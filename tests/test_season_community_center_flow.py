"""Exercise the harvest-to-story handoff using the production SeasonLoop."""

import asyncio
from copy import deepcopy

import pytest

from stardew_agent import season_community_center, season_community_center_defer
from stardew_agent.season.contracts import SPRING_5_HARVEST_METRIC, SeasonPlan
from stardew_agent.season.harvest_progress import spring5_harvest_evidence
from stardew_agent.season_community_center_defer import make_community_center_defer_decider
from stardew_agent.season_community_center_flow import INTRO_METRIC, SCROLL_METRIC, make_community_center_decider
from stardew_agent.season_loop import SeasonLoop
from stardew_agent.season_m1_willy import make_m1_willy_shopping_decider
from stardew_agent.season_m2_farm import decide_m2_farm

from test_season_community_center import BUS, DAY, END, ENTRY, INTERIOR, PLAN, TOWN, initial_state
from test_season_community_scroll import DOOR, NOTE, SCROLL
from test_season_loop import World

pytestmark = pytest.mark.anyio

FARM = {"map_id": "Farm", "x": 3, "y": 2}
FARM_EXIT = {"target": {**FARM, "x": 80}, "destination": BUS, "available": True}
CROP = {"crop_id": "(O)472", "fully_grown": True, "dead": False}
HOUSE = {"map_id": "FarmHouse", "x": 4, "y": 6}
BED = {**HOUSE, "x": 9}
DAY6 = "Spring 6, Year 1"


def goal(goal_id, metric, deadline=DAY):
    return {**PLAN["goals"][0], "id": goal_id, "deadline": deadline,
            "success": [{"metric": metric, "operator": "eq", "value": True}]}


