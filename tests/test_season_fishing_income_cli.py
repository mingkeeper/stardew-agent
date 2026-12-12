"""Exercise authorized income and read-only catch contrasts in the formal CLI."""

import asyncio
import json
import shlex
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from mcp import StdioServerParameters
from pydantic import ValidationError

from stardew_agent.season import cli
from stardew_agent.season.contracts import (
    FISH_INCOME_METRIC, FISH_INCOME_POSITIVE_METRIC, MOUNTAIN_FISH_METRIC, SPRING_5_HARVEST_METRIC, SeasonPlan,
)
from stardew_agent.season.fishing_income_progress import income_outing_settings
from stardew_agent.season.progress import summarize_progress
from stardew_agent.season_fishing_income import make_fishing_income_decider
from stardew_agent.season_loop import SeasonLoop

from test_season_preflight import goal, original_guide_plan, spring
from test_season_fishing_income import FISH, IncomeFarm
from test_season_fishing_cli import seed_original_crop

FIXTURE = Path(__file__).parent / "fixtures" / "season_fishing_cli_stdio.py"
BOOKING = {"goal_id": "income", "outing_date": spring(2), "location": "Mountain", "start_at": 900,
           "return_by": 2000, "finish_by": 2200, "return_reserve_minutes": 60, "max_casts": 3, "ship_surplus": True}
SOURCE = "第一年春二九时起在山湖钓鱼，最多三竿，预留60分钟返程，20时前返场，22时前结束。允许出货余鱼并正常过夜结算。"


def compile_plan(tmp_path, monkeypatch, capsys, plan):
    source = plan.pop("source_text")
    codex = tmp_path / "codex"
    codex.write_text('#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\nshift\ncat > "$0.prompt"\n'
                     f"printf '%s' {shlex.quote(json.dumps(plan, ensure_ascii=False))} > \"$1\"\n")
    codex.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    guide = tmp_path / "guide.txt"
    guide.write_text(source, encoding="utf-8")
    assert cli.main(["plan", str(guide)]) == 0
    compiled = json.loads(capsys.readouterr().out)
    assert compiled == {**plan, "source_text": source}
    prompt = (tmp_path / "codex.prompt").read_text()
    assert FISH_INCOME_POSITIVE_METRIC in prompt and FISH_INCOME_METRIC in prompt
    assert "明确允许出货余鱼" in prompt
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(compiled))
    assert cli.main(["preflight", str(path)]) == 0
    return path, json.loads(capsys.readouterr().out)


def test_original_income_intent_retains_every_goal_and_its_first_gap(tmp_path, monkeypatch, capsys):
    plan = original_guide_plan().model_dump()
    goals = {row["id"]: row for row in plan["goals"]}
    income = next(row for row in plan["goals"] if row["id"] == "catch_income")
    income["success"][0]["metric"] = FISH_INCOME_POSITIVE_METRIC
    income["deadline"] = None
    plan["fishing_income"] = [{"goal_id": "catch_income", "outing_date": spring(2)}]
    goals["stock"]["success"][0]["metric"] = "shopping_targets_met"
    goals["purchased_crops"]["success"][0]["metric"] = "purchased_spring_crops_planted"
    plan["shopping"] = {"goal_id": "stock", "targets": {"(O)473": 1, "(O)474": 1, "(O)475": 1},
                        "minimum_mode": "buy", "budget": None, "reserve_gold": None}
    plan["unrecognized"] = ["钓鱼赚钱尚缺明确的余鱼出货和过夜结算许可", "春末购种留款金额未定"]
    authorized = deepcopy(plan)
    authorized["source_text"] += "\n允许把本轮多余鱼出货并正常过夜结算。"
    authorized["fishing_income"][0]["ship_surplus"] = True
    authorized["unrecognized"].pop(0)
    _, preflight = compile_plan(tmp_path, monkeypatch, capsys, plan)
    assert len(preflight["goals"]) == 23
    assert preflight["first_gap"] == {"date": spring(2), "goal_ids": ["catch_income"], "past_deadline": False,
                                      "date_basis": "outing_date"}
    assert all(stage["id"] != "fishing_income" for stage in preflight["stages"])
    assert preflight["unrecognized"] == plan["unrecognized"]
    row = next(row for row in preflight["goals"] if row["id"] == "catch_income")
    assert row["status"] == "needs_input" and row["success"] == income["success"]
    assert row["deadline"] is None and row["outing_date"] == spring(2)
    assert row["inputs"] == [{"field": "fishing_income.ship_surplus", "source": "user_decision"}]
    assert "fishing_income.max_casts" in row["runtime_inputs"]
    contrast = tmp_path / "authorized"
    contrast.mkdir()
    _, planned = compile_plan(contrast, monkeypatch, capsys, authorized)
    resolved = next(row for row in planned["goals"] if row["id"] == "catch_income")
    assert resolved["status"] == "runtime_check" and resolved["inputs"] == []
    assert resolved["deadline"] is None and resolved["outing_date"] == spring(2)
    assert planned["first_gap"]["date"] == spring(5) and planned["first_gap"]["goal_ids"] == ["materials"]
    assert sum(row["status"] != "runtime_check" for row in planned["goals"]) == 8


