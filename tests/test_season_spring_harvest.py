import pytest

from stardew_agent.season_loop import PlannedAction, SeasonLoop

from test_season_loop import GOALS, TILE, World


@pytest.mark.anyio
@pytest.mark.parametrize(("seed", "item", "case"), [
    ("(O)473", "(O)188", "regrow"),
    ("(O)474", "(O)190", "clear"),
    ("(O)475", "(O)192", "disconnect"),
    ("(O)473", "(O)188", "lost_crop"),
    ("(O)473", "(O)188", "still_grown"),
    ("(O)474", "(O)190", "wrong_item"),
    ("(O)475", "(O)192", "absent_tile"),
    ("(O)475", "(O)192", "changed_source"),
])
async def test_spring_harvest_requires_native_target_and_item_effect(tmp_path, seed, item, case):
    world = World()
    state = world.state
    state["game_date"] = "Spring 6, Year 1"
    tile = state["tiles"][0]
    neighbor = {**tile, "x": TILE["x"] + 1, "crop": None}
    state["tiles"].append(neighbor)
    tile["crop"] = {"crop_id": seed, "dead": False, "fully_grown": True}
    metadata = {"spring_crop_harvest": {"seed_id": seed, "item_id": item}}

    async def call(tool, args):
        if tool == "observe":
            if case == "changed_source" and state["seq"] == 1:
                tile["crop"]["fully_grown"] = False
            return await world.call(tool, args)
        assert tool == "farm_harvest" and not world.writes and args["target"] == TILE
        receipt = await world.call(tool, args)
        if case == "absent_tile":
            state["tiles"].remove(tile)
        elif case == "lost_crop" or seed != "(O)473":
            tile["crop"] = None
        elif case != "still_grown":
            tile["crop"]["fully_grown"] = False
        state["inventory"]["items"].append({
            "item_id": "(O)24" if case == "wrong_item" else item, "quantity": 2, "slot": 0, "quality": 0,
        })
        if case == "disconnect":
            raise ConnectionError("response lost after harvest")
        return receipt

    async def decide(frame, plan, records, read):
        if not any(row["status"] == "observed" and row["evidence"].get("tool") == "farm_harvest" for row in records):
            return PlannedAction(None, "farm_harvest", {"target": TILE}, metadata=metadata)

    def host():
        return SeasonLoop(call, tmp_path / "crop.sqlite", run_id="crop", decide=decide, observe_interval=0)

    result = await host().run(GOALS)
    if case == "disconnect":
        assert result["reason"] == "disconnected"
        result = await host().run(GOALS)
    observed = [row for row in host().records() if row["status"] == "observed"]
    if case in {"regrow", "clear", "disconnect"}:
        assert result == {"status": "completed", "game_date": "Spring 6, Year 1"}
        proof, = (row["evidence"] for row in observed)
        assert proof["verified_by"] == "observation"
        assert proof["spring_crop_harvest"] == {"seed_id": seed, "item_id": item, "quantity": 2}
        assert (await host().run(GOALS))["status"] == "completed"
        assert len(world.writes) == 1
    else:
        assert not observed
        if case == "changed_source":
            assert result["reason"] == "spring_crop_harvest_source_changed" and not world.writes
        else:
            assert result["reason"] == "effect_unverified" and len(world.writes) == 1
            assert (await host().run(GOALS))["reason"] == "effect_unverified" and len(world.writes) == 1
