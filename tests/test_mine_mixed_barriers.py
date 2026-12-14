"""A group behind weeds and rocks needs one safe step at a time."""

from dataclasses import replace

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent import _choose
from test_season_mine_descent import DescentWorld, LIMITS, TOOLS, terrain, tile


def mixed(kind):
    world = DescentWorld()
    world.reenter(82)
    frame = world.state
    frame["player"].update(tile(82, 11, 8))
    step = tile(82, 11, 9)
    mine = frame["mining"]
    mine.update(nodes=[], weeds=[], engagement_node_routes=[], monsters=[
        {"id": "metal", "target": tile(82, 11, 13), "health": 120},
        {"id": "shaman", "target": tile(82, 14, 12), "health": 80},
    ])
    frame["tiles"] = [terrain(82, 11, 8, "."), terrain(82, 11, 9, {"weed": "w", "stone": "n", "walk": "."}[kind])]
    if kind != "walk":
        mine["nodes" if kind == "stone" else "weeds"].append({
            "id": "front", "item_id": "(O)760" if kind == "stone" else "(O)316",
            "target": step, "remaining_durability": 4 if kind == "stone" else 0,
        })
    frame["mine_survival"].update(clearance_supported=True, interrupted_operation_id=None, recovered_epoch=None,
        reason=None, engagement_probe={"visit_id": "visit-82", "control_epoch": 0, "reason": "no_clearance_route",
        "opening": {"start": tile(82, 11, 8), "monster_id": "metal", "monster_tile": tile(82, 11, 13),
                    "target": step, "kind": kind, "target_id": "front" if kind != "walk" else None}})
    return frame


def choose(state, objective="depth", hits=9):
    return _choose(state, replace(LIMITS, start_floor=82, finish_floor=85, objective=objective), TOOLS | {"move_to"},
                   actions_left=20, hits_left=hits, tried=set(), interruption_threats=set(), avoided=set())


@pytest.mark.parametrize("objective", ["depth", "ore"])
@pytest.mark.parametrize("kind,tool", [("weed", "mine_scythe"), ("stone", "mine_node"), ("walk", "move_to")])
def test_mixed_barrier_takes_only_the_immediate_native_opening(kind, tool, objective):
    frame = mixed(kind)
    action = choose(frame, objective)
    assert action.tool == tool and action.arguments["target"] == tile(82, 11, 9)
    if kind == "stone":
        assert action.arguments["max_hits"] == 1


def test_active_slime_needs_a_fresh_guarded_step_even_when_it_cannot_be_treated_as_stationary():
    frame = mixed("stone")
    probe = frame["mine_survival"]["engagement_probe"]
    probe["reason"] = "ground_state_unverified"
    with pytest.raises(SeasonPaused):
        choose(frame)
    probe["target"] = {"id": "metal", "ready_to_jump": 560, "charging": False, "flying": False}
    assert choose(frame).arguments["max_hits"] == 1
    probe["target"]["charging"] = True
    with pytest.raises(SeasonPaused):
        choose(frame)


@pytest.mark.parametrize("case", ["epoch", "visit", "actor", "taken", "stone", "wrong_type", "unknown", "low_energy", "budget"])
def test_changed_or_unaffordable_mixed_barrier_is_never_opened(case):
    frame = mixed("stone")
    probe = frame["mine_survival"]["engagement_probe"]
    if case == "epoch":
        probe["control_epoch"] = 1
    if case == "visit":
        probe["visit_id"] = "another"
    if case == "actor":
        frame["mining"]["monsters"][0]["target"] = tile(82, 10, 13)
    if case == "taken":
        frame["mine_survival"]["enabled"] = False
    if case == "stone":
        probe["opening"]["target_id"] = "another"
    if case == "wrong_type":
        probe["opening"]["kind"] = "weed"
    if case == "unknown":
        frame["tiles"][1]["route_passable"] = None
    if case == "low_energy":
        frame["player"]["energy"] = 1
    with pytest.raises(SeasonPaused):
        choose(frame, hits=0 if case == "budget" else 8)


def test_walk_cycle_uses_the_next_native_alternative_instead_of_reversing():
    from stardew_agent.season_mine_session import _Journey

    frame = mixed("walk")
    probe = frame["mine_survival"]["engagement_probe"]
    option = {**probe["opening"], "target": tile(82, 12, 8), "target_id": "side", "kind": "stone"}
    probe["alternatives"] = [option]
    frame["tiles"].append(terrain(82, 12, 8, "n"))
    frame["mining"]["nodes"].append({"target": option["target"], "id": "side", "item_id": "(O)760",
                                     "remaining_durability": 4})
    frame["mine_survival"].update(execution={"serial": 1})
    trip = _Journey(replace(LIMITS, start_floor=82), frame, 3)
    assert trip.decision(frame).tool == "move_to"
    trip.steps[11, 9, 11, 8] += 1
    assert trip.decision(frame).tool == "mine_node"
    assert trip.decision(frame).arguments["target"] == tile(82, 12, 8)
    option["target_id"] = "missing"
    with pytest.raises(SeasonPaused):
        trip.decision(frame)
