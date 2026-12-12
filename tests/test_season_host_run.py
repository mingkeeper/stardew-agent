import asyncio
import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent.season import cli
from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import PlannedAction, SeasonLoop


DAY_ONE = "Spring 1, Year 1"
DAY_TWO = "Spring 2, Year 1"
SUMMER_ONE = "Summer 1, Year 1"


def plan_for(source, metric, count):
    return SeasonPlan.model_validate({
        "source_text": source, "start_date": DAY_ONE, "end_date": DAY_ONE,
        "constraints": [], "unrecognized": [], "goals": [
            {"id": name, "deadline": DAY_ONE, "priority": priority, "prerequisites": [], "alternatives": [],
             "success": [{"metric": key, "operator": "eq", "value": value}]}
            for priority, (name, key, value) in enumerate([
                ("supported", metric, count), ("other", "unsupported_blueberry_harvest", 1),
            ], 1)
        ],
    })


def test_installed_run_uses_real_mcp_stdio(tmp_path):
    plan = tmp_path / "plan.json"
    plan.write_text(plan_for("春 1 种 1 格防风草。", "parsnip_tiles_planted", 1).model_dump_json(), encoding="utf-8")
    entrypoint = Path(sysconfig.get_path("scripts")) / "stardew-season"
    run = subprocess.run([
        str(entrypoint), "run", str(plan), "--journal", str(tmp_path / "run.sqlite"),
        "--run-id", "farm", "--backend", "fake",
    ], capture_output=True, text=True, check=True, timeout=30)

    report = json.loads(run.stdout)
    assert report["execution"] == {"status": "completed", "scope": "m1", "game_date": DAY_ONE}
    assert report["season_completion"] == "not_evaluated"
    progress = report["progress"]
    assert progress["evidence_mode"] == "synthetic"
    assert progress["live_acceptance"] == "not_evaluated"
    assert progress["achieved"] == 1
    assert [goal["status"] for goal in progress["goals"]] == ["achieved", "unsupported"]
    assert progress["goals"][0]["evidence"]["evidence"]["metrics"] == {"parsnip_tiles_planted": 1}


