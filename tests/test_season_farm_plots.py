from copy import deepcopy

import pytest

from stardew_agent.season_farm_plots import allocate_spring_seed_plots
from stardew_agent.season_m1 import _tillable

BEAN, CAULIFLOWER, POTATO = "(O)473", "(O)474", "(O)475"


def point(x, y, map_id="Farm"):
    return {"map_id": map_id, "x": x, "y": y}


def tile(x, y, **fields):
    return {
        **point(x, y), "same_frame": True, "in_bounds": True, "kind": "unknown",
        "walkable": True, "tillable": False, "has_hoe_dirt": False, "crop": None,
        **fields,
    }


def farm(rows, *, exits=(), interactions=()):
    paths = {(row["x"], row["y"]): row for row in rows}
    # Explicitly sampled unwalkable ground surrounds these known routes.
    return {
        "map_id": "Farm", "player": point(1, 2), "exits": list(exits),
        "interactions": list(interactions),
        "tiles": [
            paths.get((x, y), tile(x, y, walkable=False))
            for y in range(5) for x in range(7)
        ],
    }


def test_existing_nearest_ground_rule_would_block_the_only_route_to_water():
    rows = [
        tile(1, 2), tile(2, 2, tillable=True), tile(3, 2),
        tile(4, 2, water_source=True, walkable=False, kind="water"),
        tile(3, 3, kind="soil", has_hoe_dirt=True),
    ]
    state = farm(rows)
    player = state["player"]
    nearest = min((row for row in state["tiles"] if _tillable(row)), key=lambda row: (
        abs(row["x"] - player["x"]) + abs(row["y"] - player["y"]),
    ))
    assert (nearest["x"], nearest["y"]) == (2, 2)
    assert (nearest["x"], nearest["y"]) == (player["x"] + 1, player["y"])
    assert [row["x"] for row in rows if row["walkable"] and row["y"] == 2] == [1, 2, 3]


def test_beans_use_the_dead_end_and_potatoes_can_use_the_walkable_route():
    state = farm([
        tile(1, 2), tile(2, 2, tillable=True), tile(3, 2),
        tile(4, 2, water_source=True, walkable=False, kind="water"),
        tile(3, 3, kind="soil", has_hoe_dirt=True),
        tile(1, 1, tillable=True),
    ])
    before = deepcopy(state)
    result = allocate_spring_seed_plots(state, {POTATO: 2, BEAN: 1, CAULIFLOWER: 1})
    assert result["plots"][BEAN] == [{"target": point(3, 3), "stand": point(3, 2), "needs_till": False}]
    assigned = [plot["target"] for seed in (POTATO, CAULIFLOWER) for plot in result["plots"][seed]]
    assert point(2, 2) in assigned and point(1, 1) in assigned and len(assigned) == 2
    assert sum(result["shortfall"].values()) == 1
    assert result["reason"] == "insufficient_safe_plots"
    assert state == before


def test_reserves_existing_crop_chest_exit_and_water_approaches():
    state = farm(
        [
            tile(1, 2), tile(2, 2), tile(3, 2, tillable=True),
            tile(4, 2, kind="soil", has_hoe_dirt=True, walkable=False, crop={"crop_id": "473"}),
            tile(2, 1, tillable=True), tile(2, 0, tillable=True),
            tile(1, 1, tillable=True), tile(3, 1, tillable=True, kind="obstacle"),
            tile(3, 3, kind="water", water_source=True, walkable=False),
            tile(2, 3, tillable=True), tile(1, 3, tillable=True),
        ],
        exits=[{"target": point(2, 0), "approach": point(2, 1), "available": False}],
        interactions=[{"kind": "chest", "target": point(3, 1), "approach": point(3, 2)}],
    )
    result = allocate_spring_seed_plots(state, {BEAN: 8, POTATO: 2})
    all_plots = [plot for group in result["plots"].values() for plot in group]
    assert not any(plot["target"] in [point(2, 0), point(2, 1), point(3, 1), point(3, 2), point(4, 2)]
                   for plot in all_plots)
    selected_beans = result["plots"][BEAN]
    assert [plot["target"] for plot in selected_beans] == [point(1, 1), point(1, 3), point(2, 3)]
    assert result["shortfall"] == {BEAN: 5, POTATO: 2}


def test_unknown_connectivity_is_unusable_and_frontier_is_kept_open():
    rows = [
        tile(1, 2), tile(2, 2, tillable=True),
        tile(3, 2, same_frame=False), tile(4, 2, tillable=True),
        tile(1, 1, tillable=True, map_id="Town"),
        tile(1, 3, has_hoe_dirt=True, crop={}),
    ]
    result = allocate_spring_seed_plots(farm(rows), {BEAN: 1, CAULIFLOWER: 2})
    assert result["plots"][BEAN] == []
    assert result["plots"][CAULIFLOWER] == [{"target": point(2, 2), "stand": point(1, 2), "needs_till": True}]
    assert result["shortfall"] == {BEAN: 1, CAULIFLOWER: 1}

    off_farm = allocate_spring_seed_plots({"map_id": "SeedShop"}, {POTATO: 3})
    assert off_farm["plots"] == {POTATO: []}
    assert off_farm["shortfall"] == {POTATO: 3}
    assert off_farm["reason"] == "farm_observation_unverified"


@pytest.mark.parametrize("obstacle", [
    {"kind": "water", "water_source": True, "walkable": False},
    {"kind": "soil", "has_hoe_dirt": True, "crop": {"crop_id": "473"}},
])
def test_sole_adjacent_stand_for_water_or_existing_trellis_is_preserved(obstacle):
    state = farm([
        tile(1, 2), tile(2, 2), tile(3, 2, tillable=True),
        tile(4, 2, **obstacle), tile(5, 2, tillable=True),
    ])
    result = allocate_spring_seed_plots(state, {BEAN: 1, POTATO: 1})
    assert result["plots"] == {
        BEAN: [],
        POTATO: [{"target": point(3, 2), "stand": point(2, 2), "needs_till": True}],
    }
    assert result["shortfall"] == {BEAN: 1}


def test_a_new_trellis_keeps_its_only_watering_stand_after_the_whole_batch():
    state = farm([
        tile(1, 2), tile(2, 2, tillable=True),
        tile(3, 2, kind="soil", has_hoe_dirt=True),
    ])
    result = allocate_spring_seed_plots(state, {BEAN: 2})
    assert result["plots"][BEAN] == [{"target": point(3, 2), "stand": point(2, 2), "needs_till": False}]
    assert result["shortfall"] == {BEAN: 1}
