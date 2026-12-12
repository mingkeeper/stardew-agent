"""Run the production CLI and SeasonLoop with a persistent synthetic stdio game."""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from mcp import StdioServerParameters
from pydantic import ValidationError

from stardew_agent.season import cli
from stardew_agent.season.contracts import MOUNTAIN_FISH_METRIC, SPRING_5, SPRING_5_HARVEST_METRIC, SeasonPlan
from stardew_agent.season.mine_progress import MINE_METRIC
from stardew_agent.season_community_center_flow import INTRO_METRIC
from stardew_agent.season_loop import SeasonLoop, day_index

from test_season_community_center_flow import goal, plan_for
from test_season_m2_fishing import FarmFishingWorld, date
from test_season_spring_planting import OLD_CROP, row_at


def seed_original_crop(loop, plan, day, outing):
    game = FarmFishingWorld(outing_day=outing, jobs=False, case="full")
    game.state.update(game_date=date(day), seq=2)
    before = {**deepcopy(game.state), "game_date": date(1), "seq": 1}
    before["inventory"]["items"] = [{"item_id": "(O)472", "quantity": 1, "slot": 0, "quality": 0}]
    row_at(before, OLD_CROP)["crop"] = None
    planted = {**deepcopy(game.state), "game_date": date(1)}
    rows = []
    loop._append(rows, before, "started", after=before, goals=plan.model_dump(mode="json"))
    intent = loop._append(rows, before, "intent", intent={"goal_id": "plant", "operation_id": "plant"},
                          tool="farm_plant", before=before,
                          arguments={"target": OLD_CROP, "seed_id": "(O)472", "operation_id": "plant"})
    loop._append(rows, planted, "observed", intent=intent, tool="farm_plant", verified_by="observation", after=planted)
    loop._append(rows, game.state, "resumed", after={**game.state, "seq": 0})