def test_full_spring_plan_resumes_m1_without_losing_later_goals(tmp_path, monkeypatch, capsys):
    source = tmp_path / "strategy.txt"
    source.write_text(
        "第一年春 1 只领一次礼盒，播 15 格防风草并浇透。采木制箱、放置并存取一次，正常上床过夜。\n"
        "春 2 给昨天的地浇一格，再读信领竹竿。用初始的500金购买一些土豆种子和少量花椰菜、青豆种子。\n"
        "春 13 买草莓，春末收两轮，夏 1 重载核对存档。每种作物留一份。\n",
        encoding="utf-8",
    )
    inputs = []
    early = [
        ("gift", DAY_ONE, "parsnip_seeds_claimed", 15),
        ("plant", DAY_ONE, "parsnip_tiles_planted", 15),
        ("water", DAY_ONE, "parsnip_tiles_watered", 15),
        ("craft", DAY_ONE, "wood_chests_crafted", 1),
        ("place", DAY_ONE, "wood_chests_placed", 1),
        ("transfer", DAY_ONE, "chest_round_trips", 1),
        ("sleep", DAY_TWO, "spring_2_reached", True),
        ("next_water", DAY_TWO, "spring_2_parsnip_tiles_watered", 1),
    ]
    later = [
        ("fish", DAY_TWO, "unsupported_bamboo_pole_received", True),
        ("shop", "Spring 4, Year 1", "unsupported_spring_seed_purchase", True),
        ("festival", "Spring 13, Year 1", "unsupported_strawberry_seeds_purchased", True),
        ("harvest", "Spring 28, Year 1", "unsupported_strawberry_harvest_rounds", 2),
        ("reload", SUMMER_ONE, "unsupported_summer_save_reloaded", True),
    ]

    def infer(text, date):
        inputs.append(text)
        return SeasonPlan.model_validate({
            "source_text": text, "start_date": DAY_ONE, "end_date": SUMMER_ONE,
            "constraints": ["每种作物留一份"], "unrecognized": ["一些土豆和少量花椰菜、青豆的数量未定"], "goals": [
                {"id": name, "deadline": deadline, "priority": priority, "prerequisites": [], "alternatives": [],
                 "success": [{"metric": metric, "operator": "eq", "value": value}]}
                for priority, (name, deadline, metric, value) in enumerate(early + later, 1)
            ],
        })

    def parameters(backend, owner):
        assert backend == "fake" and owner is None
        return StdioServerParameters(command=sys.executable, args=[str(fixture), str(world)])

    fixture = Path(__file__).parent / "fixtures" / "season_stdio.py"
    world = tmp_path / "world.json"
    monkeypatch.setattr(cli, "_infer", infer)
    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    assert cli.main(["plan", str(source)]) == 0
    plan = tmp_path / "plan.json"
    plan.write_text(capsys.readouterr().out, encoding="utf-8")
    document = json.loads(plan.read_text())
    journal = tmp_path / "run.sqlite"
    args = ["run", "--backend", "fake", "--run-id", "spring", "--journal", str(journal)]

    assert cli.main([*args, str(plan)]) == 3
    paused = json.loads(capsys.readouterr().out)
    assert paused["execution"]["status"] == "paused"
    assert paused["execution"]["reason"] == "disconnected"
    assert paused["progress"]["achieved"] == 0
    first_operation = paused["execution"]["operation_id"]
    assert first_operation

    plan.unlink()
    assert cli.main(args) == 0
    resumed = json.loads(capsys.readouterr().out)
    assert resumed["execution"] == {"status": "completed", "scope": "m1", "game_date": DAY_TWO}
    assert resumed["season_completion"] == "not_evaluated"
    assert "shopping" not in resumed["progress"]
    assert resumed["progress"]["achieved"] == len(early)
    assert [goal["status"] for goal in resumed["progress"]["goals"]] == ["achieved"] * len(early) + ["unsupported"] * len(later)
    assert resumed["progress"]["goals"][0]["evidence"]["operation_id"] == first_operation
    assert [goal["deadline"] for goal in resumed["progress"]["goals"]] == [row[1] for row in early + later]
    state = json.loads(world.read_text())
    assert state["claims"] == [first_operation]
    assert state["writes"].count(["farm_plant", DAY_ONE]) == 15
    assert state["writes"].count(["farm_water", DAY_ONE]) == 15
    assert state["writes"].count(["farm_water", DAY_TWO]) == 1
    assert not any(tool == "shop_buy" for tool, _ in state["writes"])
    rows = SeasonLoop(parameters, journal, run_id="spring").records()
    assert rows[0]["evidence"]["goals"] == document
    assert not any((row.get("metadata") or {}).get("purchase_round") for row in rows)
    assert inputs == [source.read_text(encoding="utf-8")]


