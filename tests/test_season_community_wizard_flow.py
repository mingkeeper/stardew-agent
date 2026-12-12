"""Verify the scroll, invitation night, and native wizard event in one SeasonLoop."""

from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_community_wizard_flow import WIZARD_METRIC, make_community_center_wizard_decider
from stardew_agent.season_loop import SeasonLoop

from test_season_community_center import BUS
from test_season_community_center_flow import BED, HOUSE
from test_season_community_scroll import CENTER, NOTE, SCROLL, TOWN
from test_season_community_wizard import DOOR, FARM, FOREST, HOUSE as WIZARD_HOUSE, LETTER, GOAL_PLAN
from test_season_loop import World

pytestmark = pytest.mark.anyio
DAY5 = "Spring 5, Year 1"
DAY6 = "Spring 6, Year 1"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.parametrize("scenario", [
    "success", "unapproved_resume", "other_work", "nonfirst_resume",
    "sleep_disconnect", "entry_disconnect", "undelivered", "deadline",
])
async def test_wizard_flow_after_scroll_over_one_journal(tmp_path, scenario):
    goal = {**GOAL_PLAN["goals"][0], "deadline": DAY5 if scenario == "deadline" else DAY6}
    goals = [goal]
    if scenario == "other_work":
        goals.insert(0, {**goal, "id": "other", "success": [{"metric": "fish_caught", "operator": "gte", "value": 1}]})
    plan = SeasonPlan.model_validate({**GOAL_PLAN, "goals": goals})
    world = World()
    state = world.state
    state.update(map_id=CENTER["map_id"], game_date=DAY5, game_time=1100, exits=[], interactions=[NOTE],
                 tiles=[{**SCROLL, "same_frame": True, "in_bounds": True}])
    state["player"].update(CENTER)
    progress = {"community_center_available": True, "community_center_scroll_seen": False,
                "community_center_wizard_letter": "none", "community_center_wizard_intro_seen": False,
                "community_center_scroll_deciphered": False}
    event = {"active": False, "controllable": True}
    state["social"] = {"progression": progress, "event_state": event}
    state["special"] = {"next_mail_id": None}
    allowed = scenario != "unapproved_resume"
    checked = []
    prior_calls = []
    writes = []

    async def prior(state, plan, records, read):
        assert any(goal.id == "other" for goal in plan.goals)
        prior_calls.append(state["game_date"])
        return None

    def can_close_day(state, plan, records):
        checked.append(state["game_date"])
        assert progress["community_center_wizard_letter"] == "scheduled"
        return allowed and all(goal.id != "other" for goal in plan.goals)

    def locate(target):
        state.update(map_id=target["map_id"], tiles=[], exits=[], interactions=[])
        state["player"].update(target)
        destinations = {CENTER["map_id"]: [TOWN], "Town": [BUS], "BusStop": [FARM], "Farm": [HOUSE, FOREST],
                        "FarmHouse": [FARM], "Forest": [WIZARD_HOUSE]}
        state["exits"] = [{"target": target, "destination": destination, "available": True}
                          for destination in destinations.get(target["map_id"], ())]
        if target == FOREST:
            state["exits"] = [DOOR]
        if target == FARM:
            state["special"]["entries"] = [{"id": "mail:68:16", "kind": "mail", "available": True,
                                            "target": {**FARM, "x": 68}}]

    locate(CENTER)
    state["interactions"] = [NOTE]
    state["tiles"] = [{**SCROLL, "same_frame": True, "in_bounds": True}]

    def menu(name, metadata=None):
        state.update(menu=name, menu_state=metadata)
        event["controllable"] = name is None and event["active"] is False

    async def call(tool, args):
        if tool == "observe":
            return await world.call(tool, args)
        if tool == "farm_details":
            assert args == {"section": "shipping"} and state["map_id"] == "FarmHouse"
            shipping = state["menu"] == "ShippingMenu"
            return {"ok": True, "section": "shipping", "day": 4 if state["game_date"] == DAY5 else 5,
                    "map_id": "FarmHouse", "menu_id": "shipping" if shipping else None,
                    "data": {"bed": BED, "pending_settlement": shipping, "settlement_ready": shipping}}

        writes.append((tool, deepcopy(args)))
        status, reason = "succeeded", "applied"
        if tool == "interact":
            assert args["object_id"] == NOTE["id"] and args["target"] == SCROLL
            progress.update(community_center_scroll_seen=True, community_center_wizard_letter="scheduled",
                            bundle_page={"page_id": "scroll", "bundle_id": None, "can_donate": False})
            menu("JunimoNoteMenu", {"id": "scroll", "kind": "JunimoNoteMenu", "object_id": NOTE["id"], "closable": True})
        elif tool == "menu_close":
            assert args["menu_id"] == "scroll" and progress["bundle_page"]["can_donate"] is False
            progress["bundle_page"] = None
            menu(None)
        elif tool == "travel_to":
            assert args["target"] in [row["destination"] for row in state["exits"]]
            locate(args["target"])
            if args["target"] == WIZARD_HOUSE:
                event.update(active=True, event_id="112", page_id="wizard:1",
                             options=[{"id": "continue", "available": True}])
                menu("DialogueBox", {"id": "wizard:1", "kind": "dialogue"})
                if scenario == "entry_disconnect":
                    raise ConnectionError("lost entry response after original event appeared")
                status, reason = "failed", "player_busy"
        elif tool == "farm_sleep":
            assert args["day"] == 4 and args["target"] == BED and state["game_date"] == DAY5
            state.update(game_date=DAY6, game_time=600)
            menu("ShippingMenu", {"id": "shipping"})
            if scenario != "undelivered":
                progress["community_center_wizard_letter"] = "mailbox"
                state["special"]["next_mail_id"] = "otherMail" if scenario == "nonfirst_resume" else LETTER
            if scenario == "sleep_disconnect":
                raise ConnectionError("lost sleep response after advancing the game date")
        elif tool == "farm_settle":
            assert args["day"] == 5 and args["menu_id"] == "shipping"
            menu(None)
        elif tool == "special_open":
            assert state["special"]["next_mail_id"] == LETTER and progress["community_center_wizard_letter"] == "mailbox"
            assert args["entry_id"] == "mail:68:16"
            progress["community_center_wizard_letter"] = "read"
            letter_menu = {"id": "letter", "kind": "LetterViewerMenu", "closable": True}
            menu("LetterViewerMenu", letter_menu)
            state["special"].update(next_mail_id=None, menu={**letter_menu, "letter": {
                "mail_id": LETTER, "page": 0, "total_pages": 1, "registered": True, "attachments": False, "ready": True,
            }})
        elif tool == "special_close":
            assert args["menu_id"] == "letter"
            state["special"]["menu"] = None
            menu(None)
        else:
            assert tool == "event_choose" and args["page_id"] == event["page_id"]
            if event["page_id"] == "wizard:1":
                progress["community_center_scroll_deciphered"] = True
                event["page_id"] = "wizard:2"
                menu("DialogueBox", {"id": "wizard:2", "kind": "dialogue"})
            else:
                progress["community_center_wizard_intro_seen"] = True
                event.update(active=False, event_id=None, page_id=None)
                locate(FOREST)
                menu(None)
        return {"operation_id": args["operation_id"], "status": status, "reason": reason}

    def new_loop():
        return SeasonLoop(call, tmp_path / "wizard-flow.sqlite", run_id="wizard-flow",
                          decide=make_community_center_wizard_decider(prior, can_close_day=can_close_day),
                          observe_interval=0)

    loop = new_loop()
    result = await loop.run(plan)
    assert loop.records()[0]["evidence"]["goals"] == plan.model_dump(mode="json")
    if scenario == "unapproved_resume":
        assert result["reason"] == "wizard_invitation_pending"
        assert [tool for tool, _ in writes] == ["interact", "menu_close"]
        allowed = True
        loop = new_loop()
        result = await loop.run(plan)
    if scenario in {"sleep_disconnect", "entry_disconnect"}:
        assert result["reason"] == "disconnected"
        loop = new_loop()
        result = await loop.run(plan)
    if scenario == "nonfirst_resume":
        assert result["reason"] == "wizard_invitation_not_first"
        assert not any(tool == "special_open" for tool, _ in writes)
        state["special"]["next_mail_id"] = LETTER  # The host handled the earlier mail.
        loop = new_loop()
        result = await loop.run(plan)

    if scenario in {"other_work", "deadline", "undelivered"}:
        assert result["status"] == "paused" and result["reason"] == {
            "other_work": "wizard_invitation_pending", "deadline": "wizard_invitation_deadline_passed",
            "undelivered": "wizard_invitation_delivery_unverified",
        }[scenario]
        assert prior_calls == ([DAY5] if scenario == "other_work" else [])
        assert sum(tool == "farm_sleep" for tool, _ in writes) == (1 if scenario == "undelivered" else 0)
        before_resume = list(writes)
        assert (await new_loop().run(plan))["reason"] == result["reason"] and writes == before_resume
        return

    assert result == {"status": "completed", "game_date": DAY6}
    assert not prior_calls
    assert [tool for tool, _ in writes] == [
        "interact", "menu_close", "travel_to", "travel_to", "travel_to", "travel_to", "farm_sleep", "farm_settle",
        "travel_to", "special_open", "special_close", "travel_to", "travel_to", "event_choose", "event_choose",
    ]
    assert checked == [DAY5] * (6 if scenario == "unapproved_resume" else 5)
    assert await new_loop().run(plan) == result and len(writes) == 15
    after = loop.records()[-1]["evidence"]["after"]
    assert after["social"]["event_state"]["controllable"] is True
    assert after["social"]["progression"]["community_center_wizard_intro_seen"] is True
    assert after["social"]["progression"]["community_center_scroll_deciphered"] is True
    assert after["social"]["progression"]["bundle_page"] is None
    assert goal["success"][0]["metric"] == WIZARD_METRIC


async def test_plans_without_wizard_goal_keep_the_prior_policy(tmp_path):
    world = World()
    plan = SeasonPlan.model_validate({
        **GOAL_PLAN, "goals": [{**GOAL_PLAN["goals"][0], "success": [
            {"metric": "community_center_scroll_completed", "operator": "eq", "value": True},
        ]}],
    })
    prior_calls = []

    async def prior(state, plan, records, read):
        prior_calls.append(plan.goals[0].success[0].metric)
        return None

    def can_close_day(state, plan, records):
        pytest.fail("overnight was not requested")

    loop = SeasonLoop(world.call, tmp_path / "legacy.sqlite", run_id="legacy",
                      decide=make_community_center_wizard_decider(prior, can_close_day=can_close_day))
    assert (await loop.run(plan))["status"] == "completed"
    assert prior_calls == ["community_center_scroll_completed"] and world.writes == []
