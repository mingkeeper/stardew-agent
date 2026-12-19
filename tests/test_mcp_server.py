"""Exercise the installed MCP command over real stdio pipes."""

import asyncio
import json
import os
import shutil
import socket
import sysconfig
from contextlib import asynccontextmanager

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@asynccontextmanager
async def connect(*args, env=None):
    command = shutil.which("stardew-mcp", path=sysconfig.get_path("scripts"))
    assert command, "the installed package must expose stardew-mcp"
    params = StdioServerParameters(command=command, args=list(args), env=env)
    async with asyncio.timeout(60):
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                handshake = await client.initialize()
                assert handshake.serverInfo.name == "stardew-mcp"
                yield client


async def test_client_can_read_the_fake_farm():
    async with connect("--backend", "fake") as client:
        tools = (await client.list_tools()).tools
        assert {tool.name for tool in tools} == {
            "observe", "doctor", "farm_snapshot", "move_to", "stop", "farm_till", "farm_plant", "farm_water",
            "travel_to", "interact", "menu_choose", "menu_close",
            "inventory_move", "inventory_equip", "inventory_use", "chest_transfer", "shop_buy", "shop_sell",
            "farm_clear", "farm_fill", "farm_fertilize", "farm_harvest", "farm_batch",
            "machine_load", "machine_collect", "farm_ship", "farm_craft",
            "animal_pet", "animal_feed", "animal_collect", "farm_sleep", "farm_settle",
            "farm_build_order", "tool_upgrade_order", "tool_upgrade_collect",
            "npc_info", "talk_to", "give_gift", "quest_accept", "quest_deliver", "quest_claim",
            "event_choose", "bundle_donate", "joja_purchase",
        }
        assert {tool.name for tool in tools if tool.annotations.readOnlyHint} == {"observe", "doctor", "farm_snapshot", "npc_info"}

        diagnostic = await client.call_tool("doctor", {})
        assert not diagnostic.isError
        assert diagnostic.structuredContent["backend"] == "fake"

        target = {"map_id": "Farm", "x": 80, "y": 22}
        reply = await client.call_tool("observe", {"targets": [target]})
        assert not reply.isError
        payload = reply.structuredContent
        assert json.loads(reply.content[0].text) == payload
        assert payload["backend"] == "fake"
        farm = payload["observation"]
        assert farm["map_id"] == "Farm"
        seeds = next(row for row in farm["inventory"]["items"] if row["item_id"] == "472")
        assert seeds["name"] == "防风草种子" and seeds["quantity"] == 15
        tiles = {(tile["x"], tile["y"]): tile for tile in farm["tiles"]}
        assert tiles[(64, 16)]["watered"] is False
        assert tiles[(80, 22)]["watered"] is None


async def test_farm_snapshot_paginates_and_rejects_a_changed_sample():
    async with connect("--backend", "fake") as client:
        first = await client.call_tool("farm_snapshot", {"page_size": 1})
        assert not first.isError
        snapshot = first.structuredContent
        assert snapshot["regions"] == ["Farm"]
        assert snapshot["summary"]["tillable"] == 4
        assert len(snapshot["tiles"]) == 1

        second = await client.call_tool("farm_snapshot", {"page_size": 1, "cursor": snapshot["next_cursor"]})
        assert not second.isError
        assert second.structuredContent["snapshot_id"] == snapshot["snapshot_id"]
        assert second.structuredContent["tiles"] != snapshot["tiles"]

        target = {"map_id": "Farm", "x": 64, "y": 16}
        observed = (await client.call_tool("observe", {"targets": [target]})).structuredContent["observation"]
        till = await client.call_tool("farm_till", {
            "target": target, "session_id": observed["session_id"],
            "control_epoch": observed["control_epoch"], "operation_id": "snapshot-mutation",
        })
        assert not till.isError
        stale = await client.call_tool("farm_snapshot", {"cursor": snapshot["next_cursor"]})
        assert stale.isError
        assert stale.structuredContent["reason"] == "snapshot_changed"


async def test_default_live_mode_remains_discoverable_with_invalid_bridge_config():
    async with connect(env={"STARDEW_BRIDGE_PORT": "invalid"}) as client:
        assert {"observe", "doctor"} <= {tool.name for tool in (await client.list_tools()).tools}
        report = await client.call_tool("doctor", {})
        assert not report.isError  # Diagnosis succeeded and describes the configuration issue.
        assert report.structuredContent["status"] == "config_invalid"
        reply = await client.call_tool("observe", {})
        assert reply.isError
        assert reply.structuredContent["backend"] == "live"
        assert reply.structuredContent["status"] == "config_invalid"
        assert "observation" not in reply.structuredContent


async def test_live_diagnosis_keeps_game_and_protocol_status_distinct():
    # Reserve a loopback port without listening so this test never reads a player's game.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        async with connect(env={"STARDEW_BRIDGE_PORT": str(reserved.getsockname()[1])}) as client:
            diagnosis = await client.call_tool("doctor", {})
            assert not diagnosis.isError
            report = diagnosis.structuredContent
            assert report["backend"] == "live" and report["ok"] is False
            assert report["bridge"]["connected"] is False
            reply = await client.call_tool("observe", {})
            assert reply.isError
            assert reply.structuredContent["status"] == "bridge_unavailable"


async def test_invalid_arguments_and_wrong_map_leave_the_session_usable():
    async with connect("--backend", "fake") as client:
        invalid = await client.call_tool("observe", {"targets": [{"x": 1, "y": "bad"}]})
        assert invalid.isError
        extra = await client.call_tool("doctor", {"unexpected": True})
        assert extra.isError
        wrong_map = await client.call_tool("observe", {"targets": [{"map_id": "Town", "x": 1, "y": 2}]})
        assert wrong_map.isError
        assert wrong_map.structuredContent["reason"] == "invalid_target"
        assert not (await client.call_tool("observe", {})).isError