@pytest.mark.parametrize(("budget", "reserve", "expected_count", "exit_code", "willy"), [
    (120, 350, 2, 0, False), (70, 350, 1, 3, False), (300, 400, 1, 3, False), (120, 350, 2, 0, True),
])
def test_run_shops_after_watering_and_recovers_paid_purchase(tmp_path, monkeypatch, capsys,
                                                            budget, reserve, expected_count, exit_code, willy):
    potato = "(O)475"
    document = plan_for("春 1 播种，春 2 浇水后把背包马铃薯种子补到 2 颗。", "parsnip_tiles_planted", 1).model_dump()
    document["end_date"] = DAY_TWO
    document["goals"][1].update(deadline=DAY_TWO, success=[{"metric": "shopping_targets_met", "operator": "eq", "value": True}])
    document["goals"].append({**document["goals"][0], "id": "water", "deadline": DAY_TWO, "success": [
        {"metric": "spring_2_parsnip_tiles_watered", "operator": "gte", "value": 1},
    ]})
    document["shopping"] = {"targets": {potato: 2}, "budget": budget, "reserve_gold": reserve, "goal_id": "other"}
    if willy:
        document["goals"].append({**document["goals"][0], "id": "willy", "deadline": DAY_TWO, "success": [
            {"metric": "bamboo_pole_received", "operator": "eq", "value": True},
        ]})
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    world = tmp_path / "world.json"
    journal = tmp_path / "run.sqlite"
    fixture = Path(__file__).parent / "fixtures" / "season_stdio.py"

    def parameters(backend, owner):
        assert backend == "fake" and owner is None
        return StdioServerParameters(command=sys.executable, args=[str(fixture), str(world)])

    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    args = ["run", "--backend", "fake", "--run-id", "spring-shop", "--journal", str(journal)]
    assert cli.main([*args, str(plan)]) == 3  # Gift response lost.
    capsys.readouterr()
    plan.unlink()
    assert cli.main(args) == 3  # Purchase response lost after the debit.
    paused = json.loads(capsys.readouterr().out)
    assert paused["execution"]["reason"] == "disconnected"
    actual_exit_code = cli.main(args)
    report = json.loads(capsys.readouterr().out)
    assert actual_exit_code == exit_code, report["execution"]
    assert report["execution"]["scope"] == ("m1_willy_shopping" if willy else "m1_shopping")
    assert report["execution"]["status"] == ("completed" if exit_code == 0 else "paused")
    assert report["season_completion"] == "not_evaluated"
    assert next(goal["status"] for goal in report["progress"]["goals"] if goal["id"] == "water") == "achieved"
    assert next(goal["status"] for goal in report["progress"]["goals"] if goal["id"] == "other") == (
        "achieved" if exit_code == 0 else "pending"
    )
    if exit_code == 3:
        assert report["execution"]["reason"] == "purchase_targets_unmet"
        assert cli.main(args) == 3
        assert json.loads(capsys.readouterr().out)["execution"]["reason"] == "purchase_targets_unmet"

    state = json.loads(world.read_text())
    assert state["writes"].index(["farm_water", DAY_TWO]) < state["writes"].index(["shop_buy", DAY_TWO])
    if willy:
        assert state["writes"].index(["farm_water", DAY_TWO]) < state["writes"].index(["event_choose", DAY_TWO])
        assert state["writes"].index(["event_choose", DAY_TWO]) < state["writes"].index(["shop_buy", DAY_TWO])
        assert state["pack"]["(T)BambooPole"] == 1
        assert next(goal["status"] for goal in report["progress"]["goals"] if goal["id"] == "willy") == "achieved"
    assert [purchase["quantity"] for purchase in state["purchases"]] == [expected_count]
    assert state["receipt_queries"] == [state["purchases"][0]["operation_id"]]
    assert state["pack"][potato] == expected_count
    assert state["wallet"] == 500 - expected_count * 60
    assert state["wallet"] >= reserve and 500 - state["wallet"] <= budget
    rows = SeasonLoop(parameters, journal, run_id="spring-shop").records()
    assert rows[0]["evidence"]["goals"]["shopping"] == document["shopping"]
    purchase_intents = [row for row in rows if row["status"] == "intent" and row["evidence"]["tool"] == "shop_buy"]
    assert len(purchase_intents) == 1
    assert purchase_intents[0]["metadata"]["purchase_round"]["operation_id"] == "spring-shop:shopping:other"
    plan.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    records = tmp_path / "journal.jsonl"
    records.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert cli.main(["progress", str(plan), "--records", str(records), "--run-id", "spring-shop",
                     "--save-id", "fixture-save", "--farmer-id", "fixture-farmer", "--game-date", DAY_TWO]) == 0
    assert json.loads(capsys.readouterr().out) == report["progress"]


