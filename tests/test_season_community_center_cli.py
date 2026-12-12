"""Exercise the CLI and its production loop against an isolated synthetic world."""

import json
from contextlib import asynccontextmanager
from copy import deepcopy

import pytest

from stardew_agent.season import cli
from stardew_agent.season.contracts import SPRING_5_HARVEST_METRIC
from stardew_agent.season_community_center_flow import INTRO_METRIC, SCROLL_METRIC
from stardew_agent.season_loop import SeasonLoop

from test_season_community_center import BUS, DAY, END, ENTRY, TOWN, initial_state
from test_season_community_center_flow import CROP, FARM, FARM_EXIT, goal, plan_for
from test_season_community_scroll import DOOR, NOTE, SCROLL
from test_season_loop import World


@pytest.fixture
def host(monkeypatch):
    def connect(world):
        @asynccontextmanager
        async def stdio(parameters):
            yield None, None

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                pass

            async def initialize(self):
                pass

            async def call_tool(self, tool, arguments):
                return await world.call(tool, arguments)

        monkeypatch.setattr(cli, "stdio_client", stdio)
        monkeypatch.setattr(cli, "ClientSession", lambda *_: Client())

    return connect


@pytest.mark.parametrize("scenario", ["story", "harvest", "disconnect", "missing_receipt", "rain", "late_opening"])
def test_cli_composes_community_center_progress(tmp_path, capsys, host, scenario, monkeypatch):
    world = World()
    world.state.update(initial_state())
    world.state["player"].update(BUS)
    event = world.state["social"]["event_state"]
    flags = world.state["social"]["progression"]
    flags.update(community_center_scroll_seen=False, community_center_wizard_letter="none",
                 community_center_town_raining=scenario == "rain")
    goals = [goal("intro", INTRO_METRIC)]
    if scenario != "late_opening":
        goals.append(goal("scroll", SCROLL_METRIC, "Spring 6, Year 1"))
    goals.append(goal("donation", "unsupported_community_center_bundle_donated", None))
    if scenario == "harvest":
        goals.insert(0, goal("harvest", SPRING_5_HARVEST_METRIC))
        world.state.update(map_id="Farm", exits=[FARM_EXIT],
                           tiles=[{**FARM, "crop": CROP, "same_frame": True, "in_bounds": True}])
        world.state["player"].update(FARM)
    plan = plan_for(*goals)
    plan_path = tmp_path / "guide.json"
    plan_path.write_text(plan.model_dump_json(), encoding="utf-8")
    journal = tmp_path / "run.sqlite"
    args = ["run", "--backend", "fake", "--run-id", "story", "--journal", str(journal)]
    host(world)

    def play_intro():
        world.state["player"].update(END)
        world.state.update(map_id="Town", menu=None, menu_state=None, exits=[{**DOOR, "target": END}])
        flags.update(community_center_intro_seen=True, community_center_available=True)
        event.update(active=False, controllable=True, event_id=None, page_id=None, options=[])

    def apply(tool, args):
        if tool == "farm_harvest":
            world.state["tiles"][0]["crop"] = None
            world.state["inventory"]["items"].append({"item_id": "(O)24", "quantity": 1, "slot": 0, "quality": 0})
        elif tool == "travel_to":
            target = args["target"]
            world.state.update(map_id=target["map_id"], tiles=[], exits=[])
            world.state["player"].update(target)
            if target == BUS:
                world.state["exits"] = [ENTRY]
            elif target == TOWN:
                event.update(active=True, event_id="611439", controllable=False, page_id="intro",
                             options=[{"id": "continue", "available": True}])
                world.state.update(menu="DialogueBox", menu_state={"id": "intro", "kind": "dialogue"})
            else:
                assert target == DOOR["destination"]
                world.state["interactions"] = [NOTE]
        elif tool == "event_choose":
            play_intro()
        elif tool == "interact":
            assert args["target"] == SCROLL and args["object_id"] == NOTE["id"]
            flags.update(community_center_scroll_seen=True, community_center_wizard_letter="scheduled",
                         bundle_page={"page_id": "scroll", "bundle_id": None, "can_donate": False})
            world.state.update(menu="JunimoNoteMenu", menu_state={
                "id": "scroll", "kind": "JunimoNoteMenu", "object_id": NOTE["id"], "closable": True,
            })
            event["controllable"] = False
            if scenario == "missing_receipt":
                raise ConnectionError("scroll took effect before the response was lost")
        elif tool == "menu_close":
            assert args["menu_id"] == "scroll"
            world.state.update(menu=None, menu_state=None)
            flags["bundle_page"] = None
            event["controllable"] = True
        else:
            pytest.fail(f"unexpected write {tool}")

    world.apply = apply
    if scenario == "disconnect":
        call = world.call
        interrupted = False

        async def lose_first_post_scroll_sample(tool, args):
            nonlocal interrupted
            if tool == "observe" and world.state["menu"] == "JunimoNoteMenu" and not interrupted:
                interrupted = True
                raise ConnectionError("scroll receipt arrived before the transport was lost")
            return await call(tool, args)

        monkeypatch.setattr(world, "call", lose_first_post_scroll_sample)
    loop = SeasonLoop(world.call, journal, run_id="story")
    if scenario == "harvest":
        # The day scheduler has already admitted Spring 5 with a verified Spring 1 plot.
        before = {**deepcopy(world.state), "game_date": "Spring 1, Year 1", "seq": 1}
        before["tiles"][0]["crop"] = None
        before["inventory"]["items"] = [{"item_id": "(O)472", "quantity": 1, "slot": 0, "quality": 0}]
        after = {**deepcopy(world.state), "game_date": before["game_date"], "seq": 2}
        rows = []
        loop._append(rows, before, "started", after=before, goals=plan.model_dump(mode="json"))
        plant = loop._append(rows, before, "intent", intent={"goal_id": "plant", "operation_id": "plant"},
                             tool="farm_plant", before=before,
                             arguments={"target": FARM, "seed_id": "(O)472", "operation_id": "plant"})
        loop._append(rows, after, "observed", intent=plant, tool="farm_plant", verified_by="observation", after=after)
        world.state["seq"] = 3
        loop._append(rows, world.state, "resumed", after=world.state)
    elif scenario == "late_opening":
        event.update(active=True, event_id="611439", controllable=False, page_id=None, options=[])
        world.state.update(map_id="Town", menu=None, menu_state=None)
        world.state["player"].update(TOWN)
        call = world.call

        async def finish_while_waiting(tool, args):
            if tool == "observe" and world.state["seq"] == 1:
                play_intro()
            return await call(tool, args)

        monkeypatch.setattr(world, "call", finish_while_waiting)

    code = cli.main([*args, str(plan_path)])
    report = json.loads(capsys.readouterr().out)
    if scenario == "rain":
        assert code == 3 and report["execution"]["reason"] == "community_center_defer_deadline_passed"
        assert {goal["id"]: goal["status"] for goal in report["progress"]["goals"]} == {
            "intro": "pending", "scroll": "pending", "donation": "unsupported",
        }
        assert not world.writes
        assert not any(row["status"] == "completed" for row in loop.records())
        return
    if scenario in {"disconnect", "missing_receipt"}:
        assert code == 3 and report["execution"]["reason"] == "disconnected"
        assert {goal["id"]: goal["status"] for goal in report["progress"]["goals"]} == {
            "intro": "achieved", "scroll": "pending", "donation": "unsupported",
        }
        resume_code = cli.main(args)
        report = json.loads(capsys.readouterr().out)
        if scenario == "missing_receipt":
            assert resume_code == 3 and report["execution"]["reason"] == "effect_unverified"
            assert [tool for tool, _ in world.writes].count("interact") == 1
            return
        assert resume_code == 0, report["execution"]
    else:
        assert code == 0, report["execution"]
    assert report["execution"] == {"status": "completed", "scope": "community_center", "game_date": DAY}
    assert report["season_completion"] == "not_evaluated"
    assert {goal["id"]: goal["status"] for goal in report["progress"]["goals"]} == {
        goal.id: "unsupported" if goal.id == "donation" else "achieved" for goal in plan.goals
    }
    tools = [tool for tool, _ in world.writes]
    expected = ["travel_to", "event_choose", "travel_to", "interact", "menu_close"]
    if scenario == "harvest":
        expected = ["farm_harvest", "travel_to", *expected]
    elif scenario == "late_opening":
        expected = []
    assert tools == expected
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == report
    assert [tool for tool, _ in world.writes] == expected

    rows = tmp_path / "run.jsonl"
    rows.write_text("".join(json.dumps(row) + "\n" for row in loop.records()), encoding="utf-8")
    assert cli.main(["progress", str(plan_path), "--records", str(rows), "--run-id", "story",
                     "--save-id", "save", "--farmer-id", "farmer", "--game-date", DAY]) == 0
    assert json.loads(capsys.readouterr().out) == report["progress"]


