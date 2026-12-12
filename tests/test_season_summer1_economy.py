from copy import deepcopy

import pytest

from stardew_agent.season.contracts import (
    SPRING_12, SPRING_13, SPRING_13_STRAWBERRY_METRIC, SPRING_28, SUMMER_1, SUMMER_1_RELOAD_METRIC, SeasonPlan,
)
from stardew_agent.season.progress import summarize_progress
from stardew_agent.season.summer1_host import RELOAD_CHECKPOINT, RELOAD_OBSERVATION, boundary_progress, resume_summer1
from stardew_agent.season_loop import SeasonLoop
from stardew_agent.season_spring_boundary import SPRING_CLOSEOUT

BED = {"map_id": "FarmHouse", "x": 7, "y": 5}
BERRY = {"item_id": "(O)400", "quality": 1, "quantity": 16, "slot": 1}


def goal(name, metric, date):
    return {"id": name, "priority": 1, "deadline": date, "prerequisites": [], "alternatives": [],
            "success": [{"metric": metric, "operator": "eq", "value": True}]}


PLAN = SeasonPlan.model_validate({
    "source_text": "睡到夏一，手动重载后核对钱包和背包",
    "start_date": "Spring 1, Year 1", "end_date": SUMMER_1, "spring_daily_until": SPRING_12,
    "spring13_festival": {"goal_id": "festival", "budget": 50, "reserve_gold": 0},
    "late_spring_until": SPRING_28, "summer1_reload_goal_id": "summer",
    "constraints": [], "unrecognized": [],
    "goals": [goal("festival", SPRING_13_STRAWBERRY_METRIC, SPRING_13),
              goal("summer", SUMMER_1_RELOAD_METRIC, SUMMER_1)],
})


def observation(date, *, seq, wallet, session="spring"):
    summer = date == SUMMER_1
    return {"save_key": "save", "player": {"farmer_id": "farmer", **BED}, "map_id": BED["map_id"], "seq": seq,
            "session_id": session, "control_epoch": 0, "game_date": date, "game_time": 600 if summer else 2200,
            "wallet": wallet, "inventory": {"items": [dict(BERRY)]},
            "menu": "ShippingMenu" if summer and session == "spring" else None,
            "menu_state": {"id": "settlement"} if summer and session == "spring" else None}


class Boundary:
    def __init__(self, path, *, credit=0, receipt=True, morning=True, morning_menu=True):
        self.calls = []
        self.credit = credit
        spring = observation(SPRING_28, seq=2, wallet=100)
        self.state = observation(SUMMER_1, seq=3, wallet=100 + credit)
        self.details = {"ok": True, "section": "shipping", "day": 28, "map_id": "FarmHouse", "menu_id": "settlement",
                        "data": {"wallet": 100 + credit, "shipping_income": credit, "pending_settlement": True,
                                 "settlement_ready": True}}
        self.loop = SeasonLoop(self.call, path, run_id="test", observe_interval=0)
        rows = []
        self.loop._append(rows, spring, "started", after=spring, goals=PLAN.model_dump(mode="json"))
        args = {"target": BED, "day": 27, "operation_id": "night", "session_id": "spring", "control_epoch": 0}
        report = {"game_date": SPRING_28, "save_id": "save", "farmer_id": "farmer", "wallet": 100,
                  "session_id": "spring", "control_epoch": 0, "seq": 1, "shipping": {"pending_settlement": False}}
        intent = self.loop._append(rows, spring, "intent", intent={
            "operation_id": "night", "goal_id": None, "metadata": {"spring_boundary": "sleep", SPRING_CLOSEOUT: report},
        }, before=spring, tool="farm_sleep", arguments=args, metric=None)
        if receipt:
            self.loop._append(rows, spring, "receipt", intent=intent, receipt={
                **args, "status": "succeeded", "reason": "sleep_started", "before": {"day": 27}, "after": {"day": 27},
            })
        if morning:
            after = self.state if morning_menu else {**self.state, "menu": None, "menu_state": None}
            self.loop._append(rows, self.state, "observed", intent=intent, tool="farm_sleep",
                              after=after, verified_by="observation")

    async def call(self, tool, args):
        self.calls.append(tool)
        if tool == "observe":
            self.state["seq"] += 1
            return {"ok": True, "observation": deepcopy(self.state)}
        assert tool == "farm_details" and args == {"section": "shipping"}
        return deepcopy(self.details)

    def reload(self):
        self.state.update(session_id="new", seq=0, menu=None, menu_state=None)

    async def resume(self):
        result = await resume_summer1(self.loop, PLAN, resume_control=True)
        assert set(self.calls) <= {"observe", "farm_details"}
        return result

    def progress(self, records=None):
        if records is None:
            records = self.loop.records()
        report = summarize_progress(PLAN, records, run_id="test", save_id="save", farmer_id="farmer", game_date=SUMMER_1)
        return report["spring_boundary"], next(goal["status"] for goal in report["goals"] if goal["id"] == "summer")


