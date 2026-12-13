from collections import Counter
from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_mine_descent_evidence import _bag_gains
from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, stack


def recovering_with_cheese():
    world = DescentWorld()
    state = world.state
    state["control_epoch"] = 1
    state["player"]["health"] = 55
    state["inventory"]["items"].extend([stack("(O)424", 4, slot=5), stack("(O)424", 1, slot=6, quality=2)])
    cheese = {
        "id": "serving-once", "session_id": state["session_id"], "visit_id": "visit-80",
        "farmer_id": state["player"]["farmer_id"], "control_epoch": 1,
        "item_id": "(O)424", "quality": 0, "slot": 5, "status": "pending", "reason": None,
        "quantity": 1, "debit_verified": True, "slot_before": 5, "slot_after": 4,
        "inventory_before": 5, "inventory_after": 4, "health_before": 55,
        "health_after": None, "native_health_before": None, "native_health_after": None,
    }
    state["mine_survival"].update(
        state="recovering", reason="mine_survival_food", min_health=30, recovered_epoch=None,
        clearance_supported=True, interrupted_operation_id=None,
        food={"food_allowlist": [{"item_id": "(O)424", "reserve": 1}], "pending": cheese, "consumption": []},
    )
    for key in ("rewards", "nodes"):
        state["mining"][key] = []
    state["pickups"] = []
    return world


def settle_cheese(state):
    watch = state["mine_survival"]
    food = watch["food"]
    food["consumption"].append({
        **food["pending"], "status": "succeeded", "reason": "food_consumed",
        "health_after": 100, "native_health_before": 55, "native_health_after": 100,
    })
    food["pending"] = None
    watch.update(state="watching", reason=None, recovered_epoch=2, remaining_ms=58_000)
    state["control_epoch"] = 2
    state["player"]["health"] = 100


@pytest.mark.anyio
@pytest.mark.parametrize("disconnect", [False, True], ids=["uninterrupted", "reopen-journal"])
async def test_floor80_resumes_same_journal_after_first_observation_already_contains_the_debit(tmp_path, disconnect):
    world = recovering_with_cheese()
    read = world.call
    reads = 0

    async def call(tool, args):
        nonlocal reads
        if tool == "observe":
            reads += 1
            if disconnect and reads == 2:
                raise ConnectionError("lost observation while the native serving was pending")
            if reads == 3:
                settle_cheese(world.state)
                if not disconnect:
                    world.state["control_epoch"] = 1
                    world.state["mine_survival"].update(state="recovering", reason="mine_survival_food", recovered_epoch=None)
            if not disconnect and reads == 4:
                world.state["control_epoch"] = 2
                world.state["mine_survival"].update(state="watching", reason=None, recovered_epoch=2, remaining_ms=57_000)
        else:
            assert tool == "mine_transition" and args["control_epoch"] == 2
        return await read(tool, args)

    world.call = call
    journal = tmp_path / "mine80.sqlite"
    limits = replace(LIMITS, finish_floor=81)
    loop = host(world, journal, limits)
    if disconnect:
        assert (await loop.run(GOALS))["reason"] == "disconnected"
        loop = host(world, journal, limits)
    assert (await loop.run(GOALS))["status"] == "completed"
    assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
    assert [tool for _, tool, _ in world.writes] == ["mine_transition"]
    assert world.state["inventory"]["items"][-2]["quantity"] == 4
    resumed = [row for row in loop.records() if row["evidence"].get("verified_by") == "mine_survival"]
    assert len(resumed) == 1 and resumed[0]["evidence"]["before"]["mine_survival"]["food"]["pending"]["debit_verified"]


