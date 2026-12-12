"""Run the opt-in Spring 2 policy through SeasonLoop and an MCP stdio child."""

import asyncio
import json
from uuid import uuid4

import pytest

from stardew_agent import season_m1_willy, season_willy
from stardew_agent.season_loop import SeasonLoop, SeasonPaused
from stardew_agent.season_m1_willy import WILLY_ROD_METRIC, make_m1_willy_shopping_decider

from test_mcp_server import anyio_backend, connect
from test_season_m1_shopping import FARM, POTATO, SPRING_2, make_plan
from test_spring2_willy import EVENT, LETTER, ROD

pytestmark = pytest.mark.anyio

POSITIONS = {
    "Farm": FARM, "BusStop": {"map_id": "BusStop", "x": 0, "y": 23},
    "Town": {"map_id": "Town", "x": 33, "y": 18}, "Beach": {"map_id": "Beach", "x": 38, "y": 0},
    "SeedShop": {"map_id": "SeedShop", "x": 6, "y": 29},
}
MAILBOX = {"id": "mail:59:18", "kind": "mail", "available": True, "target": {**FARM, "x": 59}}
SHOP_DOOR = {"map_id": "Town", "x": 43, "y": 56}
COUNTER = {"id": "counter:8:17", "kind": "counter", "available": True,
           "target": {"map_id": "SeedShop", "x": 8, "y": 17}}


