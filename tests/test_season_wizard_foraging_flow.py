"""Run the wizard, donation, and following schedule on one SeasonLoop journal."""

import pytest

from stardew_agent.season_community_wizard_flow import make_community_center_wizard_decider
from stardew_agent.season_loop import PlannedAction, SeasonLoop, SeasonPaused
from stardew_agent.season_spring_foraging import make_spring_foraging_policy

from test_mcp_server import anyio_backend
from test_season_community_wizard import DOOR, GOAL_PLAN, HOUSE
from test_season_spring_foraging import BUNDLE, CENTER, GOALS, CraftsRoom, donations, tile

pytestmark = pytest.mark.anyio
LATER_GOAL = {**GOALS["goals"][0], "id": "later", "deadline": "Spring 12, Year 1",
              "success": [{"metric": "later_schedule_test", "operator": "eq", "value": True}]}
COMBINED = {**GOALS, "goals": [*GOAL_PLAN["goals"], *GOALS["goals"], LATER_GOAL]}


class WizardToCraftsRoom(CraftsRoom):
    def __init__(self):
        super().__init__()
        self.place = "Forest"
        self.wizard = self.deciphered = False
        self.event_page = 0
        self.unknown_note = False
        self.disconnect_close = False
        self.moved = False
        self.completion_reads = 0

    async def call(self, tool, args):
        if tool == "observe":
            if all(self.flags) and self.detail:
                self.completion_reads += 1
                if self.completion_reads == 3:
                    self.detail = False
            reply = await super().call(tool, args)
            state = reply["observation"]
            social = state["social"]
            social["progression"].update(community_center_scroll_seen=True, community_center_wizard_letter="read")
            if self.place == "Forest" and not self.wizard:
                state["exits"] = [DOOR]
            if self.event_page:
                page = f"wizard:{self.event_page}"
                social["event_state"].update(active=True, controllable=False, event_id="112", page_id=page,
                                             options=[{"id": "continue", "available": True}])
                state.update(menu="DialogueBox", menu_state={"id": page, "kind": "dialogue"})
            if self.menu:
                state["menu_state"]["closable"] = not (all(self.flags) and self.detail)
                if self.unknown_note:
                    state["menu_state"]["object_id"] = "unknown-note"
            if self.moved:
                state["player"].update(tile(CENTER, x=2))
            return reply
        if (tool == "travel_to" and args["target"] == HOUSE) or tool in {"event_choose", "menu_close", "move_to"}:
            self.writes.append((tool, dict(args)))
            status, reason = "succeeded", "applied"
            if tool == "travel_to":
                self.place, self.event_page = "WizardHouse", 1
                status, reason = "failed", "player_busy"
            elif tool == "event_choose":
                assert args["page_id"] == f"wizard:{self.event_page}"
                if self.event_page == 1:
                    self.deciphered, self.event_page = True, 2
                else:
                    self.wizard, self.event_page, self.place = True, 0, "Forest"
            elif tool == "menu_close":
                assert self.menu and not self.detail and args["menu_id"] == self.page_id
                self.menu, reason = False, "menu_closed"
                if self.disconnect_close:
                    self.disconnect_close = False
                    raise ConnectionError("lost response after the completed note closed")
            else:
                assert not self.menu and args["target"]["map_id"] == CENTER
                self.moved = True
            return {"status": status, "reason": reason,
                    **{key: args[key] for key in ("operation_id", "session_id", "control_epoch")}}
        return await super().call(tool, args)


async def prior(_state, _plan, _records, _read):
    return None


def forbid_night(*_):
    pytest.fail("overnight was not authorized")


async def test_wizard_alone_does_not_handoff_to_requested_donation(tmp_path):
    world = WizardToCraftsRoom()
    plan = {**GOALS, "goals": [*GOAL_PLAN["goals"], *GOALS["goals"]]}
    wizard = make_community_center_wizard_decider(prior, can_close_day=forbid_night)
    loop = SeasonLoop(world.call, tmp_path / "baseline.sqlite", run_id="forage", decide=wizard, observe_interval=0)

    result = await loop.run(plan)
    assert result["status"] == "completed" and world.wizard and world.deciphered
    assert not donations(world) and not any(world.flags)


def callbacks(world):
    wizard = make_community_center_wizard_decider(prior, can_close_day=forbid_night)

    async def following(state, plan, records, _read):
        assert any(goal.id == "later" for goal in plan.goals)
        assert state["map_id"] == CENTER and not state["menu"]
        assert all(world.flags) and not any(record["status"] == "completed" for record in records)
        if not any(record["goal_id"] == "later" for record in records):
            return PlannedAction("later", "move_to", {"target": tile(CENTER, x=2)})
        raise SeasonPaused("following_schedule_wait")

    return make_spring_foraging_policy(world.call, run_id="forage", goal_id="spring_bundle",
                                       wizard=wizard, following=following)


