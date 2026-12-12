import asyncio
import json

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import SeasonLoop
from stardew_agent.season_m1 import decide_m1
from test_mcp_server import connect


DAY = "Spring 1, Year 1"
START = {"map_id": "Farm", "x": 10, "y": 10}
DROP = {**START, "x": 14}
WOOD = "(O)388"
PLAN = {
    "source_text": "春一捡木材制箱", "start_date": DAY, "end_date": DAY,
    "constraints": [], "unrecognized": [],
    "goals": [{"id": "chest", "priority": 1, "deadline": DAY, "prerequisites": [], "alternatives": [],
               "success": [{"metric": "wood_chests_crafted", "operator": "eq", "value": 1}]}],
}


@pytest.mark.anyio
@pytest.mark.parametrize("received", [True, False], ids=["native-pickup", "vanished-without-pickup"])
async def test_m1_native_wood_batch_over_stdio(tmp_path, received):
    position = START
    wood = 48
    crafted = False
    seq = 0
    near_samples = 0
    writes = []

    async def bridge(reader, writer):
        nonlocal position, wood, crafted, seq, near_samples
        try:
            request = json.loads(await reader.readline())
            tool = request["op"]
            if tool == "observe":
                seq += 1
                if position == DROP:
                    near_samples += 1
                    if received and near_samples == 4:
                        wood += 2
                pickups = ([{"id": "radial-wood", "item_id": WOOD, "quality": 0, "target": DROP,
                             "quantity": 3 if near_samples < 2 else 1, "chunk_count": 3 if near_samples < 2 else 1}]
                           if near_samples < 3 else [])
                inventory = ([{"slot": 0, "item_id": WOOD, "quantity": wood, "quality": 0}] if wood else [])
                if crafted:
                    inventory.append({"slot": 1, "item_id": "(BC)130", "quantity": 1, "quality": 0})
                payload = {
                    "schema": 1, "ok": True, "bridge": "AgentControl 0.10.0",
                    "save_key": "isolated-save", "session_id": "loaded-save", "control_epoch": 0, "seq": seq,
                    "game_date": {"season": "spring", "day": 1, "year": 1}, "game_time": 610,
                    "player": {**position, "farmer_id": "farmer"}, "inventory": inventory,
                    "tiles": [{**DROP, "kind": "unknown", "in_bounds": True, "walkable": True}],
                    "pickups": pickups,
                }
            else:
                writes.append((tool, request))
                payload = {"schema": 1, "status": "succeeded", "operation_id": request["operation_id"]}
                if tool == "move_to":
                    position = request["target"]
                elif tool == "farm_craft" and wood >= 50:
                    wood -= 50
                    crafted = True
                else:
                    payload.update(status="failed", reason="unexpected_action")
            writer.write(json.dumps(payload).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        async with connect("--bridge", "agentcontrol", env={"STARDEW_BRIDGE_PORT": str(port)}) as client:
            sampled = await client.call_tool("observe", {})
            assert not sampled.isError
            assert sampled.structuredContent["observation"]["pickups"][0]["chunk_count"] == 3
            journal = tmp_path / "m1.sqlite"
            loop = SeasonLoop(client.call_tool, journal, run_id="wood", observe_interval=0)
            result = await loop.run(PLAN)
            records = loop.records()

    assert writes, result
    move = writes[0][1]
    assert move["target"] == DROP and "pickup" not in (move.get("action_args") or {})
    intent = next(row for row in records if row["status"] == "intent")
    assert intent["metadata"] == {"native_wood_drop": "radial-wood"}
    assert near_samples >= 4
    if received:
        assert result == {"status": "completed", "game_date": DAY}
        assert [tool for tool, _ in writes] == ["move_to", "farm_craft"]
    else:
        assert result["status"] == "paused"
        assert result["reason"] in {"wood_pickup_not_observed", "effect_unverified"}
        assert [tool for tool, _ in writes] == ["move_to"]
        assert wood == 48


@pytest.mark.anyio
@pytest.mark.parametrize("drop_id", ["radial-wood", "twig"])
async def test_only_the_remaining_chunk_of_a_native_batch_keeps_native_pickup(drop_id):
    state = {
        "map_id": "Farm", "game_date": DAY, "player": DROP, "tiles": [],
        "inventory": {"items": [{"item_id": WOOD, "quantity": 49}]},
        "pickups": [{"id": drop_id, "target": {**DROP, "x": 15}, "item_id": WOOD,
                     "quality": 0, "quantity": 1, "chunk_count": 1}],
    }
    move = {"game_date": DAY, "operation_id": "approach", "metadata": {"native_wood_drop": "radial-wood"}}
    records = [
        {**move, "status": "intent", "evidence": {"before": {"inventory": {"items": [
            {"item_id": WOOD, "quantity": 48},
        ]}}}},
        {**move, "status": "verified", "evidence": {"tool": "move_to", "after": state}},
    ]

    async def read(tool, args):
        pytest.fail(f"Already verified the wood increase, no read needed for {tool}")

    action = await decide_m1(state, SeasonPlan.model_validate(PLAN), records, read)
    assert action.tool == "move_to" and action.arguments["target"] == state["pickups"][0]["target"]
    if drop_id == "radial-wood":
        assert action.metadata == move["metadata"] and "pickup" not in action.arguments
    else:
        assert action.metadata == {"wood_drop_id": "twig"}
        assert "wood_drop_id" not in action.arguments
        assert action.arguments["pickup"]["carry"] == [{"item_id": WOOD, "quantity": 1, "quality": 0}]