@pytest.mark.parametrize("scenario", [
    "opens_at_nine", "closed_shop_restart", "clock_frozen", "late_gate_reply", "missing_gate_reply", "too_early", "expired", "reward_restart",
    "late", "legacy", "full", "seen_without_rod", "preclaimed", "control_changed",
])
async def test_composed_spring2_policy_over_stdio(tmp_path, scenario, monkeypatch):
    monkeypatch.setattr(season_willy, "_PAGE_POLL_SECONDS", 0)
    monkeypatch.setattr(season_m1_willy, "_SHOP_POLL_SECONDS", 0.01)
    if scenario in {"clock_frozen", "late_gate_reply", "missing_gate_reply"}:
        monkeypatch.setattr(season_m1_willy, "_SHOP_WAIT_SECONDS", 0.5)
    deadline = "Spring 1, Year 1" if scenario == "expired" else SPRING_2
    plan = make_plan(targets={POTATO: 2}, deadline=deadline)
    if scenario != "legacy":
        plan = plan.model_validate({
            **plan.model_dump(), "source_text": "春 2 浇水、领威利的竹竿，再买土豆种子",
            "goals": [*plan.model_dump()["goals"], {
                "id": "willy", "deadline": SPRING_2, "priority": 1, "prerequisites": [], "alternatives": [],
                "success": [{"metric": WILLY_ROD_METRIC, "operator": "eq", "value": True}],
            }],
        })
    location, menu, page = "Farm", None, 0
    watered, wallet, seeds, seq = False, 500, 0, 0
    mailed = scenario in {"late", "full", "seen_without_rod", "preclaimed"}
    has_rod = scenario == "preclaimed"
    seen = has_rod or scenario == "seen_without_rod"
    closed = scenario == "closed_shop_restart"
    lose_reward_sample = scenario == "reward_restart"
    game_time = {"late": 1720, "too_early": 830, "opens_at_nine": 840, "clock_frozen": 850, "control_changed": 850,
                 "closed_shop_restart": 850, "expired": 850, "late_gate_reply": 850, "missing_gate_reply": 850}.get(scenario, 900)
    gate_samples = []
    late_gate_reply_sent = asyncio.Event()
    unanswered_connection_closed = asyncio.Event()
    actions = []
    errors = []
    page_samples = 0

    async def bridge(reader, writer):
        nonlocal location, menu, page, watered, wallet, seeds, seq, mailed, seen, has_rod, page_samples, game_time
        try:
            request = json.loads(await reader.readline())
            tool = request["op"]
            seq += 1
            late_gate_reply = False
            if tool == "observe":
                if has_rod and lose_reward_sample:
                    writer.write(b'{"schema": 1, "ok": false, "error": "sample_timeout"}\n')
                    await writer.drain()
                    return
                if location == "Town" and has_rod and menu is None and not seeds:
                    if scenario == "opens_at_nine" and len(gate_samples) in {4, 5}:
                        game_time = 850 if len(gate_samples) == 4 else 900
                    if scenario == "closed_shop_restart" and len(gate_samples) == 4:
                        game_time = 900
                    if scenario == "missing_gate_reply" and len(gate_samples) == 3:
                        gate_samples.append(game_time)
                        # Send no bytes. The actual AgentControl adapter must expire this socket.
                        assert await reader.read() == b""
                        unanswered_connection_closed.set()
                        return
                    late_gate_reply = scenario == "late_gate_reply" and len(gate_samples) == 3
                    if late_gate_reply:
                        # Answer an outstanding observe after the planner's deadline, with an open door.
                        await asyncio.sleep(0.55)
                        game_time = 900
                    gate_samples.append(game_time)
                page_samples += int(page == 1)
                page_id = f"willy:{page}" if page and page_samples >= 5 else None
                menu_name, menu_state = None, None
                if page_id:
                    menu_name, menu_state = "DialogueBox", {"id": page_id, "kind": "dialogue"}
                if menu == "letter":
                    menu_name = "LetterViewerMenu"
                    menu_state = {"id": menu, "kind": menu_name, "closable": True, "letter": {
                        "mail_id": LETTER, "registered": True, "attachments": False, "ready": True,
                    }}
                if menu == "shop":
                    menu_name = "ShopMenu"
                    menu_state = {"id": menu, "kind": "shop", "object_id": COUNTER["id"], "closable": True, "shop": {
                        "currency": 0, "balance": wallet, "entries": [
                            {"id": "potato", "item_id": POTATO, "price": 60, "stock": 20, "quality": 0,
                             "available": True, "supported": True},
                        ],
                    }}
                destinations = {"Farm": ["BusStop"], "BusStop": ["Town"], "Town": ["Beach", "SeedShop"],
                                "Beach": ["Town"], "SeedShop": ["Town"]}
                stock = [(ROD, 1)] if has_rod else []
                if scenario == "full":
                    stock = [("(O)388", 1)] * 12
                if seeds:
                    stock.append((POTATO, seeds))
                tiles = {(x, y): {"map_id": location, "x": x, "y": y, "in_bounds": True}
                         for x, y in request.get("targets", [])}
                if location == "Farm":
                    tiles[FARM["x"], FARM["y"]] = {
                        **FARM, "in_bounds": True, "watered": watered, "crop": {"seed_id": "(O)472"},
                    }
                reply = {
                    "schema": 1, "ok": True, "action_protocol": 1,
                    "extra_actions": ["special_open", "special_close", "event_choose", "shop_buy"],
                    "session_id": "spring2", "control_epoch": int(scenario == "control_changed" and len(gate_samples) >= 4),
                    "seq": seq, "save_key": "fixture",
                    "game_date": {"year": 1, "season": "spring", "day": 2}, "game_time": game_time,
                    "player": {**POSITIONS[location], "farmer_id": "Fixture", "watering_can_water": 5},
                    "wallet": wallet, "inventory_capacity": 12,
                    "inventory": [{"slot": slot, "item_id": item, "quantity": count, "quality": 0}
                                  for slot, (item, count) in enumerate(stock)],
                    "tiles": list(tiles.values()),
                    "exits": [{"target": SHOP_DOOR if destination == "SeedShop" else POSITIONS[location],
                               "destination": POSITIONS[destination],
                               "kind": "door" if destination == "SeedShop" else "warp",
                               "available": destination != "SeedShop" or (900 <= game_time < 2100 and not closed)}
                              for destination in destinations[location]],
                    "interactions": [COUNTER] if location == "SeedShop" else [],
                    "menu": menu_name, "menu_state": menu_state,
                    "special": {"next_mail_id": None if mailed else LETTER,
                                "entries": [MAILBOX] if location == "Farm" else [],
                                "menu": menu_state if menu == "letter" else None},
                    "social": {"progression": {"willy_intro_mail_received": mailed, "willy_intro_seen": seen},
                               "event_state": {"active": bool(page), "event_id": EVENT if page else None,
                                               "controllable": not page and menu is None, "page_id": page_id,
                                               "options": [{"id": "continue", "available": True}] if page_id else []}},
                }
            else:
                assert not request["poll"]
                args = request.get("action_args", {})
                actions.append((tool, (request.get("target") or {}).get("map_id")))
                status, reason = "succeeded", "applied"
                if tool == "farm_water":
                    assert not watered and request["target"] == FARM
                    watered = True
                elif tool == "special_open":
                    assert not mailed and watered and request["target"] == MAILBOX["target"]
                    mailed, menu = True, "letter"
                elif tool == "special_close":
                    assert args["menu_id"] == menu == "letter"
                    menu = None
                elif tool == "travel_to":
                    location = request["target"]["map_id"]
                    if location == "SeedShop":
                        assert game_time >= 900 and not closed
                    if location == "Beach":
                        assert watered and mailed and not seen and game_time <= 1710
                        page = 1
                        status, reason = "failed", "player_busy"
                elif tool == "event_choose":
                    assert args == {"page_id": f"willy:{page}", "choice_id": "continue"}
                    if page == 1:
                        page, reason = 2, "event_page_changed"
                    else:
                        page, seen, has_rod, reason = 0, True, True, "event_finished"
                elif tool == "interact":
                    assert location == "SeedShop" and request["target"] == COUNTER["target"]
                    assert has_rod or scenario == "legacy"
                    menu = "shop"
                elif tool == "shop_buy":
                    assert request["menu_id"] == menu == "shop" and not seeds and args == {
                        "expected_unit_price": 60, "quantity": 2, "offer_id": "potato",
                    }
                    wallet, seeds = 380, 2
                else:
                    assert tool == "menu_close" and request["menu_id"] == menu == "shop"
                    menu = None
                reply = {"schema": 1, "session_id": "spring2", "control_epoch": 0, "status": status,
                         "reason": reason, "operation_id": request["operation_id"], "position": POSITIONS[location]}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
            if late_gate_reply:
                late_gate_reply_sent.set()
        except Exception as error:
            errors.append(error)
            writer.write(b'{"schema": 1, "ok": false, "error": "fixture_failure"}\n')
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]),
               "STARDEW_MCP_CONTROL_OWNER": uuid4().hex}
        path = tmp_path / "run.sqlite"
        async with connect("--bridge", "agentcontrol", env=env) as first:
            loop = SeasonLoop(first.call_tool, path, run_id="spring2",
                              decide=make_m1_willy_shopping_decider("spring2"), observe_interval=0)
            # Seed only the Spring 1 crop provenance. All Spring 2 actions run over MCP.
            snapshot = await loop._observe()
            records = []
            loop._append(records, snapshot, "started", goals=plan.model_dump(mode="json"), after=snapshot)
            spring1 = {**snapshot, "game_date": "Spring 1, Year 1"}
            planted = loop._append(records, spring1, "intent", intent={"goal_id": "plant", "operation_id": "plant"},
                                   tool="farm_plant", arguments={"target": FARM})
            loop._append(records, spring1, "verified", intent=planted, tool="farm_plant")
            loop._append(records, snapshot, "resumed", after=snapshot)
            async with asyncio.timeout(15 if scenario == "missing_gate_reply" else None):
                result = await loop.run(plan)
            reply_drained_at_pause = late_gate_reply_sent.is_set()

        if scenario in {"closed_shop_restart", "reward_restart"}:
            assert not errors, errors
            expected_pause = "purchase_shop_closed" if closed else "sample_timeout"
            assert result.get("reason") == expected_pause, (result, actions)
            if lose_reward_sample:
                assert loop.records()[-2]["status"] == "receipt"
            assert has_rod and wallet == 500 and seeds == 0
            before_restart = list(actions)
            closed = False
            lose_reward_sample = False
            async with connect("--bridge", "agentcontrol", env=env) as second:
                loop = SeasonLoop(second.call_tool, path, run_id="spring2",
                                  decide=make_m1_willy_shopping_decider("spring2"), observe_interval=0)
                result = await loop.run(plan)
            through_reward = [
                ("farm_water", "Farm"), ("special_open", "Farm"), ("special_close", None),
                ("travel_to", "BusStop"), ("travel_to", "Town"), ("travel_to", "Beach"),
                ("event_choose", None), ("event_choose", None),
            ]
            assert before_restart == through_reward + (
                [("travel_to", "Town")] if scenario == "closed_shop_restart" else []
            )
            assert page_samples >= 5
            deferred, = [row for row in loop.records() if row["status"] == "deferred"]
            assert deferred["goal_id"] == "willy" and deferred["evidence"]["reason"] == "player_busy"
            assert all(tool not in {"event_choose", "special_open"} and target != "Beach"
                       for tool, target in actions[len(before_restart):])

    assert not errors, errors
    records = loop.records()
    water, = [row for row in records if row["status"] == "verified" and row["evidence"].get("tool") == "farm_water"]
    assert water["goal_id"] == "water"
    assert water["evidence"]["metrics"]["spring_2_parsnip_tiles_watered"] == 1
    blocked = {"late": "willy_beach_time_unavailable", "full": "willy_inventory_full",
               "seen_without_rod": "willy_rod_missing_after_event"}
    shopping_blocked = {"too_early": "purchase_shop_closed", "clock_frozen": "purchase_shop_wait_timeout",
                        "late_gate_reply": "purchase_shop_wait_timeout", "missing_gate_reply": "read_timeout",
                        "expired": "purchase_deadline_passed",
                        "control_changed": "purchase_shop_wait_context_changed"}
    if scenario in shopping_blocked:
        assert result["reason"] == shopping_blocked[scenario]
        assert has_rod and wallet == 500 and seeds == 0
        assert all(target != "SeedShop" for _, target in actions)
        if scenario == "clock_frozen":
            assert gate_samples == [850] * len(gate_samples) and len(gate_samples) > 3
        elif scenario == "late_gate_reply":
            assert reply_drained_at_pause and gate_samples == [850, 850, 850, 900]
        elif scenario == "missing_gate_reply":
            assert unanswered_connection_closed.is_set() and gate_samples == [850] * 4
        elif scenario == "expired":
            assert not gate_samples
        elif scenario == "too_early":
            assert gate_samples == [830, 830]
    elif scenario in blocked:
        assert result["reason"] == blocked[scenario]
        assert actions == [("farm_water", "Farm")]
        assert not has_rod and wallet == 500 and seeds == 0
    else:
        assert result == {"status": "completed", "game_date": SPRING_2}, actions
        assert actions[0] == ("farm_water", "Farm")
        assert actions[-5:] == [("travel_to", "SeedShop"), ("interact", "SeedShop"), ("shop_buy", None),
                                 ("menu_close", None), ("travel_to", "Town")]
        assert (wallet, seeds, has_rod) == (380, 2, scenario != "legacy")
        final = records[-1]["evidence"]["after"]
        assert final["wallet"] == 380
        assert {item["item_id"]: item["quantity"] for item in final["inventory"]["items"]} == (
            {POTATO: 2} if scenario == "legacy" else {ROD: 1, POTATO: 2}
        )
        if scenario == "opens_at_nine":
            assert gate_samples[:6] == [840, 840, 840, 840, 850, 900]
        if scenario in {"legacy", "preclaimed"}:
            assert actions[1:3] == [("travel_to", "BusStop"), ("travel_to", "Town")]
            assert len(actions) == 8