@pytest.mark.parametrize("limit", ["deadline", "end_date"])
def test_same_day_deadline_is_preserved_and_needs_a_timing_decision(tmp_path, monkeypatch, capsys, limit):
    plan = {"source_text": "春二钓鱼并允许出货余鱼和过夜结算，但鱼款须在春二到账。",
            "start_date": spring(2), "end_date": spring(2),
            "goals": [goal("income", FISH_INCOME_POSITIVE_METRIC, spring(2))],
            "constraints": [], "unrecognized": ["次晨结算与春二到账期限冲突"],
            "fishing_income": [{"goal_id": "income", "outing_date": spring(2), "ship_surplus": True}]}
    if limit == "deadline":
        plan["end_date"] = spring(3)
    else:
        plan["goals"][0]["deadline"] = None
    _, report = compile_plan(tmp_path, monkeypatch, capsys, plan)
    row, = report["goals"]
    assert row["deadline"] == plan["goals"][0]["deadline"] and row["outing_date"] == spring(2)
    assert {item["field"] for item in row["inputs"]} == {"fishing_income.settlement_timing"}
    assert report["stages"] == []


def test_income_progress_requires_the_booked_terms_and_settlement_day(tmp_path):
    plan = SeasonPlan.model_validate({"source_text": SOURCE + "取得正鱼款。", "start_date": spring(2), "end_date": spring(3),
                                       "goals": [goal("income", FISH_INCOME_POSITIVE_METRIC, spring(3))],
                                       "constraints": [], "unrecognized": [], "fishing_income": [BOOKING]})
    farm = IncomeFarm([(FISH, 1, 0), (FISH, 1, 0), (FISH, 1, 0)])
    booking, = plan.fishing_income
    run_id = "income-proof"
    loop = SeasonLoop(farm.call, tmp_path / "proof.sqlite", run_id=run_id, observe_interval=0,
                      decide=make_fishing_income_decider(**income_outing_settings(booking, plan.goals[0], run_id)))
    assert asyncio.run(loop.run(plan))["status"] == "completed"
    rows = loop.records()
    scope = {key: rows[0][key] for key in ("run_id", "save_id", "farmer_id")}
    assert summarize_progress(plan, rows, game_date=spring(3), **scope)["fishing_income"][0]["fish_income"] == 110
    early = summarize_progress(plan, rows, game_date=spring(2), **scope)
    assert early["goals"][0]["status"] == "pending" and early["fishing_income"][0]["fish_income"] is None
    altered = deepcopy(rows)
    next(row for row in altered if row["metadata"].get("fishing_day"))["metadata"]["fishing_day"]["max_casts"] += 1
    invalid = summarize_progress(plan, altered, game_date=spring(3), **scope)
    assert invalid["goals"][0]["evidence"] is None and invalid["fishing_income"][0]["status"] == "unknown"


