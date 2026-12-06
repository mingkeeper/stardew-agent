"""P9 gameplay through the installed MCP server on the isolated test save."""

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from .test_navigation import _client, anyio_backend

pytestmark = [pytest.mark.live, pytest.mark.anyio]


async def observation(client):
    reply = await client.call_tool("observe", {})
    assert not reply.isError, reply.structuredContent
    return reply.structuredContent["observation"]


async def fixture(action):
    path = Path(os.environ["STARDEW_P9_FIXTURE_REQUEST"])
    staged = path.with_suffix(".tmp")
    staged.write_text(action)
    staged.replace(path)
    async with asyncio.timeout(5):
        while path.exists():
            await asyncio.sleep(0.05)


async def await_state(client, predicate):
    async with asyncio.timeout(10):
        while True:
            current = await observation(client)
            if predicate(current):
                return current
            await asyncio.sleep(0.1)


async def action(client, state, name, target, operation_id=None, **fields):
    reply = await client.call_tool(name, {
        "session_id": state["session_id"], "control_epoch": state["control_epoch"],
        "operation_id": operation_id or uuid4().hex, "visit_id": state["mining"]["visit_id"],
        "target_id": target["id"], "target": target["target"], **fields,
    })
    assert reply.structuredContent is not None, reply.content
    return reply.structuredContent


def floor(state):
    return (state.get("mining") or {}).get("floor")


def transition(state, kind):
    return next(entry for entry in state["mining"]["transitions"] if entry["kind"] == kind)


def record_evidence(scenario, evidence):
    if path := os.environ.get("STARDEW_P9_EVIDENCE"):
        with Path(path).open("a", encoding="utf-8") as output:
            output.write(json.dumps({"scenario": scenario, **evidence}, ensure_ascii=False) + "\n")


async def enter_first_floor(client):
    await fixture("lobby")
    lobby = await await_state(client, lambda state: floor(state) == 0 and state["player"]["x"] >= 0
                              and state["player"]["y"] >= 0 and state["menu"] is None)
    entered = await action(client, lobby, "mine_transition", transition(lobby, "entrance"), destination_level=1)
    assert entered["reason"] == "mine_arrived" and entered["after"]["floor"] == 1, json.dumps(entered)
    return lobby


async def test_enter_mine_break_ore_engage_and_leave():
    if os.environ.get("STARDEW_P9_LIVE") != "1" or not os.environ.get("STARDEW_P9_FIXTURE_REQUEST"):
        pytest.skip("requires the isolated P9 fixture and its request path")
    async with _client() as client:
        lobby = await enter_first_floor(client)
        await fixture("ore")
        first = await observation(client)
        copper_before = sum(item["quantity"] for item in first["inventory"]["items"] if item["item_id"] == "(O)378")
        current_tile = {key: first["player"][key] for key in ("map_id", "x", "y")}
        absent = await action(client, first, "mine_transition", {"id": "absent", "target": current_tile}, destination_level=2)
        assert absent["reason"] == "mine_transition_missing"
        node = next(item for item in first["mining"]["nodes"] if item["item_id"] == "(O)751")
        operation_id = uuid4().hex
        mined = await action(client, first, "mine_node", node, operation_id, max_hits=3)
        assert mined["reason"] == "node_broken" and not mined["after"]["node_present"], json.dumps(mined)
        assert mined["after"]["stamina"] < mined["before"]["stamina"]
        assert mined["after"]["picked_up"] or mined["after"]["ground"], json.dumps(mined)
        assert await action(client, first, "mine_node", node, operation_id, max_hits=3) == mined
        after_mining = await observation(client)
        loose_ore = next((item for item in after_mining["pickups"] if item["item_id"] == "(O)378"), None)
        if loose_ore:
            collected = await action(client, after_mining, "mine_pickup", loose_ore)
            assert collected["reason"] == "picked_up", json.dumps(collected)
        after_pickup = await observation(client)
        copper_after = sum(item["quantity"] for item in after_pickup["inventory"]["items"] if item["item_id"] == "(O)378")
        assert copper_after > copper_before
        await fixture("stairs")
        stairs = await await_state(client, lambda state: floor(state) == 1
                                  and any(row["kind"] == "ladder_down" for row in state["mining"]["transitions"]))
        entered = await action(client, stairs, "mine_transition", transition(stairs, "ladder_down"), destination_level=2)
        assert entered["reason"] == "mine_arrived" and entered["after"]["floor"] == 2, json.dumps(entered)
        assert (await action(client, first, "mine_node", node, max_hits=1))["reason"] == "stale_mine_visit"
        await fixture("monster")
        low = await observation(client)
        slime = next(row for row in low["mining"]["monsters"] if row["health"] == 1)
        refused = await action(client, low, "mine_engage", slime, min_health=20, timeout_seconds=5)
        assert refused["reason"] == "health_limit" and refused["after"]["hits"] == 0, json.dumps(refused)
        await fixture("heal")
        armed = await observation(client)
        fight = await action(client, armed, "mine_engage", slime, min_health=20, timeout_seconds=12)
        assert fight["reason"] == "monster_defeated" and fight["after"]["monster"]["health"] == 0, json.dumps(fight)
        before_exit = await observation(client)
        exited = await action(client, before_exit, "mine_transition", transition(before_exit, "exit"), destination_level=0)
        assert exited["reason"] == "mine_arrived" and exited["after"]["floor"] == 0, json.dumps(exited)
        returned = await observation(client)
        assert returned["mining"]["visit_id"] != lobby["mining"]["visit_id"]
        stale_entrance = await action(client, lobby, "mine_transition", transition(lobby, "entrance"), destination_level=1)
        assert stale_entrance["reason"] == "stale_mine_visit", json.dumps(stale_entrance)
        elevator = transition(returned, "elevator")
        locked = await action(client, returned, "mine_transition", elevator, destination_level=10)
        assert locked["reason"] == "elevator_locked", json.dumps(locked)
        elevated = await action(client, returned, "mine_transition", elevator, destination_level=5)
        assert elevated["reason"] == "mine_arrived" and elevated["after"]["floor"] == 5, json.dumps(elevated)
        record_evidence("mine_round_trip", {"copper_gained": copper_after - copper_before, "mined": mined,
                                           "ladder": entered, "health_limit": refused, "combat": fight,
                                           "exit": exited, "elevator": elevated})