async def test_wednesday_gate_stays_paused_even_just_before_opening():
    wednesday = "Spring 3, Year 1"
    plan = make_plan(targets={POTATO: 2}, deadline=wednesday)
    plan.goals.append(plan.goals[0].model_copy(update={
        "id": "willy", "deadline": wednesday,
        "success": [plan.goals[0].success[0].model_copy(
            update={"metric": WILLY_ROD_METRIC, "operator": "eq", "value": True},
        )],
    }))
    # Supply a shopping-phase checkpoint to isolate the Wednesday gate from M1's calendar.
    records = [{"status": "verified", "run_id": "wednesday", "save_id": "fixture", "farmer_id": "Fixture",
                "game_date": wednesday, "metadata": {"m1_willy_phase": "shopping"},
                "evidence": {"tool": "travel_to"}}]
    state = {
        "save_key": "fixture", "map_id": "Town", "game_date": wednesday, "game_time": 850,
        "wallet": 500, "player": {**POSITIONS["Town"], "farmer_id": "Fixture"},
        "inventory": {"capacity": 12, "items": [{"item_id": ROD, "slot": 0, "quantity": 1, "quality": 0}]},
        "social": {"event_state": {"active": False, "controllable": True}},
        "exits": [{"target": SHOP_DOOR, "destination": POSITIONS["SeedShop"],
                   "kind": "door", "available": False}],
    }

    async def unexpected_read(name, arguments):
        pytest.fail(f"unexpected read: {name}")

    with pytest.raises(SeasonPaused, match="^purchase_shop_closed$"):
        await make_m1_willy_shopping_decider("wednesday")(state, plan, records, unexpected_read)
