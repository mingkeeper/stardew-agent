"""Exercise the CLI's story day permissions over MCP stdio."""

import json
import sys
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent import season_community_center_defer
from stardew_agent.season import cli
from stardew_agent.season.contracts import MOUNTAIN_FISH_METRIC, SPRING_5_HARVEST_METRIC, SPRING_FORAGING_METRIC, SeasonPlan
from stardew_agent.season.story_permissions import can_close_day, can_close_day_for_wizard, can_wait_for_intro
from stardew_agent.season_community_center_flow import INTRO_METRIC
from stardew_agent.season_community_wizard_flow import WIZARD_METRIC
from stardew_agent.season_loop import SeasonLoop

from test_season_community_center import DAY
from test_season_community_center_flow import goal, plan_for
from test_season_loop import World

DAY6 = "Spring 6, Year 1"
DAY7 = "Spring 7, Year 1"


def seed_wood_replan(journal, world, plan, case):
    state = {**World().state, "save_key": "permits-save", "session_id": "fixture-session",
             "game_date": DAY, "game_time": 1100, "seq": 9, "storage": {"is_host": True}, "social": {
                 "event_state": {"active": False, "controllable": True},
                 "progression": {"community_center_town_raining": True, "community_center_available": False,
                                 "community_center_intro_seen": False, "route": "undecided"},
             }}
    state["player"]["farmer_id"] = "permits-farmer"
    world.write_text(json.dumps({"state": state, "writes": [], "morning_reads": 0}), encoding="utf-8")
    loop = SeasonLoop(None, journal, run_id="story", mode="synthetic")
    rows = []
    before = {**state, "game_date": "Spring 1, Year 1", "seq": 1}
    after = {**before, "seq": 2}
    target = {"map_id": "Farm", "x": 70, "y": 22}
    relocated = {**target, "x": 69, "y": 24}
    loop._append(rows, before, "started", after=before, goals=plan.model_dump(mode="json"))

    def record_move(operation, start, destination):
        identity = {"operation_id": operation, "session_id": state["session_id"], "control_epoch": 0}
        intent = loop._append(rows, start, "intent", intent={"operation_id": operation, "goal_id": "chest",
                              "metadata": {"wood_drop_id": "selected"}}, tool="move_to",
                              before=start, arguments={**identity, "target": destination, "pickup": True})
        proof = {**identity, "status": "succeeded", "reason": "arrived", "position": destination,
                 "target": destination}
        loop._append(rows, start, "receipt", intent=intent, receipt=proof)
        return intent, proof

    move, proof = record_move("original-move", before, target)
    if case != "wood_pending":
        frames = {"before": before, "after": after}
        incidental = {**frames, "drop_id": "other-a", "target": {**target, "y": 23},
                      "source_operation_id": "clear", "source_target": {**target, "y": 23},
                      "origin": "tree", "event_ids": [14, 15], "incidental_move_operation_id": "original-move"}
        loop._append(rows, after, "wood_pickup_missed", intent=move, companion=("wood_pickup_observed", incidental),
                     tool="move_to", drop_id="selected", next_target=relocated, receipt=proof, **frames)
    retry, _ = record_move("retry-move", after, relocated)
    gathered = {**after, "seq": 3}
    loop._append(rows, gathered, "verified", intent=retry, tool="move_to", verified_by="observation", after=gathered)
    if case != "wood_unverified":
        craft = loop._append(rows, gathered, "intent", intent={"operation_id": "craft", "goal_id": "chest"},
                             tool="farm_craft", before=gathered, metric="wood_chests_crafted")
        loop._append(rows, {**gathered, "seq": 4}, "verified", intent=craft, tool="farm_craft",
                     verified_by="observation", after={**gathered, "seq": 4}, metrics={"wood_chests_crafted": 1})
    loop._append(rows, state, "resumed", after=state)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.parametrize(("case", "expected", "date"), [
    ("rain", None, DAY6),
    ("restart", None, DAY6),
    ("frozen", "community_center_wait_clock_frozen", DAY6),
    ("expiry", "community_center_defer_deadline_passed", DAY),
    ("conflict", "community_center_defer_rain", DAY),
    ("future", None, DAY6),
    ("unbounded", "community_center_defer_rain", DAY),
    ("legacy", "outside_m1_dates", DAY),
    ("wood_replanned", None, DAY6),
    ("wood_pending", "community_center_defer_rain", DAY),
    ("wood_unverified", "community_center_defer_rain", DAY),
])
def test_cli_defers_only_with_permissions(tmp_path, monkeypatch, capsys, case, expected, date):
    monkeypatch.setattr(season_community_center_defer, "_MORNING_POLL_SECONDS", 0.002)
    monkeypatch.setattr(season_community_center_defer, "_MORNING_WAIT_SECONDS", 0.8)
    monkeypatch.setattr(season_community_center_defer, "_CLOCK_IDLE_SECONDS", 0.2)
    deadline = DAY if case == "expiry" else None if case == "unbounded" else DAY6
    goals = [goal("intro", "unsupported_community_center_intro" if case == "legacy" else INTRO_METRIC, deadline)]
    if case in {"conflict", "future"}:
        goals.append(goal("manual_chores", "unsupported_manual_chore", DAY6 if case == "conflict" else DAY7))
    if case.startswith("wood_"):
        chest = goal("chest", "wood_chests_crafted", "Spring 1, Year 1")
        chest["success"][0]["value"] = 1
        goals.append(chest)
    plan = plan_for(*goals)
    source = tmp_path / "plan.json"
    source.write_text(plan.model_dump_json(), encoding="utf-8")
    journal = tmp_path / "run.sqlite"
    world = tmp_path / "world.json"
    if case.startswith("wood_"):
        seed_wood_replan(journal, world, plan, case)
    fixture = Path(__file__).parent / "fixtures" / "season_story_permits_stdio.py"

    def parameters(backend, owner):
        assert backend == "fake" and owner is None
        return StdioServerParameters(command=sys.executable, args=[str(fixture), str(world), case])

    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    args = ["run", "--backend", "fake", "--run-id", "story", "--journal", str(journal)]
    if case == "restart":
        assert cli.main([*args, str(source)]) == 3
        report = json.loads(capsys.readouterr().out)
        assert report["execution"]["reason"] == "disconnected"
        assert json.loads(world.read_text())["writes"].count(["farm_sleep", DAY, 1100]) == 1
        source.unlink()
        command = args
    else:
        command = [*args, str(source)]
    code = cli.main(command)
    report = json.loads(capsys.readouterr().out)
    assert code == (3 if expected else 0), report["execution"]
    assert report["execution"].get("reason") == expected
    assert report["execution"]["game_date"] == date
    fixture_state = json.loads(world.read_text())
    writes = [row[0] for row in fixture_state["writes"]]
    if date == DAY:
        assert not writes
    else:
        assert writes.count("farm_sleep") == writes.count("farm_settle") == 1
        if case == "frozen":
            assert writes[-1] == "farm_settle" and not "event_choose" in writes
        else:
            assert writes == ["travel_to", "farm_sleep", "farm_settle", "travel_to", "travel_to", "travel_to", "event_choose"]
            assert fixture_state["writes"][3][2] >= 800
    intro = next(row for row in report["progress"]["goals"] if row["id"] == "intro")
    assert intro["status"] == ("unsupported" if case == "legacy" else "pending" if expected else "achieved")
    if case.startswith("wood_"):
        chest = next(row for row in report["progress"]["goals"] if row["id"] == "chest")
        assert chest["status"] == ("overdue" if case == "wood_unverified" else "achieved")
        if chest["evidence"] is not None:
            assert chest["evidence"]["operation_id"] == "craft"
    if case in {"frozen", "restart"}:
        assert cli.main(args) == code
        assert json.loads(capsys.readouterr().out) == report
        assert json.loads(world.read_text())["writes"] == fixture_state["writes"]