@pytest.mark.anyio
async def test_same_quality_inventory_compares_totals_and_latest_drift_revokes_achievement(tmp_path):
    world = Boundary(tmp_path / "run.sqlite")
    world.reload()
    world.state["inventory"]["items"] = [{**BERRY, "quantity": 6}, {**BERRY, "quantity": 10, "slot": 8}]
    assert (await world.resume())["status"] == "completed"
    proof, status = world.progress()
    assert status == "achieved" and proof["economy"]["reload"]["backpack"] == {"status": "matched", "changes": []}

    world.state.update(wallet=877, inventory={"items": [{**BERRY, "quality": 0, "quantity": 1}]})
    assert (await world.resume())["reason"] == "spring_boundary_reload_economy_mismatch"
    proof, status = world.progress()
    assert status == "pending" and proof["reload_identity"]["status"] == "verified"
    assert proof["economy"]["reload"]["wallet"] == {"status": "unexplained", "before": 100, "after": 877, "delta": 777}
    assert proof["economy"]["reload"]["backpack"]["changes"] == [
        {"item_id": "(O)400", "quality": 0, "before": 0, "after": 1},
        {"item_id": "(O)400", "quality": 1, "before": 16, "after": 0},
    ]
    rows = world.loop.records()
    assert rows[-1]["status"] == RELOAD_OBSERVATION
    assert (await world.resume())["status"] == "paused" and world.loop.records() == rows


@pytest.mark.anyio
@pytest.mark.parametrize("wallet", [145, 146])
async def test_shipping_requires_exact_native_credit_and_is_rechecked_on_export(tmp_path, wallet):
    world = Boundary(tmp_path / "run.sqlite", credit=45, morning_menu=False)
    world.details["data"]["wallet"] = wallet
    assert (await world.resume())["reason"] == "spring_boundary_same_session"
    world.reload()
    result = await world.resume()
    proof, status = world.progress()
    if wallet != 145:
        assert result["reason"] == "spring_boundary_overnight_economy_mismatch"
        assert status == "pending" and proof["economy"]["overnight"]["wallet"]["status"] == "unexplained"
        return
    assert result["status"] == "completed" and status == "achieved"
    assert proof["economy"]["overnight"]["wallet"]["status"] == "settled"
    assert proof["economy"]["reload"]["wallet"]["delta"] == 0
    tampered = world.loop.records()
    shipping = next(row for row in tampered if row["status"] == "summer1_shipping_observed")
    shipping["evidence"]["details"]["data"]["shipping_income"] = 44
    assert world.progress(tampered)[1] == "pending"


@pytest.mark.anyio
@pytest.mark.parametrize("issue", ["no_receipt", "no_morning", "hidden_bag", "unknown_quality", "missing_wallet"])
async def test_missing_evidence_remains_pending(tmp_path, issue):
    world = Boundary(tmp_path / "run.sqlite", receipt=issue != "no_receipt", morning=issue != "no_morning")
    world.reload()
    if issue == "hidden_bag":
        world.state.pop("inventory")
    elif issue == "unknown_quality":
        world.state["inventory"]["items"][0].pop("quality")
    elif issue == "missing_wallet":
        world.state.pop("wallet")
    result = await world.resume()
    reason = {"no_receipt": "overnight_receipt_unverified", "no_morning": "overnight_unverified"}.get(
        issue, "reload_economy_unknown",
    )
    assert result["reason"] == "spring_boundary_" + reason
    assert world.progress()[1] == "pending"


@pytest.mark.parametrize(("inventory", "status"), [([BERRY], "verified"), ([], "pending"), (None, "pending")])
def test_legacy_success_status_is_recomputed_from_its_raw_snapshot(tmp_path, inventory, status):
    world = Boundary(tmp_path / "run.sqlite")
    legacy = observation(SUMMER_1, seq=1, wallet=100, session="old-reload")
    legacy["inventory"] = {"items": inventory}
    records = world.loop.records()
    world.loop._append(records, legacy, RELOAD_CHECKPOINT, after=legacy, overnight_operation_id="night")
    proof, checkpoint = boundary_progress(PLAN, world.loop.records(), (1, 1, 1))
    assert proof["reload"]["status"] == status
    assert bool(checkpoint) == (status == "verified")


def test_export_cannot_replace_original_morning_with_an_unrelated_row(tmp_path):
    world = Boundary(tmp_path / "run.sqlite")
    records = world.loop.records()
    morning = records[-1]
    reloaded = observation(SUMMER_1, seq=1, wallet=877, session="other-session")
    world.loop._append(records, reloaded, RELOAD_CHECKPOINT, after=reloaded, overnight_operation_id="night")
    forged = {**morning, "status": "resumed", "operation_id": None,
              "evidence": {"ref": morning["evidence"]["ref"], "after": {**morning["evidence"]["after"], "wallet": 877}}}
    records.insert(records.index(morning), forged)
    proof, status = world.progress(records)
    assert status == "pending" and proof["economy"]["reload"]["wallet"]["delta"] == 777
