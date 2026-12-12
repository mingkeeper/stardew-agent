"""Run the actual CLI with a persistent synthetic MCP game across both story nights."""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent import season_community_center_defer
from stardew_agent.season import cli
from stardew_agent.season_community_center_flow import INTRO_METRIC, SCROLL_METRIC
from stardew_agent.season_community_wizard_flow import WIZARD_METRIC
from stardew_agent.season_loop import SeasonLoop

from test_season_community_center_flow import goal, plan_for

DAY5 = "Spring 5, Year 1"
DAY6 = "Spring 6, Year 1"
DAY7 = "Spring 7, Year 1"
DAY8 = "Spring 8, Year 1"


@pytest.mark.parametrize(("case", "expected", "sleeps"), [
    ("wizard_rain", None, 2),
    ("wizard_restart", None, 2),
    ("wizard_nonfirst", "wizard_invitation_not_first", 2),
    ("wizard_deadline", "wizard_invitation_deadline_passed", 1),
    ("wizard_open_expiry", "community_center_defer_deadline_passed", 0),
    ("wizard_other_work", "wizard_invitation_pending", 1),
    ("wizard_only", None, 1),
])
def test_wizard_cli_keeps_the_two_overnights_separate(tmp_path, monkeypatch, capsys, case, expected, sleeps):
    monkeypatch.setattr(season_community_center_defer, "_MORNING_POLL_SECONDS", 0.002)
    monkeypatch.setattr(season_community_center_defer, "_CLOCK_IDLE_SECONDS", 0.3)
    monkeypatch.setattr(season_community_center_defer, "_MORNING_WAIT_SECONDS", 1)
    goals = [goal("wizard", WIZARD_METRIC, DAY6 if case == "wizard_deadline" else DAY7)]
    if case != "wizard_only":
        goals[:0] = [goal("intro", INTRO_METRIC, DAY5 if case == "wizard_open_expiry" else DAY6),
                     goal("scroll", SCROLL_METRIC, DAY6)]
    goals.append(goal("other", "unsupported_bundle_donated", DAY7 if case == "wizard_other_work" else DAY8))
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
    args = ["run", "--backend", "fake", "--run-id", "wizard", "--journal", str(journal)]
    command = [*args, str(source)]
    if case == "wizard_restart":
        for attempt in range(2):
            assert cli.main(command) == 3
            disconnected = json.loads(capsys.readouterr().out)
            assert disconnected["execution"]["reason"] == "disconnected"
            if attempt == 0:
                source.unlink()
                command = args
            else:
                assert next(goal["status"] for goal in disconnected["progress"]["goals"]
                            if goal["id"] == "wizard") == "pending"
    code = cli.main(command)
    report = json.loads(capsys.readouterr().out)
    assert code == (3 if expected else 0), report["execution"]
    assert report["execution"].get("reason") == expected
    assert report["execution"]["scope"] == "community_center_wizard"
    assert report["season_completion"] == "not_evaluated"
    statuses = {row["id"]: row["status"] for row in report["progress"]["goals"]}
    assert statuses["other"] == "unsupported"
    assert statuses["wizard"] == ("pending" if expected else "achieved")
    if case != "wizard_only":
        assert statuses["intro"] == statuses["scroll"] == ("pending" if sleeps == 0 else "achieved")

    fixture_state = json.loads(world.read_text())
    writes = [row[0] for row in fixture_state["writes"]]
    assert writes.count("farm_sleep") == writes.count("farm_settle") == sleeps
    if expected == "wizard_invitation_not_first":
        assert "special_open" not in writes
        fixture_state["state"]["special"]["next_mail_id"] = "wizardJunimoNote"
        world.write_text(json.dumps(fixture_state), encoding="utf-8")
        assert cli.main(args) == 0
        report = json.loads(capsys.readouterr().out)
        fixture_state = json.loads(world.read_text())
        writes = [row[0] for row in fixture_state["writes"]]
        expected = None
    if expected:
        assert "special_open" not in writes
        return

    assert writes.count("farm_sleep") == sleeps
    assert writes.count("special_open") == writes.count("letter_page") == writes.count("special_close") == 1
    assert writes.index("special_open") < writes.index("letter_page") < writes.index("special_close")
    assert writes.count("event_choose") == (1 if case == "wizard_only" else 2)
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == report
    assert json.loads(world.read_text())["writes"] == fixture_state["writes"]

    source.write_text(plan.model_dump_json(), encoding="utf-8")
    rows = SeasonLoop(None, journal, run_id="wizard").records()
    export = tmp_path / "progress.jsonl"
    progress_args = ["progress", str(source), "--records", str(export), "--run-id", "wizard",
                     "--save-id", "permits-save", "--farmer-id", "permits-farmer", "--game-date", DAY7]

    def query(records):
        export.write_text("".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")
        assert cli.main(progress_args) == 0
        return json.loads(capsys.readouterr().out)

    assert query(rows) == report["progress"]
    for field, value in (
        ("community_center_wizard_intro_seen", False),
        ("community_center_scroll_deciphered", False),
        ("controllable", False),
        ("farmer_id", "foreign"),
    ):
        damaged = deepcopy(rows)
        for row in damaged:
            after = row["evidence"].get("after")
            if not after or not after["social"]["progression"].get("community_center_wizard_intro_seen"):
                continue
            if field == "farmer_id":
                after["player"][field] = value
            elif field == "controllable":
                after["social"]["event_state"][field] = value
            else:
                after["social"]["progression"][field] = value
        progress = query(damaged)
        assert next(goal["status"] for goal in progress["goals"] if goal["id"] == "wizard") == "pending"
