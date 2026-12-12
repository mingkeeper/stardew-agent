"""Exercise the production CLI mine handoff using persistent synthetic stdio."""

import json
import sys
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent import season_community_center_defer
from stardew_agent.season import cli
from stardew_agent.season.contracts import SPRING_5_HARVEST_METRIC
from stardew_agent.season.mine_progress import MINE_METRIC
from stardew_agent.season_community_center_flow import INTRO_METRIC, SCROLL_METRIC
from stardew_agent.season_community_wizard_flow import WIZARD_METRIC
from stardew_agent.season_loop import SeasonLoop

from test_season_community_center_flow import goal, plan_for

DAY1 = "Spring 1, Year 1"
DAY5 = "Spring 5, Year 1"
DAY6 = "Spring 6, Year 1"
DAY7 = "Spring 7, Year 1"


@pytest.mark.parametrize(("case", "date", "final_reason"), [
    ("mine_rain", DAY7, None),
    ("mine_invitation", DAY6, None),
    ("mine_standalone", DAY5, None),
    ("mine_restart", DAY5, None),
    ("mine_lost_receipt", DAY5, "effect_unverified"),
    ("mine_stale_visit", DAY5, "mine_entry_unverified"),
    ("mine_wrong_floor", DAY5, "mine_entry_unverified"),
    ("mine_copper_only", DAY5, "outside_m1_dates"),
])
def test_first_mine_cli(tmp_path, monkeypatch, capsys, case, date, final_reason):
    monkeypatch.setattr(season_community_center_defer, "_MORNING_POLL_SECONDS", 0.002)
    monkeypatch.setattr(season_community_center_defer, "_CLOCK_IDLE_SECONDS", 0.35)
    monkeypatch.setattr(season_community_center_defer, "_MORNING_WAIT_SECONDS", 1)
    goals = [goal("mine", MINE_METRIC, DAY5),
             goal("copper_coal", "unsupported_mine_copper_and_coal", "Spring 8, Year 1")]
    if case == "mine_rain":
        goals[:0] = [goal("harvest", SPRING_5_HARVEST_METRIC, DAY5), goal("intro", INTRO_METRIC, DAY6),
                     goal("scroll", SCROLL_METRIC, DAY6), goal("wizard", WIZARD_METRIC, DAY7)]
    if case == "mine_invitation":
        goals.append(goal("wizard", WIZARD_METRIC, DAY6))
    if case == "mine_copper_only":
        goals = goals[1:]
    plan = plan_for(*goals)
    source = tmp_path / "plan.json"
    source.write_text(plan.model_dump_json(), encoding="utf-8")
    journal = tmp_path / "journal.sqlite"
    world = tmp_path / "world.json"
    fixture = Path(__file__).parent / "fixtures" / "season_story_permits_stdio.py"

    def parameters(backend, owner):
        assert backend == "fake" and owner is None
        return StdioServerParameters(command=sys.executable, args=[str(fixture), str(world), case])

    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    args = ["run", "--backend", "fake", "--run-id", "first-mine", "--journal", str(journal)]
    command = [*args, str(source)]
    loop = SeasonLoop(None, journal, run_id="first-mine", mode="synthetic")
    if case == "mine_rain":
        farm = {"map_id": "Farm", "x": 2, "y": 3}
        tile = {**farm, "x": 3}
        state = {"save_key": "permits-save", "session_id": "fixture-session", "control_epoch": 0,
                 "game_date": DAY1, "seq": 1, "map_id": "Farm", "player": {**farm, "farmer_id": "permits-farmer"},
                 "inventory": {"items": [{"item_id": "(O)472", "quantity": 1, "slot": 0, "quality": 0}]},
                 "tiles": [{**tile, "crop": None, "same_frame": True}]}
        planted = {**state, "seq": 2, "inventory": {"items": []},
                   "tiles": [{**tile, "same_frame": True, "crop": {"crop_id": "(O)472"}}]}
        rows = []
        loop._append(rows, state, "started", after=state, goals=plan.model_dump(mode="json"))
        intent = loop._append(rows, state, "intent", intent={"operation_id": "plant", "goal_id": "plant"},
                              tool="farm_plant", before=state,
                              arguments={"target": tile, "seed_id": "(O)472", "operation_id": "plant"})
        loop._append(rows, planted, "observed", intent=intent, tool="farm_plant", verified_by="observation", after=planted)
        day5 = {**state, "seq": 0, "game_date": DAY5}
        loop._append(rows, day5, "resumed", after=day5)
    if case in {"mine_restart", "mine_lost_receipt"}:
        assert cli.main(command) == 3
        assert json.loads(capsys.readouterr().out)["execution"]["reason"] == "disconnected"
        command = args
    code = cli.main(command)
    report = json.loads(capsys.readouterr().out)
    assert code == (3 if final_reason else 0), report["execution"]
    assert report["execution"].get("reason") == final_reason
    assert report["execution"]["game_date"] == date
    statuses = {goal["id"]: goal["status"] for goal in report["progress"]["goals"]}
    if case != "mine_copper_only":
        assert statuses["mine"] == ("pending" if final_reason else "achieved")
    assert statuses["copper_coal"] == "unsupported"
    writes = json.loads(world.read_text())["writes"]
    tools = [row[0] for row in writes]
    if case == "mine_copper_only":
        assert not tools
    else:
        assert tools.count("mine_transition") == (2 if case in {"mine_rain", "mine_invitation"} else 1)
    if case == "mine_rain":
        assert all(statuses[key] == "achieved" for key in ("harvest", "intro", "scroll", "wizard"))
        assert tools.index("farm_harvest") < tools.index("mine_transition") < tools.index("farm_sleep")
        assert tools.count("farm_sleep") == 2
    if case == "mine_invitation":
        assert tools.count("farm_sleep") == 1 and tools.index("mine_transition") < tools.index("farm_sleep")
        assert statuses["wizard"] == "achieved"
    assert cli.main(args) == code
    capsys.readouterr()
    assert json.loads(world.read_text())["writes"] == writes

    if not final_reason:
        rows = loop.records()
        export = tmp_path / "progress.jsonl"
        progress_args = ["progress", str(source), "--records", str(export), "--run-id", "first-mine",
                         "--save-id", "permits-save", "--farmer-id", "permits-farmer", "--game-date", date]

        def query():
            export.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            assert cli.main(progress_args) == 0
            return json.loads(capsys.readouterr().out)

        assert query() == report["progress"]
        completion = next(row for row in rows if row["status"] == "verified" and row.get("goal_id") == "mine"
                          and row["evidence"].get("tool") == "mine_transition")
        observation = completion["evidence"]["after"]
        observation["player"]["farmer_id"] = "another-farmer"
        assert next(row for row in query()["goals"] if row["id"] == "mine")["status"] != "achieved"
