import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent.season import cli
from stardew_agent.season.contracts import SPRING_5_HARVEST_METRIC, SeasonPlan
from stardew_agent.season.preflight import preflight_season
from stardew_agent.season_community_center_flow import INTRO_METRIC
from stardew_agent.season_loop import SeasonLoop

from test_season_community_center_flow import DAY6, goal
from test_season_fishing_income_cli import compile_plan
from test_season_optional_mining import DAY, GOAL, ORIGINAL_GUIDE, SOURCE_CLAUSE
from test_season_preflight import original_guide_plan, spring

DAY7 = spring(7)
FIXTURE = Path(__file__).parent / "fixtures" / "season_stdio.py"


def document(source=ORIGINAL_GUIDE):
    return {"source_text": source, "start_date": DAY, "end_date": "Spring 7, Year 1",
            "goals": [deepcopy(GOAL)], "constraints": [], "unrecognized": [],
            "optional_mining": {"goal_id": GOAL["id"], "game_date": DAY, "source_clause": SOURCE_CLAUSE}}


@pytest.mark.parametrize("source", [
    ORIGINAL_GUIDE,
    ORIGINAL_GUIDE.replace(SOURCE_CLAUSE, "不要" + SOURCE_CLAUSE),
    ORIGINAL_GUIDE.replace("春5：", "春5至春7："),
    ORIGINAL_GUIDE.replace("春5：", "春6："),
    ORIGINAL_GUIDE + "\n春7：可以继续采铜和煤。",
])
def test_preflight_binds_only_the_complete_single_day_permission(source):
    report = preflight_season(SeasonPlan.model_validate(document(source)))
    goal, = report["goals"]
    if source == ORIGINAL_GUIDE:
        assert goal["status"] == "runtime_check"
        assert report["stages"][0]["id"] == "optional_mining"
        assert not goal["inputs"] and "optional_mining.max_hits" in goal["runtime_inputs"]
    else:
        assert goal["status"] == "unsupported" and report["stages"] == []
        assert goal["optional_mining_reason"] == "source_binding_unverified"


def test_competing_goal_and_incompatible_limits_do_not_schedule_mining():
    plan = document()
    plan["goals"].append({**GOAL, "id": "second"})
    duplicate = preflight_season(SeasonPlan.model_validate(plan))
    assert all(row["status"] == "unsupported" for row in duplicate["goals"])
    assert duplicate["stages"] == []
    plan["goals"].pop()
    plan["optional_mining"]["opens_at"] = 2200
    late = preflight_season(SeasonPlan.model_validate(plan))
    assert late["goals"][0]["optional_mining_reason"] == "window_conflict" and late["stages"] == []


def test_original_plan_keeps_all_goals_without_granting_more_overnights(tmp_path, monkeypatch, capsys):
    encoded = original_guide_plan().model_dump()
    encoded["optional_mining"] = {**document()["optional_mining"], "goal_id": "materials"}
    path, report = compile_plan(tmp_path, monkeypatch, capsys, encoded)
    assert len(report["goals"]) == 23
    materials = next(row for row in report["goals"] if row["id"] == "materials")
    assert materials["deadline"] == DAY and materials["status"] == "runtime_check"
    assert "spring_daily_until" not in json.loads(path.read_text())