def plan_for(*goals):
    return SeasonPlan.model_validate({**PLAN, "start_date": None, "goals": list(goals)})


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.parametrize("scenario", [
    "normal", "rain", "early", "late", "late_page", "resume_scroll", "intro_only",
    "overnight_rain", "overnight_late", "overnight_early", "overnight_unapproved",
    "overnight_deadline", "overnight_sleep_lost", "overnight_entry_lost", "overnight_wrong_date", "overnight_wait",
    "overnight_wait_denied", "overnight_wait_revoked", "overnight_wait_frozen", "overnight_wait_timeout",
    "overnight_wait_weather", "overnight_wait_epoch", "overnight_wait_identity", "overnight_wait_date",
])
async def test_harvest_and_story_share_one_durable_run(tmp_path, monkeypatch, scenario):
    monkeypatch.setattr(season_community_center, "_PAGE_POLL_SECONDS", 0.005)
    monkeypatch.setattr(season_community_center, "_PAGE_WAIT_SECONDS", 0.08 if scenario == "late_page" else 0.5)
    overnight = scenario.startswith("overnight_")
    wait_enabled = scenario.startswith("overnight_wait")
    if wait_enabled:
        monkeypatch.setattr(season_community_center_defer, "_MORNING_POLL_SECONDS", 0.005)
        monkeypatch.setattr(season_community_center_defer, "_MORNING_WAIT_SECONDS",
                            0.06 if scenario == "overnight_wait_timeout" else 0.5)
        monkeypatch.setattr(season_community_center_defer, "_CLOCK_IDLE_SECONDS",
                            0.04 if scenario == "overnight_wait_frozen" else 0.3)
    deadline = DAY6 if overnight and scenario != "overnight_deadline" else DAY
    story_goals = [goal("intro", INTRO_METRIC, deadline)]
    if scenario != "intro_only":
        story_goals.append(goal("scroll", SCROLL_METRIC, deadline))
    if scenario == "overnight_unapproved":
        story_goals.append(goal("pending_fishing", "fish_caught"))
    plan = plan_for(goal("harvest", SPRING_5_HARVEST_METRIC), *story_goals)
    state = World().state
    home_exit = {"target": {**FARM, "x": 6}, "destination": HOUSE, "available": True}
    state.update(initial_state(), map_id="Farm", exits=[FARM_EXIT, home_exit],
                 game_time={"early": 750, "overnight_early": 750, "late": 1310, "overnight_late": 1310}.get(scenario, 900),
                 tiles=[{**FARM, "crop": CROP, "same_frame": True, "in_bounds": True}])
    state["player"].update(FARM)
    progress = state["social"]["progression"]
    progress.update(
        community_center_town_raining=wait_enabled or scenario in {
            "rain", "overnight_rain", "overnight_unapproved", "overnight_deadline",
            "overnight_sleep_lost", "overnight_entry_lost", "overnight_wrong_date",
        },
        community_center_scroll_seen=False, community_center_wizard_letter="none",
    )
    page = 0
    writes = []
    waiting_on_page = False
    delayed_reads = 0
    scroll_receipt = False
    resumed = False
    entry_lost = False
    permissions = []
    weather_samples = []
    wait_checks = []
    wait_reads = []

    async def call(tool, arguments):
        nonlocal page, delayed_reads, scroll_receipt, entry_lost
        if tool == "observe":
            if scroll_receipt and not resumed and scenario == "resume_scroll":
                return {"ok": False, "reason": "sample_timeout"}
            if waiting_on_page and scenario == "late_page" and not resumed:
                delayed_reads += 1
                await asyncio.sleep(0.1)
            if wait_enabled and waiting_on_page and state["game_date"] == DAY6 and page == 0:
                if scenario == "overnight_wait_timeout":
                    await asyncio.sleep(0.12)
                if scenario == "overnight_wait":
                    state["game_time"] = 700 if not wait_reads else 800
                elif scenario not in {"overnight_wait_frozen", "overnight_wait_revoked"}:
                    state["game_time"] = 800
                if state["game_time"] == 800:
                    state["exits"] = [{"target": HOUSE, "destination": FARM, "available": True}]
                if scenario == "overnight_wait_weather":
                    progress["community_center_town_raining"] = True
                if scenario == "overnight_wait_epoch":
                    state["control_epoch"] += 1
                if scenario == "overnight_wait_identity":
                    state["player"]["farmer_id"] = "different farmer"
                if scenario == "overnight_wait_date":
                    state["game_date"] = "Spring 7, Year 1"
                wait_reads.append(state["game_time"])
            state["seq"] += 1
            weather_samples.append((state["game_date"], progress["community_center_town_raining"]))
            if waiting_on_page and page == 1:
                state["social"]["event_state"].update(page_id="intro:1", options=[{"id": "continue", "available": True}])
                state.update(menu="DialogueBox", menu_state={"id": "intro:1", "kind": "dialogue"})
            return {"ok": True, "observation": deepcopy(state)}

        if tool == "farm_details":
            assert arguments == {"section": "shipping"} and state["map_id"] == "FarmHouse"
            shipping = state["menu"] == "ShippingMenu"
            return {"ok": True, "section": "shipping", "day": 4 if state["game_date"] == DAY else 5,
                    "map_id": "FarmHouse", "menu_id": "shipping" if shipping else None,
                    "data": {"bed": BED, "pending_settlement": shipping, "settlement_ready": shipping}}

        writes.append((tool, deepcopy(arguments)))
        event = state["social"]["event_state"]
        reason = "applied"
        status = "succeeded"
        if tool == "farm_harvest":
            assert arguments["target"] == FARM
            state["tiles"][0]["crop"] = None
            state["inventory"]["items"].append({"item_id": "(O)24", "quantity": 1, "slot": 0, "quality": 0})
        elif tool == "travel_to":
            target = arguments["target"]
            state["player"].update(target)
            state.update(map_id=target["map_id"], tiles=[], exits=[])
            if target == HOUSE:
                state["exits"] = [{"target": HOUSE, "destination": FARM, "available": True}]
            elif target == FARM:
                state["exits"] = [FARM_EXIT, home_exit]
            elif target == BUS:
                state["exits"] = [ENTRY]
            elif target == TOWN:
                page = 1
                event.update(active=True, event_id="611439", controllable=False)
                progress["community_center_available"] = True
                status, reason = "failed", "player_busy"
                if scenario == "overnight_entry_lost" and not entry_lost:
                    entry_lost = True
                    raise ConnectionError("lost Town entry reply after natural event triggered")
            else:
                assert target == DOOR["destination"] and page == 3
                state["interactions"] = [NOTE]
        elif tool == "farm_sleep":
            assert arguments["target"] == BED and arguments["day"] == 4 and state["game_date"] == DAY
            state.update(game_date="Spring 7, Year 1" if scenario == "overnight_wrong_date" else DAY6,
                         game_time=600, menu="ShippingMenu", menu_state={"id": "shipping"})
            event["controllable"] = False
            progress["community_center_town_raining"] = False
            if scenario == "overnight_sleep_lost":
                raise ConnectionError("lost sleep reply after advancing the date")
        elif tool == "farm_settle":
            assert arguments["day"] == 5 and arguments["menu_id"] == "shipping" and state["game_date"] == DAY6
            state.update(menu=None, menu_state=None)
            event["controllable"] = True
            if wait_enabled:
                state["exits"] = []  # Only the fresh 08:00 frame exposes the exit.
        elif tool == "event_choose":
            assert arguments["page_id"] == f"intro:{page}"
            page += 1
            if page == 2:
                state["player"].update(INTERIOR)
                state["map_id"] = INTERIOR["map_id"]
                state["menu_state"]["id"] = "intro:2"
                event["page_id"] = "intro:2"
                reason = "event_page_changed"
            else:
                state["player"].update(END)
                state.update(map_id=END["map_id"], menu=None, menu_state=None, exits=[{**DOOR, "target": END}])
                event.update(active=False, event_id=None, controllable=True, page_id=None)
                progress["community_center_intro_seen"] = True
                reason = "event_finished"
        elif tool == "interact":
            assert arguments["target"] == SCROLL and arguments["object_id"] == NOTE["id"]
            progress.update(community_center_scroll_seen=True, community_center_wizard_letter="scheduled",
                            bundle_page={"page_id": "scroll", "bundle_id": None, "can_donate": False})
            state.update(menu="JunimoNoteMenu", menu_state={
                "id": "scroll", "kind": "JunimoNoteMenu", "object_id": NOTE["id"], "closable": True,
            })
            event["controllable"] = False
            scroll_receipt = True
            reason = "menu_opened"
        else:
            assert tool == "menu_close" and arguments["menu_id"] == "scroll"
            progress["bundle_page"] = None
            state.update(menu=None, menu_state=None)
            event["controllable"] = True
            reason = "menu_closed"
        return {"operation_id": arguments["operation_id"], "status": status, "reason": reason}

    composed = make_community_center_decider(decide_m2_farm)
    if overnight:
        def can_close_day(state, plan, records):
            permissions.append((state["game_date"], state["map_id"]))
            assert spring5_harvest_evidence(records) is not None
            return state["game_date"] == DAY and all(item.id != "pending_fishing" for item in plan.goals)

        def can_wait_for_intro(state, plan, records):
            wait_checks.append(state["game_time"])
            return scenario != "overnight_wait_denied" and (
                scenario != "overnight_wait_revoked" or not wait_reads
            )

        composed = make_community_center_defer_decider(
            composed, can_close_day=can_close_day, can_wait_for_intro=can_wait_for_intro if wait_enabled else None,
        )

    async def decide(state, plan, records, read):
        async def signal(tool, arguments):
            nonlocal waiting_on_page
            waiting_on_page = True
            try:
                return await read(tool, arguments)
            finally:
                waiting_on_page = False

        return await composed(state, plan, records, signal)

    def new_loop():
        return SeasonLoop(call, tmp_path / "flow.sqlite", run_id="spring5", decide=decide, observe_interval=0)

    loop = new_loop()
    # Seed only the prior planting provenance. Spring 5 harvest is executed and verified by SeasonLoop.
    original = {**deepcopy(state), "game_date": "Spring 1, Year 1"}
    before, after = deepcopy(original), deepcopy(original)
    before["seq"], after["seq"] = 1, 2
    before["inventory"]["items"] = [{"item_id": "(O)472", "quantity": 1, "slot": 0, "quality": 0}]
    before["tiles"][0]["crop"] = None
    after["tiles"][0]["crop"] = {**CROP, "fully_grown": False}
    records = []
    loop._append(records, before, "started", goals=plan.model_dump(mode="json"), after=before)
    planted = loop._append(records, before, "intent", intent={"goal_id": "plant", "operation_id": "planted"},
                           tool="farm_plant", before=before,
                           arguments={"target": FARM, "seed_id": "(O)472", "operation_id": "planted"})
    loop._append(records, after, "observed", intent=planted, tool="farm_plant", verified_by="observation", after=after)
    state["seq"] = 3
    loop._append(records, deepcopy(state), "resumed", after=deepcopy(state))

    result = await loop.run(plan)
    if overnight:
        nights = [tool for tool, _ in writes]
        blocked = {
            "overnight_early": "community_center_defer_outside_window",
            "overnight_unapproved": "community_center_defer_rain",
            "overnight_deadline": "community_center_defer_deadline_passed",
            "overnight_wrong_date": "date_mismatch",
        }
        if scenario in blocked:
            assert result["status"] == "paused" and result["reason"] == blocked[scenario]
            assert nights == (
                ["farm_harvest", "travel_to", "farm_sleep"] if scenario == "overnight_wrong_date" else ["farm_harvest"]
            )
            if scenario in {"overnight_early", "overnight_deadline"}:
                assert permissions == []
            return
        if scenario == "overnight_sleep_lost":
            assert result["reason"] == "disconnected" and nights[-1] == "farm_sleep"
            loop = new_loop()
            result = await loop.run(plan)
        assert (DAY, scenario != "overnight_late") in weather_samples and (DAY6, False) in weather_samples
        assert permissions == [(DAY, "Farm"), (DAY, "FarmHouse")]
        if wait_enabled:
            if scenario == "overnight_wait":
                assert wait_checks == [600, 700, 800] and wait_reads == [700, 800]
            else:
                reasons = {
                    "overnight_wait_denied": "community_center_defer_outside_window",
                    "overnight_wait_revoked": "community_center_wait_not_authorized",
                    "overnight_wait_frozen": "community_center_wait_clock_frozen",
                    "overnight_wait_timeout": "community_center_wait_timeout",
                    "overnight_wait_weather": "community_center_wait_weather_changed",
                    "overnight_wait_epoch": "community_center_wait_context_changed",
                    "overnight_wait_identity": "community_center_wait_context_changed",
                    "overnight_wait_date": "community_center_wait_context_changed",
                }
                assert result["status"] == "paused" and result["reason"] == reasons[scenario]
                assert [tool for tool, _ in writes] == ["farm_harvest", "travel_to", "farm_sleep", "farm_settle"]
                if scenario == "overnight_wait_denied":
                    assert wait_reads == []
                elif scenario == "overnight_wait_frozen":
                    assert wait_reads and set(wait_reads) == {600}
                else:
                    # Even a late, otherwise eligible reply must finish and be ignored.
                    assert len(wait_reads) == 1
                return
        else:
            assert result == {"status": "paused", "reason": "community_center_defer_outside_window",
                              "game_date": DAY6, "operation_id": None}
            assert [tool for tool, _ in writes] == ["farm_harvest", "travel_to", "farm_sleep", "farm_settle"]
            state["game_time"] = 900  # Simulate the clock advancing naturally before the host resumes.
            loop = new_loop()
            result = await loop.run(plan)
        if scenario == "overnight_entry_lost":
            assert result["reason"] == "disconnected" and page == 1
            loop = new_loop()
            result = await loop.run(plan)
        assert result == {"status": "completed", "game_date": DAY6}
        assert [tool for tool, _ in writes] == [
            "farm_harvest", "travel_to", "farm_sleep", "farm_settle", "travel_to", "travel_to", "travel_to",
            "event_choose", "event_choose", "travel_to", "interact", "menu_close",
        ]
        assert [args["target"] for tool, args in writes if tool == "travel_to"] == [
            HOUSE, FARM, BUS, TOWN, DOOR["destination"],
        ]
        assert await new_loop().run(plan) == result and len(writes) == 12
        final = loop.records()[-1]["evidence"]["after"]["social"]["progression"]
        assert final["community_center_scroll_seen"] is True and final["community_center_wizard_letter"] == "scheduled"
        return

    if scenario == "late":
        assert result["reason"] == "community_center_defer_outside_window"
        assert [tool for tool, _ in writes] == ["farm_harvest"]
        return

    expected_pause = {"rain": "community_center_defer_rain", "early": "community_center_defer_outside_window",
                      "late_page": "community_center_event_waiting", "resume_scroll": "sample_timeout"}
    if scenario in expected_pause:
        assert result["status"] == "paused" and result["reason"] == expected_pause[scenario]
        assert loop.records()[0]["evidence"]["goals"] == plan.model_dump(mode="json")
        assert not any(row["status"] == "completed" for row in loop.records())
        if scenario in {"rain", "early"}:
            assert [tool for tool, _ in writes] == ["farm_harvest"]
            progress["community_center_town_raining"] = False
            state["game_time"] = 900
        if scenario == "late_page":
            assert [tool for tool, _ in writes] == ["farm_harvest", "travel_to", "travel_to"]
            assert delayed_reads == 1
        resumed = True
        loop = new_loop()
        result = await loop.run(plan)
    assert result == {"status": "completed", "game_date": DAY}
    before_restart = list(writes)
    assert await new_loop().run(plan) == result and writes == before_restart
    expected_writes = ["farm_harvest", "travel_to", "travel_to", "event_choose", "event_choose"]
    if scenario != "intro_only":
        expected_writes += ["travel_to", "interact", "menu_close"]
    assert [tool for tool, _ in writes] == expected_writes
    rows = loop.records()
    assert spring5_harvest_evidence(rows) is not None
    intro_writes = [row for row in rows if row["status"] == "intent" and row["goal_id"] == "intro"]
    scroll_writes = [row for row in rows if row["status"] == "intent" and row["goal_id"] == "scroll"]
    assert [row["evidence"]["tool"] for row in intro_writes] == ["travel_to", "travel_to", "event_choose", "event_choose"]
    if scenario == "intro_only":
        assert scroll_writes == []
        return
    assert [row["evidence"]["tool"] for row in scroll_writes] == ["travel_to", "interact", "menu_close"]
    assert scroll_writes[-1]["evidence"]["before"]["social"]["progression"]["bundle_page"]["can_donate"] is False
    assert rows[-1]["evidence"]["after"]["social"]["progression"]["community_center_wizard_letter"] == "scheduled"


