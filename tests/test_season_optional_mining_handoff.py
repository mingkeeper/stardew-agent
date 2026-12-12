"""Run Spring 5 harvest, native story, and the optional mining handoff on SeasonLoop."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season.contracts import SPRING_5_HARVEST_METRIC, SeasonPlan
from stardew_agent.season.harvest_progress import spring5_harvest_evidence
from stardew_agent.season.progress import summarize_progress
from stardew_agent.season_community_center_flow import INTRO_METRIC, make_community_center_decider
from stardew_agent.season_loop import SeasonLoop
from stardew_agent.season_m2_farm import decide_m2_farm
from stardew_agent.season_optional_mining import make_optional_mine_handoff, make_optional_mine_policy
from stardew_agent.season_spring_daily import make_spring_daily_decider

from test_mcp_server import anyio_backend
from test_season_community_center import BUS, END, ENTRY, TOWN, initial_state
from test_season_community_center_flow import BED, CROP, DAY6, FARM, FARM_EXIT, HOUSE, goal
from test_season_loop import World
from test_season_optional_mining import DAY, GOAL, RAW, WINDOW, OptionalMine
from test_season_mine_outing import COAL, COPPER, MAP

pytestmark = pytest.mark.anyio

PLAN = SeasonPlan.model_validate({**RAW, "start_date": "Spring 1, Year 1", "end_date": DAY6,
    "goals": [goal("harvest", SPRING_5_HARVEST_METRIC), goal("intro", INTRO_METRIC), GOAL],
})
DAY7 = "Spring 7, Year 1"
EXTENDED = SeasonPlan.model_validate({**PLAN.model_dump(mode="json"), "end_date": DAY7})
MOUNTAIN = {"map_id": "Mountain", "x": 12, "y": 13}
MINE = {"map_id": "Mine", "x": 18, "y": 13}
BACKWOODS = {"map_id": "Backwoods", "x": 9, "y": 8}


def exits(state, *destinations):
    return [{"target": {axis: state["player"][axis] for axis in ("map_id", "x", "y")},
             "destination": target, "available": True, "kind": "warp"} for target in destinations]


class Spring5World(World):
    def __init__(self):
        super().__init__()
        self.state.update(initial_state(), map_id="Farm", exits=[FARM_EXIT],
                          tiles=[{**FARM, "crop": CROP, "same_frame": True, "in_bounds": True}])
        self.state["player"].update(FARM, energy=90)
        self.state["inventory"]["items"] = [{"item_id": "(T)Pickaxe", "quantity": 1, "quality": 0, "slot": 1}]
        self.state["social"]["progression"].update(mine_entrance_open=False, mine_intro_seen=False)
        self.actions = []
        self.disconnect = None
        self.no_shipping = False
        self.mine = OptionalMine()

    async def call(self, tool, arguments):
        state = self.state
        if tool == "observe":
            state["seq"] += 1
            if state["map_id"] in {"Mine", MAP}:
                native = (await self.mine.call(tool, arguments))["observation"]
                state["mining"], state["pickups"] = native["mining"], native["pickups"]
                state["player"]["energy"] = native["player"]["energy"]
                state["inventory"]["items"] = [
                    row for row in state["inventory"]["items"] if row["item_id"] not in {COPPER, COAL, "(W)0"}
                ] + [{**row, "slot": row["slot"] + 3} for row in native["inventory"]["items"] if row["item_id"] != "(T)Pickaxe"]
                if state["mining"].get("pickaxe"):
                    state["mining"]["pickaxe"]["slot"] = 1
            return {"ok": True, "observation": deepcopy(state)}
        if tool == "farm_details":
            assert state["map_id"] == "FarmHouse" and arguments == {"section": "shipping"}
            menu = state["menu"]
            return {"ok": True, "section": "shipping", "map_id": "FarmHouse", "day": (DAY, DAY6, DAY7).index(state["game_date"]) + 4,
                    "menu_id": "shipping" if menu else None,
                    "data": {"bed": BED, "pending_settlement": bool(menu), "settlement_ready": True}}
        self.actions.append((tool, deepcopy(arguments)))
        event = state["social"]["event_state"]
        progress = state["social"]["progression"]
        status, reason = "succeeded", "applied"
        if tool == "farm_harvest":
            assert arguments["target"] == FARM and state["tiles"][0]["crop"] == CROP
            state["tiles"][0]["crop"] = None
            state["inventory"]["items"].append({"item_id": "(O)24", "quantity": 1, "quality": 0, "slot": 0})
        elif tool in {"mine_transition", "mine_node", "mine_pickup"}:
            reply = await self.mine.call(tool, arguments)
            if tool == "mine_transition":
                landing = MINE if self.mine.map == "Mine" else {"map_id": MAP, "x": 8, "y": 6}
                state["player"].update(landing)
                state.update(map_id=landing["map_id"], exits=exits(state, MOUNTAIN) if landing == MINE else [])
            return reply
        elif tool == "travel_to":
            target = arguments["target"]
            state["player"].update(target)
            state.update(map_id=target["map_id"], tiles=[], exits=[])
            if target == BUS:
                state["exits"] = [ENTRY] if not progress["community_center_intro_seen"] else exits(state, FARM)
            elif target == TOWN:
                event.update(active=True, event_id="611439", controllable=False, page_id="intro:1",
                             options=[{"id": "continue", "available": True}])
                state.update(menu="DialogueBox", menu_state={"id": "intro:1", "kind": "dialogue"})
                status, reason = "failed", "player_busy"
            else:
                paths = {"Mountain": (MINE, BACKWOODS), "Mine": (MOUNTAIN,), "Backwoods": (FARM,),
                         "Farm": (HOUSE,), "FarmHouse": (FARM,)}
                state["exits"] = exits(state, *paths[target["map_id"]])
                if target == MINE:
                    progress["mine_intro_seen"] = True
        elif tool == "event_choose":
            assert tool == "event_choose" and arguments["page_id"] == "intro:1"
            state["player"].update(END)
            state.update(map_id="Town", menu=None, menu_state=None)
            event.update(active=False, controllable=True, event_id=None, page_id=None)
            progress.update(community_center_intro_seen=True, community_center_available=True)
            state["exits"] = exits(state, BUS, MOUNTAIN)
            reason = "event_finished"
        elif tool == "farm_sleep":
            assert arguments["target"] == BED and state["game_date"] in {DAY, DAY6}
            menu = None if self.no_shipping else "ShippingMenu"
            state.update(game_date=DAY6 if state["game_date"] == DAY else DAY7, game_time=600,
                         menu=menu, menu_state={"id": "shipping"} if menu else None)
            event["controllable"] = menu is None
        else:
            assert tool == "farm_settle" and arguments["menu_id"] == "shipping" and state["game_date"] in {DAY6, DAY7}
            state.update(menu=None, menu_state=None)
            event["controllable"] = True
        if tool == self.disconnect and (tool != "travel_to" or target == FARM):
            self.disconnect = None
            raise ConnectionError("lost action reply after observing its effect")
        return {"operation_id": arguments["operation_id"], "status": status, "reason": reason}


def prior_planting(loop, world, plan):
    before = {**deepcopy(world.state), "game_date": "Spring 1, Year 1", "seq": 1}
    before["inventory"]["items"] = [{"item_id": "(O)472", "quantity": 1, "slot": 0, "quality": 0}]
    before["tiles"][0]["crop"] = None
    after = {**deepcopy(world.state), "game_date": "Spring 1, Year 1", "seq": 2}
    after["tiles"][0]["crop"] = {**CROP, "fully_grown": False}
    records = []
    loop._append(records, before, "started", goals=plan.model_dump(mode="json"), after=before)
    planted = loop._append(records, before, "intent", intent={"goal_id": "plant", "operation_id": "planted"},
                           tool="farm_plant", before=before,
                           arguments={"target": FARM, "seed_id": "(O)472", "operation_id": "planted"})
    loop._append(records, after, "observed", intent=planted, tool="farm_plant", verified_by="observation", after=after)
    world.state["seq"] = 3
    loop._append(records, deepcopy(world.state), "resumed", after=deepcopy(world.state))


async def quiet(*_):
    return None


async def test_proven_closed_mine_still_blocks_original_spring5_night_gate(tmp_path):
    world, path = Spring5World(), tmp_path / "original-gate.sqlite"
    mine, call, report = make_optional_mine_policy(world.call, PLAN, run_id="spring5", window=WINDOW)
    story = make_community_center_decider(decide_m2_farm)
    window_reports = []

    async def earlier(state, plan, records, read):
        action = await story(state, plan, records, read)
        if action is not None:
            return action
        action = await mine(state, plan, records, read)
        assert action is None
        window_reports.append(report({"status": "completed"}, records))
        return None

    loop = SeasonLoop(call, path, run_id="spring5", observe_interval=0,
                      decide=make_spring_daily_decider(earlier, schedule={DAY6: quiet}))
    prior_planting(loop, world, PLAN)
    result = await loop.run(PLAN)
    assert result["reason"] == "spring_daily_work_pending" and result["game_date"] == DAY
    assert spring5_harvest_evidence(loop.records()) is not None and world.state["social"]["progression"][
        "community_center_intro_seen"]
    assert window_reports[0]["status"] == "conditions_not_met" and window_reports[0]["reason"] == "mine_entrance_blocked"
    assert [tool for tool, _ in world.actions] == ["farm_harvest", "travel_to", "travel_to", "event_choose"]


def compose(world, path, plan, scenario, *, single_day_only=False, window=WINDOW):
    mine, call, report, night = make_optional_mine_handoff(
        world.call, plan, run_id="spring5", window=window, single_day_only=single_day_only,
    )
    story = make_community_center_decider(decide_m2_farm)

    async def earlier(state, plan, records, read):
        action = await story(state, plan, records, read)
        if action is not None:
            return action
        action = await mine(state, plan, records, read)
        if action is None and scenario == "stale":
            # The gate sees the original dark mine, but the next fresh preflight sees it open.
            world.state["social"]["progression"]["mine_entrance_open"] = True
        return action

    if scenario == "wrong_binding":
        night = replace(night, window=replace(WINDOW, goal_id="required"))
    schedule = {DAY6: quiet, DAY7: quiet} if plan.end_date == DAY7 else {DAY6: quiet}
    loop = SeasonLoop(call, path, run_id="spring5", observe_interval=0, decide=make_spring_daily_decider(
        earlier, schedule=schedule, optional_mine_night=night,
    ))
    return loop, report


@pytest.mark.parametrize("case", ["closed", "lost_travel", "lost_sleep", "attempted", "collected"])
async def test_only_verified_mine_window_can_close_the_day(tmp_path, case):
    world, path = Spring5World(), tmp_path / "handoff.sqlite"
    if case in {"attempted", "collected"}:
        world.state["social"]["progression"]["mine_entrance_open"] = True
    if case == "attempted":
        world.mine.nodes.clear()
    if case == "lost_travel":
        world.disconnect = "travel_to"
    if case == "lost_sleep":
        world.disconnect = "farm_sleep"
    loop, report = compose(world, path, PLAN, case)
    prior_planting(loop, world, PLAN)
    result = await loop.run(PLAN)
    if case.startswith("lost"):
        assert result["reason"] == "disconnected"
        loop, report = compose(world, path, PLAN, case)
        result = await loop.run(PLAN)
    assert result["status"] == "paused" and result["reason"] == "spring_daily_work_pending", result
    assert result["game_date"] == DAY6 and world.state["menu"] is None
    tools = [tool for tool, _ in world.actions]
    assert tools[:4] == ["farm_harvest", "travel_to", "travel_to", "event_choose"]
    assert tools.count("farm_sleep") == tools.count("farm_settle") == 1
    assert tools.count("mine_transition") == (2 if case in {"attempted", "collected"} else 0)

    records = loop.records()
    sleep, = [row for row in records if row["status"] == "intent" and row["evidence"]["tool"] == "farm_sleep"]
    proof = sleep["metadata"]["optional_mine_night"]
    assert proof["window"]["goal_id"] == WINDOW.goal_id
    if case in {"attempted", "collected"}:
        phase = report(result, records)
        assert phase["status"] == case and phase["attempted"] and phase["returned_to_lobby"]
        expected = {COPPER: 2, COAL: 1} if case == "collected" else {COPPER: 0, COAL: 0}
        assert phase["collected"] == expected and phase["return_ref"] == proof["return_ref"]
    else:
        first, = [row for row in records if row["status"] == "intent" and row["evidence"]["ref"] == proof["departure_ref"]]
        assert first["evidence"]["before"]["social"]["progression"]["mine_entrance_open"] is False
        assert proof["condition"] == "mine_entrance_blocked"
    assert all(row["game_date"] == DAY for row in records
               if row["status"] == "intent" and "optional_mine_night" in row["metadata"])
    progress = summarize_progress(PLAN, records, run_id="spring5", save_id=world.state["save_key"],
                                  farmer_id=world.state["player"]["farmer_id"], game_date=DAY6)
    assert {row["id"]: row["status"] for row in progress["goals"]} == {
        "harvest": "achieved", "intro": "achieved", WINDOW.goal_id: "unsupported",
    }
    writes = list(world.actions)
    loop, _ = compose(world, path, PLAN, case)
    assert await loop.run(PLAN) == result and world.actions == writes


@pytest.mark.parametrize(("case", "reason"), [
    ("unknown", "mine_entrance_unknown"),
    ("stale", "mine_optional_night_preflight_changed"),
    ("required", "spring_daily_work_pending"),
    ("wrong_binding", "mine_optional_night_context_changed"),
])
async def test_night_handoff_never_exempts_unknown_stale_or_required_work(tmp_path, case, reason):
    world = Spring5World()
    if case == "unknown":
        world.state["social"]["progression"].pop("mine_entrance_open")
    declared = PLAN.model_dump(mode="json")
    if case in {"required", "wrong_binding"}:
        declared["goals"].append(goal("required", "parsnip_tiles_watered"))
    plan = SeasonPlan.model_validate(declared)
    loop, _ = compose(world, tmp_path / "blocked.sqlite", plan, case)
    prior_planting(loop, world, plan)
    result = await loop.run(plan)
    assert result["status"] == "paused" and result["reason"] == reason and result["game_date"] == DAY, result
    assert [tool for tool, _ in world.actions] == ["farm_harvest", "travel_to", "travel_to", "event_choose"]


@pytest.mark.parametrize("case", ["closed", "attempted", "collected", "lost_sleep", "lost_settlement", "not_needed"])
async def test_explicit_single_day_outing_closes_after_settlement_and_reaches_spring_seven(tmp_path, case):
    world, path = Spring5World(), tmp_path / "terminal.sqlite"
    if case in {"attempted", "collected"}:
        world.state["social"]["progression"]["mine_entrance_open"] = True
    if case == "attempted":
        world.mine.nodes.clear()
    if case == "lost_sleep":
        world.disconnect = "farm_sleep"
    if case == "lost_settlement":
        world.disconnect = "farm_settle"
    if case == "not_needed":
        world.no_shipping = True

    loop, report = compose(world, path, EXTENDED, case, single_day_only=True)
    prior_planting(loop, world, EXTENDED)
    result = await loop.run(EXTENDED)
    if case.startswith("lost"):
        assert result["reason"] == "disconnected"
        loop, report = compose(world, path, EXTENDED, case, single_day_only=True)
        result = await loop.run(EXTENDED)

    assert result == {"status": "completed", "game_date": DAY7}
    records = loop.records()
    phase = report(result, records)
    closure = phase["closure"]
    expected = ({COPPER: 2, COAL: 1} if case == "collected" else {COPPER: 0, COAL: 0})
    assert closure["status"] == "handled" and closure["collected"] == expected
    assert closure["attempt_status"] == (case if case in {"attempted", "collected"} else "conditions_not_met")
    assert closure["settlement"] == ("not_needed" if world.no_shipping else "observed")
    assert closure["settled_date"] == DAY6 and closure["mine_evidence"]["single_day_only"] is True
    sleeps = [row for row in records if row["status"] == "intent" and row["evidence"]["tool"] == "farm_sleep"]
    assert [row["game_date"] for row in sleeps] == [DAY, DAY6]
    assert sleeps[1]["metadata"]["optional_mine_closure"] == closure
    assert "optional_mine_night" not in sleeps[1]["metadata"]
    assert sum(tool == "mine_transition" for tool, _ in world.actions) == (2 if case in {"attempted", "collected"} else 0)
    assert sum(tool == "farm_sleep" for tool, _ in world.actions) == 2
    assert sum(tool == "farm_settle" for tool, _ in world.actions) == (0 if world.no_shipping else 2)
    recorded = summarize_progress(EXTENDED, records, run_id="spring5", save_id=world.state["save_key"],
                                  farmer_id=world.state["player"]["farmer_id"], game_date=DAY7)
    assert {row["id"]: row["status"] for row in recorded["goals"]}[WINDOW.goal_id] == "unsupported"
    writes = list(world.actions)
    loop, report = compose(world, path, EXTENDED, case, single_day_only=True)
    result = await loop.run(EXTENDED)
    assert report(result, loop.records())["closure"] == closure and world.actions == writes


async def test_remaining_due_work_still_blocks_even_after_single_day_mine_closes(tmp_path):
    world = Spring5World()
    required = goal("day6_required", "parsnip_tiles_watered", DAY6)
    plan = SeasonPlan.model_validate({**EXTENDED.model_dump(mode="json"),
                                     "goals": [*EXTENDED.model_dump(mode="json")["goals"], required]})
    loop, report = compose(world, tmp_path / "pending.sqlite", plan, "required", single_day_only=True)
    prior_planting(loop, world, plan)
    result = await loop.run(plan)
    assert result["reason"] == "spring_daily_work_pending" and result["game_date"] == DAY6
    assert report(result, loop.records())["closure"]["attempt_status"] == "conditions_not_met"
    assert sum(tool == "farm_sleep" for tool, _ in world.actions) == 1


@pytest.mark.parametrize("previous_terminal", [False, True])
async def test_later_authorization_never_inherits_the_old_night(tmp_path, previous_terminal):
    world, path = Spring5World(), tmp_path / "future-window.sqlite"
    plan = SeasonPlan.model_validate({**EXTENDED.model_dump(mode="json"), "goals": [
        *EXTENDED.model_dump(mode="json")["goals"][:-1], {**GOAL, "deadline": DAY6},
        *([goal("day6_required", "parsnip_tiles_watered", DAY6)] if previous_terminal else []),
    ]})
    loop, report = compose(world, path, plan, "future", single_day_only=previous_terminal)
    prior_planting(loop, world, plan)
    result = await loop.run(plan)
    assert result["reason"] == "spring_daily_work_pending" and result["game_date"] == DAY6
    assert ("closure" in report(result, loop.records())) is previous_terminal

    loop, report = compose(world, path, plan, "future", single_day_only=True)
    assert (await loop.run(plan))["reason"] == "spring_daily_work_pending"
    assert ("closure" in report(result, loop.records())) is previous_terminal
    world.state["game_time"] = 900
    world.state["social"]["progression"].pop("mine_entrance_open")
    loop, report = compose(world, path, plan, "future", window=replace(WINDOW, game_date=DAY6), single_day_only=True)
    assert (await loop.run(plan))["reason"] == "mine_entrance_unknown"
    assert "closure" not in report(result, loop.records())
    assert sum(tool == "farm_sleep" for tool, _ in world.actions) == 1


@pytest.mark.parametrize("fault", ["farmer", "condition", "lost_settlement"])
async def test_closure_rechecks_original_rows_instead_of_trusting_later_metadata(tmp_path, fault):
    world, path = Spring5World(), tmp_path / "recheck.sqlite"
    loop, _ = compose(world, path, EXTENDED, "closed", single_day_only=True)
    prior_planting(loop, world, EXTENDED)
    assert (await loop.run(EXTENDED))["status"] == "completed"
    records = loop.records()
    _, _, _, night = make_optional_mine_handoff(
        world.call, EXTENDED, run_id="spring5", window=WINDOW, single_day_only=True,
    )
    assert night.closed(world.state, EXTENDED, records)["status"] == "handled"
    if fault == "farmer":
        records[0]["farmer_id"] = "different farmer"
    elif fault == "condition":
        sleep = next(row for row in records if row["status"] == "intent" and row["evidence"]["tool"] == "farm_sleep")
        sleep["metadata"]["optional_mine_night"]["condition"] = "mine_materials_hit_budget"
    else:
        records = [row for row in records if not (row["game_date"] == DAY6 and row["status"] == "observed"
                   and row["evidence"].get("tool") == "farm_settle")]
    assert night.closed(world.state, EXTENDED, records) is None