def test_early_willy_remains_done_when_story_defers(tmp_path, capsys, host):
    world = World()
    day_two = "Spring 2, Year 1"
    world.state.update(initial_state(), game_date=day_two, map_id="Beach", menu="DialogueBox",
                       menu_state={"id": "willy", "kind": "dialogue"})
    world.state["player"].update(map_id="Beach", x=38, y=0)
    event = world.state["social"]["event_state"]
    event.update(active=True, event_id="739330", page_id="willy", controllable=False,
                 options=[{"id": "continue", "available": True}])

    def finish_willy(tool, args):
        assert tool == "event_choose" and args["page_id"] == "willy"
        world.state["inventory"]["items"].append({"item_id": "(T)BambooPole", "quantity": 1, "slot": 0})
        world.state["social"]["progression"]["willy_intro_seen"] = True
        event.update(active=False, event_id=None, controllable=True)
        world.state.update(menu=None, menu_state=None)

    world.apply = finish_willy
    host(world)
    plan = plan_for(goal("willy", "bamboo_pole_received", day_two), goal("intro", INTRO_METRIC))
    source = tmp_path / "plan.json"
    source.write_text(plan.model_dump_json(), encoding="utf-8")
    args = ["run", "--backend", "fake", "--run-id", "early", "--journal", str(tmp_path / "early.sqlite")]
    for command in ([*args, str(source)], args):
        assert cli.main(command) == 3
        report = json.loads(capsys.readouterr().out)
        assert report["execution"]["reason"] == "community_center_defer_before_spring_5"
        assert [goal["status"] for goal in report["progress"]["goals"]] == ["achieved", "pending"]
    assert [tool for tool, _ in world.writes] == ["event_choose"]