async def test_expired_goals_do_not_complete_from_late_world_state(tmp_path):
    world = World()
    world.state.update(initial_state(), game_date="Spring 6, Year 1")
    world.state["social"]["progression"].update(
        community_center_intro_seen=True, community_center_available=True,
        community_center_scroll_seen=True, community_center_wizard_letter="mailbox",
    )
    loop = SeasonLoop(world.call, tmp_path / "expired.sqlite", run_id="spring6",
                      decide=make_community_center_decider(decide_m2_farm))
    result = await loop.run(plan_for(goal("intro", INTRO_METRIC), goal("scroll", SCROLL_METRIC)))
    assert result["status"] == "paused" and result["reason"] == "community_center_goal_deadline_passed"
    assert not world.writes


async def test_no_story_goal_delegates_to_the_existing_policy(tmp_path):
    world = World()
    called = []

    async def farm(state, plan, records, read):
        called.append(plan.goals[0].id)
        return None

    loop = SeasonLoop(world.call, tmp_path / "farm.sqlite", run_id="farm", decide=make_community_center_decider(farm))
    assert (await loop.run(plan_for(goal("harvest", SPRING_5_HARVEST_METRIC))))["status"] == "completed"
    assert called == ["harvest"]


async def test_scroll_only_does_not_initiate_unrequested_opening(tmp_path):
    world = World()
    world.state.update(initial_state())
    world.state["player"].update(BUS)
    loop = SeasonLoop(world.call, tmp_path / "scroll.sqlite", run_id="scroll",
                      decide=make_community_center_decider(decide_m2_farm))
    result = await loop.run(plan_for(goal("scroll", SCROLL_METRIC)))
    assert result["reason"] == "community_center_scroll_center_unavailable"
    assert not world.writes


