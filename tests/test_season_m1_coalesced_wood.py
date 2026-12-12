from copy import deepcopy

import pytest

from stardew_agent.season_loop import PlannedAction, SeasonLoop

from test_season_loop import GOALS, TILE, World


@pytest.mark.anyio
@pytest.mark.parametrize(("natural", "case"), [
    (True, "same_source"), (True, "mixed_source"), (True, "other_guids"),
    (False, "same_source"), (False, "mixed_source"), (False, "other_guids"),
    (False, "single_chunk"), (False, "missing_events"), (False, "legacy_other_guids"),
])
async def test_coalesced_wood_window_requires_the_selected_drop(tmp_path, natural, case):
    world = World()
    world.state["tiles"][0]["obstacle"] = "tree"
    world.state["pickups"] = []
    ledger = {"dropped_through": 0, "events": []}
    if case != "legacy_other_guids":
        world.state["wood_pickups"] = ledger
    drops = [dict(id=drop_id, target=TILE, item_id="(O)388", quality=0, quantity=1)
             for drop_id in ("selected", "sibling", "other")]
    observed_frames = {}

    def collect():
        ids = ("sibling", "other") if case in {"other_guids", "legacy_other_guids"} else ("selected", "sibling")
        source = {"origin": "tree", "source_operation_id": world.writes[0][1]["operation_id"], "source_target": TILE}
        ledger["events"] = [dict(event_id=i, drop_id=drop_id, farmer_id="farmer", item_id="(O)388", quality=0,
                                 quantity=1, **source) for i, drop_id in enumerate(ids, 1)]
        if case == "mixed_source":
            ledger["events"][-1]["source_operation_id"] = "another-clearance"
        if case == "missing_events":
            ledger["events"].pop(0)
        world.state["inventory"]["items"] = [{"item_id": "(O)388", "quantity": 2}]
        world.state["pickups"] = [drop for drop in drops if drop["id"] not in ids]

    def apply(tool, args):
        if tool == "farm_clear":
            world.state["tiles"][0]["obstacle"] = None
            world.state["pickups"] = drops
        else:
            world.state["player"].update(TILE)
            if not natural:
                collect()

    world.apply = apply

    async def call(tool, args):
        if tool == "observe" and natural and world.state["seq"] == 3:
            collect()
        result = await world.call(tool, args)
        if tool == "observe":
            frame = result["observation"]
            observed_frames[frame["seq"]] = deepcopy(frame)
        elif tool == "farm_clear":
            result.update(session_id=args["session_id"], control_epoch=args["control_epoch"])
        return result

    async def decide(state, plan, records, read):
        if state["seq"] == 1:
            return PlannedAction("wood", "farm_clear", {"target": TILE, "obstacle": "tree"})
        if state["seq"] == 3:
            if case in {"single_chunk", "legacy_other_guids"}:
                return PlannedAction("wood", "move_to", {"target": TILE, "pickup": {
                    "keep": ["(O)388"], "carry": [{"item_id": "(O)388", "quantity": 1, "quality": 0}],
                }}, metadata={"wood_drop_id": "selected"})
            return PlannedAction("wood", "move_to", {"target": TILE}, metadata={"native_wood_drop": "selected"})
        return None

    loop = SeasonLoop(call, tmp_path / "wood.sqlite", run_id="wood", decide=decide, observe_interval=0)
    result = await loop.run(GOALS)
    records = loop.records()
    moves = [row for row in records if row["evidence"].get("tool") == "move_to"]
    natural_rows = [row for row in records if row["status"] == "wood_pickup_observed"]
    if natural and case == "other_guids":
        assert not natural_rows and not any(row["status"] == "verified" for row in moves)
        return
    verified = case in {"same_source", "single_chunk"}
    if not natural and not verified:
        assert result["status"] == "paused" and result["reason"] == "effect_unverified"
        assert not natural_rows and not any(row["status"] == "verified" for row in moves)
        return
    assert result["status"] == "completed"
    if natural:
        assert not moves
        [record] = natural_rows
        before = record["evidence"]["before"]
    else:
        assert not natural_rows
        [intent, record] = moves
        assert record["status"] == "verified"
        before = intent["evidence"]["before"]
    evidence = record["evidence"]
    assert evidence["drop_id"] == "selected"
    assert before == observed_frames[before["seq"]]
    assert evidence["after"] == observed_frames[evidence["after"]["seq"]]
    if verified:
        assert evidence["origin"] == "tree"
        assert evidence["source_operation_id"] == world.writes[0][1]["operation_id"]
        assert evidence["event_ids"] == [1, 2]
    else:
        assert evidence["origin"] is evidence["source_operation_id"] is None
        assert "event_ids" not in evidence