def run_combination(world, path):
    decide, call, report = callbacks(world)
    loop = SeasonLoop(call, path, run_id="forage", decide=decide, observe_interval=0)
    return loop, report


@pytest.mark.parametrize("disconnect", [None, "observe", "close"])
async def test_wizard_donation_and_following_schedule_share_one_journal(tmp_path, disconnect):
    world, path = WizardToCraftsRoom(), tmp_path / "combined.sqlite"
    world.day = GOALS["goals"][0]["deadline"]
    world.disconnect = disconnect
    world.disconnect_close = disconnect == "close"
    loop, report = run_combination(world, path)
    execution = await loop.run(COMBINED)
    if disconnect:
        assert execution["reason"] == "disconnected", execution
        loop, report = run_combination(world, path)
        execution = await loop.run(COMBINED)
    result = report(execution, loop.records())

    assert result["status"] == "paused" and result["reason"] == "following_schedule_wait", result
    proof = result["spring_foraging"]
    assert proof["bundle_complete"] and proof["bundle_id"] == BUNDLE and proof["completion_date"] == world.day
    assert len({row["operation_id"] for row in proof["donations"]}) == 4
    assert len(donations(world)) == 4 and all(world.bag[i]["quantity"] == 1 for i in range(4))
    tools = [tool for tool, _ in world.writes]
    assert tools.count("event_choose") == 2 and tools[-2:] == ["menu_close", "move_to"]
    assert tools.count("menu_close") == 1 and world.completion_reads == 3
    assert not set(tools) & {"farm_sleep", "bundle_claim"}
    assert not any(row["status"] == "completed" for row in loop.records())
    evidence, = [row for row in loop.records() if row["evidence"]["ref"] == proof["completion_ref"]]
    assert evidence["evidence"]["after"]["menu"] is None

    before = list(world.writes)
    world.day = "Spring 11, Year 1"
    loop, report = run_combination(world, path)
    recovered = report(await loop.run(COMBINED), loop.records())
    assert recovered["reason"] == "date_mismatch" and recovered["spring_foraging"] == proof
    assert world.writes == before


@pytest.mark.parametrize(("fault", "reason"), [
    ("missing", "spring_foraging_missing_items"), ("unknown_note", "spring_foraging_page_unverified"),
    ("receipt", "spring_foraging_receipt_missing"), ("expired", "spring_foraging_outside_dates"),
])
async def test_wizard_donation_problem_never_hands_off(tmp_path, fault, reason):
    world, path = WizardToCraftsRoom(), tmp_path / "blocked.sqlite"
    if fault == "missing":
        world.bag[0]["quantity"] = 1
    elif fault == "unknown_note":
        world.unknown_note = True
    elif fault == "receipt":
        world.disconnect = "receipt"
    else:
        world.day = "Spring 11, Year 1"
    loop, report = run_combination(world, path)
    execution = await loop.run(COMBINED)
    if fault == "receipt":
        assert execution["reason"] == "disconnected"
        loop, report = run_combination(world, path)
        execution = await loop.run(COMBINED)
    result = report(execution, loop.records())
    assert result["reason"] == reason and "spring_foraging" not in result, result
    if fault == "missing":
        assert result["missing"][0]["reason"] == "keep_one"
    assert len(donations(world)) == int(fault == "receipt")
    assert not any(tool in {"menu_close", "move_to", "farm_sleep", "bundle_claim"} for tool, _ in world.writes)


async def test_existing_complete_bundle_hands_off_without_a_donation(tmp_path):
    world = WizardToCraftsRoom()
    world.flags = [True] * 4
    loop, report = run_combination(world, tmp_path / "already-complete.sqlite")
    result = report(await loop.run(COMBINED), loop.records())
    assert result["reason"] == "following_schedule_wait" and result["spring_foraging"]["bundle_complete"], result
    assert result["spring_foraging"]["donations"] == [] and not donations(world)
    assert [tool for tool, _ in world.writes][-2:] == ["menu_close", "move_to"]


async def test_no_donation_goal_retains_original_wizard_result_and_actions(tmp_path):
    expected, world = WizardToCraftsRoom(), WizardToCraftsRoom()
    wizard = make_community_center_wizard_decider(prior, can_close_day=forbid_night)
    old = SeasonLoop(expected.call, tmp_path / "original.sqlite", run_id="forage", decide=wizard, observe_interval=0)
    result = await old.run(GOAL_PLAN)
    loop, report = run_combination(world, tmp_path / "same.sqlite")
    assert report(await loop.run(GOAL_PLAN), loop.records()) == result
    assert [(tool, args.get("target")) for tool, args in world.writes] == [
        (tool, args.get("target")) for tool, args in expected.writes]