async def test_mine_pickup_full_bag_and_same_id_retry():
    if os.environ.get("STARDEW_P9_LIVE") != "1" or not os.environ.get("STARDEW_P9_FIXTURE_REQUEST"):
        pytest.skip("requires the isolated P9 fixture and its request path")
    async with _client() as client:
        await enter_first_floor(client)
        await fixture("full_bag")
        full = await await_state(client, lambda state: any(item["item_id"] == "(O)72" for item in state["pickups"]))
        diamond = next(item for item in full["pickups"] if item["item_id"] == "(O)72")
        denied = await action(client, full, "mine_pickup", diamond)
        assert denied["reason"] == "inventory_full" and denied["after"]["drop_present"], json.dumps(denied)
        await fixture("free_slot")
        space = await observation(client)
        operation_id = uuid4().hex
        acquired = await action(client, space, "mine_pickup", diamond, operation_id)
        assert acquired["reason"] == "picked_up" and not acquired["after"]["drop_present"], json.dumps(acquired)
        assert {"item_id": "(O)72", "quality": 0, "quantity": 1} in acquired["after"]["picked_up"]
        assert await action(client, space, "mine_pickup", diamond, operation_id) == acquired
        record_evidence("mine_pickup", {"full_bag": denied, "acquired": acquired})


async def test_mine_combat_timeout_and_f8():
    if os.environ.get("STARDEW_P9_LIVE") != "1" or not os.environ.get("STARDEW_P9_FIXTURE_REQUEST"):
        pytest.skip("requires the isolated P9 fixture and its request path")
    async with _client() as client:
        await enter_first_floor(client)
        await fixture("stubborn_monster")
        before = await observation(client)
        slime = next(row for row in before["mining"]["monsters"] if row["health"] > 9000)
        timed_out = await action(client, before, "mine_engage", slime, min_health=1, timeout_seconds=1)
        assert timed_out["reason"] == "combat_timeout" and timed_out["after"]["hits"] > 0, json.dumps(timed_out)
        assert timed_out["after"]["monster"]["health"] < timed_out["before"]["monster"]["health"]
        await fixture("stubborn_monster")
        ready = await observation(client)
        slime = next(row for row in ready["mining"]["monsters"] if row["health"] == 10000)
        fight = asyncio.create_task(action(client, ready, "mine_engage", slime, min_health=1, timeout_seconds=15))
        await asyncio.sleep(0.45)
        await fixture("takeover")
        interrupted = await fight
        assert interrupted["reason"] == "player_takeover", json.dumps(interrupted)
        after = await observation(client)
        assert after["control_epoch"] == before["control_epoch"] + 1
        health = next(row["health"] for row in after["mining"]["monsters"] if row["id"] == slime["id"])
        await asyncio.sleep(0.85)
        later = await observation(client)
        assert next(row["health"] for row in later["mining"]["monsters"] if row["id"] == slime["id"]) == health
        record_evidence("combat_limits", {"timeout": timed_out, "takeover": interrupted, "final_monster_health": health})


async def test_mine_transition_takeover_and_blocked_approach():
    if os.environ.get("STARDEW_P9_LIVE") != "1" or not os.environ.get("STARDEW_P9_FIXTURE_REQUEST"):
        pytest.skip("requires the isolated P9 fixture and its request path")
    async with _client() as client:
        await fixture("lobby")
        lobby = await await_state(client, lambda state: floor(state) == 0 and state["player"]["x"] == 17)
        entry = transition(lobby, "entrance")
        moving = asyncio.create_task(action(client, lobby, "mine_transition", entry, destination_level=1))
        await await_state(client, lambda state: state["player"]["x"] != 17 or state["player"]["y"] != 4)
        await fixture("takeover")
        stopped = await moving
        assert stopped["reason"] == "player_takeover" and stopped["after"]["floor"] == 0, json.dumps(stopped)
        await fixture("lobby")
        await await_state(client, lambda state: floor(state) == 0 and state["player"]["x"] == 17)
        await fixture("seal_entrance")
        blocked = await observation(client)
        result = await action(client, blocked, "mine_transition", transition(blocked, "entrance"), destination_level=1)
        assert result["reason"] == "unreachable" and result["after"]["floor"] == 0, json.dumps(result)
        record_evidence("transition_limits", {"takeover": stopped, "blocked": result})
