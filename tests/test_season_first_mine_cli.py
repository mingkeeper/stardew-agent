"""Exercise the production CLI mine handoff using persistent synthetic stdio."""

import json
import sys
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent import season_community_center_defer
from stardew_agent.season import cli
from stardew_agent.season.contracts import MINE_COAL_METRIC, MINE_COPPER_METRIC, SPRING_5_HARVEST_METRIC, SeasonPlan
from stardew_agent.season.mine_progress import MINE_METRIC
from stardew_agent.season_community_center_flow import INTRO_METRIC, SCROLL_METRIC
from stardew_agent.season_community_wizard_flow import WIZARD_METRIC
from stardew_agent.season_loop import SeasonLoop

from test_season_community_center_flow import goal, plan_for
from test_season_mine_shortcut import BLOCKER

DAY1 = "Spring 1, Year 1"
DAY5 = "Spring 5, Year 1"
DAY6 = "Spring 6, Year 1"
DAY7 = "Spring 7, Year 1"


@pytest.mark.parametrize(("case", "date", "final_reason"), [
    ("mine_rain", DAY7, None),
    ("mine_rain_daily", DAY7, None),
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
    rainy_mine = case in {"mine_rain", "mine_rain_daily"}
    if rainy_mine:
        goals[:0] = [goal("harvest", SPRING_5_HARVEST_METRIC, DAY5), goal("intro", INTRO_METRIC, DAY6),
                     goal("scroll", SCROLL_METRIC, DAY6), goal("wizard", WIZARD_METRIC, DAY7)]
    if case == "mine_invitation":
        goals.append(goal("wizard", WIZARD_METRIC, DAY6))
    if case == "mine_copper_only":
        goals = goals[1:]
    plan = plan_for(*goals)
    if case == "mine_rain_daily":
        plan = SeasonPlan.model_validate({**plan.model_dump(), "spring_daily_until": DAY7})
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
    if rainy_mine:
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
        assert tools.count("mine_transition") == (2 if rainy_mine or case == "mine_invitation" else 1)
    if rainy_mine:
        assert all(statuses[key] == "achieved" for key in ("harvest", "intro", "scroll", "wizard"))
        assert tools.index("farm_harvest") < tools.index("mine_transition") < tools.index("farm_sleep")
        assert tools.count("farm_sleep") == 2
    if case == "mine_rain_daily":
        assert report["progress"]["spring_daily"]["status"] == "completed"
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


@pytest.mark.parametrize(("case", "target", "reason"), [
    ("mine_materials_sunny", 2, None),
    ("mine_materials_shortfall", 3, "mine_materials_no_source"),
    ("mine_materials_missing_receipt", 2, "effect_unverified"),
])
def test_mine_materials_cli(tmp_path, monkeypatch, capsys, case, target, reason):
    entry = goal("mine", MINE_METRIC, DAY5)
    materials = goal("materials", MINE_COPPER_METRIC, DAY5)
    materials["success"] = [{"metric": MINE_COPPER_METRIC, "operator": "gte", "value": target}]
    goals = [entry, materials]
    if case.endswith("sunny"):
        materials["success"].append({"metric": MINE_COAL_METRIC, "operator": "gte", "value": 1})
        goals.extend([goal("intro", INTRO_METRIC, DAY5), goal("scroll", SCROLL_METRIC, DAY5),
                      goal("wizard", WIZARD_METRIC, DAY6)])
    plan = SeasonPlan.model_validate({**plan_for(*goals).model_dump(), "mining": {
        "entry_goal_id": "mine", "materials_goal_id": "materials",
        "max_hits": 4, "return_by": 1800, "stamina_reserve": 10,
    }})
    source = tmp_path / "plan.json"
    source.write_text(plan.model_dump_json(), encoding="utf-8")
    journal = tmp_path / "journal.sqlite"
    world = tmp_path / "world.json"
    fixture = Path(__file__).parent / "fixtures" / "season_story_permits_stdio.py"
    monkeypatch.setattr(cli, "_mcp_parameters", lambda backend, owner: StdioServerParameters(
        command=sys.executable, args=[str(fixture), str(world), case],
    ))

    args = ["run", "--backend", "fake", "--run-id", "materials", "--journal", str(journal)]
    command = [*args, str(source)]
    interruptions = 0
    for _ in range(4):
        code = cli.main(command)
        report = json.loads(capsys.readouterr().out)
        if report["execution"].get("reason") != "disconnected":
            break
        interruptions += 1
        command = args
    assert interruptions == (2 if case.endswith("missing_receipt") else 1), report["execution"]
    assert code == (3 if reason else 0), report["execution"]
    assert report["execution"].get("reason") == reason
    date = DAY5 if reason else DAY6
    assert report["execution"]["game_date"] == date
    progress = report["progress"]
    assert {row["id"]: row["status"] for row in progress["goals"]} == (
        {"mine": "achieved", "materials": "pending"} if reason
        else {key: "achieved" for key in ("mine", "materials", "intro", "scroll", "wizard")}
    )
    counts = progress["mining"]
    if case.endswith("missing_receipt"):
        assert counts["collected"]["(O)378"] == 0
        assert not counts["returned_to_lobby"]
    else:
        assert counts["collected"]["(O)378"] == 2 and counts["missing"]["(O)378"] == target - 2
        assert counts["returned_to_lobby"]
        assert counts["hits_confirmed"] == (3 if reason else 4)
        if not reason:
            assert counts["collected"]["(O)382"] == 1
    rows = SeasonLoop(None, journal, run_id="materials").records()
    intents = [row for row in rows if row["status"] == "intent"]
    clears = [row for row in intents if row["metadata"].get("mine_shortcut")]
    assert [row["evidence"]["arguments"]["target_id"] for row in clears] == [BLOCKER]
    writes = json.loads(world.read_text())["writes"]
    tools = [row[0] for row in writes]
    assert tools.count("mine_transition") == (1 if case.endswith("missing_receipt") else 2)
    assert tools.count("mine_pickup") == 1
    if not reason:
        assert max(i for i, tool in enumerate(tools) if tool == "mine_transition") < tools.index("farm_sleep")
        opening = next(row for row in intents if row["goal_id"] == "intro" and row["evidence"]["tool"] == "event_choose")
        assert intents.index(opening) < next(i for i, row in enumerate(intents) if row["goal_id"] == "mine")
        assert opening["evidence"]["before"]["game_time"] <= 1300
    else:
        assert "farm_sleep" not in tools
    assert sum(row["status"] == "completed" for row in rows) == int(reason is None)
    assert cli.main(args) == code
    assert json.loads(capsys.readouterr().out) == report
    assert json.loads(world.read_text())["writes"] == writes

    export = tmp_path / "progress.jsonl"

    def query(records):
        export.write_text("".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")
        assert cli.main(["progress", str(source), "--records", str(export), "--run-id", "materials",
                         "--save-id", "permits-save", "--farmer-id", "permits-farmer", "--game-date", date]) == 0
        return json.loads(capsys.readouterr().out)

    assert query(rows) == progress
    if not reason:
        pickup = next(row for row in intents if row["evidence"]["tool"] == "mine_pickup")
        incomplete = query([row for row in rows if (row["status"], row["operation_id"]) != ("receipt", pickup["operation_id"])])
        statuses = {row["id"]: row["status"] for row in incomplete["goals"]}
        assert statuses["mine"] == "achieved" and statuses["materials"] == "overdue"
        assert incomplete["mining"]["collected"]["(O)378"] == 0


@pytest.mark.parametrize("explicit", [True, False])
def test_mine_materials_plan_preserves_unstated_quantity(tmp_path, monkeypatch, capsys, explicit):
    raw = ("春五首次下矿首层实收至少两个铜矿石，至多敲四次，十八点前返回大厅，至少保留十点体力。"
           if explicit else "春五到矿井首层；有条件时收铜和煤。")
    source = tmp_path / "guide.txt"
    source.write_text(raw, encoding="utf-8")
    material = goal("materials", MINE_COPPER_METRIC if explicit else "unsupported_mine_copper_and_coal", DAY5)
    if explicit:
        material["success"][0].update(operator="gte", value=2)
    inferred = plan_for(goal("mine", MINE_METRIC, DAY5), material).model_dump(exclude={"source_text"})
    inferred["unrecognized"] = [] if explicit else ["有条件时收铜和煤：数量和作业界限未定"]
    inferred["mining"] = ({"entry_goal_id": "mine", "materials_goal_id": "materials", "max_hits": 4,
                           "return_by": 1800, "stamina_reserve": 10} if explicit else None)

    def fake_model(command, **kwargs):
        schema = json.loads(Path(command[command.index("--output-schema") + 1]).read_text())
        assert "mining" in schema["required"]
        assert schema["$defs"]["MiningOuting"]["additionalProperties"] is False
        assert MINE_COPPER_METRIC in kwargs["input"]
        Path(command[command.index("-o") + 1]).write_text(json.dumps(inferred), encoding="utf-8")

    monkeypatch.setattr(cli.subprocess, "run", fake_model)
    assert cli.main(["plan", str(source)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["source_text"] == raw and result["unrecognized"] == inferred["unrecognized"]
    assert result.get("mining") == inferred["mining"]
    plan = SeasonPlan.model_validate(result)
    assert plan.mining_targets == ({MINE_COPPER_METRIC: 2} if explicit else {})