@pytest.mark.parametrize("case", ["original", "closed", "collected", "blocked", "negated"])
def test_optional_mining_composes_in_the_formal_cli_and_progress(tmp_path, monkeypatch, capsys, case):
    plan = document()
    plan["start_date"] = spring(1)
    plan["goals"] += original_guide_plan().model_dump()["goals"][:10]
    plan["goals"] += [goal("harvest", SPRING_5_HARVEST_METRIC), goal("intro", INTRO_METRIC)]
    if case != "original":
        plan["source_text"] += "\n春六至春七继续执行当日农务，按日正常过夜结算，到春七停止。"
        plan["spring_daily_until"] = DAY7
    if case == "collected":
        plan["source_text"] += "\n最早八点出发，最多击打一次，二十一点前返大厅，留十点体力。"
        plan["optional_mining"].update(opens_at=800, return_by=2100, max_hits=1, stamina_reserve=10)
    if case == "blocked":
        plan["source_text"] += "\n春六必须另外核实一项未接入工作。"
        plan["goals"].append(goal("required", "unsupported_required_work", DAY6))
    if case == "negated":
        plan["source_text"] = plan["source_text"].replace(SOURCE_CLAUSE, "不要" + SOURCE_CLAUSE)
    path, preflight = compile_plan(tmp_path, monkeypatch, capsys, plan)
    assert any(stage["id"] == "optional_mining" for stage in preflight["stages"]) == (case != "negated")
    world, journal = tmp_path / "world.json", tmp_path / "run.sqlite"
    synthetic = "collected" if case == "collected" else "closed"
    monkeypatch.setattr(cli, "_mcp_parameters", lambda *_: StdioServerParameters(
        command=sys.executable, args=[str(FIXTURE), str(world), "0", "0", f"optional_{synthetic}"],
    ))
    run = ["run", "--backend", "fake", "--run-id", "optional-cli", "--journal", str(journal)]
    command = [*run, str(path)]
    disconnects = 0
    for _ in range(10):
        code = cli.main(command)
        output = json.loads(capsys.readouterr().out)
        if output["execution"].get("reason") != "disconnected":
            break
        disconnects += 1
        command = run
    else:
        pytest.fail("合成 MCP 未恢复")
    expected_day = {"original": DAY, "negated": DAY, "blocked": DAY6}.get(case, DAY7)
    expected_code = 3 if case in {"blocked", "negated"} else 0
    assert (code, output["execution"]["game_date"]) == (expected_code, expected_day), output["execution"]
    assert output["season_completion"] == "not_evaluated" and disconnects >= 2
    goals = {row["id"]: row for row in output["progress"]["goals"]}
    assert goals["harvest"]["status"] == goals["intro"]["status"] == "achieved"
    writes = json.loads(world.read_text())["writes"]
    assert sum(tool == "mine_transition" for tool, _ in writes) == (2 if case == "collected" else 0)
    assert sum(tool == "mine_node" for tool, _ in writes) == (1 if case == "collected" else 0)
    assert [day for tool, day in writes if tool == "farm_settle" and day in {DAY6, DAY7}] == (
        [] if expected_day == DAY else [DAY6] if expected_day == DAY6 else [DAY6, DAY7]
    )
    rows = SeasonLoop(None, journal, run_id="optional-cli").records()
    if case == "negated":
        assert goals[GOAL["id"]]["status"] == "unsupported" and "optional_mining" not in output["progress"]
    else:
        mine = output["progress"]["optional_mining"]
        assert mine["status"] == ("collected" if case == "collected" else "conditions_not_met")
        assert mine["evidence_mode"] == "synthetic"
        assert goals[GOAL["id"]]["evidence"] is None
        assert mine["collected"] == {"(O)378": 0, "(O)382": int(case == "collected")}
        if case == "original":
            assert "closure" not in mine
        else:
            assert mine["closure"]["settled_date"] == DAY6 and mine["closure"]["settlement_ref"]
        if case == "collected":
            assert mine["window"]["max_hits"] == mine["hits_confirmed"] == 1
            assert mine["window"]["return_by"] == 2100 and mine["window"]["stamina_reserve"] == 10
            assert disconnects >= 5
    assert cli.main(run) == expected_code
    assert json.loads(capsys.readouterr().out) == output and json.loads(world.read_text())["writes"] == writes
    export = tmp_path / "progress.jsonl"
    export.write_text("".join(json.dumps(row) + "\n" for row in rows))
    assert cli.main(["progress", str(path), "--records", str(export), "--run-id", "optional-cli",
                     "--save-id", rows[0]["save_id"], "--farmer-id", rows[0]["farmer_id"], "--game-date", expected_day]) == 0
    assert json.loads(capsys.readouterr().out) == output["progress"]
