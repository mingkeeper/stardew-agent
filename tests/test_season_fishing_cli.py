"""Run the production CLI and SeasonLoop with a persistent synthetic stdio game."""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent.season import cli
from stardew_agent.season.contracts import MOUNTAIN_FISH_METRIC, SPRING_5, SPRING_5_HARVEST_METRIC, SeasonPlan
from stardew_agent.season_community_center_flow import INTRO_METRIC
from stardew_agent.season_loop import SeasonLoop

from test_season_community_center_flow import goal, plan_for
from test_season_m2_fishing import FarmFishingWorld, date
from test_season_spring_planting import OLD_CROP, row_at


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
    else:
        assert not {"farm_ship", "farm_sleep", "farm_settle"} & set(writes)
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
