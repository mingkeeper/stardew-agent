import sqlite3
from contextlib import closing
from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import SeasonLoop, SeasonPaused
from stardew_agent.season_m1 import decide_m1

from test_season_loop import World


DATE = "Spring 1, Year 1"
SOURCE = {"map_id": "Farm", "x": 70, "y": 23}
REQUESTED = {**SOURCE, "y": 22}
RELOCATED = {**SOURCE, "x": 69, "y": 24}
WOOD = "(O)388"
PLAN = SeasonPlan.model_validate({
    "source_text": "春一采木制箱", "start_date": DATE, "end_date": DATE,
    "constraints": [], "unrecognized": [], "goals": [{
        "id": "chest", "deadline": DATE, "priority": 1, "prerequisites": [], "alternatives": [],
        "success": [{"metric": "wood_chests_crafted", "operator": "eq", "value": 1}],
    }],
})


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["confirmed", "before_pair", "after_pair", "atomic", "mixed_source",
                                  "gap", "missing_target", "wrong_receipt", "no_receipt", "missing_source",
                                  "wrong_delta", "changed_target_quantity", "pending_items", "other_quality",
                                  "other_farmer", "duplicated_target", "same_tile"])
async def test_incidental_wood_after_arrival_replans_without_replaying_move(tmp_path, case):
    world = World()
    state = world.state
    state["player"].update(SOURCE)
    state["tiles"] = [{**point, "same_frame": True, "in_bounds": True, "walkable": True}
                      for point in (SOURCE, REQUESTED, RELOCATED)]
    state["tiles"][0]["obstacle"] = "tree"
    state["pickups"] = []
    ledger = {"dropped_through": 13, "events": []}
    state["wood_pickups"] = ledger
    wood = {"item_id": WOOD, "slot": 0, "quantity": 13, "quality": 0}
    state["inventory"]["items"] = [wood]
    receipts = {}
    frames = {}
    disconnected = False

    async def call(tool, args):
        nonlocal disconnected
        if tool == "observe":
            if case == "before_pair" and len(world.writes) == 2 and not disconnected:
                disconnected = True
                raise ConnectionError("lost transport after recording the arrival receipt")
            result = await world.call(tool, args)
            snapshot = result["observation"]
            frames[snapshot["seq"]] = deepcopy(snapshot)
            return result
        result = await world.call(tool, args)
        if tool == "farm_clear":
            state["tiles"][0]["obstacle"] = None
            source = {"source_operation_id": args["operation_id"], "source_target": SOURCE, "origin": "tree"}
            drops = [{**source, "id": guid, "target": REQUESTED, "item_id": WOOD, "quality": 0, "quantity": 1}
                     for guid in ("selected", "other-a", "other-b")]
            state["pickups"] = drops
            result.update(session_id=args["session_id"], control_epoch=args["control_epoch"])
        elif tool == "move_to":
            target = args["target"]
            state["player"].update(target)
            result.update(reason="arrived", target=target, position=target, session_id=args["session_id"],
                          control_epoch=args["control_epoch"])
            if len(world.writes) == 2:
                selected, *others = state["pickups"]
                selected["target"] = REQUESTED if case == "same_tile" else RELOCATED
                ledger["events"] = [dict(event_id=event_id, drop_id=drop["id"], farmer_id="farmer", item_id=WOOD,
                                         quality=0, quantity=1, source_operation_id=drop["source_operation_id"],
                                         source_target=SOURCE, origin="tree") for event_id, drop in enumerate(others, 14)]
                state["pickups"] = [] if case == "missing_target" else [selected]
                wood["quantity"] = 15
                if case == "mixed_source":
                    ledger["events"][-1]["source_operation_id"] = "other-source"
                if case == "gap":
                    ledger["events"].pop(0)
                if case == "wrong_receipt":
                    result["position"] = SOURCE
                if case == "no_receipt":
                    raise ConnectionError("lost the arrival receipt")
                if case == "missing_source":
                    selected.pop("source_operation_id")
                if case == "wrong_delta":
                    wood["quantity"] = 16
                if case == "changed_target_quantity":
                    selected["quantity"] = 2
                if case == "pending_items":
                    result["after"] = {"pending_items": [{"id": "selected"}]}
                if case == "other_quality":
                    wood["quantity"] = 13
                    state["inventory"]["items"].append({"item_id": WOOD, "slot": 1, "quantity": 2, "quality": 2})
                if case == "other_farmer":
                    ledger["events"].append({**ledger["events"][-1], "event_id": 16, "farmer_id": "other-farmer"})
                if case == "duplicated_target":
                    state["pickups"].append({**selected, "target": REQUESTED})
            else:
                [selected] = state["pickups"]
                ledger["events"].append({**ledger["events"][-1], "event_id": 16, "drop_id": selected["id"]})
                state["pickups"] = []
                wood["quantity"] = 16
        else:
            pytest.fail(f"unexpected action {tool}")
        receipts[args["operation_id"]] = deepcopy(result)
        return result

    async def decide(snapshot, plan, records, read):
        nonlocal disconnected
        if case == "after_pair" and any(row["status"] == "wood_pickup_missed" for row in records) and not disconnected:
            disconnected = True
            raise ConnectionError("lost transport after recording the pair")
        if any(row["status"] == "verified" and row["evidence"].get("tool") == "move_to" for row in records):
            return None  # Stop the scenario after the actual M1 strategy reaches the relocated target.
        return await decide_m1(snapshot, plan, records, read)

    journal = tmp_path / "incidental.sqlite"
    loop = SeasonLoop(call, journal, run_id="wood", decide=decide, observe_interval=0)
    if case == "atomic":
        with closing(sqlite3.connect(journal)) as db, db:
            db.execute("""CREATE TRIGGER reject_incidental BEFORE INSERT ON journal
                        WHEN json_extract(NEW.record, '$.status') = 'wood_pickup_observed'
                        BEGIN SELECT RAISE(ABORT, 'interrupted pair'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="interrupted pair"):
            await loop.run(PLAN)
        assert loop.records()[-1]["status"] == "receipt"
        assert not any(row["status"] == "wood_pickup_missed" for row in loop.records())
        with closing(sqlite3.connect(journal)) as db, db:
            db.execute("DROP TRIGGER reject_incidental")
    else:
        result = await loop.run(PLAN)
        if case in {"before_pair", "after_pair", "no_receipt"}:
            assert result["reason"] == "disconnected"
    if case in {"before_pair", "after_pair", "atomic", "no_receipt"}:
        loop = SeasonLoop(call, journal, run_id="wood", decide=decide, observe_interval=0)
        result = await loop.run(PLAN)

    rows = loop.records()
    moves = [args for tool, args in world.writes if tool == "move_to"]
    missed = [row for row in rows if row["status"] == "wood_pickup_missed"]
    incidental = [row for row in rows if row["status"] == "wood_pickup_observed"]
    if case in {"mixed_source", "gap", "missing_target", "wrong_receipt", "no_receipt", "missing_source",
                "wrong_delta", "changed_target_quantity", "pending_items", "other_quality", "other_farmer", "duplicated_target"}:
        assert result["status"] == "paused" and result["reason"] == "effect_unverified"
        assert not missed and not incidental and len(moves) == 1
        return

    [miss], [pickup] = missed, incidental
    original = moves[0]["operation_id"]
    assert miss["operation_id"] == original and pickup["operation_id"] is None
    assert pickup["evidence"]["incidental_move_operation_id"] == original
    assert rows.index(pickup) == rows.index(miss) + 1
    assert miss["evidence"]["receipt"] == receipts[original]
    assert miss["evidence"]["drop_id"] == "selected" and pickup["evidence"]["drop_id"] == "other-a"
    assert pickup["evidence"]["event_ids"] == [14, 15]
    for when, amount in (("before", 13), ("after", 15)):
        frame = miss["evidence"][when]
        assert frame == pickup["evidence"][when] == frames[frame["seq"]]
        assert frame["inventory"]["items"][0]["quantity"] == amount
    assert not any(row["operation_id"] == original and row["status"] in {"verified", "observed"} for row in rows)
    if case == "same_tile":
        assert result["reason"] == "wood_pickup_replan_exhausted" and len(moves) == 1
        return
    assert miss["evidence"]["next_target"] == RELOCATED
    assert result["status"] == "completed" and [args["target"] for args in moves] == [REQUESTED, RELOCATED]
    assert moves[1]["operation_id"] != original and wood["quantity"] == 16


@pytest.mark.anyio
async def test_wood_replan_limit_is_per_guid_even_at_new_coordinates():
    state = World().state
    chosen = {"id": "selected", "item_id": WOOD, "quality": 0, "quantity": 1, "target": RELOCATED}
    state["pickups"] = [chosen]
    attempts = [{"status": "wood_pickup_missed", "game_date": DATE, "evidence": {
        "drop_id": "selected", "after": state, "receipt": {"target": {**REQUESTED, "x": x}},
    }} for x in (70, 71, 72)]

    async def no_reads(tool, args):
        pytest.fail(f"unexpected read {tool}")

    action = await decide_m1(state, PLAN, attempts[:2], no_reads)
    assert action.arguments["target"] == RELOCATED and action.metadata["wood_drop_id"] == "selected"
    with pytest.raises(SeasonPaused, match="wood_pickup_replan_exhausted"):
        await decide_m1(state, PLAN, attempts, no_reads)
    state["pickups"].append({**chosen, "id": "other"})
    action = await decide_m1(state, PLAN, attempts, no_reads)
    assert action.arguments["target"] == RELOCATED and action.metadata["wood_drop_id"] == "other"
