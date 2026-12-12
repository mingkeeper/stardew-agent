"""Exercise Mountain observations through the installed MCP and AgentControl adapter."""

import asyncio
import json
import os
from pathlib import Path

import pytest

from stardew_agent import season_fishing
from stardew_agent.season_loop import SeasonPaused

from test_mcp_server import anyio_backend, connect

pytestmark = pytest.mark.anyio


def point(x, y):
    return {"map_id": "Mountain", "x": x, "y": y}


@pytest.mark.parametrize("scenario", ["synthetic", "native", "dry", "changed", "limit"])
async def test_town_to_verified_mountain_cast(scenario, monkeypatch):
    if scenario == "native":
        native = os.environ.get("STARDEW_MOUNTAIN_OBSERVATION_FIXTURE")
        if not native:
            pytest.skip("requires a native map export from tests/bridge/FishingCast")
        data = json.loads(Path(native).read_text())
    else:
        data = {
            "entry": point(4, 20),
            "exits": [{"target": {"map_id": "Town", "x": 1, "y": -1},
                       "destination": point(4, 20), "available": True}],
            "full_cast": {"game_version": "1.6.15", "standing_x": 288, "standing_y": 1312,
                          "horizontal_pixels": 248, "vertical_pixels": 192},
            "tiles": [{**point(x, y), "in_bounds": True, "walkable": x < 30,
                       "fishable": x >= 30 and scenario != "dry"}
                      for x in range(42) for y in range(40)],
        }
    if scenario == "limit":
        monkeypatch.setattr(season_fishing, "_MAX_SURVEY_MOVES", 1)
    tiles = {(row["x"], row["y"]): row for row in data["tiles"]}
    entry = data["entry"]
    position = {"map_id": "Town", "x": 1, "y": 1}
    requests = []
    visible = set()

    async def bridge(reader, writer):
        nonlocal position, visible
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            if request["op"] == "observe":
                x, y = position["x"], position["y"]
                mountain = position["map_id"] == "Mountain"
                profile = {**data["full_cast"]}
                profile["standing_x"] += (x - entry["x"]) * 64
                profile["standing_y"] += (y - entry["y"]) * 64
                radius = request["radius"]
                targets = request.get("targets", [])
                assert radius == 3 and len(targets) <= 16
                visible = {(sx, sy) for sx in range(x - radius, x + radius + 1)
                           for sy in range(y - radius, y + radius + 1) if (sx, sy) in tiles}
                visible.update(tuple(p) for p in targets)
                reply = {
                    "schema": 1, "action_protocol": 1, "extra_actions": ["fish_once"], "ok": True,
                    "save_key": "mountain-fixture", "session_id": "mountain", "control_epoch": 0,
                    "seq": len(requests), "inventory_capacity": 12,
                    "game_date": {"year": 1, "season": "spring", "day": 2},
                    "player": {**position, "farmer_id": "Fixture", "energy": 100},
                    "inventory": [{"slot": 0, "item_id": "(T)BambooPole", "quantity": 1,
                                   "fishing_rod": {"full_cast": profile}}],
                    "tiles": [tiles.get((sx, sy), {**point(sx, sy), "in_bounds": False})
                              for sx, sy in sorted(visible)] if mountain else [],
                    "exits": [] if mountain else data["exits"],
                }
                if scenario == "changed" and targets:
                    reply["player"]["farmer_id"] = "SomeoneElse"
            else:
                target = request["target"]
                if request["op"] == "travel_to":
                    assert target == entry
                else:
                    assert request["op"] == "move_to"
                    # A remote single-tile clue cannot authorize an unobserved path.
                    here = (position["x"], position["y"])
                    pending, reached = [here], {here}
                    for x, y in pending:
                        for adjacent in [(x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)]:
                            if adjacent not in reached and adjacent in visible and tiles.get(adjacent, {}).get("walkable"):
                                reached.add(adjacent)
                                pending.append(adjacent)
                    assert (target["x"], target["y"]) in reached
                position = target
                reply = {"schema": 1, "operation_id": request["operation_id"],
                         "status": "succeeded", "position": position}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        port = str(listener.sockets[0].getsockname()[1])
        async with connect("--bridge", "agentcontrol", env={"STARDEW_BRIDGE_PORT": port}) as client:
            async def call(tool, arguments):
                response = await client.call_tool(tool, arguments)
                assert not response.isError, response.content
                return response.structuredContent

            async def observe():
                return (await call("observe", {}))["observation"]

            async def move(action):
                response = await call(action.tool, {"session_id": "mountain", "control_epoch": 0,
                                                    "operation_id": f"move-{len(requests)}", **action.arguments})
                assert response["status"] == "succeeded"

            operation_id = "one-cast"
            await move(season_fishing.decide_mountain_fishing(await observe(), [], operation_id=operation_id))
            arrival = await observe()
            assert arrival["inventory"]["items"][0]["fishing_rod"]["full_cast"] == data["full_cast"]
            assert not any(tile["fishable"] for tile in arrival["tiles"])
            with pytest.raises(SeasonPaused, match="fishing_spot_unverified"):
                season_fishing.decide_mountain_fishing(arrival, [], operation_id=operation_id)

            decide = season_fishing.decide_mountain_fishing_with_search
            if scenario in {"dry", "changed"}:
                reason = "fishing_water_unobserved" if scenario == "dry" else "fishing_search_context_changed"
                with pytest.raises(SeasonPaused, match=reason):
                    await decide(arrival, [], call, operation_id=operation_id)
                assert {row["op"] for row in requests} == {"observe", "travel_to"}
                return

            if scenario == "limit":
                action = await decide(arrival, [], call, operation_id=operation_id)
                await move(action)
                state = await observe()
                # The completed move survives serialization in the host journal.
                records = json.loads(json.dumps([{"status": "verified", "metadata": action.metadata}]))
                with pytest.raises(SeasonPaused, match="fishing_search_exhausted"):
                    await decide(state, records, call, operation_id=operation_id)
                assert [row["op"] for row in requests if row["op"] != "observe"] == ["travel_to", "move_to"]
                return

            records, state = [], arrival
            for _ in range(25):
                action = await decide(state, records, call, operation_id=operation_id)
                if action.tool == "fish_once":
                    break
                await move(action)
                state = await observe()
                records.append({"status": "verified", "metadata": action.metadata, "evidence": {"after": state}})
            else:
                pytest.fail("bounded search never found a verified cast")
            assert records
            assert action.arguments["cast_power"] == 100
            x, y = action.arguments["stand_x"], action.arguments["stand_y"]
            target = action.arguments["target"]
            assert position == point(x, y) and tiles[x, y]["walkable"]
            assert (target["x"], target["y"]) in visible
            assert tiles[target["x"], target["y"]]["fishable"]
            assert any(row.get("targets") for row in requests)
            assert not any(row["op"] == "fish_once" for row in requests)