def test_progress_checks_each_story_deadline_and_snapshot_identity(tmp_path, capsys):
    world = World()
    base = {**world.state, **initial_state()}
    day_six = "Spring 6, Year 1"
    on_time = deepcopy(base)
    on_time["seq"] = 1
    on_time["social"]["progression"].update(community_center_intro_seen=True, community_center_available=True)
    late = deepcopy(on_time)
    late.update(seq=2, game_date=day_six)
    late["social"]["progression"].update(
        community_center_scroll_seen=True, community_center_wizard_letter="mailbox",
        bundle_page={"can_donate": True},
    )
    plan = plan_for(goal("intro", INTRO_METRIC), goal("scroll", SCROLL_METRIC),
                    goal("bundles", "unsupported_community_center_bundle_donated"))
    source = tmp_path / "plan.json"
    source.write_text(plan.model_dump_json(), encoding="utf-8")
    loop = SeasonLoop(world.call, tmp_path / "progress.sqlite", run_id="proof", mode="synthetic")
    rows = []
    loop._append(rows, base, "started", after=base, goals=plan.model_dump(mode="json"))
    loop._append(rows, on_time, "observed", after=on_time)
    loop._append(rows, late, "completed", after=late)
    records = tmp_path / "proof.jsonl"
    args = ["progress", str(source), "--records", str(records), "--run-id", "proof",
            "--save-id", "save", "--farmer-id", "farmer", "--game-date", day_six]

    def statuses():
        records.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        assert cli.main(args) == 0
        return [goal["status"] for goal in json.loads(capsys.readouterr().out)["goals"]]

    assert statuses() == ["achieved", "achieved_late", "unsupported"]
    rows[-1]["evidence"]["after"]["player"]["farmer_id"] = "other"
    assert statuses() == ["achieved", "overdue", "unsupported"]
    rows[-1]["evidence"]["after"]["player"]["farmer_id"] = "farmer"
    rows[-1]["evidence"]["after"]["social"]["progression"]["community_center_wizard_letter"] = None
    assert statuses() == ["achieved", "overdue", "unsupported"]


def test_old_terminal_without_story_proof_stays_unchanged(tmp_path, capsys, host):
    world = World()
    world.state.update(initial_state(), seq=1)
    world.state["player"].update(BUS)
    plan = plan_for(goal("intro", INTRO_METRIC))
    journal = tmp_path / "legacy.sqlite"
    loop = SeasonLoop(world.call, journal, run_id="legacy", mode="synthetic")
    original = []
    loop._append(original, world.state, "started", after=deepcopy(world.state), goals=plan.model_dump(mode="json"))
    loop._append(original, world.state, "completed", after=deepcopy(world.state))
    host(world)

    assert cli.main(["run", "--backend", "fake", "--run-id", "legacy", "--journal", str(journal)]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["execution"]["reason"] == "community_center_completion_unverified"
    assert report["progress"]["goals"][0]["status"] == "pending"
    assert loop.records() == original
    assert not world.writes
