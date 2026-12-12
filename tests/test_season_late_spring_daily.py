import pytest

from stardew_agent.season_loop import COMPLETED_ACTION_STATUSES, PlannedAction, SeasonLoop, SeasonPaused, tile_at
from stardew_agent.season_spring_daily import make_spring_daily_decider

import test_season_spring_daily as early_spring
from test_season_loop import TILE
from test_season_spring_daily import DailyWorld, farm_day


DATES = {day: f"Spring {day}, Year 1" for day in range(5, 29)}
FESTIVAL_DAY = DATES[13]
BERRY = {**TILE, "x": TILE["x"] + 1}
SEED = "(O)745"


@pytest.fixture(autouse=True)
def extended_fake_calendar(monkeypatch):
    monkeypatch.setattr(early_spring, "DATES", DATES)


def schedule(policy=farm_day, *, through=28):
    return {DATES[day]: policy for day in range(6, through + 1)}


def plan_for(end=DATES[28]):
    return {**early_spring.PLAN, "source_text": "春五交接，核实彩蛋节当晚农务，逐日照料至季末", "end_date": end}


class LateFarm(DailyWorld):
    """Synthetic evening operations. The native-shaped festival policies have their own fixtures."""

    def __init__(self, *, disconnect=None):
        super().__init__()
        self.late_disconnect = disconnect
        self.berry = {**BERRY, "same_frame": True, "has_hoe_dirt": True, "crop": None, "watered": False}
        self.state["tiles"].append(self.berry)

    async def call(self, tool, args):
        if (self.day, tool) == self.late_disconnect:
            self.disconnect = tool
            self.late_disconnect = None
        if tool == "move_to":
            self.state["player"].update(args["target"])
        elif tool == "interact":
            assert self.day == 13 and args["object_id"] == "synthetic_festival_handoff"
            self.state["game_time"] = 2200
            self.state["inventory"]["items"].append({"item_id": SEED, "quantity": 1, "quality": 0, "slot": 1})
        elif tool == "farm_plant":
            assert self.day == 13 and args["target"] == BERRY and args["seed_id"] == SEED
            [seed] = self.state["inventory"]["items"]
            seed["quantity"] -= 1
            self.berry["crop"] = {"crop_id": SEED, "dead": False, "fully_grown": False}
        elif tool == "farm_water" and args["target"] == BERRY:
            assert self.day == 13 and self.berry["crop"] is not None
            self.berry["watered"] = True
        else:
            if self.day == 13 and tool == "farm_sleep":
                assert self.berry["watered"]
            return await super().call(tool, args)
        self.daily_writes.append((self.day, tool))
        return {"status": "succeeded", "operation_id": args["operation_id"]}


def festival_day(*, pending=None, steps=0):
    async def decide(state, plan, records, read):
        if state["map_id"] != "Farm":
            return await farm_day(state, plan, records, read)
        completed = [row for row in records if row["game_date"] == FESTIVAL_DAY and row["status"] in COMPLETED_ACTION_STATUSES]
        if not any(row["metadata"].get("synthetic_festival_handoff") for row in completed):
            if pending == "festival":
                raise SeasonPaused("festival_action_unverified")
            return PlannedAction(None, "interact", {"target": TILE, "object_id": "synthetic_festival_handoff"},
                                 metadata={"synthetic_festival_handoff": True})
        walked = sum(row["metadata"].get("synthetic_evening_path") is True for row in completed)
        if walked < steps:
            return PlannedAction(None, "move_to", {"target": {**TILE, "x": TILE["x"] + walked + 1}},
                                 metadata={"synthetic_evening_path": True})
        berry = tile_at(state, BERRY)
        if not berry["crop"]:
            if pending == "planting":
                raise SeasonPaused("strawberry_planting_capacity_shortfall")
            return PlannedAction(None, "farm_plant", {"target": BERRY, "seed_id": SEED})
        if not berry["watered"]:
            return PlannedAction(None, "farm_water", {"target": BERRY})
        return await farm_day(state, plan, records, read)

    return decide


@pytest.mark.anyio
@pytest.mark.parametrize("disconnect", [None, (13, "farm_sleep"), (14, "farm_settle")])
async def test_late_spring_uses_the_same_journal_scheduler(tmp_path, disconnect):
    world = LateFarm(disconnect=disconnect)

    async def earlier(state, plan, records, read):
        assert state["game_date"] != FESTIVAL_DAY
        return await farm_day(state, plan, records, read)

    policy = make_spring_daily_decider(
        earlier, schedule={**schedule(), FESTIVAL_DAY: festival_day()},
        story_pending=lambda state, *_: state["game_date"] == FESTIVAL_DAY,
    )

    def host():
        return SeasonLoop(world.call, tmp_path / "season.sqlite", run_id="late", decide=policy, observe_interval=0)

    result = await host().run(plan_for())
    if disconnect:
        assert result["reason"] == "disconnected"
        result = await host().run(plan_for())
    assert result == {"status": "completed", "game_date": DATES[28]}
    writes = list(world.daily_writes)
    assert [day for day, tool in writes if tool == "farm_sleep"] == list(range(5, 28))
    assert [day for day, tool in writes if tool == "farm_settle"] == list(range(6, 29))
    assert [tool for day, tool in writes if day == 13] == [
        "farm_settle", "travel_to", "interact", "farm_plant", "farm_water", "farm_water", "travel_to", "farm_sleep",
    ]
    for day in range(14, 29):
        assert writes.index((day, "farm_settle")) < writes.index((day, "farm_water"))
    rows = host().records()
    assert [row["game_date"] for row in rows if row["status"] == "completed"] == [DATES[28]]
    assert await host().run(plan_for()) == result and world.daily_writes == writes