async def test_combined_goal_cannot_treat_scroll_as_donation(tmp_path):
    world = World()
    world.state.update(initial_state())
    world.state["social"]["progression"].update(
        community_center_intro_seen=True, community_center_available=True,
        community_center_scroll_seen=True, community_center_wizard_letter="read",
    )
    mixed = goal("scroll_and_donate", SCROLL_METRIC)
    mixed["success"].append({"metric": "community_center_bundle_donated", "operator": "eq", "value": True})
    loop = SeasonLoop(world.call, tmp_path / "mixed.sqlite", run_id="mixed",
                      decide=make_community_center_decider(decide_m2_farm))
    result = await loop.run(plan_for(mixed))
    assert result["status"] == "paused" and result["reason"] == "community_center_goal_unsupported"
    assert not world.writes


async def test_completed_farm_callback_cannot_replace_harvest_evidence(tmp_path):
    world = World()
    world.state.update(initial_state())
    world.state["player"].update(BUS)

    async def farm(state, plan, records, read):
        return None

    loop = SeasonLoop(world.call, tmp_path / "unverified.sqlite", run_id="unverified",
                      decide=make_community_center_decider(farm))
    result = await loop.run(plan_for(goal("harvest", SPRING_5_HARVEST_METRIC), goal("intro", INTRO_METRIC)))
    assert result["status"] == "paused" and result["reason"] == "community_center_harvest_unverified"
    assert not world.writes


