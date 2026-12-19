import pytest

from stardew_agent.contracts import TileRef
from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season.layout import CHEST_SLOTS, FIELDS, STANDARD_LAYOUT
from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_m1 import CHEST, CRAFT, PLACE, PLANT, decide_m1
from stardew_agent.season_spring_planting import decide_spring_planting
from test_season_loop import World
from test_season_spring_planting import WANTED, scenario


def layout_plan(metric):
    return SeasonPlan.model_validate({
        "source_text": "按图纸种田放箱", "start_date": "Spring 1, Year 1", "end_date": "Summer 1, Year 1",
        "constraints": [STANDARD_LAYOUT], "unrecognized": [],
        "goals": [{"id": "opening", "deadline": "Spring 1, Year 1", "priority": 1,
                   "success": [{"metric": metric, "operator": "eq", "value": 1}],
                   "prerequisites": [], "alternatives": []}],
    })


@pytest.mark.anyio
async def test_fields_exclude_roads_and_buildings():
    assert len(FIELDS) == 594
    world = World()
    tile = dict(world.state["tiles"][0], walkable=True)
    world.state["tiles"] = [dict(tile, x=x, y=y) for x, y in [(11, 26), (71, 48), (54, 19)]]
    action = await decide_m1(world.state, layout_plan(PLANT), [], world.call)
    assert action.tool == "farm_till"
    assert action.arguments["target"] == TileRef("Farm", 54, 19).to_dict()
    with pytest.raises(SeasonPaused, match="insufficient_safe_plots"):
        decide_spring_planting(scenario(), [], batch_id="purchase", quantities=WANTED, standard_layout=True)


@pytest.mark.anyio
async def test_only_east_depot_can_receive_chest():
    assert len(CHEST_SLOTS) == 16
    world = World()
    state = world.state
    state["inventory"]["items"] = [{"slot": 0, "item_id": CHEST, "quality": 0, "quantity": 1}]
    records = [{"status": "observed", "game_date": state["game_date"], "evidence": {
        "tool": "farm_craft", "metrics": {CRAFT: 1}}}]
    tile = dict(state["tiles"][0], walkable=True)
    state["tiles"] = [dict(tile, x=62, y=20), dict(tile, x=69, y=20, obstacle="tree"), dict(tile, x=76, y=22)]
    action = await decide_m1(state, layout_plan(PLACE), records, world.call)
    assert action.tool == "chest_place"
    assert action.arguments["target"] == TileRef("Farm", 76, 22).to_dict()
    state["tiles"].pop()
    with pytest.raises(SeasonPaused, match="standard_chest_slots_unavailable"):
        await decide_m1(state, layout_plan(PLACE), records, world.call)
