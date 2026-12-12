from copy import deepcopy

import pytest

from stardew_agent.season_loop import PlannedAction, SeasonLoop, SeasonPaused
from stardew_agent.season_spring_daily import make_spring_daily_decider

from test_season_loop import TILE, World


DATES = {day: f"Spring {day}, Year 1" for day in range(5, 13)}
BED = {"map_id": "FarmHouse", "x": 8, "y": 4}
PLAN = {
    "source_text": "春五完成农务后，每日照料到春十二", "start_date": DATES[5], "end_date": DATES[12],
    "goals": [{"id": "water", "deadline": DATES[5], "priority": 1, "prerequisites": [], "alternatives": [],
               "success": [{"metric": "parsnip_tiles_watered", "operator": "eq", "value": 1}]}],
    "constraints": [], "unrecognized": [],
}


class DailyWorld(World):
    def __init__(self):
        super().__init__()
        self.day = 5
        self.state.update(game_date=DATES[self.day], exits=[{"available": True, "target": TILE, "destination": BED}])
        self.state["tiles"][0].update(has_hoe_dirt=True, watered=False,
                                      crop={"crop_id": "(O)472", "dead": False, "fully_grown": False})
        self.daily_writes = []
        self.disconnect = None
        self.unready = False
        self.lose_sleep_before_effect = False
        self.interrupt_bedtime = False

    async def call(self, tool, args):
        state = self.state
        if tool == "observe":
            return await super().call(tool, args)
        if tool == "farm_details":
            assert args == {"section": "shipping"}
            shipping = state["menu"] == "ShippingMenu"
            reply = {"ok": True, "section": "shipping", "map_id": state["map_id"], "day": self.day - 1,
                     "menu_id": f"shipping-{self.day}" if shipping else None,
                     "data": {"bed": BED, "pending_settlement": shipping, "settlement_ready": not self.unready}}
            if self.interrupt_bedtime:
                state.update(menu="Dialogue", menu_state={"id": "dialogue"})
            return reply
        self.daily_writes.append((self.day, tool))
        if tool == "travel_to":
            target = args["target"]
            state["player"].update(target)
            state.update(map_id=target["map_id"],
                         exits=[{"available": True, "target": target, "destination": TILE if target == BED else BED}])
        elif tool == "farm_water":
            assert state["map_id"] == "Farm" and args["target"] == TILE and not state["tiles"][0]["watered"]
            state["tiles"][0]["watered"] = True
        elif tool == "farm_sleep":
            assert state["map_id"] == "FarmHouse" and not state["menu"] and state["tiles"][0]["watered"]
            assert args["target"] == BED and args["day"] == self.day - 1
            if self.lose_sleep_before_effect:
                raise ConnectionError("lost transport before sleep was observed")
            self.day += 1
            state.update(game_date=DATES[self.day], menu="ShippingMenu",
                         menu_state={"id": f"shipping-{self.day}"}, game_time=600)
            state["tiles"][0]["watered"] = False
        elif tool == "farm_settle":
            assert state["menu"] == "ShippingMenu" and args["menu_id"] == f"shipping-{self.day}"
            state.update(menu=None, menu_state=None)
        else:
            pytest.fail(f"unexpected action {tool}")
        if tool == self.disconnect:
            self.disconnect = None
            raise ConnectionError("lost the reply after applying the action")
        return {"status": "succeeded", "operation_id": args["operation_id"]}


async def farm_day(state, plan, records, read):
    if state["menu"] or state["menu_state"]:
        raise SeasonPaused("farm_menu_not_closed")
    if state["map_id"] != "Farm":
        return PlannedAction(None, "travel_to", {"target": TILE})
    if state["tiles"][0]["watered"] is not True:
        return PlannedAction("water", "farm_water", {"target": TILE}, "parsnip_tiles_watered")
    return None


@pytest.mark.anyio
async def test_existing_completed_loop_ends_at_spring_five(tmp_path):
    world = DailyWorld()
    loop = SeasonLoop(world.call, tmp_path / "legacy.sqlite", run_id="daily", decide=farm_day)
    assert await loop.run(PLAN) == {"status": "completed", "game_date": DATES[5]}
    assert world.daily_writes == [(5, "farm_water")]
    loop.decide = make_spring_daily_decider(farm_day, schedule={date: farm_day for day, date in DATES.items() if day > 5})
    assert await loop.run(PLAN) == {"status": "completed", "game_date": DATES[5]}
    assert world.daily_writes == [(5, "farm_water")]


