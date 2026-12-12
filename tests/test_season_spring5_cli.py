"""Run the original guide and an explicit contrast through a continuous stdio journal."""

import json
import shlex
import sys
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent.season import cli
from stardew_agent.season.contracts import (
    SPRING_13, SPRING_13_STRAWBERRY_METRIC, SPRING_28, STRAWBERRY_QUANTITY_METRIC, STRAWBERRY_ROUNDS_METRIC,
    SUMMER_1, SUMMER_1_RELOAD_METRIC,
)
from stardew_agent.season.spring13_host import SPRING13_PREPARED, spring13_farm_handoff, spring13_round_id
from stardew_agent.season.wood_progress import WOOD_METRIC
from stardew_agent.season_loop import SeasonLoop

DAY1 = "Spring 1, Year 1"
DAY2 = "Spring 2, Year 1"
DAY5 = "Spring 5, Year 1"
DAY6 = "Spring 6, Year 1"
DAY12 = "Spring 12, Year 1"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("scenario", ["original", "booked", "purchases_opening", "purchases_mine",
                                     "daily", "daily_blocked", "daily_wood_short",
                                     "festival", "festival_missing", "festival_wrong_return", "festival_blocked",
                                     "festival_late", "festival_late_short", "festival_late_early", "festival_late_unspecified",
                                     "festival_late_summer", "festival_late_summer_missing", "festival_late_summer_short"])
