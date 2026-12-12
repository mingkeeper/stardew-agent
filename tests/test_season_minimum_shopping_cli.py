"""Exercise exact minimum spring seed authorization through the formal MCP host."""

import json
import shlex
import sys
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent.season import cli
from stardew_agent.season.contracts import PURCHASED_CROPS_METRIC, PURCHASED_PLANTING_METRIC
from stardew_agent.season_loop import SeasonLoop

FIXTURES = Path(__file__).parent / "fixtures"
DAY1 = "Spring 1, Year 1"
DAY2 = "Spring 2, Year 1"
TARGETS = {"(O)473": 1, "(O)474": 1, "(O)475": 1}


@pytest.mark.parametrize(("case", "reason"), [
    ("original", None), ("water", None), ("old_buy", None), ("old_stock", None),
    ("funds", "purchase_minimum_funds_insufficient"), ("reserve", "purchase_minimum_funds_insufficient"),
    ("quote", "purchase_minimum_quote_or_stock_unverified"), ("receipt", "effect_unverified"),
    ("price", "purchase_minimum_price_changed"), ("budget", "purchase_minimum_funds_insufficient"),
    ("expired", "purchase_deadline_passed"),
])
def test_minimum_spring_seed_cli(tmp_path, monkeypatch, capsys, case, reason):
    source = (FIXTURES / "spring5_original_guide.txt").read_text(encoding="utf-8")
    if case == "water":
        source += "\n在播种当天明确浇湿三种新购春种。"
    if case == "old_stock":
        source = ("春一领种并播浇15颗防风草，正常睡到春二。春二浇一格防风草并领威利竹竿，"
                  "买种直到青豆、花椰菜和马铃薯种子在背包各至少一颗。")
    if case == "reserve":
        source += "\n春季这轮买种至少留350金。"
    if case == "budget":
        source += "\n春季这轮买种最多花199金。"
    if case == "expired":
        source = source.replace("春4结束前采购", "春1结束前采购")

    def goal(name, metric, deadline, value=True):
        return {"id": name, "success": [{"metric": metric, "operator": "eq", "value": value}],
                "deadline": deadline, "priority": 1, "prerequisites": [], "alternatives": []}

    deadline = "Spring 1, Year 1" if case == "expired" else "Spring 4, Year 1"
    payload = {"goals": [goal("minimum", "shopping_targets_met", deadline)], "start_date": None, "end_date": None,
               "constraints": [], "unrecognized": ["春28预留下一季购种金的金额未定"] if case != "old_stock" else [],
               "shopping": {"targets": TARGETS, "budget": 199 if case == "budget" else None,
                            "reserve_gold": 350 if case == "reserve" else None,
                            "goal_id": "minimum", "minimum_mode": "stock" if case == "old_stock" else "buy"}}
    payload["goals"].extend([
        goal("gift", "parsnip_seeds_claimed", DAY1, 15),
        goal("parsnips", "parsnip_tiles_planted", DAY1, 15),
        goal("water_parsnips", "parsnip_tiles_watered", DAY1, 15),
        goal("day_two", "spring_2_reached", DAY2),
        goal("next_water", "spring_2_parsnip_tiles_watered", DAY2, 1),
        goal("willy", "bamboo_pole_received", DAY2),
    ])
    if case != "old_stock":
        metric = PURCHASED_CROPS_METRIC if case == "water" else PURCHASED_PLANTING_METRIC
        payload["goals"].append(goal("plant", metric, deadline))
    if case == "original":
        payload["goals"].append(goal("harvest", "spring_5_original_parsnips_harvested", "Spring 5, Year 1"))

    model = tmp_path / "codex"
    model.write_text('#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\nshift\ncat > "$0.prompt"\n'
                     f"printf '%s' {shlex.quote(json.dumps(payload, ensure_ascii=False))} > \"$1\"\n")
    model.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    guide = tmp_path / "guide.txt"
    guide.write_text(source)
    assert cli.main(["plan", str(guide)]) == 0
    compiled = json.loads(capsys.readouterr().out)
    assert compiled["source_text"] == source and compiled["shopping"] == payload["shopping"]
    plan, world, journal = (tmp_path / filename for filename in ("plan.json", "world.json", "run.sqlite"))
    plan.write_text(json.dumps(compiled))

    def parameters(_backend, _owner):
        return StdioServerParameters(command=sys.executable, args=[
            str(FIXTURES / "season_stdio.py"), str(world), str(int(case in {"old_buy", "old_stock"})), "0", f"minimum_{case}",
        ])

    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    command = ["run", "--backend", "fake", "--journal", str(journal), "--run-id", "minimum"]
    args = [*command, str(plan)]
    for _ in range(6):
        code = cli.main(args)
        report = json.loads(capsys.readouterr().out)
        if report["execution"].get("reason") != "disconnected":
            break
        args = command
    else:
        pytest.fail("合成 stdio 未恢复")

    state = json.loads(world.read_text())
    records = SeasonLoop(None, journal, run_id="minimum").records()
    assert code == (3 if reason else 0), report["execution"]
    assert report["execution"].get("reason") == reason
    assert report["progress"]["shopping"]["status"] == (
        "overdue" if case == "expired" else "pending" if reason else "achieved"
    )
    receipts = state["purchases"]
    if reason:
        assert len(receipts) == int(case in {"receipt", "price"}) and not any(
            row["goal_id"] == "plant" and row["status"] == "intent" for row in records
        )
        return
    assert len(receipts) == (2 if case == "old_stock" else 3)
    assert state["receipt_queries"] == [receipts[0]["operation_id"]]
    assert len({row["operation_id"] for row in receipts}) == len(receipts)
    assert all(row["quantity"] == 1 for row in receipts)
    assert state["wallet"] == (360 if case == "old_stock" else 300)
    purchase_rounds = [row["metadata"]["purchase_round"] for row in records
                       if row["status"] == "intent" and row["evidence"]["tool"] == "shop_buy"]
    assert all(terms == purchase_rounds[0] and terms["budget"] == 500 - state["wallet"] for terms in purchase_rounds)
    assert state["pack"]["(O)475"] == int(case in {"old_buy", "old_stock"})
    if case != "old_stock":
        plant = next(row for row in report["progress"]["goals"] if row["id"] == "plant")
        assert plant["status"] == "achieved"
        actions = [row["evidence"]["tool"] for row in records if row["goal_id"] == "plant" and row["status"] == "intent"]
        assert actions.count("farm_plant") == 3 and actions.count("farm_water") == (3 if case == "water" else 0)
        if case == "original":
            assert not any(row["status"] == "intent" and row["game_date"] != DAY2
                           and row["evidence"]["tool"] == "farm_water"
                           and row["evidence"]["arguments"]["target"] in [
                               {key: plot[key] for key in ("map_id", "x", "y")}
                               for plot in plant["evidence"]["evidence"]["plots"]
                           ] for row in records)

    export = tmp_path / "journal.jsonl"
    export.write_text("".join(json.dumps(row) + "\n" for row in records))
    assert cli.main(["progress", str(plan), "--records", str(export), "--run-id", "minimum", "--save-id",
                     "fixture-save", "--farmer-id", "fixture-farmer", "--game-date", report["execution"]["game_date"]]) == 0
    assert json.loads(capsys.readouterr().out) == report["progress"]
    assert cli.main(command) == 0
    assert json.loads(capsys.readouterr().out)["progress"] == report["progress"]
    assert json.loads(world.read_text())["purchases"] == receipts
