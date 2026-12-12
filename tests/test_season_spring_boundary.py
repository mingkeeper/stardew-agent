from copy import deepcopy

import pytest

from stardew_agent.season_loop import PlannedAction, SeasonLoop
from stardew_agent.season_spring_boundary import make_spring_boundary_decider, spring_boundary_evidence
from stardew_agent.season_spring_daily import make_spring_daily_decider

import test_season_spring_daily as early_spring
from test_season_spring_daily import DailyWorld, farm_day


SPRING_END = "Spring 28, Year 1"
SUMMER = "Summer 1, Year 1"
DATES = {day: f"Spring {day}, Year 1" for day in range(5, 29)} | {29: SUMMER}


@pytest.fixture(autouse=True)
def full_fake_calendar(monkeypatch):
    monkeypatch.setattr(early_spring, "DATES", DATES)


def seasonal_farm():
    return make_spring_daily_decider(farm_day, schedule={DATES[day]: farm_day for day in range(6, 29)})


class BoundaryWorld(DailyWorld):
    def __init__(self, fault=None):
        super().__init__()
        self.fault = fault
        self.lost_observation = False

    async def call(self, tool, args):
        if tool == "observe" and self.lost_observation:
            self.lost_observation = False
            raise ConnectionError("lost first Summer 1 observation")
        if self.day != 28 or tool != "farm_sleep":
            return await super().call(tool, args)
        if self.fault == "lost_receipt":
            self.disconnect = tool
        if self.fault == "no_transition":
            self.lose_sleep_before_effect = True
        received = await super().call(tool, args)
        if self.fault == "lost_observation":
            self.lost_observation = True
        if self.fault == "wrong_date":
            self.state["game_date"] = "Summer 2, Year 1"
        return {**received, "session_id": args["session_id"], "control_epoch": args["control_epoch"],
                "target": args["target"], "reason": "sleep_started",
                "before": {"day": args["day"] - int(self.fault == "wrong_receipt")},
                "after": {"day": args["day"], "time_went_to_bed": 2200}}

    def reloaded_observation(self):
        return {**self.state, "session_id": "new-save-session", "control_epoch": 0, "seq": 1}


@pytest.mark.anyio
@pytest.mark.parametrize("through", [SPRING_END, SUMMER])
async def test_daily_schedule_does_not_cross_the_season_on_its_own(tmp_path, through):
    world = DailyWorld()
    plan = {**early_spring.PLAN, "end_date": through}
    loop = SeasonLoop(world.call, tmp_path / "spring.sqlite", run_id="boundary", decide=seasonal_farm(), observe_interval=0)
    result = await loop.run(plan)
    assert world.day == 28 and (28, "farm_sleep") not in world.daily_writes
    if through == SPRING_END:
        assert result == {"status": "completed", "game_date": SPRING_END}
    else:
        assert result["reason"] == "spring_daily_unscheduled"