@pytest.mark.parametrize(("case", "day", "outing", "code", "quantity", "casts"), [
    ("double", 2, 2, 0, 2, 1),
    ("shipping", 2, 2, 0, 2, 2),
    ("farm", 2, 2, 0, 2, 2),
    ("late", 2, 2, 3, 0, 0),
    ("bad_catch", 2, 2, 3, 0, 1),
    ("late_story", 5, 5, 3, 0, 0),
    ("story", 5, 5, 0, 2, 2),
    ("future", 2, 3, 3, 0, 0),
    ("single_later", 3, 3, 0, 2, 2),
])
def test_scheduled_fishing_through_stdio(tmp_path, monkeypatch, capsys, case, day, outing, code, quantity, casts):
    fishing = goal("catch", MOUNTAIN_FISH_METRIC, date(outing))
    fishing["success"] = [{"metric": MOUNTAIN_FISH_METRIC, "operator": "gte", "value": 2}]
    goals = [fishing]
    if case == "farm":
        water = goal("water", "spring_2_parsnip_tiles_watered", date(2))
        water["success"][0]["value"] = 1
        goals.append(water)
    if case == "story":
        goals.append(goal("harvest", SPRING_5_HARVEST_METRIC, SPRING_5))
    if case in {"story", "late_story"}:
        goals.append(goal("intro", INTRO_METRIC, SPRING_5))
    document = {**plan_for(*goals).model_dump(), "source_text": f"春 {outing} 去山湖钓到至少两条鱼。",
                "fishing": {"goal_id": "catch", "outing_date": date(outing), "ship_surplus": case == "shipping"}}
    plan = SeasonPlan.model_validate(document)
    source = tmp_path / "plan.json"
    source.write_text(plan.model_dump_json(), encoding="utf-8")
    journal = tmp_path / "run.sqlite"
    world = tmp_path / "world.json"
    fixture = Path(__file__).parent / "fixtures" / "season_fishing_cli_stdio.py"

    def parameters(backend, owner):
        assert backend == "fake" and owner is None
        return StdioServerParameters(command=sys.executable, args=[str(fixture), str(world), str(day), case])

    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    args = ["run", "--backend", "fake", "--run-id", "fishing", "--journal", str(journal)]
    loop = SeasonLoop(parameters, journal, run_id="fishing", mode="synthetic")
    if case in {"farm", "story"}:
        seed_original_crop(loop, plan, day, outing)

    if case == "shipping":
        for command in ([*args, str(source)], args):
            assert cli.main(command) == 3
            paused = json.loads(capsys.readouterr().out)
            assert paused["execution"]["reason"] == "disconnected"
        command = args
    else:
        command = [*args, str(source)]

    actual = cli.main(command)
    report = json.loads(capsys.readouterr().out)
    assert actual == code, report["execution"]
    fishing = report["progress"]["fishing"]
    assert fishing["verified_catches"] == quantity
    assert fishing["operation_id"] == "fishing:mountain_fishing:catch"
    status = {goal["id"]: goal["status"] for goal in report["progress"]["goals"]}
    assert status["catch"] == ("achieved" if quantity else "pending")
    assert report["execution"]["game_date"] == date(day + (case == "shipping"))
    effects = json.loads(world.read_text())["writes"]
    writes = [row[1] for row in effects]
    assert writes.count("fish_once") == casts
    if case == "farm":
        assert writes.index("farm_water") < writes.index("fish_once")
        assert status["water"] == "achieved"
    if case == "shipping":
        assert writes.count("farm_ship") == 2 and writes.count("farm_settle") == 1
        assert fishing["settlement"]["shipping_income"] == 330
        assert fishing["settlement"]["fish_income"] is None
        income = fishing["income_evidence"]
        assert income["shipment_status"] == "verified"
        assert income["settlement_status"] == "verified"
        assert income["attribution_reason"] == "mixed_shipping_manifest"
        assert income["fish_income"] is None
        assert sum(row["quantity"] for row in income["shipped"]) == 2
        assert all(row["quantity"] >= 1 for row in income["retained"])
    else:
        assert not {"farm_ship", "farm_sleep", "farm_settle"} & set(writes)
        assert fishing["income_evidence"]["shipment_status"] == "not_authorized"
    if case == "story":
        assert writes.index("farm_harvest") < writes.index("fish_once") < writes.index("event_choose")
        assert writes[-1] == "event_choose"
        assert status["harvest"] == status["intro"] == "achieved"
    if case == "bad_catch":
        assert report["execution"]["reason"] == "fishing_catch_unverified"
        assert cli.main(args) == 3
        assert json.loads(world.read_text())["writes"] == effects
        capsys.readouterr()
    if case == "late_story":
        assert report["execution"]["reason"] == "m2_fishing_target_unmet"
        assert status["intro"] == "pending"
        assert not writes
    if not code:
        assert cli.main(args) == 0
        assert json.loads(capsys.readouterr().out) == report
        assert json.loads(world.read_text())["writes"] == effects

    if quantity:
        rows = loop.records()
        record = next(row for row in rows if row["status"] == "receipt"
                      and row["evidence"]["receipt"].get("reason") == "fish_caught")
        rows.remove(record)
        export = tmp_path / "progress.jsonl"
        export.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        first = rows[0]
        assert cli.main(["progress", str(source), "--records", str(export), "--run-id", "fishing",
                         "--save-id", first["save_id"], "--farmer-id", first["farmer_id"],
                         "--game-date", report["execution"]["game_date"]]) == 0
        progress = json.loads(capsys.readouterr().out)
        assert next(goal["status"] for goal in progress["goals"] if goal["id"] == "catch") != "achieved"

    if case == "shipping":
        checkpoint = json.loads(world.read_text())
        checkpoint["state"]["game_date"] = date(day)
        world.write_text(json.dumps(checkpoint), encoding="utf-8")
        assert cli.main(args) == 3
        assert json.loads(capsys.readouterr().out)["execution"]["reason"] == "date_mismatch"
        assert json.loads(world.read_text())["writes"] == effects


def itinerary_document(*, partial=False, harvest=True):
    goals = []
    # The bookings are supplied out of order to exercise calendar ordering.
    for day in (4, 2, 3):
        row = goal(f"catch_{day}", MOUNTAIN_FISH_METRIC, date(day))
        row["success"][0].update(operator="gte", value=2 if day == 3 and partial else 1)
        goals.append(row)
    if harvest:
        goals.extend([goal("harvest", SPRING_5_HARVEST_METRIC, SPRING_5), goal("intro", INTRO_METRIC, SPRING_5),
                      goal("mine", MINE_METRIC, SPRING_5)])
    return {**plan_for(*goals).model_dump(), "source_text": "春二至春四每天按明示数量钓山湖鱼。",
            "fishing_itinerary": [{"goal_id": f"catch_{day}", "outing_date": date(day), "ship_surplus": day != 3}
                                  for day in (4, 2, 3)]}