@pytest.mark.anyio
@pytest.mark.parametrize("disconnect", [None, "travel_to", "farm_sleep", "farm_settle"])
async def test_walk_each_scheduled_day_and_reconcile_disconnect_without_repeat(tmp_path, disconnect):
    world = DailyWorld()
    world.disconnect = disconnect
    judge = make_spring_daily_decider(farm_day, schedule={DATES[day]: farm_day for day in range(6, 13)})

    def host():
        return SeasonLoop(world.call, tmp_path / "scheduled.sqlite", run_id="daily", decide=judge, observe_interval=0)

    result = await host().run(PLAN)
    if disconnect:
        assert result["reason"] == "disconnected"
        result = await host().run(PLAN)
    assert result == {"status": "completed", "game_date": DATES[12]}
    assert [day for day, tool in world.daily_writes if tool == "farm_sleep"] == list(range(5, 12))
    assert [day for day, tool in world.daily_writes if tool == "farm_settle"] == list(range(6, 13))
    assert [day for day, tool in world.daily_writes if tool == "farm_water"] == list(range(5, 13))
    assert world.daily_writes.count((5, "travel_to")) == 1
    for day in range(6, 13):
        assert world.daily_writes.index((day, "farm_settle")) < world.daily_writes.index((day, "farm_water"))
    writes = list(world.daily_writes)
    assert await host().run(PLAN) == result
    assert world.daily_writes == writes


@pytest.mark.anyio
@pytest.mark.parametrize(("case", "reason"), [
    ("due", "spring_daily_work_pending"),
    ("daytime_pending", "farm_work_unverified"),
    ("injected_sleep", "spring_daily_unexpected_night_action"),
    ("unrelated_morning_menu", "spring_daily_settlement_unverified"),
    ("not_ready", "settlement_not_ready"),
    ("unsettled_dispatch", "disconnected"),
    ("unscheduled", "spring_daily_unscheduled"),
    ("bedtime_interrupted", "spring_daily_night_source_changed"),
])
async def test_host_keeps_work_or_settlement_pending(tmp_path, case, reason):
    world = DailyWorld()

    async def early(state, plan, records, read):
        if case == "due":
            return None
        if case == "injected_sleep":
            return PlannedAction(None, "farm_sleep", {"target": BED, "day": 4})
        return await farm_day(state, plan, records, read)

    async def daytime(state, plan, records, read):
        if case == "daytime_pending":
            raise SeasonPaused("farm_work_unverified")
        return await farm_day(state, plan, records, read)

    if case == "unrelated_morning_menu":
        world.day = 6
        world.state.update(game_date=DATES[6], menu="ShippingMenu", menu_state={"id": "shipping-6"})
    if case == "not_ready":
        world.unready = True
    if case == "unsettled_dispatch":
        world.disconnect = "farm_water"
    if case == "bedtime_interrupted":
        world.interrupt_bedtime = True
    schedule = {DATES[6]: daytime} if case == "unscheduled" else {DATES[6]: daytime, DATES[7]: daytime}
    loop = SeasonLoop(world.call, tmp_path / "pending.sqlite", run_id="daily", observe_interval=0,
                      decide=make_spring_daily_decider(early, schedule=schedule))
    result = await loop.run(PLAN)
    assert result["status"] == "paused" and result["reason"] == reason
    assert not any(day >= 6 for day, tool in world.daily_writes if tool == "farm_sleep")
    if case in {"due", "injected_sleep", "unsettled_dispatch", "unrelated_morning_menu", "bedtime_interrupted"}:
        assert not any(tool == "farm_sleep" for _, tool in world.daily_writes)
    if case in {"unrelated_morning_menu", "not_ready"}:
        assert not any(tool == "farm_settle" for _, tool in world.daily_writes)