@pytest.mark.parametrize("scenario", ["farm", "willy_shopping", "willy_shopping_plant", "legacy"])
def test_run_hands_off_to_spring_five(tmp_path, monkeypatch, capsys, scenario):
    day_five = "Spring 5, Year 1"
    source = tmp_path / "guide.txt"
    original = "春 1 种两格防风草，春 2 先浇一格再领竿和采购，春 5 收齐首批防风草，并触发社区中心。"
    if scenario == "farm":
        original = "春 1 种两格防风草，春 2 先浇一格，春 5 收齐首批防风草，并触发社区中心。"
    source.write_text(original, encoding="utf-8")
    document = plan_for(original, "parsnip_tiles_planted", 2).model_dump()
    document["end_date"] = SUMMER_ONE
    document["goals"][1].update(deadline=DAY_TWO, success=[
        {"metric": "shopping_targets_met", "operator": "eq", "value": True},
    ])
    for goal_id, date, metric, value in (
        ("water", DAY_TWO, "spring_2_parsnip_tiles_watered", 1),
        ("willy", DAY_TWO, "bamboo_pole_received", True),
        ("harvest", day_five, "spring_5_original_parsnips_harvested", True),
        ("center", day_five, "unsupported_community_center_intro", True),
    ):
        document["goals"].append({**document["goals"][0], "id": goal_id, "deadline": date, "success": [
            {"metric": metric, "operator": "gte" if goal_id == "water" else "eq", "value": value},
        ]})
    document["shopping"] = {"targets": {"(O)475": 2}, "budget": 120, "reserve_gold": 350, "goal_id": "other"}
    if scenario == "farm":
        document.pop("shopping")
        document["goals"] = [goal for goal in document["goals"] if goal["id"] not in {"other", "willy"}]
    elif scenario == "willy_shopping_plant":
        original += "把本轮新买的种子种下并浇湿。"
        source.write_text(original, encoding="utf-8")
        document["source_text"] = original
        document["goals"].append({**document["goals"][0], "id": "grow", "deadline": DAY_TWO, "success": [
            {"metric": "purchased_spring_crops_planted_and_watered", "operator": "eq", "value": True},
        ]})
    inferences = []

    def infer(text, date):
        inferences.append(text)
        return SeasonPlan.model_validate(document)

    fixture = Path(__file__).parent / "fixtures" / "season_stdio.py"
    world = tmp_path / "world.json"

    def parameters(backend, owner):
        assert backend == "fake" and owner is None
        return StdioServerParameters(command=sys.executable, args=[str(fixture), str(world)])

    monkeypatch.setattr(cli, "_infer", infer)
    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    assert cli.main(["plan", str(source)]) == 0
    plan = tmp_path / "plan.json"
    plan.write_text(capsys.readouterr().out, encoding="utf-8")
    journal = tmp_path / "run.sqlite"
    args = ["run", "--backend", "fake", "--run-id", "spring-five", "--journal", str(journal)]

    assert cli.main([*args, str(plan)]) == 3  # Gift response lost.
    capsys.readouterr()
    plan.unlink()
    if scenario != "farm":
        assert cli.main(args) == 3  # Purchase response lost.
        capsys.readouterr()
    if scenario == "legacy":
        with monkeypatch.context() as previous:
            previous.setattr(cli, "make_m2_farm_decider", lambda old: old)
            assert cli.main(args) == 3  # Create a journal terminated by the previous M1 policy.
        capsys.readouterr()
        loop = SeasonLoop(parameters, journal, run_id="spring-five")
        existing = loop.records()
        assert existing[-1]["status"] == "completed" and existing[-1]["game_date"] == DAY_TWO
        assert cli.main(args) == 3
        report = json.loads(capsys.readouterr().out)
        assert report["execution"]["reason"] == "legacy_m1_completed"
        assert report["execution"]["scope"] == "m1_willy_shopping"
        assert loop.records() == existing
        return
    exit_code = cli.main(args)
    report = json.loads(capsys.readouterr().out)
    assert exit_code == 3, report["execution"]  # Spring 2 sleep response lost.
    assert report["execution"]["reason"] == "disconnected"
    rows = SeasonLoop(parameters, journal, run_id="spring-five").records()
    assert not any(row["status"] == "completed" for row in rows)
    assert rows[0]["evidence"]["goals"]["source_text"] == original
    status = {goal["id"]: goal["status"] for goal in report["progress"]["goals"]}
    assert status["harvest"] == "pending"
    if scenario in {"willy_shopping", "willy_shopping_plant"}:
        assert status["other"] == status["willy"] == "achieved"

    assert cli.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["execution"] == {"status": "completed", "scope": "m2_farm", "game_date": day_five}
    assert report["season_completion"] == "not_evaluated"
    status = {goal["id"]: goal["status"] for goal in report["progress"]["goals"]}
    assert status == {goal["id"]: "achieved" for goal in document["goals"]} | {"center": "unsupported"}
    state = json.loads(world.read_text())
    assert state["writes"].count(["farm_sleep", DAY_TWO]) == 1
    assert state["writes"].count(["farm_water", DAY_TWO]) == (4 if scenario == "willy_shopping_plant" else 2)
    assert state["writes"].count(["farm_harvest", day_five]) == 2
    assert state["pack"]["(O)24"] == 2
    if scenario in {"willy_shopping", "willy_shopping_plant"}:
        assert state["writes"].count(["event_choose", DAY_TWO]) == 1
        assert state["writes"].count(["shop_buy", DAY_TWO]) == 1
        assert state["receipt_queries"] == [state["purchases"][0]["operation_id"]]
        assert state["pack"]["(T)BambooPole"] == 1
        assert state["wallet"] == 380
    else:
        assert not any(tool in {"event_choose", "shop_buy"} for tool, _ in state["writes"])
    assert inferences == [original]
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == report
    assert json.loads(world.read_text())["writes"] == state["writes"]

    plan.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    rows = SeasonLoop(parameters, journal, run_id="spring-five").records()
    output = tmp_path / "journal.jsonl"
    progress_args = ["progress", str(plan), "--records", str(output), "--run-id", "spring-five",
                     "--save-id", "fixture-save", "--farmer-id", "fixture-farmer", "--game-date", day_five]
    output.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert cli.main(progress_args) == 0
    assert json.loads(capsys.readouterr().out) == report["progress"]

    last_harvest = next(row for row in reversed(rows) if row["status"] == "observed"
                        and row["evidence"]["tool"] == "farm_harvest")
    last_harvest["evidence"].pop("after")
    last_harvest["evidence"]["metrics"] = {"spring_5_original_parsnips_harvested": True}
    last_harvest["status"] = "verified"
    last_harvest["goal_id"] = "harvest"
    output.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert cli.main(progress_args) == 0
    progress = json.loads(capsys.readouterr().out)
    assert next(goal["status"] for goal in progress["goals"] if goal["id"] == "harvest") == "pending"