@pytest.mark.anyio
@pytest.mark.parametrize("fault", [None, "lost_observation", "lost_receipt", "wrong_receipt", "no_transition", "wrong_date"])
async def test_explicit_summer_boundary_recovers_once_and_waits_for_manual_reload(tmp_path, fault):
    world = BoundaryWorld(fault)
    plan = {**early_spring.PLAN, "end_date": SUMMER}
    policy = make_spring_boundary_decider(seasonal_farm(), final_day=farm_day, overnight_to_summer=True)

    def host():
        return SeasonLoop(world.call, tmp_path / "summer.sqlite", run_id="boundary", decide=policy, observe_interval=0)

    result = await host().run(plan)
    if fault in {"lost_observation", "lost_receipt", "no_transition"}:
        assert result["reason"] == "disconnected"
        result = await host().run(plan)
    assert world.daily_writes.count((28, "farm_sleep")) == 1
    assert not any(day >= 29 for day, _ in world.daily_writes)
    if fault in {"no_transition", "wrong_date"}:
        assert result["reason"] == ("effect_unverified" if fault == "no_transition" else "date_mismatch")
        assert spring_boundary_evidence(host().records(), overnight_to_summer=True)["overnight"]["status"] == "pending"
        return

    assert result["reason"] == "spring_boundary_reload_pending" and result["game_date"] == SUMMER
    records = host().records()
    same_session = spring_boundary_evidence(records, world.state, overnight_to_summer=True)
    new_session = spring_boundary_evidence(records, world.reloaded_observation(), overnight_to_summer=True)
    assert same_session["season_completion"] == new_session["season_completion"] == "not_evaluated"
    assert same_session["summer_intents"] == new_session["summer_intents"] == 0
    if fault in {"lost_receipt", "wrong_receipt"}:
        assert new_session["overnight"]["status"] == "observed"
        assert new_session["reload"] == {"status": "pending", "reason": "overnight_receipt_unverified"}
    else:
        assert same_session["overnight"]["status"] == "verified"
        assert same_session["reload"] == {"status": "pending", "reason": "same_session"}
        assert new_session["reload"] == {"status": "verified", "game_date": SUMMER, "save_id": "save",
                                         "farmer_id": "farmer", "session_id": "new-save-session", "seq": 1}
        for key, wrong in (("save_key", "other"), ("player", {"farmer_id": "other"}), ("game_date", SPRING_END)):
            invalid = {**world.reloaded_observation(), key: wrong}
            evidence = spring_boundary_evidence(records, invalid, overnight_to_summer=True)
            assert evidence["reload"]["reason"] == "reload_observation_mismatch"
        summer_intent = {**records[0], "status": "intent", "game_date": SUMMER}
        assert spring_boundary_evidence([*records, summer_intent], world.reloaded_observation(),
                                         overnight_to_summer=True)["reload"]["reason"] == "summer_actions_present"
    writes = list(world.daily_writes)
    world.state = world.reloaded_observation()
    resumed = await host().run(plan, resume_control=True)
    if fault in {"lost_receipt", "wrong_receipt"}:
        assert resumed["reason"] == "spring_boundary_reload_pending"
    else:
        assert resumed == {"status": "completed", "game_date": SUMMER}
    assert world.daily_writes == writes
    assert host().records()[:len(records)] == records


@pytest.mark.anyio
@pytest.mark.parametrize(("case", "reason"), [
    ("unrequested", None),
    ("deadline", "spring_boundary_deadline"),
    ("pending", "spring_daily_work_pending"),
    ("unexpected_exit", "spring_boundary_manual_reload_only"),
])
async def test_spring_boundary_does_not_cross_without_authorization_and_due_work(tmp_path, case, reason):
    world = BoundaryWorld()
    plan = {**deepcopy(early_spring.PLAN), "end_date": SPRING_END if case == "deadline" else SUMMER}
    if case == "pending":
        plan["goals"].append({**plan["goals"][0], "id": "additional", "deadline": SPRING_END,
                              "success": [{"metric": "parsnip_tiles_watered", "operator": "eq", "value": 2}]})

    async def final_day(state, plan, records, read):
        if case == "unexpected_exit":
            return PlannedAction(None, "exit_to_title", {})
        return await farm_day(state, plan, records, read)

    policy = make_spring_boundary_decider(seasonal_farm(), final_day=final_day, overnight_to_summer=case != "unrequested")
    loop = SeasonLoop(world.call, tmp_path / "spring-stop.sqlite", run_id="boundary", decide=policy, observe_interval=0)
    result = await loop.run(plan)
    assert world.day == 28 and (28, "farm_sleep") not in world.daily_writes
    if reason:
        assert result["reason"] == reason
    else:
        assert result == {"status": "completed", "game_date": SPRING_END}
        assert spring_boundary_evidence(loop.records())["reload"]["status"] == "not_requested"