def test_cli_original_guide_from_spring1_to_spring5(tmp_path, monkeypatch, capsys, scenario):
    explicit = scenario != "original"
    fishing = scenario == "booked"
    festival = scenario.startswith("festival")
    summer = scenario.startswith("festival_late_summer")
    late = summer or scenario in {"festival_late", "festival_late_short", "festival_late_early"}
    late_short = scenario.endswith("late_short") or scenario == "festival_late_summer_short"
    crossed = summer and not late_short
    late_early = scenario == "festival_late_early"
    late_date = "Spring 22, Year 1" if late_early else SPRING_28
    daily = scenario.startswith("daily") or festival
    blocked = scenario in {"daily_blocked", "daily_wood_short", "festival_blocked"}
    missing = scenario == "festival_missing"
    wrong_return = scenario == "festival_wrong_return"
    festival_failed = missing or wrong_return
    unsupported_copper = not daily or scenario in {"daily_blocked", "festival_blocked"}
    mine = daily or scenario in {"booked", "purchases_mine"}
    center = scenario != "purchases_mine"
    original = (FIXTURES / "spring5_original_guide.txt").read_text(encoding="utf-8")
    source = original
    if explicit:
        source = source.replace("并钓鱼赚钱", "并在春2去山湖钓到至少一条鱼，留在背包" if fishing else "")
        source = source.replace("春4结束前采购并种下花椰菜、马铃薯和青豆，至少各一颗。",
                                "春2把背包花椰菜、马铃薯和青豆种子补到各一颗，预算300金，至少留200金，播种并浇湿新购种子。")
        source = (source.replace("有条件时下矿收铜和煤", "春5完成矿井原版开场并进入首层；有条件时收铜和煤")
                  if mine else source.replace("；有条件时下矿收铜和煤", ""))
    if not center:
        source = source.replace("，自然触发社区中心剧情", "")
    if daily:
        if not unsupported_copper:
            source = source.replace("；有条件时收铜和煤", "")
        if scenario == "daily_wood_short":
            source += "\n春一至少实收 53 木材。"
        source += "\n春五事项核实后，春六至春十二每天照料这批新购春种，收下成熟作物。"
    if festival:
        source += "\n春十三彩蛋节预算200金，留款100金，在当晚能播浇范围内购草莓种，返场全部播浇。"
    if late:
        source += f"\n春十四开始逐日照料这批草莓，至{late_date}停止，原格收{'一' if late_early else '两'}轮。"
        source += f"实际入包至少{8 if late_short else 6}个。"
        if scenario == "festival_late" or summer and not late_short:
            source += "春二十八盘点现金和库存，夏种至少留150金。"
    if summer:
        source += "\n完成春二十八当日事项后正常睡到第一年夏一，我手动重载后只读核验同档同农夫的新会话。"
    if scenario == "festival_late_unspecified":
        source += "\n晚春想收两轮草莓，但晚春照料排期未定。"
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
    if center:
        add("center", "community_center_intro_completed", True, DAY5)
    if daily:
        add("wood", WOOD_METRIC, 53 if scenario == "daily_wood_short" else 50, DAY1, "gte")
    if unsupported_copper:
        add("copper_coal", "unsupported_mine_copper_and_coal", True, DAY12 if festival else DAY5)
    add("festival", SPRING_13_STRAWBERRY_METRIC if festival else "unsupported_strawberry_seeds_purchased", True, SPRING_13)
    add("summer", SUMMER_1_RELOAD_METRIC if summer else "unsupported_summer_reload", True, SUMMER_1)
    plan = {"start_date": DAY1, "end_date": "Summer 1, Year 1", "constraints": ["每种作物、鱼和采集物保留一份"],
            "goals": goals, "unrecognized": [], "shopping": None, "fishing": None}
    if daily:
        plan["spring_daily_until"] = DAY12
    if festival:
        plan["spring13_festival"] = {"goal_id": "festival", "budget": 200, "reserve_gold": 100}
    if late:
        plan["late_spring_until"] = late_date
        add("rounds", STRAWBERRY_ROUNDS_METRIC, 1 if late_early else 2, late_date, "gte")
        add("berries", STRAWBERRY_QUANTITY_METRIC, 8 if late_short else 6, late_date, "gte")
        if scenario == "festival_late" or summer and not late_short:
            plan["summer_seed_reserve_gold"] = 150
    if summer:
        plan["summer1_reload_goal_id"] = "summer"
    if scenario == "festival_late_unspecified":
        plan["unrecognized"] = ["晚春照料排期未定"]
    if explicit:
        add("stock", "shopping_targets_met", True, DAY2)
        add("purchased_crops", "purchased_spring_crops_planted_and_watered", True, DAY2)
        plan["shopping"] = {"targets": {"(O)473": 1, "(O)474": 1, "(O)475": 1}, "budget": 300,
                            "reserve_gold": 200, "goal_id": "stock"}
        if fishing:
            add("catch", "mountain_lake_fish_caught", 1, DAY2, "gte")
            plan["fishing"] = {"goal_id": "catch", "outing_date": DAY2, "ship_surplus": False}
        if mine:
            add("mine", "mine_first_floor_entered", True, DAY5)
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
    assert bool(document.get("shopping")) == explicit and bool(document.get("fishing")) == fishing
    assert document.get("spring_daily_until") == (DAY12 if daily else None)
    assert document.get("spring13_festival") == plan.get("spring13_festival")
    assert document.get("late_spring_until") == (late_date if late else None)
    assert document.get("summer1_reload_goal_id") == ("summer" if summer else None)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(document), encoding="utf-8")
    if summer:
        invalid_path = tmp_path / "outside-plan.json"
        for invalid in ({"end_date": SPRING_28}, {"late_spring_until": "Spring 22, Year 1"}):
            invalid_path.write_text(json.dumps({**document, **invalid}), encoding="utf-8")
            assert cli.main(["progress", str(invalid_path)]) == 2
            assert capsys.readouterr().err

    world = tmp_path / "world.json"
    journal = tmp_path / "run.sqlite"

    def parameters(backend, owner):
        assert backend == "fake" and owner is None
        return StdioServerParameters(command=sys.executable, args=[
            str(FIXTURES / "season_stdio.py"), str(world), "0", "0",
            scenario.replace("festival", "spring13", 1) if festival else "spring_daily" if daily else "spring5",
        ])

    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    args = ["run", "--backend", "fake", "--run-id", "spring5", "--journal", str(journal)]
    command = [*args, str(plan_path)]
    disconnects = []
    for _ in range(12):
        code = cli.main(command)
        report = json.loads(capsys.readouterr().out)
        if report["execution"].get("reason") != "disconnected":
            break
        if late and report["execution"]["game_date"] == "Spring 22, Year 1":
            assert report["progress"]["late_spring"]["quantity"] == 0
        disconnects.append(report["execution"]["game_date"])
        command = args
    else:
        pytest.fail(f"did not reach a stable result: {disconnects}, {report['execution']}")
    assert code == (3 if blocked or festival_failed or late_short or crossed else 0), report["execution"]
    if blocked or late_short:
        assert report["execution"]["reason"] == "spring_daily_work_pending"
    assert disconnects.count(DAY5) == int(center) + int(mine)
    completed_daily = daily and not blocked
    reached_daily_end = completed_daily or scenario == "festival_blocked"
    last_day = SUMMER_1 if crossed else late_date if late else SPRING_13 if festival and not blocked else DAY12 if reached_daily_end else DAY5
    assert report["execution"]["game_date"] == last_day
    assert report["season_completion"] == "not_evaluated"
    statuses = {row["id"]: row["status"] for row in report["progress"]["goals"]}
    assert all(statuses[key] == "achieved" for key in ("gift", "plant", "water", "craft", "place", "transfer",
                                                      "day_two", "second_water", "willy", "harvest"))
    if center:
        assert statuses["center"] == "achieved"
    assert statuses["summer"] == ("pending" if summer else "unsupported")
    assert statuses["festival"] == ("pending" if festival_failed or festival and blocked else "achieved" if festival else "unsupported")
    if unsupported_copper:
        assert statuses["copper_coal"] == "unsupported"
    if daily:
        assert report["progress"]["wood_gathering"]["verified_quantity"] == 52
        assert statuses["wood"] == ("overdue" if scenario == "daily_wood_short" else "achieved")
    state = json.loads(world.read_text())
    writes = state["writes"]
    assert len(state["claims"]) == 1
    assert writes.count(["farm_harvest", DAY5]) == 15
    assert writes.count(["event_choose", DAY2]) == 1
    assert writes.count(["special_open", DAY2]) == 1
    assert [date for tool, date in writes if tool == "farm_sleep"] == [
        f"Spring {day}, Year 1" for day in range(1, 29 if crossed else int(last_day.split()[1].rstrip(",")))
    ]
    if explicit:
        assert statuses["stock"] == statuses["purchased_crops"] == "achieved"
        if fishing:
            assert statuses["catch"] == "achieved"
        if mine:
            assert statuses["mine"] == "achieved"
        assert writes.count(["fish_once", DAY2]) == int(fishing)
        assert writes.count(["farm_plant", DAY2]) == 3
        assert len(state["purchases"]) == 3 and state["wallet"] == (100 if festival and not blocked else 300)
        assert state["receipt_queries"] == [state["purchases"][0]["operation_id"]]
        assert writes.count(["mine_transition", DAY5]) == (1 + int(center) if mine else 0)
    else:
        assert statuses["stock"] == statuses["catch"] == "unsupported"
        assert not {"shop_buy", "fish_once", "mine_transition"} & {tool for tool, _ in writes}
    rows = SeasonLoop(None, journal, run_id="spring5").records()
    if explicit:
        purchased = [row["evidence"]["arguments"]["target"] for row in rows
                     if row["status"] == "intent" and row["goal_id"] == "purchased_crops"
                     and row["evidence"]["tool"] == "farm_plant"]
        assert len(purchased) == 3
        spring5_water = [row for row in rows if row["status"] == "intent" and row["game_date"] == DAY5
                         and row["evidence"]["tool"] == "farm_water"]
        assert [row["evidence"]["arguments"]["target"] for row in spring5_water] == purchased
        harvests = [row for row in rows if row["status"] == "intent" and row["game_date"] == DAY5
                    and row["evidence"]["tool"] == "farm_harvest"]
        last_harvest = harvests[-1]
        # Both wrappers can leave the farm as soon as this harvest is verified.
        assert all(rows.index(harvests[-2]) < rows.index(water) < rows.index(last_harvest) for water in spring5_water)
        for water in spring5_water:
            done, = [row for row in rows if row["operation_id"] == water["operation_id"] and row["status"] == "observed"]
            assert done["evidence"]["verified_by"] == "observation"
            assert rows.index(done) < rows.index(last_harvest)
        if center:
            opening = next(row for row in rows if row["status"] == "intent" and row["goal_id"] == "center"
                           and row["evidence"]["tool"] == "event_choose")
            assert opening["evidence"]["before"]["social"]["event_state"]["event_id"] == "611439"
            assert 800 <= opening["evidence"]["before"]["game_time"] <= 1300
            assert rows.index(last_harvest) < rows.index(opening)
            assert sum(row["status"] == "intent" and row["goal_id"] == "center"
                       and row["evidence"]["tool"] == "travel_to" for row in rows) == 2
        if mine:
            first_mine = next(row for row in rows if row["status"] == "intent" and row["goal_id"] == "mine")
            assert rows.index(opening if center else last_harvest) < rows.index(first_mine)
    if completed_daily:
        assert disconnects.count(DAY6) == 1
        assert report["progress"]["spring_daily"] == {"through": DAY12, "status": "completed", "harvests": [
            {"game_date": DAY6, "items": {"(O)188": 1}},
            {"game_date": "Spring 8, Year 1", "items": {"(O)192": 1}},
            {"game_date": "Spring 9, Year 1", "items": {"(O)188": 1}},
            {"game_date": DAY12, "items": {"(O)188": 1, "(O)190": 1}},
        ]}
        day6 = [row for row in rows if row["status"] == "intent" and row["game_date"] == DAY6]
        assert [row["evidence"]["tool"] for row in day6[:3]] == ["farm_settle", "travel_to", "farm_harvest"]
        assert day6[1]["evidence"]["before"]["map_id"] == "FarmHouse"
        assert day6[1]["evidence"]["arguments"]["target"]["map_id"] == "Farm"
        export = tmp_path / "progress.jsonl"
        export.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        assert cli.main(["progress", str(plan_path), "--records", str(export), "--run-id", "spring5",
                         "--save-id", "fixture-save", "--farmer-id", "fixture-farmer", "--game-date", last_day]) == 0
        assert json.loads(capsys.readouterr().out) == report["progress"]
    elif daily:
        assert report["progress"]["spring_daily"]["status"] == "pending"
    else:
        assert "spring_daily" not in report["progress"]
    if festival and not blocked:
        assert writes.count(["shop_buy", SPRING_13]) == 1
        assert state["festival_queries"] == [state["festival_receipt"]["operation_id"]]
        if festival_failed:
            assert report["execution"]["reason"] == ("effect_unverified" if missing else "festival_return_unverified")
            assert report["progress"]["spring13_festival"]["purchased"] is None
            assert ["farm_plant", SPRING_13] not in writes
            if wrong_return:
                assert state["position"] == {"map_id": "Farm", "x": 63, "y": 15}
        else:
            assert disconnects.count(SPRING_13) == (3 if scenario == "festival" else 2)
            assert report["progress"]["spring13_festival"] == {
                "date": SPRING_13, "status": "completed", "capacity": 2, "purchased": 2, "returned_at": 2200,
            }
            day13 = [row for row in rows if row["status"] == "intent" and row["game_date"] == SPRING_13]
            assert day13[0]["evidence"]["tool"] == "farm_settle"
            assert day13[1]["evidence"]["arguments"]["target"] == {"map_id": "Farm", "x": 64, "y": 15}
            first_leg, = [row for row in day13 if SPRING13_PREPARED in row["metadata"]]
            settings = first_leg["metadata"]["spring13_festival"]
            enters = [row for row in day13 if row["metadata"].get("festival_phase") == "enter"]
            assert len(enters) == 1
            assert settings["entry_window"] == [900, 1400] and settings["return_by"] == 2330
            assert first_leg["metadata"][SPRING13_PREPARED]["finish_by"] == 2540
            entry = next(row["evidence"]["receipt"] for row in rows if row["status"] == "receipt"
                         and row["evidence"]["receipt"].get("reason") == "festival_entered")
            assert entry["operation_id"] == enters[0]["operation_id"]
            assert entry["native_receipt"]["reason"] == "festival_redirected"
            final = next(row["evidence"]["after"] for row in reversed(rows) if "after" in row["evidence"])
            handoff = spring13_farm_handoff(final, rows, round_id=spring13_round_id("spring5", "festival"))
            assert handoff["prepared"] == first_leg["metadata"][SPRING13_PREPARED]
            assert handoff["handoff"]["purchase_operation_id"] == state["festival_receipt"]["operation_id"]
            assert writes.count(["farm_plant", SPRING_13]) == 2
            if not late:
                assert sum(tile.get("crop") == {"crop_id": "(O)745", "dead": False} and tile["watered"] is True
                           for tile in state["fields"]) == 2
            first_plant = next(i for i, row in enumerate(rows) if row["status"] == "observed"
                               and row["game_date"] == SPRING_13 and row["evidence"].get("tool") == "farm_plant")
            for checkpoint, status in ((rows[:first_plant + 1], "pending"), (rows[:-1], "completed")):
                export.write_text("".join(json.dumps(row) + "\n" for row in checkpoint), encoding="utf-8")
                assert cli.main(["progress", str(plan_path), "--records", str(export), "--run-id", "spring5",
                                 "--save-id", "fixture-save", "--farmer-id", "fixture-farmer", "--game-date", SPRING_13]) == 0
                assert json.loads(capsys.readouterr().out)["spring13_festival"]["status"] == status
    if late:
        assert disconnects.count("Spring 22, Year 1") == 1
        harvest = report["progress"]["late_spring"]
        assert harvest["rounds"] == (1 if late_early or late_short else 2)
        assert harvest["quantity"] == (6 if late_early else 7 if late_short else 8)
        assert sorted(plot["rounds"] for plot in harvest["plots"]) == (
            [1, 1] if late_early else [1, 2] if late_short else [2, 2]
        )
        assert state["pack"]["(O)400"] == 8 + harvest["quantity"]
        assert [date for tool, date in writes if tool == "farm_harvest" and int(date.split()[1].rstrip(",")) >= 14] == (
            ["Spring 22, Year 1"] * 2 + ["Spring 26, Year 1"] * (0 if late_early else 1 if late_short else 2)
        )
        assert harvest["status"] == ("pending" if late_short else "completed")
        assert statuses["rounds"] == statuses["berries"] == ("pending" if late_short else "achieved")
        if late_early:
            assert "spring_closeout" not in report
        else:
            closeout = report["spring_closeout"]
            assert closeout["wallet"] == 100 and closeout["game_date"] == SPRING_28
            assert closeout["reserve"] == ({"amount": None, "shortfall": None, "status": "amount_unspecified"} if late_short
                                           else {"amount": 150, "shortfall": 50, "status": "shortfall"})
            assert closeout["inventory"]["chests"][0]["items"] is None
            assert closeout["chest_evidence"][0]["after_ref"]
            assert len(closeout["retention_evidence"]["(O)400"]) == (3 if late_short else 4)
        export.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        assert cli.main(["progress", str(plan_path), "--records", str(export), "--run-id", "spring5",
                         "--save-id", "fixture-save", "--farmer-id", "fixture-farmer",
                         "--game-date", "Spring 22, Year 1"]) == 0
        first_round = json.loads(capsys.readouterr().out)
        assert first_round["late_spring"]["rounds"] == 1 and first_round["late_spring"]["quantity"] == 6
        assert next(goal["status"] for goal in first_round["goals"] if goal["id"] == "rounds") == (
            "achieved" if late_early else "pending"
        )
        if not late_short:
            assert next(goal["status"] for goal in first_round["goals"] if goal["id"] == "berries") == "achieved"
    else:
        assert "late_spring" not in report["progress"] and "spring_closeout" not in report
    assert [row["game_date"] for row in rows if row["status"] == "completed"] == (
        [] if blocked or festival_failed or late_short or crossed else [last_day]
    )
    assert rows[0]["evidence"]["goals"] == document
    if crossed:
        proof = report["progress"]["spring_boundary"]
        missing_receipt = scenario.endswith("_missing")
        assert proof["overnight"]["status"] == ("observed" if missing_receipt else "verified")
        assert proof["reload"]["status"] == "pending" and proof["summer_intents"] == 0
        assert proof["spring_closeout"] == report["spring_closeout"]
        assert report["progress"]["evidence_mode"] == "synthetic"

        def reload(**fields):
            world.write_text(json.dumps({**state, **fields}), encoding="utf-8")
            exit_code = cli.main([*args, "--resume-control"])
            result = json.loads(capsys.readouterr().out)
            assert json.loads(world.read_text())["writes"] == writes
            assert result["spring_closeout"] == report["spring_closeout"]
            return exit_code, result

        assert reload()[0] == 3
        for fields in ({"date": "Summer 2, Year 1"}, {"save_key": "other"}, {"farmer_id": "other"}):
            assert reload(session_id="reloaded", **fields)[0] == 3
        exit_code, result = reload(session_id="reloaded", seq=0)
        assert exit_code == (3 if missing_receipt else 0)
        assert result["season_completion"] == "not_evaluated"
        final = SeasonLoop(None, journal, run_id="spring5").records()
        assert final[:len(rows)] == rows
        assert sum(row["status"] == SUMMER_1_RELOAD_METRIC for row in final) == int(not missing_receipt)
        assert reload(session_id="reloaded")[0] == exit_code
        assert SeasonLoop(None, journal, run_id="spring5").records() == final
        export.write_text("".join(json.dumps(row) + "\n" for row in final), encoding="utf-8")
        assert cli.main(["progress", str(plan_path), "--records", str(export), "--run-id", "spring5",
                         "--save-id", "fixture-save", "--farmer-id", "fixture-farmer", "--game-date", SUMMER_1]) == 0
        persisted = json.loads(capsys.readouterr().out)
        assert persisted == result["progress"]
        assert next(goal["status"] for goal in persisted["goals"] if goal["id"] == "summer") == (
            "pending" if missing_receipt else "achieved"
        )
        if not missing_receipt:
            export.write_text("".join(json.dumps({**row, "metadata": {
                key: value for key, value in row["metadata"].items() if key != "spring_closeout"
            }}) + "\n" for row in final), encoding="utf-8")
            assert cli.main(["progress", str(plan_path), "--records", str(export), "--run-id", "spring5",
                             "--save-id", "fixture-save", "--farmer-id", "fixture-farmer", "--game-date", SUMMER_1]) == 0
            assert json.loads(capsys.readouterr().out)["spring_boundary"]["reload"]["status"] == "pending"
            exit_code, drift = reload(session_id="reloaded-again", seq=0, wallet=877,
                                      pack={**state["pack"], "(O)400": 1})
            assert exit_code == 3 and drift["execution"]["reason"] == "spring_boundary_reload_economy_mismatch"
            proof = drift["progress"]["spring_boundary"]
            assert proof["reload_identity"]["status"] == "verified"
            assert proof["economy"]["overnight"]["wallet"]["delta"] == 0
            assert proof["economy"]["reload"]["wallet"]["delta"] == 777
            assert proof["economy"]["reload"]["backpack"]["changes"] == [
                {"item_id": "(O)400", "quality": 0, "before": 16, "after": 1},
            ]
            updated = SeasonLoop(None, journal, run_id="spring5").records()
            assert updated[:len(final)] == final and proof["summer_intents"] == 0
            export.write_text("".join(json.dumps(row) + "\n" for row in updated), encoding="utf-8")
            assert cli.main(["progress", str(plan_path), "--records", str(export), "--run-id", "spring5",
                             "--save-id", "fixture-save", "--farmer-id", "fixture-farmer", "--game-date", SUMMER_1]) == 0
            assert json.loads(capsys.readouterr().out) == drift["progress"]
        assert (tmp_path / "codex.prompt").read_text(encoding="utf-8").count("输入 JSON：") == 1
        return
    assert cli.main(args) == code
    resumed = json.loads(capsys.readouterr().out)
    if "spring_closeout" in report:
        assert resumed["spring_closeout"].pop("seq") > report["spring_closeout"].pop("seq")
    assert resumed == report
    assert json.loads(world.read_text())["writes"] == writes
    assert (tmp_path / "codex.prompt").read_text(encoding="utf-8").count('输入 JSON：') == 1
    if scenario == "daily":
        # A new authorization cannot reopen a Spring 12 terminal journal.
        goal = next(goal for goal in document["goals"] if goal["id"] == "festival")
        goal["success"][0]["metric"] = SPRING_13_STRAWBERRY_METRIC
        document["spring13_festival"] = {"goal_id": "festival", "budget": 200, "reserve_gold": 100}
        plan_path.write_text(json.dumps(document), encoding="utf-8")
        assert cli.main([*args, str(plan_path)]) == 3
        assert json.loads(capsys.readouterr().out)["execution"]["reason"] == "goals_mismatch"
        assert SeasonLoop(None, journal, run_id="spring5").records() == rows
        assert json.loads(world.read_text())["writes"] == writes
    if scenario == "festival_late_unspecified":
        document["late_spring_until"] = SPRING_28
        plan_path.write_text(json.dumps(document), encoding="utf-8")
        assert cli.main([*args, str(plan_path)]) == 3
        assert json.loads(capsys.readouterr().out)["execution"]["reason"] == "goals_mismatch"
        assert SeasonLoop(None, journal, run_id="spring5").records() == rows
        assert json.loads(world.read_text())["writes"] == writes
    if scenario == "festival_late":
        document["summer1_reload_goal_id"] = "summer"
        next(goal for goal in document["goals"] if goal["id"] == "summer")["success"][0]["metric"] = SUMMER_1_RELOAD_METRIC
        plan_path.write_text(json.dumps(document), encoding="utf-8")
        assert cli.main([*args, str(plan_path)]) == 3
        assert json.loads(capsys.readouterr().out)["execution"]["reason"] == "goals_mismatch"
        assert SeasonLoop(None, journal, run_id="spring5").records() == rows
        assert json.loads(world.read_text())["writes"] == writes