@pytest.mark.anyio
@pytest.mark.parametrize(("pending", "reason"), [
    ("festival", "festival_action_unverified"), ("planting", "strawberry_planting_capacity_shortfall"),
])
async def test_unfinished_festival_or_evening_planting_prevents_sleep(tmp_path, pending, reason):
    world = LateFarm()
    policy = make_spring_daily_decider(farm_day, schedule={**schedule(), FESTIVAL_DAY: festival_day(pending=pending)})
    loop = SeasonLoop(world.call, tmp_path / "pending.sqlite", run_id="late", decide=policy, observe_interval=0)
    result = await loop.run(plan_for())
    assert result["reason"] == reason and result["game_date"] == FESTIVAL_DAY
    assert (13, "farm_sleep") not in world.daily_writes


@pytest.mark.anyio
async def test_daytime_handoff_cannot_waive_a_due_goal(tmp_path):
    world = LateFarm()
    plan = plan_for()
    due = {**plan["goals"][0], "id": "more_tiles", "deadline": FESTIVAL_DAY,
           "success": [{"metric": "parsnip_tiles_watered", "operator": "eq", "value": 2}]}
    plan["goals"] = [*plan["goals"], due]
    policy = make_spring_daily_decider(farm_day, schedule={**schedule(), FESTIVAL_DAY: festival_day()})
    loop = SeasonLoop(world.call, tmp_path / "due.sqlite", run_id="late", decide=policy, observe_interval=0)
    result = await loop.run(plan)
    assert result["reason"] == "spring_daily_work_pending" and result["game_date"] == FESTIVAL_DAY
    assert (13, "farm_plant") in world.daily_writes and world.berry["watered"]
    assert (13, "farm_sleep") not in world.daily_writes


@pytest.mark.anyio
async def test_unobserved_late_sleep_does_not_reissue(tmp_path):
    world = LateFarm()

    async def call(tool, args):
        if world.day == 13 and tool == "farm_sleep":
            world.lose_sleep_before_effect = True
        return await world.call(tool, args)

    policy = make_spring_daily_decider(farm_day, schedule={**schedule(), FESTIVAL_DAY: festival_day()})

    def host():
        return SeasonLoop(call, tmp_path / "pending-sleep.sqlite", run_id="late", decide=policy, observe_interval=0)

    assert (await host().run(plan_for()))["reason"] == "disconnected"
    assert (await host().run(plan_for()))["reason"] == "effect_unverified"
    assert world.daily_writes.count((13, "farm_sleep")) == 1 and world.day == 13


@pytest.mark.anyio
async def test_action_limit_can_resume_finite_evening_work_without_duplicates(tmp_path):
    world = LateFarm()
    policy = make_spring_daily_decider(farm_day, schedule={**schedule(), FESTIVAL_DAY: festival_day(steps=193)})

    def host():
        return SeasonLoop(world.call, tmp_path / "limit.sqlite", run_id="late", decide=policy, observe_interval=0)

    first = await host().run(plan_for())
    assert first["reason"] == "action_limit" and first["game_date"] == FESTIVAL_DAY
    assert (13, "farm_sleep") not in world.daily_writes
    prefix = host().records()
    assert await host().run(plan_for()) == {"status": "completed", "game_date": DATES[28]}
    records = host().records()
    assert records[:len(prefix)] == prefix
    path = [row for row in records if row["status"] == "intent" and row["metadata"].get("synthetic_evening_path")]
    assert len({row["evidence"]["arguments"]["target"]["x"] for row in path}) == len(path) == 193
    assert world.daily_writes.count((13, "interact")) == world.daily_writes.count((13, "farm_sleep")) == 1


def test_schedule_rejects_a_gap_and_summer_booking():
    gapped = schedule()
    del gapped[DATES[17]]
    for invalid in (gapped, {**schedule(), "Summer 1, Year 1": farm_day}):
        with pytest.raises(ValueError, match="连续"):
            make_spring_daily_decider(farm_day, schedule=invalid)


@pytest.mark.anyio
async def test_missing_prior_night_cannot_start_late_day(tmp_path):
    world = DailyWorld()
    world.day = 14
    world.state["game_date"] = DATES[14]
    loop = SeasonLoop(world.call, tmp_path / "skip.sqlite", run_id="late",
                      decide=make_spring_daily_decider(farm_day, schedule=schedule()))
    result = await loop.run(plan_for())
    assert result["reason"] == "spring_daily_handoff_unverified" and world.daily_writes == []


@pytest.mark.anyio
@pytest.mark.parametrize("last", [12, 13, 27, None])
async def test_short_plan_or_end_of_spring_remains_a_hard_cap(tmp_path, last):
    world = LateFarm()
    end = DATES[last] if last else "Summer 1, Year 1"
    policy = make_spring_daily_decider(farm_day, schedule={**schedule(), FESTIVAL_DAY: festival_day()})
    loop = SeasonLoop(world.call, tmp_path / "cap.sqlite", run_id="late", decide=policy, observe_interval=0)
    result = await loop.run(plan_for(end))
    assert world.day == (last or 28)
    if last:
        assert result == {"status": "completed", "game_date": DATES[last]}
    else:
        assert result["reason"] == "spring_daily_unscheduled"
    assert (world.day, "farm_sleep") not in world.daily_writes