@pytest.mark.anyio
async def test_unproved_pending_sleep_does_not_resend_or_advance(tmp_path):
    world = DailyWorld()
    world.lose_sleep_before_effect = True
    decide = make_spring_daily_decider(farm_day, schedule={DATES[6]: farm_day})

    def host():
        return SeasonLoop(world.call, tmp_path / "pending.sqlite", run_id="daily", observe_interval=0, decide=decide)

    plan = {**PLAN, "end_date": DATES[6]}
    assert (await host().run(plan))["reason"] == "disconnected"
    write_count = len(world.daily_writes)
    assert (await host().run(plan))["reason"] == "effect_unverified"
    assert len(world.daily_writes) == write_count and world.day == 5


@pytest.mark.anyio
@pytest.mark.parametrize("limit", [None, 5, 6])
async def test_schedule_respects_explicit_plan_end(tmp_path, limit):
    world = DailyWorld()
    plan = {**deepcopy(PLAN), "end_date": DATES[limit] if limit else None}
    loop = SeasonLoop(world.call, tmp_path / "bounded.sqlite", run_id="daily",
                      decide=make_spring_daily_decider(farm_day, schedule={DATES[6]: farm_day, DATES[7]: farm_day}))
    assert await loop.run(plan) == {"status": "completed", "game_date": DATES[limit or 5]}
    assert [day for day, tool in world.daily_writes if tool == "farm_sleep"] == ([5] if limit == 6 else [])


@pytest.mark.anyio
@pytest.mark.parametrize(("day", "reason"), [
    (4, "spring_daily_handoff_unreached"), (6, "spring_daily_handoff_unverified"),
])
async def test_explicit_daily_stage_needs_spring_five_handoff(tmp_path, day, reason):
    world = DailyWorld()
    world.state["game_date"] = f"Spring {day}, Year 1"

    async def earlier(*_):
        return None

    plan = {**PLAN, "start_date": None, "spring_daily_until": DATES[6]}
    loop = SeasonLoop(world.call, tmp_path / "daily.sqlite", run_id="daily",
                      decide=make_spring_daily_decider(earlier, schedule={DATES[6]: farm_day}))
    assert (await loop.run(plan))["reason"] == reason
    assert world.daily_writes == []
    assert all(row["status"] != "completed" for row in loop.records())


@pytest.mark.parametrize("settled", [False, True])
def test_due_work_checks_every_itinerary_settlement(monkeypatch, settled):
    from stardew_agent import season_spring_daily
    from stardew_agent.season.contracts import MOUNTAIN_FISH_METRIC, SeasonPlan

    rows = [{"status": "started", "operation_id": None, "run_id": "daily", "save_id": "save", "farmer_id": "farmer"},
            {"status": "intent", "operation_id": "ship", "metadata": {"fishing_shipping": "outing_4"},
             "run_id": "daily", "save_id": "save", "farmer_id": "farmer"},
            {"status": "observed", "operation_id": "ship", "run_id": "daily", "save_id": "save", "farmer_id": "farmer"}]
    days = ["Spring 2, Year 1", "Spring 4, Year 1"]
    plan = SeasonPlan.model_validate({**PLAN, "start_date": None, "goals": [
        {**PLAN["goals"][0], "id": f"catch_{day}", "deadline": date,
         "success": [{"metric": MOUNTAIN_FISH_METRIC, "operator": "gte", "value": 1}]}
        for day, date in zip((2, 4), days, strict=True)
    ], "fishing_itinerary": [
        {"goal_id": f"catch_{day}", "outing_date": date, "ship_surplus": day == 4}
        for day, date in zip((2, 4), days, strict=True)
    ]})
    progress = {"goals": [{"status": "achieved", "deadline": date} for date in days],
                "fishing_itinerary": [
                    {"outing_date": days[0], "operation_id": "outing_2", "verified_catches": 1,
                     "target_catches": 1, "settlement": None},
                    {"outing_date": days[1], "operation_id": "outing_4", "verified_catches": 1,
                     "target_catches": 1, "settlement": {"settlement_id": "verified"} if settled else None},
                ]}
    monkeypatch.setattr(season_spring_daily, "summarize_progress", lambda *args, **kwargs: progress)
    state = {"save_key": "save", "player": {"farmer_id": "farmer"}, "game_date": DATES[5]}
    if settled:
        season_spring_daily._require_due_work(state, plan, rows)
    else:
        with pytest.raises(SeasonPaused, match="spring_daily_work_pending"):
            season_spring_daily._require_due_work(state, plan, rows)