async def test_scroll_uses_the_fresh_frame_when_intro_finishes_during_read(monkeypatch):
    monkeypatch.setattr(season_community_center, "_PAGE_POLL_SECONDS", 0)
    world = World()
    world.state.update(initial_state(), map_id="Town", seq=1)
    world.state["player"].update(TOWN)
    world.state["social"]["event_state"].update(active=True, event_id="611439", controllable=False)
    after = deepcopy(world.state)
    after.update(seq=2, exits=[{**DOOR, "target": END}])
    after["player"].update(END)
    after["social"]["event_state"].update(active=False, controllable=True)
    after["social"]["progression"].update(
        community_center_intro_seen=True, community_center_available=True,
        community_center_scroll_seen=False, community_center_wizard_letter="none",
    )

    async def read(tool, arguments):
        assert tool == "observe" and not arguments
        return {"ok": True, "observation": after}

    policy = make_community_center_decider(decide_m2_farm)
    action = await policy(world.state, plan_for(goal("intro", INTRO_METRIC), goal("scroll", SCROLL_METRIC)), [], read)
    assert (action.goal_id, action.tool, action.arguments) == ("scroll", "travel_to", {"target": DOOR["destination"]})


@pytest.mark.parametrize("day", [1, 2])
async def test_early_requested_actions_run_before_the_story_and_are_not_replayed(tmp_path, day):
    world = World()
    date = f"Spring {day}, Year 1"
    world.state.update(initial_state(), game_date=date)
    world.state["player"].update(BUS if day == 1 else {"map_id": "Beach", "x": 38, "y": 0})
    if day == 1:
        world.state.update(map_id="Farm", tiles=[{
            **FARM, "same_frame": True, "in_bounds": True, "has_hoe_dirt": True, "crop": None, "watered": False,
        }])
        world.state["player"].update(FARM, watering_can_water=5)
        world.state["inventory"]["items"] = [{"item_id": "(O)472", "quantity": 1, "slot": 0}]
        plant = goal("plant", "parsnip_tiles_planted", date)
        water = goal("water", "parsnip_tiles_watered", date)
        for farm_goal in (plant, water):
            farm_goal["success"][0]["value"] = 1
        plan = plan_for(plant, water, goal("intro", INTRO_METRIC, None))
    else:
        world.state["map_id"] = "Beach"
        world.state["social"]["event_state"].update(
            active=True, event_id="739330", page_id="willy", controllable=False,
            options=[{"id": "continue", "available": True}],
        )
        world.state.update(menu="DialogueBox", menu_state={"id": "willy", "kind": "dialogue"})
        plan = plan_for(goal("willy", "bamboo_pole_received", date), goal("intro", INTRO_METRIC, None))

    def apply(tool, args):
        if tool == "farm_plant":
            assert args["target"] == FARM
            world.state["inventory"]["items"].clear()
            world.state["tiles"][0]["crop"] = {**CROP, "fully_grown": False}
        elif tool == "farm_water":
            assert args["target"] == FARM
            world.state["tiles"][0]["watered"] = True
        else:
            assert tool == "event_choose" and args["page_id"] == "willy"
            world.state["inventory"]["items"].append({"item_id": "(T)BambooPole", "quantity": 1, "slot": 0})
            world.state["social"]["progression"]["willy_intro_seen"] = True
            world.state["social"]["event_state"].update(active=False, controllable=True, event_id=None)
            world.state.update(menu=None, menu_state=None)

    world.apply = apply

    async def opening(state, plan, records, read):
        # The synthetic farm phase ends on its own day once requested work is done.
        return await make_m1_willy_shopping_decider("early")(state, plan.model_copy(update={"end_date": date}), records, read)

    def new_loop():
        return SeasonLoop(world.call, tmp_path / "early.sqlite", run_id="early",
                          decide=make_community_center_decider(opening), observe_interval=0)

    result = await new_loop().run(plan)
    expected = ["farm_plant", "farm_water"] if day == 1 else ["event_choose"]
    assert [tool for tool, _ in world.writes] == expected
    assert result["reason"] == "community_center_defer_before_spring_5"
    assert (await new_loop().run(plan))["reason"] == result["reason"]
    assert [tool for tool, _ in world.writes] == expected


