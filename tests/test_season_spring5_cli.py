"""Run the original guide and an explicit contrast through a continuous stdio journal."""

import json
import shlex
import sys
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent.season import cli
from stardew_agent.season_loop import SeasonLoop

DAY1 = "Spring 1, Year 1"
DAY2 = "Spring 2, Year 1"
DAY5 = "Spring 5, Year 1"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("explicit", [False, True])
def test_cli_original_guide_from_spring1_to_spring5(tmp_path, monkeypatch, capsys, explicit):
    original = (FIXTURES / "spring5_original_guide.txt").read_text(encoding="utf-8")
    source = original
    if explicit:
        source = source.replace("并钓鱼赚钱", "并在春2去山湖钓到至少一条鱼，留在背包")
        source = source.replace("春4结束前采购并种下花椰菜、马铃薯和青豆，至少各一颗。",
                                "春2把背包花椰菜、马铃薯和青豆种子补到各一颗，预算300金，至少留200金，播种并浇湿新购种子。")
        source = source.replace("有条件时下矿收铜和煤", "春5完成矿井原版开场并进入首层；有条件时收铜和煤")
    goals = []

    def add(name, metric, value, date, operator="eq"):
        goals.append({"id": name, "deadline": date, "priority": len(goals) + 1, "prerequisites": [],
                      "alternatives": [], "success": [{"metric": metric, "value": value, "operator": operator}]})

    for name, metric, value in (
        ("gift", "parsnip_seeds_claimed", 15), ("plant", "parsnip_tiles_planted", 15),
        ("water", "parsnip_tiles_watered", 15), ("craft", "wood_chests_crafted", 1),
        ("place", "wood_chests_placed", 1), ("transfer", "chest_round_trips", 1),
    ):
        add(name, metric, value, DAY1)
    add("day_two", "spring_2_reached", True, DAY2)
    add("second_water", "spring_2_parsnip_tiles_watered", 1, DAY2, "gte")
    add("willy", "bamboo_pole_received", True, DAY2)
    add("harvest", "spring_5_original_parsnips_harvested", True, DAY5)
    add("center", "community_center_intro_completed", True, DAY5)
    add("copper_coal", "unsupported_mine_copper_and_coal", True, DAY5)
    add("festival", "unsupported_strawberry_seeds_purchased", True, "Spring 13, Year 1")
    add("summer", "unsupported_summer_reload", True, "Summer 1, Year 1")
    plan = {"start_date": DAY1, "end_date": "Summer 1, Year 1", "constraints": ["每种作物、鱼和采集物保留一份"],
            "goals": goals, "unrecognized": [], "shopping": None, "fishing": None}
    if explicit:
        add("stock", "shopping_targets_met", True, DAY2)
        add("purchased_crops", "purchased_spring_crops_planted_and_watered", True, DAY2)
        add("catch", "mountain_lake_fish_caught", 1, DAY2, "gte")
        add("mine", "mine_first_floor_entered", True, DAY5)
        plan.update(shopping={"targets": {"(O)473": 1, "(O)474": 1, "(O)475": 1}, "budget": 300,
                              "reserve_gold": 200, "goal_id": "stock"},
                    fishing={"goal_id": "catch", "outing_date": DAY2, "ship_surplus": False})
    else:
        plan["unrecognized"] = ["春种采购预算与留款数量未定", "钓鱼地点和鱼获数量未定"]
        add("stock", "unsupported_spring_seed_purchase", True, "Spring 4, Year 1")
        add("catch", "unsupported_fishing_income", True, None)

    client = tmp_path / "codex"
    client.write_text(
        '#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\nshift\ncat >> "$0.prompt"\n'
        f"printf '%s' {shlex.quote(json.dumps(plan, ensure_ascii=False))} > \"$1\"\n", encoding="utf-8",
    )
    client.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    guide = tmp_path / "guide.txt"
    guide.write_text(source, encoding="utf-8")
    assert cli.main(["plan", str(guide)]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["source_text"] == source
    assert document["unrecognized"] == plan["unrecognized"]
    assert bool(document.get("shopping")) == bool(document.get("fishing")) == explicit
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(document), encoding="utf-8")

    world = tmp_path / "world.json"
    journal = tmp_path / "run.sqlite"

    def parameters(backend, owner):
        assert backend == "fake" and owner is None
        return StdioServerParameters(command=sys.executable, args=[
            str(FIXTURES / "season_stdio.py"), str(world), "0", "0", "spring5",
        ])

    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    args = ["run", "--backend", "fake", "--run-id", "spring5", "--journal", str(journal)]
    command = [*args, str(plan_path)]
    disconnects = []
    for _ in range(6):
        code = cli.main(command)
        report = json.loads(capsys.readouterr().out)
        if report["execution"].get("reason") != "disconnected":
            break
        disconnects.append(report["execution"]["game_date"])
        command = args
    else:
        pytest.fail("did not reach a stable result")
    assert code == 0, report["execution"]
    assert disconnects.count(DAY5) == (2 if explicit else 1)
    assert report["execution"]["game_date"] == DAY5
    assert report["season_completion"] == "not_evaluated"
    statuses = {row["id"]: row["status"] for row in report["progress"]["goals"]}
    assert all(statuses[key] == "achieved" for key in ("gift", "plant", "water", "craft", "place", "transfer",
                                                      "day_two", "second_water", "willy", "harvest", "center"))
    assert statuses["summer"] == statuses["festival"] == statuses["copper_coal"] == "unsupported"
    state = json.loads(world.read_text())
    writes = state["writes"]
    assert len(state["claims"]) == 1
    assert writes.count(["farm_harvest", DAY5]) == 15
    assert writes.count(["event_choose", DAY2]) == 1
    assert writes.count(["special_open", DAY2]) == 1
    assert sorted(date for tool, date in writes if tool == "farm_sleep") == [
        DAY1, DAY2, "Spring 3, Year 1", "Spring 4, Year 1",
    ]
    if explicit:
        assert all(statuses[key] == "achieved" for key in ("stock", "purchased_crops", "catch", "mine"))
        assert writes.count(["fish_once", DAY2]) == 1
        assert writes.count(["farm_plant", DAY2]) == 3
        assert len(state["purchases"]) == 3 and state["wallet"] == 300
        assert state["receipt_queries"] == [state["purchases"][0]["operation_id"]]
        assert writes.count(["mine_transition", DAY5]) == 2  # Entry and exit, once each.
    else:
        assert statuses["stock"] == statuses["catch"] == "unsupported"
        assert not {"shop_buy", "fish_once", "mine_transition"} & {tool for tool, _ in writes}
    rows = SeasonLoop(None, journal, run_id="spring5").records()
    if explicit:
        opening = next(row for row in rows if row["status"] == "intent" and row["goal_id"] == "center"
                       and row["evidence"]["tool"] == "event_choose")
        first_mine = next(row for row in rows if row["status"] == "intent" and row["goal_id"] == "mine")
        assert opening["evidence"]["before"]["social"]["event_state"]["event_id"] == "611439"
        assert opening["evidence"]["before"]["game_time"] <= 1300
        assert rows.index(opening) < rows.index(first_mine)
        assert sum(row["status"] == "intent" and row["goal_id"] == "center"
                   and row["evidence"]["tool"] == "travel_to" for row in rows) == 2
    assert [row["game_date"] for row in rows if row["status"] == "completed"] == [DAY5]
    assert rows[0]["evidence"]["goals"] == document
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == report
    assert json.loads(world.read_text())["writes"] == writes
    assert (tmp_path / "codex.prompt").read_text(encoding="utf-8").count('输入 JSON：') == 1