@pytest.mark.parametrize(("case", "reason", "date_reached", "third_day_catches"), [
    ("itinerary", None, 5, 1),
    ("itinerary_partial", "m2_fishing_target_unmet", 5, 1),
    ("itinerary_missing_receipt", "effect_unverified", 3, 0),
    ("itinerary_unsettled", "fishing_settlement_menu_unverified", 5, 1),
])
def test_multi_day_fishing_through_stdio(tmp_path, monkeypatch, capsys, case, reason, date_reached, third_day_catches):
    unsettled = case.endswith("unsettled")
    document = itinerary_document(partial=case.endswith("partial"))
    if unsettled:
        document["spring_daily_until"] = date(12)
        document["end_date"] = date(12)
    plan = SeasonPlan.model_validate(document)
    source = tmp_path / "plan.json"
    source.write_text(plan.model_dump_json(), encoding="utf-8")
    journal = tmp_path / "run.sqlite"
    world = tmp_path / "world.json"
    fixture = Path(__file__).parent / "fixtures" / "season_fishing_cli_stdio.py"
    monkeypatch.setattr(cli, "_mcp_parameters", lambda backend, owner: StdioServerParameters(
        command=sys.executable, args=[str(fixture), str(world), "2", case],
    ))
    loop = SeasonLoop(None, journal, run_id="itinerary")
    seed_original_crop(loop, plan, 2, 2)
    args = ["run", "--backend", "fake", "--run-id", "itinerary", "--journal", str(journal)]
    command = [*args, str(source)]
    pauses = 0
    for _ in range(4):
        code = cli.main(command)
        report = json.loads(capsys.readouterr().out)
        if report["execution"].get("reason") != "disconnected":
            break
        pauses += 1
        command = args
    assert pauses == (2 if case.endswith("missing_receipt") else 1), report["execution"]
    assert report["execution"].get("reason") == reason and code == (3 if reason else 0), report["execution"]
    assert report["execution"]["game_date"] == date(date_reached)
    progress = report["progress"]
    days = progress["fishing_itinerary"]
    assert [row["verified_catches"] for row in days] == [2, third_day_catches, int(date_reached == 5)]
    assert [row["operation_id"] for row in days] == [
        f"itinerary:mountain_fishing:catch_{day}:{day_index(date(day))}" for day in (2, 3, 4)
    ]
    assert days[0]["settlement"]["settlement_date"] == date(3)
    assert days[1]["settlement"] is None
    if date_reached == 5 and not unsettled:
        assert days[2]["settlement"]["settlement_date"] == date(5)
        assert days[0]["settlement"]["settlement_id"] != days[2]["settlement"]["settlement_id"]
    if unsettled:
        assert days[2]["settlement"] is None
        assert progress["spring_daily"]["status"] == "pending"
    statuses = {row["id"]: row["status"] for row in progress["goals"]}
    assert statuses["catch_2"] == "achieved"
    assert statuses["catch_3"] == ("achieved" if not reason or unsettled else "overdue" if date_reached == 5 else "pending")
    assert statuses["intro"] == ("pending" if reason else "achieved")
    assert statuses["mine"] == statuses["intro"]
    effects = json.loads(world.read_text())["writes"]
    assert [day for day, tool, _ in effects if tool == "fish_once"] == ([2, 3, 4] if date_reached == 5 else [2, 3])
    assert [day for day, tool, _ in effects if tool == "farm_ship"] == ([2, 4] if date_reached == 5 else [2])
    assert next(tool for day, tool, _ in effects if day == 3) == "farm_settle"
    if date_reached == 5 and not unsettled:
        assert next(tool for day, tool, _ in effects if day == 5) == "farm_settle"
        assert statuses["harvest"] == "achieved"
    if unsettled:
        assert not any(day >= 5 for day, _, _ in effects)
    if not reason:
        actions = [tool for day, tool, _ in effects if day == 5]
        assert actions.index("farm_settle") < actions.index("farm_harvest") < actions.index("event_choose")
        assert actions.index("event_choose") < actions.index("mine_transition")
    else:
        assert not any(tool == "mine_transition" for _, tool, _ in effects)
    assert cli.main(args) == code
    assert json.loads(capsys.readouterr().out) == report
    assert json.loads(world.read_text())["writes"] == effects
    rows = loop.records()
    assert sum(row["status"] == "completed" for row in rows) == (reason is None)
    first = rows[0]
    export = tmp_path / "progress.jsonl"
    export.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert cli.main(["progress", str(source), "--records", str(export), "--run-id", "itinerary",
                     "--save-id", first["save_id"], "--farmer-id", first["farmer_id"], "--game-date", date(date_reached)]) == 0
    assert json.loads(capsys.readouterr().out) == progress