@pytest.mark.parametrize("with_wood_provenance", [False, True])
async def test_stdio_observe_reads_the_agentcontrol_reply_and_its_build(with_wood_provenance):
    target = {"map_id": "Farm", "x": 45, "y": 25}
    requests = []
    provenance = {"source_operation_id": "clear-tree", "source_target": target, "origin": "tree"}
    known_drop = {"id": "known", "target": target, "item_id": "(O)388", "quality": 0, "quantity": 2,
                  "chunk_count": 2, **provenance}
    unknown_drop = {"id": "unknown", "target": target, "item_id": "(O)388", "quality": 0, "quantity": 1,
                    "chunk_count": 1}
    wood_pickups = {"events": [{"event_id": 2, "drop_id": "known", "farmer_id": "Test", "item_id": "(O)388",
                               "quality": 0, "quantity": 1, **provenance}], "dropped_through": 1}

    async def game_bridge(reader, writer):
        try:
            requests.append(json.loads(await asyncio.wait_for(reader.readline(), timeout=4)))
            payload = {
                "schema": 1, "ok": True, "bridge": "AgentControl 1.0.0",
                "save_key": "test-save", "session_id": "test-session", "seq": 11,
                "player": {"map_id": "Farm", "farmer_id": "Test", "x": 42, "y": 24},
                "inventory": [{"slot": 1, "name": "防风草种子", "item_id": "(O)472", "quantity": 15}],
                "tiles": [{**target, "in_bounds": True, "kind": "soil", "watered": False}],
            }
            if with_wood_provenance:
                payload.update(pickups=[known_drop, unknown_drop], wood_pickups=wood_pickups)
            writer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(game_bridge, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        async with connect(env={"STARDEW_BRIDGE_PORT": str(port)}) as client:
            reply = await client.call_tool("observe", {"targets": [target]})

    assert requests == [{"op": "observe", "radius": 3, "targets": [[45, 25]]}]
    assert not reply.isError
    result = reply.structuredContent
    assert result["capabilities"]["bridge_build"] == "AgentControl 1.0.0"
    snapshot = result["observation"]
    assert snapshot["seq"] == 11
    assert snapshot["inventory"]["items"][0]["item_id"] == "(O)472"
    assert snapshot["tiles"][0]["same_frame"] is True
    assert snapshot["tiles"][0]["watered"] is False
    if with_wood_provenance:
        assert snapshot["pickups"] == [known_drop, unknown_drop]
        assert snapshot["wood_pickups"] == wood_pickups
        assert snapshot["wood_pickups"]["events"][0]["farmer_id"] == snapshot["player"]["farmer_id"]
    else:
        assert "wood_pickups" not in snapshot


@pytest.mark.parametrize("args,configured", [
    ((), "stardojo"),
    (("--bridge", "stardojo"), "agentcontrol"),
])
async def test_mcp_can_select_the_stardojo_protocol(args, configured):
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        env = {"STARDEW_BRIDGE_PORT": str(reserved.getsockname()[1]), "STARDEW_BRIDGE": configured}
        async with connect(*args, env=env) as client:
            reply = await client.call_tool("doctor", {})
            assert not reply.isError
            assert any("StarDojo2025/" in gap for gap in reply.structuredContent["fields"]["gaps"])


@pytest.mark.live
async def test_mcp_observes_the_loaded_game():
    keys = ("STARDEW_GAME_DIR", "STARDEW_BRIDGE_PORT", "STARDEW_BRIDGE_RADIUS", "STARDEW_BRIDGE")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    async with connect("--backend", "live", env=env) as client:
        diagnosis = await client.call_tool("doctor", {})
        assert not diagnosis.isError
        report = diagnosis.structuredContent
        if report["ok"]:
            reply = await client.call_tool("observe", {})
            assert not reply.isError
            sampled = reply.structuredContent["observation"]
            initial = report["observation"]
            assert sampled["player"]["farmer_id"] == initial["player"]["farmer_id"]
            assert sampled["map_id"] == initial["map_id"]
            assert sampled["tiles"]
            if initial["session_id"] is not None:
                assert sampled["session_id"] == initial["session_id"]
                assert sampled["seq"] > initial["seq"]
    if report["status"] in {"process_not_running", "bridge_unavailable", "save_not_loaded"}:
        pytest.skip(report["message"])
    assert report["ok"], report["message"]


async def test_fake_mvp_three_tiles_and_duplicate_plant():
    async with connect("--backend", "fake") as client:
        before = (await client.call_tool("observe", {})).structuredContent["observation"]
        context = {key: before[key] for key in ("session_id", "control_epoch")}
        candidates = [tile for tile in before["tiles"] if tile["tillable"] and tile["has_hoe_dirt"] is False]
        assert len(candidates) == 4
        targets = [{key: tile[key] for key in ("map_id", "x", "y")} for tile in candidates]
        for index, target in enumerate(targets[:3]):
            for action in ("farm_till", "farm_plant", "farm_water"):
                arguments = {**context, "operation_id": f"{index}-{action}", "target": target}
                if action == "farm_plant":
                    arguments["seed_id"] = "(O)472"
                reply = await client.call_tool(action, arguments)
                assert not reply.isError, reply.structuredContent
                if action == "farm_plant":
                    repeated = await client.call_tool(action, arguments)
                    assert repeated.structuredContent == reply.structuredContent
                    conflict = await client.call_tool(action, {**arguments, "seed_id": "472"})
                    assert conflict.structuredContent["reason"] == "operation_conflict"
        after = (await client.call_tool("observe", {"targets": targets})).structuredContent["observation"]
        assert after["seq"] > before["seq"]
        assert after["inventory"]["items"][2]["quantity"] == 12
        assert after["player"]["watering_can_water"] == 37
        rows = {(tile["x"], tile["y"]): tile for tile in after["tiles"]}
        for target in targets[:3]:
            tile = rows[target["x"], target["y"]]
            assert tile["crop"]["crop_id"] == "472" and tile["watered"]
        assert rows[targets[3]["x"], targets[3]["y"]] == candidates[3]


async def test_fake_mcp_stop_cancels_in_flight_action():
    async with connect("--backend", "fake") as client:
        snapshot = (await client.call_tool("observe", {})).structuredContent["observation"]
        keys = {key: snapshot[key] for key in ("session_id", "control_epoch")}
        move = {**keys, "operation_id": "move", "target": {"map_id": "Farm", "x": 68, "y": 16}}
        task = asyncio.create_task(client.call_tool("move_to", move))
        await asyncio.sleep(0.05)
        stop = await client.call_tool("stop", {**keys, "operation_id": "stop"})
        assert not stop.isError
        assert (await task).structuredContent["status"] == "cancelled"
        delayed = await client.call_tool("move_to", {**move, "operation_id": "delayed"})
        assert delayed.structuredContent["reason"] == "stale_control"
        current = {**move, "control_epoch": stop.structuredContent["control_epoch"]}
        blocked = await client.call_tool("move_to", {
            **current, "operation_id": "blocked", "target": {"map_id": "Farm", "x": 65, "y": 16},
        })
        assert blocked.structuredContent["reason"] == "unreachable"
        arrived = await client.call_tool("move_to", {**current, "operation_id": "arrive"})
        assert arrived.structuredContent["position"] == move["target"]


@pytest.mark.live
async def test_live_farming_mvp():
    """Opt in only with a disposable spring farm and basic tools."""
    if os.environ.get("STARDEW_MVP_LIVE") != "1":
        pytest.skip("set STARDEW_MVP_LIVE=1 only with a disposable spring farm")
    from pathlib import Path

    def selected(snapshot, target):
        return next(
            tile for tile in snapshot["tiles"]
            if all(tile[key] == target[key] for key in ("map_id", "x", "y"))
        )

    def seed_count(snapshot):
        return sum(row["quantity"] for row in snapshot["inventory"]["items"] if row["item_id"] == "(O)472")

    async with connect("--backend", "live", "--bridge", "agentcontrol", env={
        key: os.environ[key] for key in ("STARDEW_GAME_DIR", "STARDEW_BRIDGE_PORT") if key in os.environ
    }) as client:
        diagnostic = (await client.call_tool("doctor", {})).structuredContent
        assert diagnostic["status"] == "ready", diagnostic
        assert diagnostic["capabilities"]["commands"]["submit"] == "available", diagnostic
        evidence = {}

        async def observe(targets=()):
            reply = await client.call_tool("observe", {"targets": list(targets)})
            assert not reply.isError, reply.structuredContent
            return reply.structuredContent["observation"]

        initial = await observe()
        assert initial["map_id"] == "Farm"
        assert seed_count(initial) >= 3
        assert initial["player"]["watering_can_water"] >= 3
        nearby = [tile for tile in initial["tiles"] if tile["tillable"] and tile["walkable"]]
        px, py = initial["player"]["x"], initial["player"]["y"]
        nearby.sort(key=lambda tile: abs(tile["x"] - px) + abs(tile["y"] - py))
        assert len(nearby) >= 4
        targets = [{key: tile[key] for key in ("map_id", "x", "y")} for tile in nearby[:4]]
        before = await observe(targets)
        evidence["before"] = before
        keys = {key: before[key] for key in ("session_id", "control_epoch")}
        move_to = next(
            target for target in targets if (target["x"], target["y"]) != (px, py)
        )

        async def action(name, **args):
            reply = await client.call_tool(name, {**keys, **args})
            evidence[args["operation_id"]] = reply.structuredContent
            return reply

        arrived = await action("move_to", operation_id="move", target=move_to)
        assert not arrived.isError, arrived.structuredContent
        assert arrived.structuredContent["position"] == move_to
        out = await action("move_to", operation_id="outside", target={"map_id": "Farm", "x": -1, "y": -1})
        assert out.structuredContent["reason"] == "out_of_bounds"
        for index, target in enumerate(targets[:3]):
            for command in ("farm_till", "farm_plant", "farm_water"):
                args = {"target": target, "operation_id": f"{index}-{command}"}
                if command == "farm_plant":
                    args["seed_id"] = "(O)472"
                reply = await action(command, **args)
                assert not reply.isError, reply.structuredContent
                if command == "farm_plant":
                    assert (await action(command, **args)).structuredContent == reply.structuredContent
                observed = await observe(targets)
                evidence[f"{args['operation_id']}-observation"] = observed
                tile = selected(observed, target)
                assert tile["has_hoe_dirt"] and tile["same_frame"]
                if command == "farm_till":
                    assert tile["watered"] is False
                else:
                    assert tile["crop"]["crop_id"] in ("472", "(O)472")
                    assert seed_count(observed) == seed_count(before) - index - 1
                    assert tile["watered"] == (command == "farm_water")
        after = await observe(targets)
        evidence["after"] = after
        assert seed_count(before) - seed_count(after) == 3
        assert before["player"]["watering_can_water"] - after["player"]["watering_can_water"] == 3
        assert selected(before, targets[3]) == selected(after, targets[3])
        assert after["seq"] > before["seq"] and after["session_id"] == before["session_id"]
        first = targets[0]
        distant_tiles = [
            {"map_id": "Farm", "x": first["x"] + dx, "y": first["y"] + dy}
            for dx, dy in (
                (5, 2), (5, -2), (2, 5), (-2, 5), (-5, 2), (-5, -2),
                (2, -5), (-2, -5), (0, 5), (5, 0), (0, -5), (-5, 0),
            )
        ]
        distances = await observe(distant_tiles)
        for index, tile in enumerate(distant_tiles):
            observed = selected(distances, tile)
            if not observed["walkable"] or observed["kind"] in ("obstacle", "water"):
                continue
            if not (await action("move_to", operation_id=f"distant-{index}", target=tile)).isError:
                break
        else:
            raise AssertionError(f"no reachable stand outside the observation radius: {evidence}")
        distant = await observe([first])
        evidence["outside_radius"] = distant
        assert distant["session_id"] == before["session_id"]
        assert distant["save_key"] == before["save_key"] and distant["seq"] > after["seq"]
        assert max(abs(distant["player"][key] - first[key]) for key in ("x", "y")) > 3
        assert selected(distant, first) == selected(after, first)
        assert seed_count(distant) == seed_count(after)
        if output := os.environ.get("STARDEW_MVP_EVIDENCE"):
            Path(output).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")


async def test_mcp_retries_same_operation_after_lost_reply():
    requests = []

    async def game_bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            if len(requests) == 1:
                return
            writer.write(b'{"schema":1,"status":"succeeded","operation_id":"plant-once"}\n')
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(game_bridge, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        async with connect("--backend", "live", "--bridge", "agentcontrol", env={
            "STARDEW_BRIDGE_PORT": str(port),
        }) as client:
            reply = await client.call_tool("farm_plant", {
                "session_id": "save-session", "control_epoch": 0,
                "target": {"map_id": "Farm", "x": 45, "y": 25},
                "operation_id": "plant-once", "seed_id": "(O)472",
            })
            assert not reply.isError
    assert len(requests) == 2 and requests[0] == requests[1]


@pytest.mark.parametrize(("food_enabled", "threshold", "echo"), [
    (False, None, True), (True, None, True), (True, 10, True), (True, 10, False),
])
async def test_stdio_mine_survival_is_explicit_and_preserves_original_arguments(food_enabled, threshold, echo):
    requests = []
    activity = {"enabled": True, "state": "defending", "min_health": 30, "remaining_ms": 29600,
                "interrupted_operation_id": "ore-once"}
    if threshold is not None and echo:
        activity["food"] = {"food_stamina_threshold": threshold}

    async def game_bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            if request["op"] == "observe":
                payload = {"schema": 1, "ok": True, "action_protocol": 1, "extra_actions": ["mine_survival"],
                           "session_id": "mine-session", "control_epoch": 8, "seq": 11,
                           "player": {"map_id": "UndergroundMine81", "farmer_id": "Test", "x": 13, "y": 5},
                           "mine_survival": activity}
            elif len(requests) == 1:
                payload = {"schema": 1, "status": "running"}
            else:
                payload = {"schema": 1, "status": "succeeded", "reason": "mine_survival_enabled", "after": activity,
                           "operation_id": request["operation_id"]}
            writer.write(json.dumps(payload).encode("utf-8") + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    action = {"session_id": "mine-session", "control_epoch": 7, "operation_id": "arm-once", "mode": "enable"}
    async with await asyncio.start_server(game_bridge, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        async with connect(env={"STARDEW_BRIDGE_PORT": str(port)}) as client:
            assert "mine_survival" in {tool.name for tool in (await client.list_tools()).tools}
            assert (await client.call_tool("mine_survival", action)).isError
            assert (await client.call_tool("mine_survival", {**action, "mode": "disable", "min_health": 30})).isError
            food = {"food_allowlist": [{"item_id": "(O)194", "reserve": 2.0}]} if food_enabled else {}
            if food_enabled:
                assert (await client.call_tool("mine_survival", {**action, **food, "mode": "renew", "lease_seconds": 30})).isError
                assert (await client.call_tool("mine_survival", {**action, "min_health": 30, "lease_seconds": 30,
                    "food_allowlist": [*food["food_allowlist"], {"item_id": "(O)194", "reserve": 3}]})).isError
            arguments = {**action, **food, "min_health": 30.0, "lease_seconds": 30}
            if threshold is not None:
                arguments["food_stamina_threshold"] = threshold
                for invalid in (
                    {**action, "lease_seconds": 30, "min_health": 30, "food_stamina_threshold": 10},
                    {**arguments, "food_allowlist": []}, {**arguments, "food_stamina_threshold": 0},
                    {**arguments, "food_stamina_threshold": 25}, {**arguments, "food_stamina_threshold": 10.0},
                    {**action, "mode": "renew", "lease_seconds": 30, "food_stamina_threshold": 10},
                    {**action, "mode": "disable", "food_stamina_threshold": 10},
                ):
                    assert (await client.call_tool("mine_survival", invalid)).isError
            reply = await client.call_tool("mine_survival", arguments)
            assert reply.structuredContent["reason"] == (
                "mine_survival_enabled" if echo else "food_stamina_threshold_unverified"
            )
            snapshot = (await client.call_tool("observe", {})).structuredContent
            assert snapshot["capabilities"]["commands"]["mine_survival"] == "available"
            assert snapshot["observation"]["mine_survival"] == activity
            assert snapshot["observation"]["control_epoch"] == 8
    submitted, polled, observed = requests
    assert polled == {**submitted, "poll": True}
    assert submitted["poll"] is False
    assert submitted["control_epoch"] == 7
    assert submitted["operation_id"] == "arm-once"
    expected = {"food_allowlist": [{"item_id": "(O)194", "reserve": 2}]} if food_enabled else {}
    if threshold is not None:
        expected["food_stamina_threshold"] = threshold
    assert submitted["action_args"] == {"mode": "enable", "lease_seconds": 30, "min_health": 30, **expected}
    if food_enabled:
        assert type(submitted["action_args"]["food_allowlist"][0]["reserve"]) is int
    assert type(submitted["action_args"]["min_health"]) is int
    assert observed["op"] == "observe"


@pytest.mark.parametrize("arguments", [("--backend", "fake"), ("--bridge", "stardojo")])
async def test_exit_to_title_is_agentcontrol_only(arguments):
    async with connect(*arguments) as client:
        tools = {tool.name for tool in (await client.list_tools()).tools}
        assert {"exit_to_title", "mine_survival"}.isdisjoint(tools)


async def test_stdio_mine_scythe_reconnect_returns_interrupted_receipt_without_another_swing():
    target = {"map_id": "UndergroundMine81", "x": 14, "y": 6}
    scythe = {"slot": 4, "item_id": "(W)47", "hit_damage": 1, "stamina_per_hit_upper_bound": 0}
    weed = {"id": "purple-weed", "item_id": "(O)316", "target": target, "remaining_durability": 0}
    reward = {"id": "coal_bag:16:6", "kind": "coal_bag", "state": "available",
              "target": {**target, "x": 16}, "approach": {**target, "x": 15}}
    protection = {"state": "watching", "min_health": 30}
    arguments = {"session_id": "mine-session", "control_epoch": 3, "operation_id": "swing-once",
                 "target": target, "visit_id": "visit-81", "target_id": weed["id"],
                 "tool_slot": 4, "tool_item_id": scythe["item_id"]}
    original = None
    submitted = []
    claims = []
    owner = "defdc5ab02cc4cbca724051a32dc409c"
    receipt = {"schema": 1, "status": "unknown", "reason": "mine_survival_interrupted",
               "operation_id": "swing-once", "control_epoch": 3,
               "after": {"visit_id": "visit-81", "target_id": weed["id"], "tool_slot": 4,
                         "tool_item_id": scythe["item_id"], "swings": 1, "swept_tiles": [target]}}

    async def game_bridge(reader, writer):
        nonlocal original
        try:
            request = json.loads(await reader.readline())
            if request["op"] == "observe":
                payload = {"schema": 1, "ok": True, "action_protocol": 1,
                           "extra_actions": ["mine_scythe", "mine_reward", "mine_survival"],
                           "session_id": "mine-session", "control_epoch": 3 if original is None else 5,
                           "player": {"map_id": "UndergroundMine81", "farmer_id": "Test", "x": 13, "y": 5},
                           "mining": {"visit_id": "visit-81", "weeds": [weed] if original is None else [],
                                      "scythe": scythe, "rewards": [reward]}, "mine_survival": protection}
            elif request["op"] == "mine_reward":
                claims.append(request)
                payload = {"schema": 1, "status": "succeeded", "reason": "mine_reward_collected",
                           "operation_id": request["operation_id"], "after": {"reward_state": "consumed",
                           "picked_up": [{"item_id": "(O)382", "quality": 0, "quantity": 6}]}}
            else:
                submitted.append(request)
                if original is None:
                    original = request
                    return  # The original request reached the bridge but its reply did not.
                payload = receipt if original == request else {"schema": 1, "status": "failed", "reason": "operation_conflict"}
            writer.write(json.dumps(payload).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(game_bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]), "STARDEW_MCP_CONTROL_OWNER": owner}
        async with connect(env=env) as client:
            observed = (await client.call_tool("observe", {})).structuredContent
            assert all(observed["capabilities"]["commands"][name] == "available"
                       for name in ("mine_scythe", "mine_reward", "mine_survival"))
            initial = observed["observation"]
            assert initial["mining"] == {"visit_id": "visit-81", "weeds": [weed], "scythe": scythe, "rewards": [reward]}
            assert initial["mine_survival"] == protection
            reply = await client.call_tool("mine_scythe", arguments)
            assert reply.structuredContent["reason"] == "mine_survival_interrupted"
        async with connect(env=env) as client:
            fresh = (await client.call_tool("observe", {})).structuredContent["observation"]
            assert fresh["control_epoch"] == 5 and fresh["mining"]["weeds"] == []
            recovered = await client.call_tool("mine_scythe", arguments)
            assert recovered.structuredContent == reply.structuredContent
            conflict = await client.call_tool("mine_scythe", {**arguments, "tool_slot": 5})
            assert conflict.structuredContent["reason"] == "operation_conflict"
            claim = await client.call_tool("mine_reward", {
                "session_id": "mine-session", "control_epoch": fresh["control_epoch"], "operation_id": "claim-once",
                "visit_id": "visit-81", "target": reward["target"], "target_id": reward["id"],
            })
            assert claim.structuredContent["after"] == {
                "reward_state": "consumed", "picked_up": [{"item_id": "(O)382", "quality": 0, "quantity": 6}],
            }
    assert len(submitted) == 4 and submitted[:3] == [original] * 3
    assert submitted[0]["owner"] == owner
    assert len(claims) == 1 and claims[0]["owner"] == owner
    assert claims[0]["action_args"] == {"visit_id": "visit-81", "target_id": reward["id"]}


async def test_exit_to_title_requires_confirmation_and_uses_original_receipt_across_connections():
    identity = {"save_key": "isolated-save", "farmer_id": "Lab", "map_id": "Farm"}
    action = {
        "session_id": "old-session", "control_epoch": 2, "operation_id": "exit-once",
        **identity, "confirm_discard_unsaved": True,
    }
    outcome = {
        "schema": 1, "status": "succeeded", "reason": "returned_to_title",
        "operation_id": "exit-once", "session_id": "old-session", "control_epoch": 2,
        "after": {"title_reached": True, "session_invalidated": True},
    }
    requests = []
    current_session = "old-session"
    owner = "1" * 32

    async def game_bridge(reader, writer):
        nonlocal current_session
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            if len(requests) == 1:
                current_session = None
                return  # Lose the response to the accepted native exit.
            if len(requests) == 2:
                payload = {"schema": 1, "status": "running", "reason": "exit_in_progress"}
            elif request["op"] == "observe" and current_session is None:
                payload = {"schema": 1, "ok": False, "error": "save_not_loaded"}
            elif request["op"] == "observe":
                payload = {
                    "schema": 1, "ok": True, "bridge": "AgentControl 0.10.0",
                    "save_key": identity["save_key"], "session_id": current_session, "seq": 1,
                    "player": {"map_id": "Farm", "x": 4, "y": 4, "farmer_id": "Lab"},
                    "inventory": [], "tiles": [],
                }
            elif current_session == "incomplete-evidence":
                payload = {**outcome, "after": None}
            elif current_session is not None:
                payload = {"schema": 1, "status": "failed", "reason": "stale_session"}
            else:
                payload = outcome
            writer.write(json.dumps(payload).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(game_bridge, "127.0.0.1", 0) as listener:
        env = {
            "STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]),
            "STARDEW_MCP_CONTROL_OWNER": owner,
        }
        async with connect("--backend", "live", "--bridge", "agentcontrol", env=env) as client:
            tool = next(tool for tool in (await client.list_tools()).tools if tool.name == "exit_to_title")
            assert tool.annotations.destructiveHint and tool.annotations.idempotentHint
            for invalid in ({**action, "confirm_discard_unsaved": False},
                            {key: value for key, value in action.items() if key != "confirm_discard_unsaved"},
                            {**action, "confirm_discard_unsaved": "true"}):
                assert (await client.call_tool(tool.name, invalid)).isError
            assert requests == []
            result = await client.call_tool(tool.name, action)
            assert not result.isError
            assert result.structuredContent == {"backend": "live", **outcome}
            assert requests[0] == requests[1]
            assert requests[2] == {**requests[0], "poll": True}
            assert requests[0]["owner"] == owner
            assert requests[0]["action_args"] == {**identity, "confirm_discard_unsaved": True}
            title = await client.call_tool("observe", {})
            assert title.isError and title.structuredContent["reason"] == "save_not_loaded"

        async with connect("--backend", "live", "--bridge", "agentcontrol", env=env) as client:
            replay = await client.call_tool(tool.name, action)
            assert replay.structuredContent == result.structuredContent
            current_session = "new-session"  # Simulate the operator manually reloading the same save.
            stale = await client.call_tool(tool.name, action)
            assert stale.isError and stale.structuredContent["reason"] == "stale_session"
            observed = (await client.call_tool("observe", {})).structuredContent["observation"]
            assert observed["session_id"] == current_session and observed["save_key"] == identity["save_key"]
            current_session = "incomplete-evidence"
            incomplete = await client.call_tool(tool.name, action)
            assert incomplete.isError and incomplete.structuredContent["status"] == "unknown"


async def test_mcp_exposes_starter_gift_interaction_and_claim_evidence():
    target = {"map_id": "FarmHouse", "x": 3, "y": 7}
    gift = {"id": "starter_gift:3:7", "kind": "starter_gift", "target": target, "available": True}
    before = {"item_id": "(O)472", "quantity": 0, "gift_present": True}
    after = {**before, "quantity": 15, "gift_present": False}
    requests = []

    async def game_bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            if request["op"] == "observe":
                payload = {
                    "schema": 1, "ok": True, "bridge": "AgentControl 0.10.0", "save_key": "test-save",
                    "session_id": "test-session", "seq": 1, "control_epoch": 0,
                    "player": {**target, "x": 4, "farmer_id": "Test"}, "inventory": [], "tiles": [],
                    "game_date": {"year": 1, "season": "spring", "day": 1},
                    "interactions": [gift],
                }
            else:
                payload = {"schema": 1, "operation_id": "claim", "status": "succeeded",
                           "reason": "starter_gift_claimed", "before": before, "after": after}
            writer.write(json.dumps(payload).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(game_bridge, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        async with connect("--bridge", "agentcontrol", env={"STARDEW_BRIDGE_PORT": str(port)}) as client:
            observed = await client.call_tool("observe", {})
            assert not observed.isError, observed.structuredContent
            state = observed.structuredContent["observation"]
            assert state["game_date"] == "Spring 1, Year 1"
            assert state["interactions"] == [gift]
            claimed = await client.call_tool("interact", {
                "session_id": state["session_id"], "control_epoch": state["control_epoch"],
                "operation_id": "claim", "target": gift["target"], "object_id": gift["id"],
            })
            assert not claimed.isError, claimed.structuredContent
            assert claimed.structuredContent["before"] == before
            assert claimed.structuredContent["after"] == after
    read, action = requests
    assert read["op"] == "observe"
    assert (action["op"], action["target"], action["object_id"]) == ("interact", target, gift["id"])


async def test_farm_work_stdio_binds_layout_and_only_polls_after_lost_submission():
    requests = []
    tile = {"map_id": "Farm", "x": 69, "y": 20}
    identity = {"operation_id": "deposit-one", "session_id": "farm", "control_epoch": 5}
    work = {"task": "depot_deposit", "chest_id": "managed", "item_id": "(O)388", "source_slot": 4.0,
            "quality": 0, "stack": 30, "stack_id": "stack-4", "quantity": 7.0, "merge_only": True}
    args = {**identity, "target": tile, "day": 10, "work": work}

    async def bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            if request["op"] == "farm_details":
                reply = {"schema": 1, "ok": True, "section": request["section"], "data": {"target": tile}}
            elif not request["poll"]:
                return  # Simulate a lost response after the mutation.
            else:
                reply = {"schema": 1, **identity, "target": tile, "status": "succeeded", "reason": "completed",
                         "after": {"quantity": 7}}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        async with connect("--backend", "live", env={"STARDEW_BRIDGE_PORT": str(port)}) as client:
            assert "farm_work" in {tool.name for tool in (await client.list_tools()).tools}
            for section in ("layout", "operations"):
                result = await client.call_tool("farm_details", {"section": section})
                assert result.structuredContent["data"] == {"target": tile}
            assert (await client.call_tool("farm_work", {**args, "work": {**work, "quantity": -1}})).isError
            assert (await client.call_tool("farm_work", {**args, "work": {"task": "depot_expand"}})).isError
            assert (await client.call_tool("farm_work", {**args, "work": {"task": "farm_sleep"}})).isError
            result = await client.call_tool("farm_work", args)
            assert not result.isError and result.structuredContent["after"] == {"quantity": 7}
            replay = await client.call_tool("farm_work", {**args, "receipt_only": True})
            assert replay.structuredContent == result.structuredContent
            trip = await client.call_tool("travel_to", {**identity, "target": tile, "receipt_only": True})
            assert not trip.isError
    assert [entry.get("poll") for entry in requests] == [None, None, False, True, True, True]
    assert requests[-1]["op"] == "travel_to" and "receipt_only" not in requests[-1]
    first, poll, replay = requests[2:5]
    assert {**first, "poll": True} == poll == replay
    assert first["op"] == "farm_work" and first["action_args"] == {"day": 10, **work}
    assert type(first["action_args"]["quantity"]) is int and type(first["action_args"]["source_slot"]) is int


async def test_chest_place_uses_the_selected_wooden_chest_slot():
    requests = []

    async def game_bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            if len(requests) == 1:
                return
            row = {"item_id": "(BC)130", "source_slot": 7, "quantity": 2}
            result = {
                "schema": 1, "operation_id": "place-once", "status": "succeeded",
                "reason": "chest_placed", "target": request["target"],
                "before": row, "after": {**row, "quantity": 1, "object_id": "chest:65:16"},
            }
            writer.write(json.dumps(result).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(game_bridge, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        async with connect("--bridge", "agentcontrol", env={"STARDEW_BRIDGE_PORT": str(port)}) as client:
            tools = (await client.list_tools()).tools
            assert "chest_place" in {tool.name for tool in tools}
            args = {
                "session_id": "test-session", "control_epoch": 0, "operation_id": "place-once",
                "target": {"map_id": "Farm", "x": 65, "y": 16},
                "source_slot": 7.0, "item_id": "(BC)130", "quality": 0.0,
            }
            assert (await client.call_tool("chest_place", {**args, "item_id": "(BC)BigChest"})).isError
            assert not requests
            reply = await client.call_tool("chest_place", args)
            assert not reply.isError, reply.structuredContent
            receipt = reply.structuredContent
            assert receipt["before"]["quantity"] - receipt["after"]["quantity"] == 1
            assert receipt["after"]["object_id"] == "chest:65:16"

    first, retry = requests
    assert first == retry and first["op"] == "chest_place" and first["target"] == args["target"]
    assert first["operation_id"] == args["operation_id"] and first["poll"] is False
    stack = first["action_args"]
    assert stack == {"source_slot": 7, "item_id": "(BC)130", "quality": 0}
    assert type(stack["source_slot"]) is type(stack["quality"]) is int


@pytest.mark.live
async def test_live_control_ownership_and_disconnected_writer():
    if os.environ.get("STARDEW_MVP_LIVE") != "1":
        pytest.skip("set STARDEW_MVP_LIVE=1 only with a disposable spring farm")
    from stardew_agent.backends import AgentControlBackend, AgentControlConfig
    from stardew_agent.contracts import ActionRequest, TileRef

    config = AgentControlConfig.from_env()
    writer, observer = AgentControlBackend(config=config), AgentControlBackend(config=config)
    initial = observer.observe()
    assert initial.map_id == "Farm"
    # A far target gives the second connection time to compete while the farmer is moving.
    current = initial.player.ref
    offsets = ((15, 0), (-15, 0), (0, 15), (0, -15))
    candidates = [TileRef("Farm", current.x + dx, current.y + dy) for dx, dy in offsets]
    sampled = observer.observe(candidates)
    candidates = [
        tile for tile in candidates
        if (reading := sampled.tile(tile)).walkable and reading.kind.value not in ("obstacle", "water")
    ]
    for index, target in enumerate(candidates):
        request = ActionRequest("move_to", initial.session_id, initial.control_epoch, f"lease-{index}", target)
        assert writer.action(request)["status"] == "running"
        competing = ActionRequest("move_to", initial.session_id, initial.control_epoch, f"compete-{index}", target)
        if observer.action(competing)["reason"] == "control_busy":
            break
        raise AssertionError("the bridge granted a second writer control")
    else:
        pytest.fail("the control fixture needs a walkable target 15 tiles away")
    # Short read connections neither acquire control nor renew the writer's lease.
    observer.observe()
    await asyncio.sleep(2.8)
    receipt = writer.action(request, poll=True)
    assert receipt["reason"] == "control_expired", receipt
    released = observer.observe()
    assert released.control_epoch > initial.control_epoch
    await asyncio.sleep(0.35)
    assert observer.observe().player.ref == released.player.ref
    assert observer.action(competing)["reason"] == "stale_control"
    old = ActionRequest("move_to", "other-session", released.control_epoch, "stale", target)
    assert writer.action(old)["reason"] == "stale_session"


    async with connect("--backend", "live", "--bridge", "agentcontrol", env={
        "STARDEW_BRIDGE_PORT": str(config.port),
    }) as client:
        keys = {"session_id": released.session_id, "control_epoch": released.control_epoch}
        movement = asyncio.create_task(client.call_tool("move_to", {
            **keys, "operation_id": "stoppable", "target": current.to_dict(),
        }))
        async with asyncio.timeout(3):
            while observer.observe().player.ref == released.player.ref:
                await asyncio.sleep(0.05)
        stopped = await client.call_tool("stop", {**keys, "operation_id": "stop-live"})
        assert not stopped.isError, stopped.structuredContent
        assert (await movement).structuredContent["reason"] == "stopped"
        stable = observer.observe()
        assert stable.control_epoch > released.control_epoch
        await asyncio.sleep(0.35)
        assert observer.observe().player.ref == stable.player.ref


async def test_navigation_opens_the_observed_counter_and_returns_to_farm():
    async with connect("--backend", "fake") as client:
        async def observe():
            return (await client.call_tool("observe", {})).structuredContent["observation"]

        async def action(name, operation_id, **arguments):
            return await client.call_tool(name, {
                "session_id": start["session_id"], "control_epoch": start["control_epoch"],
                "operation_id": operation_id, **arguments,
            })

        start = await observe()
        assert any(exit["destination"]["map_id"] == "BusStop" for exit in start["exits"])
        shop = {"map_id": "SeedShop", "x": 5, "y": 17}
        trip = await action("travel_to", "outbound", target=shop)
        assert not trip.isError and trip.structuredContent["position"] == shop
        farm_tile = {"map_id": "Farm", "x": 64, "y": 16}
        for command in ("move_to", "farm_till"):
            wrong_map = await action(command, command, target=farm_tile)
            assert wrong_map.isError and wrong_map.structuredContent["reason"] == "wrong_map"
            assert wrong_map.structuredContent["position"] == shop
        counter = next(obj for obj in (await observe())["interactions"] if obj["kind"] == "counter")
        opened = await action("interact", "open", target=counter["target"], object_id=counter["id"])
        assert not opened.isError
        menu = (await observe())["menu_state"]
        assert menu["kind"] == "shop"
        invalid = await action("menu_choose", "invalid", menu_id=menu["id"], option_id="buy")
        assert invalid.isError and invalid.structuredContent["reason"] == "invalid_option"
        assert (await observe())["menu_state"]["id"] == menu["id"]
        assert not (await action("menu_close", "close", menu_id=menu["id"])).isError
        assert not (await action("interact", "reopen", target=counter["target"], object_id=counter["id"])).isError
        stale = await action("menu_close", "stale", menu_id=menu["id"])
        assert stale.isError and stale.structuredContent["reason"] == "stale_menu"
        current = (await observe())["menu_state"]
        assert not (await action("menu_close", "close-again", menu_id=current["id"])).isError
        returned = await action("travel_to", "return", target=start["player"])
        assert returned.isError  # Coordinates require a TileRef, not a player snapshot.
        home = {key: start["player"][key] for key in ("map_id", "x", "y")}
        returned = await action("travel_to", "return", target=home)
        assert not returned.isError and returned.structuredContent["position"] == home


async def test_dialogue_choices_expire_after_advancing_a_page():
    async with connect("--backend", "fake") as client:
        async def observe():
            return (await client.call_tool("observe", {})).structuredContent["observation"]

        start = await observe()

        async def action(name, operation_id, **args):
            return (await client.call_tool(name, {
                "session_id": start["session_id"], "control_epoch": start["control_epoch"],
                "operation_id": operation_id, **args,
            })).structuredContent

        await action("travel_to", "shop", target={"map_id": "SeedShop", "x": 5, "y": 17})
        npc = next(entry for entry in (await observe())["interactions"] if entry["kind"] == "npc")
        old_position = {**npc["target"], "x": npc["target"]["x"] + 1}
        changed = await action("interact", "moved-npc", target=old_position, object_id=npc["id"])
        assert changed["reason"] == "interaction_changed"
        assert (await observe())["menu_state"] is None
        opened = await action("interact", "talk", target=npc["target"], object_id=npc["id"])
        page = opened["after"]
        next_page = await action("menu_choose", "advance", menu_id=page["id"], option_id="continue")
        assert next_page["reason"] == "menu_changed" and next_page["after"]["id"] != page["id"]
        stale = await action("menu_choose", "old", menu_id=page["id"], option_id="continue")
        assert stale["reason"] == "stale_menu"
        current = (await observe())["menu_state"]
        closed = await action("menu_close", "cancel", menu_id=current["id"])
        assert closed["reason"] == "menu_closed"


async def test_p5_buys_exactly_five_once_and_deposits_them_in_the_selected_chest():
    async with connect("--backend", "fake") as client:
        async def read():
            reply = await client.call_tool("observe", {})
            assert not reply.isError
            return reply.structuredContent["observation"]

        start = await read()

        async def act(name, operation_id, **fields):
            return (await client.call_tool(name, {
                "session_id": start["session_id"], "control_epoch": start["control_epoch"],
                "operation_id": operation_id, **fields,
            })).structuredContent

        assert (await act("travel_to", "shop", target={"map_id": "SeedShop", "x": 5, "y": 17}))["status"] == "succeeded"
        counter = next(row for row in (await read())["interactions"] if row["kind"] == "counter")
        assert (await act("interact", "counter", target=counter["target"], object_id=counter["id"]))["status"] == "succeeded"
        menu = (await read())["menu_state"]
        offer = next(row for row in menu["shop"]["entries"] if row["item_id"] == "(O)472")
        purchase = {"menu_id": menu["id"], "offer_id": offer["id"], "quantity": 5, "expected_unit_price": offer["price"]}
        too_many = await act("shop_buy", "sold-out", **{**purchase, "quantity": 21})
        assert too_many["reason"] == "sold_out"
        wrong_quote = await act("shop_buy", "wrong-price", **{**purchase, "expected_unit_price": 19})
        assert wrong_quote["reason"] == "price_changed"
        assert (await read())["wallet"] == 500
        receipt = await act("shop_buy", "buy-five", **purchase)
        assert receipt["status"] == "succeeded"
        assert (await act("shop_buy", "buy-five", **purchase)) == receipt
        assert (await read())["wallet"] == 400
        assert (await act("menu_close", "close-shop", menu_id=menu["id"]))["status"] == "succeeded"

        assert (await act("travel_to", "home", target={"map_id": "Farm", "x": 64, "y": 15}))["status"] == "succeeded"
        farm = await read()
        chest = next(row for row in farm["interactions"] if row["kind"] == "chest")
        assert (await act("interact", "chest", target=chest["target"], object_id=chest["id"]))["status"] == "succeeded"
        opened = await read()
        box = opened["menu_state"]
        seeds = next(row for row in opened["inventory"]["items"] if row["item_id"] == "472")
        transfer = await act("chest_transfer", "store-five", target=chest["target"], menu_id=box["id"],
                             direction="deposit", source_slot=seeds["slot"], quantity=5,
                             item_id=seeds["item_id"], quality=seeds["quality"])
        assert transfer["status"] == "succeeded" and transfer["after"]["quantity"] == 5
        final = await read()
        assert final["wallet"] == start["wallet"] - 100
        assert next(row for row in final["inventory"]["items"] if row["item_id"] == "472")["quantity"] == 15
        assert final["menu_state"]["container"]["items"][0]["quantity"] == 5


async def test_farming_selects_hoe_after_inventory_move():
    async with connect("--backend", "fake") as client:
        before = (await client.call_tool("observe", {})).structuredContent["observation"]
        context = {"session_id": before["session_id"], "control_epoch": before["control_epoch"]}
        hoe = next(row for row in before["inventory"]["items"] if row["item_id"] == "21")
        moved = await client.call_tool("inventory_move", {
            **context, "operation_id": "move-hoe", "source_slot": hoe["slot"], "destination_slot": 11,
            "item_id": hoe["item_id"], "quality": hoe["quality"], "quantity": 1,
        })
        assert not moved.isError
        tilled = await client.call_tool("farm_till", {
            **context, "operation_id": "use-moved-hoe", "target": {"map_id": "Farm", "x": 64, "y": 16},
        })
        assert not tilled.isError
        after = (await client.call_tool("observe", {})).structuredContent["observation"]
        assert after["player"]["current_tool_slot"] == 11


async def test_fish_once_keeps_one_cast_id_across_polls():
    requests = []

    async def game_bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            result = {
                "schema": 1, "operation_id": "one-cast",
                "status": "succeeded" if request["poll"] else "running",
                "reason": "fish_caught" if request["poll"] else "in_progress",
                "after": {"items": [{"item_id": "(O)145", "quantity": 1}]} if request["poll"] else {"phase": "waiting_for_bite"},
            }
            writer.write(json.dumps(result).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(game_bridge, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        async with connect("--backend", "live", "--bridge", "agentcontrol", env={
            "STARDEW_BRIDGE_PORT": str(port),
        }) as client:
            assert "fish_once" in {tool.name for tool in (await client.list_tools()).tools}
            arguments = {
                "session_id": "save-session", "control_epoch": 0, "operation_id": "one-cast",
                "target": {"map_id": "Beach", "x": 30, "y": 40},
                "stand_x": 30, "stand_y": 37, "rod_slot": 1, "rod_id": "(T)FiberglassRod",
                "cast_power": 75, "bite_timeout_seconds": 20,
            }
            assert (await client.call_tool("fish_once", {**arguments, "cast_power": 101})).isError
            assert not requests
            reply = await client.call_tool("fish_once", arguments)
            assert not reply.isError
            assert reply.structuredContent["after"]["items"] == [{"item_id": "(O)145", "quantity": 1}]
    assert [request["poll"] for request in requests] == [False, True]
    first, second = requests
    assert {**first, "poll": True} == second
    assert first["op"] == "fish_once" and first["target"] == arguments["target"]
    assert first["action_args"] == {name: arguments[name] for name in (
        "stand_x", "stand_y", "rod_slot", "rod_id", "cast_power", "bite_timeout_seconds",
    )}


async def test_farm_batch_preserves_completed_and_remaining_tiles():
    async with connect("--backend", "fake") as client:
        first = {"map_id": "Farm", "x": 64, "y": 16}
        blocked = {"map_id": "Farm", "x": 65, "y": 16}
        last = {"map_id": "Farm", "x": 67, "y": 16}
        observation = (await client.call_tool("observe", {})).structuredContent["observation"]
        args = {
            "session_id": observation["session_id"], "control_epoch": observation["control_epoch"],
            "operation_id": "batch-till", "action": "farm_till", "targets": [first, blocked, last],
        }
        result = (await client.call_tool("farm_batch", args)).structuredContent
        assert result["status"] == "partial"
        assert result["completed"] == [first]
        assert result["remaining"] == [blocked, last]
        assert (await client.call_tool("farm_batch", args)).structuredContent == result


async def test_farm_snapshot_shows_dry_planted_tiles():
    async with connect("--backend", "fake") as client:
        target = {"map_id": "Farm", "x": 64, "y": 16}
        observation = (await client.call_tool("observe", {})).structuredContent["observation"]
        args = {
            "session_id": observation["session_id"], "control_epoch": observation["control_epoch"],
            "target": target,
        }
        for command, extra in [("farm_till", {}), ("farm_plant", {"seed_id": "(O)472"})]:
            reply = await client.call_tool(command, {**args, **extra, "operation_id": command})
            assert not reply.isError
        snapshot = (await client.call_tool("farm_snapshot", {})).structuredContent
        assert snapshot["summary"]["needs_water"] == 1
        assert next(tile for tile in snapshot["tiles"] if tile["needs_water"]) == {
            **target, "needs_water": True, "mature": False, "tillable": False,
        }


async def test_p7_discovery_knowledge_and_gift_replay_over_stdio():
    async with connect("--backend", "fake") as client:
        info = await client.call_tool("npc_info", {"npc_id": "Abigail"})
        assert not info.isError and info.structuredContent["game_version"] == "1.6.15"
        assert info.structuredContent["gift_examples"][0]["item_id"] == "(O)66"
        state = (await client.call_tool("observe", {})).structuredContent["observation"]
        assert state["social"]["source"] == "fake"
        npc = state["social"]["npcs"][0]
        args = {
            "session_id": state["session_id"], "control_epoch": state["control_epoch"],
            "operation_id": "gift", "npc_id": npc["npc_id"], "target": npc["target"],
            "slot": 4, "item_id": "(O)24", "quality": 2,
        }
        given = await client.call_tool("give_gift", args)
        assert not given.isError and given.structuredContent["reason"] == "gift_given"
        assert (await client.call_tool("give_gift", args)).structuredContent == given.structuredContent
        conflict = await client.call_tool("give_gift", {**args, "slot": 3})
        assert conflict.isError and conflict.structuredContent["reason"] == "operation_conflict"


@pytest.mark.parametrize("profile", ["old", "multiplayer", "current"])
async def test_p7_agentcontrol_discovery_uses_bridge_capabilities(profile):
    from stardew_agent.contracts import SOCIAL_COMMANDS, SPECIAL_COMMANDS

    async def bridge(reader, writer):
        command = json.loads(await reader.readline())["op"]
        if command == "observe":
            payload = {
                "schema": 1, "ok": True, "bridge": "AgentControl test", "action_protocol": 1,
                "session_id": "test", "seq": 1,
                "player": {"farmer_id": "test", "map_id": "Farm", "x": 1, "y": 1},
                "extra_actions": [*SOCIAL_COMMANDS, *SPECIAL_COMMANDS] if profile == "current" else [],
                "allowed_actions": ["move_to", "stop"] if profile == "multiplayer" else None,
            }
            if profile == "current":
                payload.update(social={"npcs": []}, special={"entries": []})
        else:
            payload = {"schema": 1, "status": "failed",
                       "reason": "multiplayer_unsupported" if profile == "multiplayer" else "unsupported_op"}
        writer.write(json.dumps(payload).encode() + b"\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        async with connect("--bridge", "agentcontrol", env={"STARDEW_BRIDGE_PORT": str(port)}) as client:
            observed = await client.call_tool("observe", {})
            assert not observed.isError
            names = {tool.name for tool in (await client.list_tools()).tools}
            assert names.intersection(SOCIAL_COMMANDS) == (set(SOCIAL_COMMANDS) if profile == "current" else set())
            if profile == "current":
                assert names.issuperset(SPECIAL_COMMANDS)
                state = observed.structuredContent["observation"]
                assert state["social"] == {"npcs": []}
                assert state["special"] == {"entries": []}
            if profile != "current":
                reply = await client.call_tool("quest_claim", {
                    "session_id": "test", "control_epoch": 0, "operation_id": "quest", "quest_id": "quest:1",
                })
                assert reply.isError
                assert reply.structuredContent["reason"] == "unavailable"


async def test_p7_fake_board_event_and_reward_via_stdio():
    from uuid import uuid4

    async with connect("--backend", "fake") as client:
        async def observe():
            return (await client.call_tool("observe", {})).structuredContent["observation"]

        async def act(name, **fields):
            reply = await client.call_tool(name, {
                "session_id": initial["session_id"], "control_epoch": initial["control_epoch"],
                "operation_id": uuid4().hex, **fields,
            })
            assert not reply.isError, reply.structuredContent
            return reply.structuredContent

        async def open_site(kind):
            state = await observe()
            site = next(row for row in state["interactions"] if row["kind"] == kind)
            await act("interact", target=site["target"], object_id=site["id"])
            return await observe()

        initial = await observe()
        absent = await client.call_tool("island_depart", {
            "session_id": initial["session_id"], "control_epoch": initial["control_epoch"], "operation_id": "boat",
            "target": {"map_id": "BoatTunnel", "x": 4, "y": 8}, "price": 1000,
        })
        assert absent.isError and absent.structuredContent["detail"] == "fake_scenario_unavailable"
        home = initial["player"]
        await act("travel_to", target={"map_id": "Town", "x": 42, "y": 56})
        board = await open_site("board")
        offer = board["social"]["quest_offer"]
        accepted = await act("quest_accept", page_id=offer["page_id"], quest_id=offer["quest_id"])
        assert accepted["after"]["days_left"] == 2
        await act("menu_close", menu_id=board["menu_state"]["id"])
        event = (await open_site("event"))["social"]["event_state"]
        ended = await act("event_choose", page_id=event["page_id"], choice_id=event["options"][0]["id"])
        assert ended["after"]["controllable"]
        await act("travel_to", target={key: home[key] for key in ("map_id", "x", "y")})
        npc = (await observe())["social"]["npcs"][0]
        delivery = await act("quest_deliver", npc_id=npc["npc_id"], target=npc["target"],
                             quest_id=offer["quest_id"], slot=4.0, quality=2.0, item_id="(O)24")
        assert delivery["after"]["slot"]["quantity"] == 1
        payment = await act("quest_claim", quest_id=offer["quest_id"])
        assert payment["after"]["gold_gained"] == 105


async def test_p7_stardojo_rejects_writes_as_unavailable():
    from stardew_agent.contracts import SOCIAL_COMMANDS

    async with connect("--bridge", "stardojo") as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert "npc_info" in names and names.isdisjoint(SOCIAL_COMMANDS)
        reply = await client.call_tool("quest_claim", {
            "session_id": "test", "control_epoch": 0, "operation_id": "test", "quest_id": "quest:1",
        })
        assert reply.isError and reply.structuredContent["detail"] == "read_only_bridge"


async def test_validation_survives_tool_refresh_and_checks_every_request():
    async with connect("--backend", "fake") as client:
        invalid = {"targets": [{"map_id": "Farm", "x": True, "y": 16}]}
        first = await client.call_tool("observe", invalid)
        assert first.isError and first.content[0].text.startswith("Input validation error:")
        assert not (await client.call_tool("observe", {})).isError
        await client.list_tools()
        repeated = await client.call_tool("observe", invalid)
        assert repeated.isError and repeated.content == first.content
