"""Preflight the original strategy and authorized contrasts through the formal CLI."""

import json
import shlex
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent.season import cli
from stardew_agent.season.contracts import (
    FISH_INCOME_POSITIVE_METRIC, MOUNTAIN_FISH_METRIC, PURCHASED_CROPS_METRIC, PURCHASED_PLANTING_METRIC,
)
from stardew_agent.season_loop import SeasonLoop

from test_season_preflight import original_guide_plan, spring

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("mode", ["original", "current_original", "classic", "buy", "stock"])
def test_preflight_before_formal_cli_writes(tmp_path, monkeypatch, capsys, mode):
    original = original_guide_plan().model_dump()
    source = original.pop("source_text")
    explicit = mode in {"classic", "buy", "stock"}
    current_original = mode == "current_original"
    if explicit:
        source = source.replace("钓鱼赚钱", "春二去山湖至少钓一条鱼并留在背包")
        source += "\n在播种当天明确浇湿三种新购春种。"
        if mode in {"classic", "stock"}:
            source = source.replace("采购并种下花椰菜、马铃薯和青豆，至少各一颗",
                                    "通过采购把花椰菜、马铃薯和青豆种子库存补至各一颗并种下新购种子")
        if mode == "classic":
            source += "\n这轮购种预算300金，至少保留200金。"
        goals = {goal["id"]: goal for goal in original["goals"]}
        goals["catch_income"]["success"] = [{"metric": MOUNTAIN_FISH_METRIC, "operator": "gte", "value": 1}]
        goals["stock"]["success"][0]["metric"] = "shopping_targets_met"
        goals["purchased_crops"]["success"][0]["metric"] = PURCHASED_CROPS_METRIC
        original["unrecognized"] = ["条件铜煤的采矿边界未定", "春末留款金额未定"]
        original["fishing"] = {"goal_id": "catch_income", "outing_date": spring(2), "ship_surplus": False}
        original["shopping"] = {
            "goal_id": "stock", "targets": {"(O)473": 1, "(O)474": 1, "(O)475": 1},
            "budget": 300 if mode == "classic" else None, "reserve_gold": 200 if mode == "classic" else None,
        }
        if mode != "classic":
            original["shopping"]["minimum_mode"] = mode
    elif current_original:
        goals = {goal["id"]: goal for goal in original["goals"]}
        goals["catch_income"].update(deadline=None, success=[{
            "metric": FISH_INCOME_POSITIVE_METRIC, "operator": "eq", "value": True,
        }])
        goals["stock"]["success"][0]["metric"] = "shopping_targets_met"
        goals["purchased_crops"]["success"][0]["metric"] = PURCHASED_PLANTING_METRIC
        original["fishing_income"] = [{"goal_id": "catch_income", "outing_date": spring(2)}]
        original["shopping"] = {"goal_id": "stock", "targets": {"(O)473": 1, "(O)474": 1, "(O)475": 1},
                                "budget": None, "reserve_gold": None, "minimum_mode": "buy"}
        original["unrecognized"].remove("春种预算和最低留款未定")

    model = tmp_path / "codex"
    model.write_text('#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\nshift\ncat > "$0.prompt"\n'
                     f"printf '%s' {shlex.quote(json.dumps(original, ensure_ascii=False))} > \"$1\"\n")
    model.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    guide = tmp_path / "strategy.txt"
    guide.write_text(source, encoding="utf-8")
    assert cli.main(["plan", str(guide)]) == 0
    compiled = json.loads(capsys.readouterr().out)
    assert compiled == {**original, "source_text": source}
    plan_path, journal, world = (tmp_path / filename for filename in ("plan.json", "run.sqlite", "world.json"))
    plan_path.write_text(json.dumps(compiled))

    def no_mcp(*_):
        pytest.fail("单独预检不应连接 MCP")

    monkeypatch.setattr(cli, "_mcp_parameters", no_mcp)
    assert cli.main(["preflight", str(plan_path), "--game-date", spring(3)]) == 0
    preflight = json.loads(capsys.readouterr().out)
    expected_gap = {
        "date": spring(5 if explicit else 2), "goal_ids": ["materials" if explicit else "catch_income"],
        "past_deadline": mode == "original",
    }
    if current_original:
        expected_gap["date_basis"] = "outing_date"
    assert preflight["first_gap"] == expected_gap
    assert preflight["unrecognized"] == original["unrecognized"] and preflight["constraints"] == original["constraints"]
    assert len(preflight["goals"]) == len(compiled["goals"]) == 23
    for declared, diagnostic in zip(compiled["goals"], preflight["goals"], strict=True):
        assert {key: diagnostic[key] for key in declared} == declared
    assert not journal.exists() and not world.exists()
    by_id = {goal["id"]: goal for goal in preflight["goals"]}
    assert by_id["materials"]["status"] == "unsupported"
    if explicit:
        stages = {stage["id"]: stage for stage in preflight["stages"]}
        assert by_id["stock"]["status"] == "runtime_check" and by_id["stock"]["inputs"] == []
        assert stages["shopping"].get("minimum_mode") == (None if mode == "classic" else mode)
        assert "purchased_crops" in stages["spring_farm"]["goal_ids"]
        assert "settlement_evidence" not in stages["fishing"]["runtime_reads"]
    elif current_original:
        assert by_id["stock"]["status"] == "runtime_check"
        assert by_id["catch_income"]["inputs"] == [{"field": "fishing_income.ship_surplus", "source": "user_decision"}]
    else:
        assert by_id["catch_income"]["status"] == by_id["stock"]["status"] == "unsupported"
        current = deepcopy(compiled)
        goals = {goal["id"]: goal for goal in current["goals"]}
        goals["stock"]["success"][0]["metric"] = "shopping_targets_met"
        goals["purchased_crops"]["success"][0]["metric"] = PURCHASED_PLANTING_METRIC
        current["shopping"] = {"goal_id": "stock", "targets": {"(O)473": 1, "(O)474": 1, "(O)475": 1},
                               "budget": None, "reserve_gold": None, "minimum_mode": "buy"}
        current["unrecognized"].remove("春种预算和最低留款未定")
        current_plan = tmp_path / "current-plan.json"
        current_plan.write_text(json.dumps(current))
        assert cli.main(["preflight", str(current_plan), "--game-date", spring(3)]) == 0
        updated = json.loads(capsys.readouterr().out)
        assert updated["first_gap"] == expected_gap and len(updated["goals"]) == 23
        assert {row["id"] for row in updated["goals"] if row["status"] != "runtime_check"} == {
            row["id"] for row in preflight["goals"] if row["status"] != "runtime_check"
        } - {"stock", "purchased_crops"}
        assert not journal.exists() and not world.exists()

    before_write = []

    class InspectingLoop(SeasonLoop):
        def __init__(self, *args, **kwargs):
            if not journal.exists():
                captured = capsys.readouterr()
                assert not captured.out and not world.exists()
                before_write.append(json.loads(captured.err)["preflight"])
            super().__init__(*args, **kwargs)

    def parameters(backend, owner):
        assert backend == "fake" and owner is None and before_write
        return StdioServerParameters(command=sys.executable, args=[
            str(FIXTURES / "season_stdio.py"), str(world), "0", "0", "minimum_original" if current_original else "spring_daily",
        ])

    monkeypatch.setattr(cli, "SeasonLoop", InspectingLoop)
    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    run = ["run", "--backend", "fake", "--journal", str(journal), "--run-id", "preflight"]
    command = [*run, str(plan_path)]
    for _ in range(8):
        code = cli.main(command)
        captured = capsys.readouterr()
        result = json.loads(captured.out)
        assert not captured.err
        if result["execution"].get("reason") != "disconnected":
            break
        command = run
    else:
        pytest.fail("合成 stdio 日志未恢复")
    assert before_write == [{**preflight, "game_date": None,
                             "first_gap": {**expected_gap, "past_deadline": False}}]
    assert code == 0 and result["execution"]["status"] == "completed", result["execution"]
    assert result["execution"]["scope"] == "community_center"
    assert result["season_completion"] == "not_evaluated"
    unsupported = {row["id"] for row in result["progress"]["goals"] if row["status"] == "unsupported"}
    assert len(unsupported) == (8 if explicit else 9 if current_original else 11)
    assert {"materials", "reserve", "rounds"} <= unsupported
    assert result["progress"]["unrecognized"] == original["unrecognized"]
    writes = json.loads(world.read_text())["writes"]
    assert sum(tool == "shop_buy" for tool, _ in writes) == (3 if explicit or current_original else 0)
    assert sum(tool == "fish_once" for tool, _ in writes) == int(explicit)
    rows = SeasonLoop(None, journal, run_id="preflight").records()
    if current_original:
        assert not any(tool == "farm_ship" for tool, _ in writes)
        assert not any(row["metadata"].get("fishing_day") for row in rows)
    assert rows[0]["evidence"]["goals"] == compiled
    assert cli.main(run) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == result and not captured.err
    assert json.loads(world.read_text())["writes"] == writes
    assert SeasonLoop(None, journal, run_id="preflight").records()[:len(rows)] == rows