def test_permissions_use_verified_goals_and_unsettled_operations(tmp_path):
    state = {**World().state, "game_date": DAY, "seq": 10}
    water = goal("water", "spring_2_parsnip_tiles_watered", "Spring 2, Year 1")
    water["success"][0]["value"] = 1
    plan = plan_for(goal("intro", INTRO_METRIC, DAY6), water)
    loop = SeasonLoop(None, tmp_path / "plan.sqlite", run_id="proof", mode="synthetic")
    rows = []
    loop._append(rows, state, "started", after=state, goals=plan.model_dump(mode="json"))
    assert not can_close_day(state, plan, rows) and not can_wait_for_intro(state, plan, rows)
    spring2 = {**state, "game_date": "Spring 2, Year 1"}
    loop._append(rows, spring2, "verified", intent={"goal_id": "water", "operation_id": "water"},
                 after=spring2, metrics={"spring_2_parsnip_tiles_watered": 1})
    assert can_close_day(state, plan, rows) and can_wait_for_intro(state, plan, rows)
    loop._append(rows, state, "intent", intent={"goal_id": "water", "operation_id": "unsettled"}, before=state)
    assert not can_close_day(state, plan, rows) and not can_wait_for_intro(state, plan, rows)


def test_permissions_do_not_treat_unverified_fishing_counter_as_a_catch(tmp_path):
    state = {**World().state, "game_date": DAY, "seq": 10}
    fish = goal("catch", MOUNTAIN_FISH_METRIC, DAY)
    fish["success"] = [{"metric": MOUNTAIN_FISH_METRIC, "operator": "gte", "value": 2}]
    payload = {**plan_for(goal("intro", INTRO_METRIC, DAY6), fish).model_dump(),
               "fishing": {"goal_id": "catch", "outing_date": DAY, "ship_surplus": True}}
    plan = SeasonPlan.model_validate(payload)
    loop = SeasonLoop(None, tmp_path / "fish.sqlite", run_id="proof", mode="synthetic")
    rows = []
    loop._append(rows, state, "started", after=state, goals=plan.model_dump(mode="json"))
    loop._append(rows, state, "verified", intent={"goal_id": "catch", "operation_id": "pretend_catch"},
                 after=state, metrics={MOUNTAIN_FISH_METRIC: 2})
    assert not can_close_day(state, plan, rows) and not can_wait_for_intro(state, plan, rows)