@pytest.mark.parametrize(("change", "reason"), [
    ({"game_time": 1800}, "fishing_income_window_insufficient"),
    ({"player": {"energy": 9}}, "fishing_income_window_insufficient"),
])
def test_derived_window_defers_before_any_action(tmp_path, change, reason):
    plan = SeasonPlan.model_validate({"source_text": "春二钓鱼，授权出货余鱼并过夜结算。",
                                       "start_date": spring(2), "end_date": spring(3),
                                       "goals": [goal("income", FISH_INCOME_POSITIVE_METRIC, None)],
                                       "constraints": [], "unrecognized": [],
                                       "fishing_income": [{"goal_id": "income", "outing_date": spring(2), "ship_surplus": True}]})
    farm = IncomeFarm([])
    for key, value in change.items():
        if key == "player":
            farm.state["player"].update(value)
        else:
            farm.state[key] = value
    loop = SeasonLoop(farm.call, tmp_path / "proof.sqlite", run_id="proof", observe_interval=0,
                      decide=make_fishing_income_decider(**income_outing_settings(plan.fishing_income[0], plan.goals[0], "proof")))
    assert asyncio.run(loop.run(plan))["reason"] == reason
    assert not farm.actions


@pytest.mark.parametrize(("case", "minimum", "status", "amount", "casts"), [
    ("recover", None, "achieved", 110, 2), ("paid", 220, "achieved", 220, 3),
    ("short", 221, "unmet", 220, 3), ("mixed", None, "unknown", None, 2),
    ("mixed_attributed", None, "achieved", 110, 2),
    ("no_items", None, "unknown", None, 2), ("keep", None, None, None, 1),
    ("farm_short", 221, "unmet", 220, 3), ("farm_unknown", None, "unknown", None, 2),
    ("daily_short", 221, "unmet", 220, 3),
    ("derived_recover", None, "achieved", 110, 2), ("derived_limit", None, "pending", None, 1),
])
def test_income_cli_uses_itemized_payment_and_preserves_old_catch_only(
    tmp_path, monkeypatch, capsys, case, minimum, status, amount, casts,
):
    planned_income = case != "keep"
    farm = case.startswith("farm") or case == "daily_short"
    check = (goal("income", FISH_INCOME_METRIC, spring(3), minimum, "gte") if minimum is not None
             else goal("income", FISH_INCOME_POSITIVE_METRIC, spring(3)))
    document = {"source_text": SOURCE + (f"鱼款至少到账{minimum}金。" if minimum else "取得正鱼款。"),
                "start_date": spring(2), "end_date": spring(3), "goals": [check], "constraints": [], "unrecognized": []}
    if planned_income:
        document["fishing_income"] = [BOOKING]
        if case.startswith("derived"):
            document["source_text"] = "第一年春二钓鱼赚钱，允许出货多余鱼并正常过夜结算。"
            check["deadline"] = None
            limits = {"max_casts": 1} if case == "derived_limit" else {}
            if limits:
                document["source_text"] += "最多抛一竿。"
            document["fishing_income"] = [{"goal_id": "income", "outing_date": spring(2), "ship_surplus": True, **limits}]
        if farm:
            document["source_text"] += "接续春一的播种记录，春五收获首批防风草。"
            document["goals"].append(goal("harvest", SPRING_5_HARVEST_METRIC, spring(5)))
            document["start_date"] = spring(1)
            document["end_date"] = spring(5)
        if case == "daily_short":
            document["source_text"] += "另授权春六照料春种。"
            document["spring_daily_until"] = document["end_date"] = spring(6)
    else:
        document["source_text"] = "第一年春二山湖捕一条鱼留背包，不授权出货。日后想用钓鱼赚钱。"
        document["goals"].insert(0, goal("catch", MOUNTAIN_FISH_METRIC, spring(2), 1, "gte"))
        document["unrecognized"].append("钓鱼赚钱未明确售鱼和行程界限")
        document["fishing"] = {"goal_id": "catch", "outing_date": spring(2), "ship_surplus": False}
    plan, preflight = compile_plan(tmp_path, monkeypatch, capsys, document)
    assert (preflight["first_gap"] is None) == planned_income
    world, journal = tmp_path / "world.json", tmp_path / "run.sqlite"
    fixture_case = {"farm_unknown": "income_no_items", "derived_recover": "income_recover"}.get(case, f"income_{case}")
    monkeypatch.setattr(cli, "_mcp_parameters", lambda *_: StdioServerParameters(
        command=sys.executable, args=[str(FIXTURE), str(world), "2", fixture_case],
    ))
    if farm:
        fresh_loop = SeasonLoop(None, journal, run_id="income-cli")
        seed_original_crop(fresh_loop, SeasonPlan.model_validate_json(plan.read_bytes()), 2, 2)
    run = ["run", "--backend", "fake", "--run-id", "income-cli", "--journal", str(journal)]
    command = [*run, str(plan)]
    disconnects = 0
    for _ in range(5):
        code = cli.main(command)
        result = json.loads(capsys.readouterr().out)
        if result["execution"].get("reason") != "disconnected":
            break
        disconnects += 1
        command = run
    else:
        pytest.fail("合成 stdio 未恢复")

    snapshot = json.loads(world.read_text())
    writes = snapshot["writes"]
    tools = [tool for _, tool, _ in writes]
    assert tools.count("fish_once") == casts
    assert result["season_completion"] == "not_evaluated"
    if not planned_income:
        assert code == 0 and "fishing_income" not in result["progress"]
        assert not {"farm_ship", "farm_sleep", "farm_settle"} & set(tools)
        assert result["progress"]["fishing"]["verified_catches"] == 1
        return

    assert disconnects == (2 if case in {"recover", "derived_recover"} else 0)
    income, = result["progress"]["fishing_income"]
    assert income["status"] == status and income["fish_income"] == amount, result
    if case in {"mixed", "mixed_attributed"}:
        assert snapshot["state"]["wallet"] == 720
    assert income["attempted_casts"] == income["verified_catches"] == casts
    if case.startswith("derived"):
        assert income["derived_window"]["max_casts"] == casts
        assert income["derived_window"]["observation_ref"] and income["derived_window"]["first_exit"]["map_id"] == "Backwoods"
    if case == "derived_limit":
        assert code == 3 and not {"farm_ship", "farm_sleep", "farm_settle"} & set(tools)
        return
    assert income["settlement_date"] == spring(3)
    assert tools.count("farm_ship") == tools.count("farm_settle") == 1
    assert tools.count("farm_sleep") == (3 if farm else 1)
    assert code == (0 if status == "achieved" else 3)
    income_goal = next(row for row in result["progress"]["goals"] if row["id"] == "income")
    assert (income_goal["status"] == "achieved") == (status == "achieved")
    if farm:
        assert result["execution"]["game_date"] == spring(5) and "farm_harvest" in tools
        assert income_goal["status"] == "overdue"
        assert next(row for row in result["progress"]["goals"] if row["id"] == "harvest")["status"] == "achieved"
    if case == "daily_short":
        assert result["execution"]["reason"] == "spring_daily_work_pending"
    elif status != "achieved":
        reason = "fishing_income_target_unmet" if status == "unmet" else "fishing_income_unverified"
        assert result["execution"]["reason"] == reason
    assert cli.main(run) == code
    replay = json.loads(capsys.readouterr().out)
    assert replay["progress"] == result["progress"]
    assert json.loads(world.read_text())["writes"] == writes

    rows = SeasonLoop(None, journal, run_id="income-cli").records()
    first = rows[0]
    export = tmp_path / "progress.jsonl"
    export.write_text("".join(json.dumps(row) + "\n" for row in rows))
    query = ["progress", str(plan), "--records", str(export), "--run-id", "income-cli",
             "--save-id", first["save_id"], "--farmer-id", first["farmer_id"]]
    assert cli.main([*query, "--game-date", result["execution"]["game_date"]]) == 0
    assert json.loads(capsys.readouterr().out) == result["progress"]
    assert cli.main([*query, "--game-date", spring(2)]) == 0
    earlier = json.loads(capsys.readouterr().out)
    assert earlier["fishing_income"][0]["fish_income"] is None


@pytest.mark.parametrize("invalid", [
    {"booking": {"max_casts": 0}}, {"booking": {"start_at": 970}},
])
def test_income_booking_rejects_invalid_explicit_limits(invalid):
    with pytest.raises(ValidationError):
        SeasonPlan.model_validate({"source_text": SOURCE, "start_date": spring(2), "end_date": invalid.get("end_date", spring(3)),
                                   "goals": [goal("income", FISH_INCOME_POSITIVE_METRIC, invalid.get("deadline", spring(3)))],
                                   "constraints": [], "unrecognized": [],
                                   "fishing_income": [{**BOOKING, **invalid.get("booking", {})}]})