def test_itinerary_without_overnight_authority_pauses(tmp_path, monkeypatch, capsys):
    document = itinerary_document(harvest=False)
    for booking in document["fishing_itinerary"]:
        booking["ship_surplus"] = False
    source = tmp_path / "plan.json"
    source.write_text(SeasonPlan.model_validate(document).model_dump_json(), encoding="utf-8")
    world, journal = tmp_path / "world.json", tmp_path / "run.sqlite"
    fixture = Path(__file__).parent / "fixtures" / "season_fishing_cli_stdio.py"
    monkeypatch.setattr(cli, "_mcp_parameters", lambda backend, owner: StdioServerParameters(
        command=sys.executable, args=[str(fixture), str(world), "2", "itinerary"],
    ))
    assert cli.main(["run", str(source), "--backend", "fake", "--run-id", "itinerary", "--journal", str(journal)]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["execution"]["reason"] == "m2_fishing_day_unreachable"
    assert [row["verified_catches"] for row in report["progress"]["fishing_itinerary"]] == [2, 0, 0]
    assert all(tool != "farm_sleep" for _, tool, _ in json.loads(world.read_text())["writes"])


@pytest.mark.parametrize("invalid", ["duplicate_goal", "duplicate_date", "spring5", "single_and_multi", "unspecified_shipping"])
def test_itinerary_requires_unambiguous_day_and_authorization(invalid):
    document = itinerary_document()
    first, second, _ = document["fishing_itinerary"]
    if invalid == "duplicate_goal":
        first["goal_id"] = second["goal_id"]
    elif invalid == "duplicate_date":
        first["outing_date"] = second["outing_date"]
    elif invalid == "spring5":
        first["outing_date"] = SPRING_5
    elif invalid == "single_and_multi":
        document["fishing"] = first
    else:
        del first["ship_surplus"]
    with pytest.raises(ValidationError):
        SeasonPlan.model_validate(document)


@pytest.mark.parametrize("explicit", [True, False])
def test_itinerary_plan_entrypoint_keeps_unstated_daily_quantities(tmp_path, monkeypatch, capsys, explicit):
    raw = ("春二山湖一条，可出货多余鱼；春三山湖一条，留包；春四山湖一条，可出货多余鱼。"
           if explicit else "春二至春四山湖累计三条，哪天几条未定。")
    source = tmp_path / "guide.txt"
    source.write_text(raw, encoding="utf-8")
    inferred = itinerary_document(harvest=False)
    del inferred["source_text"]
    if not explicit:
        inferred.update(fishing=None, fishing_itinerary=None, goals=[], unrecognized=[raw])

    def fake_model(command, **kwargs):
        schema = json.loads(Path(command[command.index("--output-schema") + 1]).read_text())
        assert "fishing_itinerary" in schema["required"]
        assert "ship_surplus" in schema["$defs"]["MountainFishing"]["required"]
        assert "多日数量不能拆分自累计目标" in kwargs["input"]
        Path(command[command.index("-o") + 1]).write_text(json.dumps(inferred), encoding="utf-8")

    monkeypatch.setattr(cli.subprocess, "run", fake_model)
    assert cli.main(["plan", str(source)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["source_text"] == raw
    assert "fishing" not in result
    assert result.get("fishing_itinerary") == inferred["fishing_itinerary"]
    assert result["unrecognized"] == inferred["unrecognized"]