def test_live_owner_is_private_and_scoped_to_run(tmp_path, monkeypatch, capsys):
    plan = tmp_path / "plan.json"
    plan.write_text(plan_for("领取礼盒。", "parsnip_seeds_claimed", 15).model_dump_json(), encoding="utf-8")
    original = cli._mcp_parameters
    spawned = []

    def parameters(backend, owner):
        params = original(backend, owner)
        assert params.env["STARDEW_MCP_CONTROL_OWNER"] == owner
        assert owner not in params.args
        assert params.args[:3] == ["-I", "-m", "stardew_agent.mcp_server"]
        spawned.append(owner)
        return params

    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    monkeypatch.setenv("STARDEW_MCP_CONTROL_OWNER", "legacy_ambient_owner")
    monkeypatch.setenv("STARDEW_BRIDGE", "agentcontrol")
    monkeypatch.setenv("STARDEW_BRIDGE_PORT", "invalid")
    args = ["run", str(plan), "--journal", str(tmp_path / "first.sqlite"), "--run-id"]
    for run_id in ("first", "first", "different"):
        assert cli.main([*args, run_id]) == 3
    assert cli.main(["run", str(plan), "--journal", str(tmp_path / "second.sqlite"), "--run-id", "first"]) == 3
    assert len(spawned) == 3
    first, recovered, isolated = spawned
    assert first == recovered and first != isolated
    assert first != "legacy_ambient_owner"
    if os.name == "posix":
        assert (tmp_path / "first.sqlite.owner").stat().st_mode & 0o777 == 0o600
    output = capsys.readouterr()
    assert all(token not in output.out + output.err for token in spawned)
    assert "control_owner_unavailable" in output.out