def test_actual_harvest_is_required_even_with_a_later_deadline(tmp_path):
    state = {**World().state, "game_date": DAY, "seq": 10}
    plan = plan_for(goal("intro", INTRO_METRIC, DAY6), goal("harvest", SPRING_5_HARVEST_METRIC, DAY7))
    loop = SeasonLoop(None, tmp_path / "farm.sqlite", run_id="proof", mode="synthetic")
    rows = []
    loop._append(rows, state, "started", after=state, goals=plan.model_dump(mode="json"))
    assert not can_close_day(state, plan, rows) and not can_wait_for_intro(state, plan, rows)

    combined = goal("combined", SPRING_5_HARVEST_METRIC, DAY7)
    combined["success"].append({"metric": "unsupported_extra_chore", "operator": "eq", "value": True})
    compound_plan = plan_for(goal("intro", INTRO_METRIC, DAY6), combined)
    compound_rows = [{**rows[0], "evidence": {**rows[0]["evidence"], "goals": compound_plan.model_dump(mode="json")}}]
    assert not can_close_day(state, compound_plan, compound_rows)
    assert not can_wait_for_intro(state, compound_plan, compound_rows)


@pytest.mark.parametrize(("deadline", "allowed"), [(DAY, False), (DAY6, True)])
def test_invitation_night_respects_the_downstream_bundle_deadline(tmp_path, deadline, allowed):
    state = {**World().state, "game_date": DAY, "seq": 10}
    plan = plan_for(goal("wizard", WIZARD_METRIC, DAY6), goal("bundle", SPRING_FORAGING_METRIC, deadline))
    loop = SeasonLoop(None, tmp_path / "bundle.sqlite", run_id="proof", mode="synthetic")
    rows = []
    loop._append(rows, state, "started", after=state, goals=plan.model_dump(mode="json"))
    assert can_close_day_for_wizard(state, plan, rows) is allowed


@pytest.mark.anyio
async def test_shipping_requires_the_verified_next_morning_settlement(tmp_path):
    from stardew_agent.season.fishing_progress import fishing_operation_id
    from stardew_agent.season_m1_willy import make_m1_willy_shopping_decider
    from stardew_agent.season_m2_fishing import make_m2_fishing_decider

    from test_season_m2_fishing import FarmFishingWorld

    fish = goal("catch", MOUNTAIN_FISH_METRIC, DAY)
    fish["success"] = [{"metric": MOUNTAIN_FISH_METRIC, "operator": "gte", "value": 2}]
    payload = {**plan_for(goal("intro", INTRO_METRIC, DAY7), fish).model_dump(),
               "fishing": {"goal_id": "catch", "outing_date": DAY, "ship_surplus": True}}
    plan = SeasonPlan.model_validate(payload)
    world = FarmFishingWorld(outing_day=5, jobs=False, case="full")
    world.day = 5
    world.state["game_date"] = DAY
    world.original["watered"] = True
    policy = make_m2_fishing_decider(
        make_m1_willy_shopping_decider("proof"), operation_id=fishing_operation_id("proof", "catch"),
        outing_date=DAY, target_catches=2, return_by=2200, return_reserve_minutes=240, finish_by=2400,
        goal_id="catch",
    )
    loop = SeasonLoop(world.call, tmp_path / "shipping.sqlite", run_id="proof", mode="synthetic", decide=policy)
    assert await loop.run(plan) == {"status": "completed", "game_date": DAY6}
    rows = loop.records()
    assert can_close_day(world.state, plan, rows) and can_wait_for_intro(world.state, plan, rows)
    settlement_id = next(row["operation_id"] for row in rows
                         if row["status"] == "intent" and row["evidence"]["tool"] == "farm_settle")
    unverified = [row for row in rows if row["operation_id"] != settlement_id]
    assert not can_close_day(world.state, plan, unverified) and not can_wait_for_intro(world.state, plan, unverified)