async def test_pure_story_does_not_call_farm_before_spring_five(tmp_path):
    world = World()
    world.state.update(initial_state(), game_date="Spring 1, Year 1")
    world.state["player"].update(BUS)

    async def farm(state, plan, records, read):
        pytest.fail("unrequested farm phase")

    loop = SeasonLoop(world.call, tmp_path / "story.sqlite", run_id="story", decide=make_community_center_decider(farm))
    assert (await loop.run(plan_for(goal("intro", INTRO_METRIC, None))))["reason"] == "community_center_defer_before_spring_5"
    assert not world.writes


@pytest.mark.parametrize("proof", ["on_time", "late", "foreign", "expired_scroll"])
async def test_scroll_deadline_is_independent_of_verified_opening(tmp_path, proof):
    world = World()
    current = "Spring 6, Year 1"
    world.state.update(initial_state(), game_date=current, map_id="CommunityCenter", tiles=[
        {**SCROLL, "same_frame": True, "in_bounds": True},
    ], interactions=[NOTE])
    world.state["player"].update(DOOR["destination"])
    progress = world.state["social"]["progression"]
    progress.update(community_center_intro_seen=True, community_center_available=True,
                    community_center_scroll_seen=False, community_center_wizard_letter="none")
    world.state["seq"] = 4
    scroll_deadline = DAY if proof == "expired_scroll" else current
    plan = plan_for(goal("intro", INTRO_METRIC), goal("scroll", SCROLL_METRIC, scroll_deadline))

    def apply(tool, args):
        event = world.state["social"]["event_state"]
        if tool == "interact":
            assert args["target"] == SCROLL and args["object_id"] == NOTE["id"]
            progress.update(community_center_scroll_seen=True, community_center_wizard_letter="scheduled",
                            bundle_page={"page_id": "scroll", "bundle_id": None, "can_donate": False})
            world.state.update(menu="JunimoNoteMenu", menu_state={
                "id": "scroll", "kind": "JunimoNoteMenu", "object_id": NOTE["id"], "closable": True,
            })
            event["controllable"] = False
        else:
            assert tool == "menu_close" and args["menu_id"] == "scroll"
            world.state.update(menu=None, menu_state=None)
            progress["bundle_page"] = None
            event["controllable"] = True

    world.apply = apply
    loop = SeasonLoop(world.call, tmp_path / "deadlines.sqlite", run_id="deadlines",
                      decide=make_community_center_decider(decide_m2_farm))
    before = {**deepcopy(world.state), "game_date": DAY, "seq": 1}
    before["social"]["progression"].update(community_center_intro_seen=False, community_center_available=False)
    after = {**deepcopy(world.state), "game_date": current if proof == "late" else DAY, "seq": 2}
    if proof == "foreign":
        after["save_key"] = "foreign"
    # A prior verified checkpoint and a later date admitted by the host's day scheduler.
    rows = []
    loop._append(rows, before, "started", goals=plan.model_dump(mode="json"), after=before)
    loop._append(rows, after, "observed", after=after, tool="event_choose")
    loop._append(rows, deepcopy(world.state), "resumed", after=deepcopy(world.state))

    result = await loop.run(plan)
    if proof != "on_time":
        assert result["reason"] == "community_center_goal_deadline_passed"
        assert not world.writes
        return
    assert result == {"status": "completed", "game_date": current}
    assert [tool for tool, _ in world.writes] == ["interact", "menu_close"]
    assert await loop.run(plan) == result
    assert [tool for tool, _ in world.writes] == ["interact", "menu_close"]