@pytest.mark.anyio
@pytest.mark.parametrize("resume_control", [False, True])
async def test_reopening_a_food_wait_does_not_authorize_an_unrelated_epoch(tmp_path, resume_control):
    world = recovering_with_cheese()
    read = world.call
    reads = 0

    async def call(tool, args):
        nonlocal reads
        if tool == "observe":
            reads += 1
            if reads == 2:
                raise ConnectionError("lost observation while the native serving was pending")
            if reads == 3:
                settle_cheese(world.state)
                world.state["control_epoch"] = 3
                world.state["mine_survival"]["recovered_epoch"] = 3
        return await read(tool, args)

    world.call = call
    journal = tmp_path / "takeover.sqlite"
    limits = replace(LIMITS, finish_floor=81)
    assert (await host(world, journal, limits).run(GOALS))["reason"] == "disconnected"
    assert (await host(world, journal, limits).run(GOALS, resume_control=resume_control))["reason"] == (
        "mine_descent_local_clearance_unverified"
    )
    assert not world.writes


@pytest.mark.parametrize("case", [
    "already_paid", "next_serving", "before_debit", "not_yet_debited", "same_pending", "pending_epoch_changed",
    "last_piece", "invalid_empty_slot", "uncertain",
    "wrong_id", "wrong_farmer", "wrong_session", "wrong_visit", "wrong_epoch", "wrong_quality", "wrong_slot",
    "wrong_total", "wrong_reason", "claimed_paid_but_stock_before", "reserve", "duplicate", "disappeared", "changed_allowlist",
])
def test_pending_debit_is_bound_to_the_same_serving_and_stock(case):
    before = recovering_with_cheese().state
    food = before["mine_survival"]["food"]
    pending = food["pending"]
    after = deepcopy(before)
    settle_cheese(after)
    terminal = after["mine_survival"]["food"]["consumption"][0]
    if case in {"same_pending", "pending_epoch_changed"}:
        after = deepcopy(before)
        if case == "pending_epoch_changed":
            after["control_epoch"] += 1
    if case in {"before_debit", "not_yet_debited", "uncertain", "claimed_paid_but_stock_before"}:
        before["inventory"]["items"][-2]["quantity"] = 5
        if case == "before_debit":
            food["pending"] = None
        elif case == "not_yet_debited":
            pending.update(debit_verified=False, quantity=None, slot_after=5, inventory_after=5)
        elif case == "uncertain":
            pending.update(debit_verified=False, quantity=None, slot_after=None, inventory_after=None)
    if case in {"last_piece", "invalid_empty_slot"}:
        pending.update(slot_before=1, slot_after=0, inventory_before=1, inventory_after=0)
        terminal.update(slot_before=1, slot_after=0, inventory_before=1, inventory_after=0)
        if case == "invalid_empty_slot":
            pending["slot"] = terminal["slot"] = before["inventory"]["capacity"]
        for frame in (before, after):
            frame["inventory"]["items"].pop(-2)
    if case == "next_serving":
        after["inventory"]["items"][-2]["quantity"] = 3
        after["mine_survival"]["food"]["consumption"].append({
            **terminal, "id": "next-serving", "slot_before": 4, "slot_after": 3,
            "inventory_before": 4, "inventory_after": 3,
        })
    if case == "reserve":
        for frame in (before, after):
            frame["mine_survival"]["food"]["food_allowlist"][0]["reserve"] = 6
    if case == "changed_allowlist":
        after["mine_survival"]["food"]["food_allowlist"][0]["reserve"] = 0
    if case == "duplicate":
        after["mine_survival"]["food"]["consumption"].append(deepcopy(terminal))
    if case == "disappeared":
        after["mine_survival"]["food"]["consumption"].clear()
    fields = {"wrong_id": ("id", "other"), "wrong_farmer": ("farmer_id", "other"),
              "wrong_session": ("session_id", "other"), "wrong_visit": ("visit_id", "other"),
              "wrong_epoch": ("control_epoch", 2), "wrong_quality": ("quality", 2),
              "wrong_slot": ("slot", 6), "wrong_total": ("inventory_after", 3), "wrong_reason": ("reason", "other")}
    if case in fields:
        field, value = fields[case]
        terminal[field] = value
    proved = {"already_paid", "next_serving", "before_debit", "not_yet_debited", "same_pending", "last_piece"}
    expected = Counter() if case in proved else None
    assert _bag_gains(before, after) == expected