def test_lost_live_owner_pauses_pending_purchase_before_mcp_start(tmp_path, monkeypatch, capsys):
    journal = tmp_path / "purchase.sqlite"
    plan = plan_for("采购种子。", "unsupported_purchase", 1)
    assert cli._control_owner(journal, "purchase", fresh=True)
    state = {"save_key": "save", "session_id": "session", "control_epoch": 0, "seq": 0,
             "player": {"farmer_id": "farmer"}, "game_date": DAY_ONE, "wallet": 500}
    writes = []

    async def call_tool(name, args):
        if name == "observe":
            state["seq"] += 1
            return {"ok": True, "backend": "live", "capabilities": {"bridge_build": "fixture"}, "observation": state.copy()}
        assert name == "shop_buy"
        writes.append(args["operation_id"])
        state["wallet"] -= 20
        raise ConnectionError("response lost after debit")

    async def decide(state, plan, records, read):
        return PlannedAction("supported", "shop_buy", {"menu_id": "shop", "offer_id": "seed", "quantity": 1})

    loop = SeasonLoop(call_tool, journal, run_id="purchase", mode="live", decide=decide)
    assert asyncio.run(loop.run(plan))["reason"] == "disconnected"
    pending = loop.records()
    journal.with_suffix(".sqlite.owner").unlink()

    def unexpected_connection(backend, owner):
        raise AssertionError("MCP must not start without the original owner")

    monkeypatch.setattr(cli, "_mcp_parameters", unexpected_connection)
    assert cli.main(["run", "--journal", str(journal), "--run-id", "purchase", "--resume-control"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["execution"]["reason"] == "control_owner_unavailable"
    assert state["wallet"] == 480 and len(writes) == 1
    assert loop.records() == pending


@pytest.mark.parametrize(("scenario", "opening", "planted", "remaining", "planting_status"), [
    ("explicit", 1, 1, 1, "achieved"),
    ("inventory_only", 1, 0, 2, None),
    ("stock_already_met", 2, 0, 2, "pending"),
    ("expired", 1, 0, 2, "overdue"),
    ("no_shopping", 1, 0, 1, "unsupported"),
])
def test_run_only_plants_the_explicit_net_purchase(tmp_path, monkeypatch, capsys,
                                                   scenario, opening, planted, remaining, planting_status):
    metric = "purchased_spring_crops_planted_and_watered"
    source = "春 1 种一格防风草，春 2 将背包土豆种子补到两颗，预算 120 金，留 350 金。"
    if planting_status is not None:
        source += "把这轮新买的种子全部种下并浇湿。"
    document = plan_for(source, "parsnip_tiles_planted", 1).model_dump()
    document["end_date"] = SUMMER_ONE
    document["goals"][1].update(deadline=DAY_TWO, success=[
        {"metric": "shopping_targets_met", "operator": "eq", "value": True},
    ])
    if scenario != "no_shopping":
        document["shopping"] = {"targets": {"(O)475": 2}, "budget": 120, "reserve_gold": 350, "goal_id": "other"}
    if planting_status is not None:
        document["goals"].append({**document["goals"][0], "id": "grow",
                                  "deadline": DAY_ONE if scenario == "expired" else DAY_TWO,
                                  "success": [{"metric": metric, "operator": "eq", "value": True}]})
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(document), encoding="utf-8")
    world = tmp_path / "world.json"
    journal = tmp_path / "run.sqlite"
    fixture = Path(__file__).parent / "fixtures" / "season_stdio.py"

    def parameters(backend, owner):
        assert backend == "fake" and owner is None
        return StdioServerParameters(command=sys.executable, args=[
            str(fixture), str(world), str(opening), str(int(bool(planted))),
        ])

    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    args = ["run", "--backend", "fake", "--run-id", "crop-round", "--journal", str(journal)]
    assert cli.main([*args, str(plan)]) == 3  # Gift credited before disconnection.
    capsys.readouterr()
    if opening < 2 and scenario != "no_shopping":
        assert cli.main(args) == 3  # Debit recorded before disconnection.
        assert json.loads(capsys.readouterr().out)["execution"]["reason"] == "disconnected"
    if planted:
        code = cli.main(args)
        paused = json.loads(capsys.readouterr().out)
        assert code == 3, paused["execution"]  # Crop planted before disconnection.
        assert paused["execution"]["reason"] == "disconnected"
        assert paused["progress"]["shopping"]["status"] == "achieved"
        assert next(goal["status"] for goal in paused["progress"]["goals"] if goal["id"] == "grow") == "pending"

    assert cli.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["execution"]["status"] == "completed"
    assert report["execution"]["game_date"] == DAY_TWO
    assert report["season_completion"] == "not_evaluated"
    statuses = {goal["id"]: goal["status"] for goal in report["progress"]["goals"]}
    assert statuses.get("grow") == planting_status
    assert statuses["other"] == ("unsupported" if scenario == "no_shopping" else "achieved")
    state = json.loads(world.read_text())
    assert state["pack"]["(O)475"] == remaining
    assert len(state["purchases"]) == (opening < 2 and scenario != "no_shopping")
    assert state["writes"].count(["farm_plant", DAY_TWO]) == planted
    assert ["farm_sleep", DAY_TWO] not in state["writes"]
    if not planted:
        return
    rows = SeasonLoop(parameters, journal, run_id="crop-round").records()
    log = tmp_path / "export.jsonl"
    progress_args = ["progress", str(plan), "--records", str(log), "--run-id", "crop-round",
                     "--save-id", "fixture-save", "--farmer-id", "fixture-farmer", "--game-date", DAY_TWO]
    log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert cli.main(progress_args) == 0
    assert json.loads(capsys.readouterr().out) == report["progress"]
    water = next(row for row in rows if row.get("goal_id") == "grow" and row["status"] == "verified"
                 and row["evidence"]["tool"] == "farm_water")
    water["evidence"].pop("after")
    water["evidence"]["metrics"] = {metric: True}
    log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert cli.main(progress_args) == 0
    progress = json.loads(capsys.readouterr().out)
    assert next(goal["status"] for goal in progress["goals"] if goal["id"] == "grow") == "pending"
    assert progress["shopping"]["status"] == "achieved"
