"""Stamina-triggered native food is verified without issuing a second serving."""

from dataclasses import replace

import pytest

from stardew_agent.season_mine_descent_evidence import mine_food_same_serving, stamina_serving_proved
from stardew_agent.season_mine_materials import native_stamina

from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, stack

LIMITS = replace(LIMITS, start_floor=82, finish_floor=83, max_hits=6, stamina_reserve=1)


class StaminaWorld(DescentWorld):
    def __init__(self, *, health=100, energy=10, threshold=10, stock=1, fault=None, authorized=True, refill=135.0):
        super().__init__()
        self.reenter(82)
        self.state["mining"]["nodes"] = self.state["mining"]["nodes"][:1]
        self.state["mining"]["nodes"][0]["remaining_durability"] = 18
        self.state["player"].update(energy=energy, health=health, max_health=100)
        self.threshold = threshold
        self.reads = 0
        self.servings = 0
        self.fault = fault
        self.refill = refill
        food = {"food_allowlist": [{"item_id": "(O)424", "reserve": 0}] if authorized else [],
                "reason": None, "pending": None, "consumption": []}
        if threshold is not None:
            food["food_stamina_threshold"] = threshold
        self.state["mine_survival"].update(clearance_supported=True, min_health=35, reason=None,
                                           recovered_epoch=None, interrupted_operation_id=None, food=food)
        self.cheese = stack("(O)424", stock, slot=5)
        if stock:
            self.state["inventory"]["items"].append(self.cheese)

    async def call(self, tool, args):
        if tool != "observe":
            assert tool in {"mine_node", "mine_transition"} and self.state["mine_survival"]["state"] == "watching"
            return await super().call(tool, args)
        self.reads += 1
        state = self.state
        player = state["player"]
        watch = state["mine_survival"]
        food = watch["food"]
        if self.reads == 2 and food["food_allowlist"] and self.threshold is not None and player["energy"] <= self.threshold:
            if self.fault == "slot_changed":
                food["reason"] = "food_slot_changed"
            elif self.cheese in state["inventory"]["items"]:
                self.servings += 1
                count = self.cheese["quantity"]
                self.cheese["quantity"] -= 1
                if not self.cheese["quantity"]:
                    state["inventory"]["items"].remove(self.cheese)
                state["control_epoch"] = 1
                watch.update(state="recovering", reason="mine_survival_food", remaining_ms=59_000)
                food["pending"] = {
                    "id": "cheese-once", "session_id": state["session_id"], "visit_id": "visit-82",
                    "farmer_id": player["farmer_id"], "control_epoch": 1, "item_id": "(O)424", "quality": 0, "slot": 5,
                    "status": "pending", "reason": None, "quantity": 1, "debit_verified": True,
                    "slot_before": count, "slot_after": count - 1, "inventory_before": count, "inventory_after": count - 1,
                    "trigger": "stamina", "health_before": player["health"], "health_after": None,
                    "stamina_before": player["energy"], "stamina_after": None,
                }
        if self.reads == 3 and self.fault == "disconnect":
            raise ConnectionError("lost the stream after the native debit")
        if self.reads == 4 and food["pending"] and self.fault != "unsettled":
            pending = food["pending"]
            player.update(energy=self.refill, health=100)
            serving = {**pending, "status": "succeeded", "reason": "food_consumed", "health_after": 100,
                       "stamina_after": self.refill, "native_stamina_before": 10.0, "native_stamina_after": self.refill}
            if self.fault == "unknown":
                serving.update(status="unknown", reason="food_effect_unverified", native_stamina_after=None)
            if self.fault == "mismatched_slot":
                serving["slot"] = 6
            if self.fault == "stale_energy":
                player["energy"] -= 1
            food.update(pending=None, consumption=[serving])
            state["control_epoch"] = 2
            watch.update(state="watching", reason=None, recovered_epoch=2, remaining_ms=58_000)
        return await super().call(tool, args)


@pytest.mark.anyio
@pytest.mark.parametrize(("health", "stock", "fault"), [(100, 1, None), (40, 10, None), (100, 1, "disconnect")])
async def test_stamina_serving_replans_after_native_refill_and_debit(tmp_path, health, stock, fault):
    world = StaminaWorld(health=health, stock=stock, fault=fault)
    journal = tmp_path / "mine.sqlite"
    loop = host(world, journal, LIMITS)
    if fault:
        assert (await loop.run(GOALS))["reason"] == "disconnected"
        assert world.servings == 1 and world.writes == []
        loop = host(world, journal, LIMITS)

    result = await loop.run(GOALS)
    assert result["status"] == "completed", result
    assert world.servings == 1
    assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_transition"]
    assert world.writes[0][2]["max_hits"] == 6 and world.writes[0][2]["control_epoch"] == 2
    assert world.cheese["quantity"] == stock - 1
    records = loop.records()
    [serving] = [row for row in records if row["evidence"].get("verified_by") == "mine_survival"]
    assert serving["evidence"]["after"]["player"]["energy"] == 135.0
    [receipt] = serving["evidence"]["after"]["mine_survival"]["food"]["consumption"]
    assert receipt["trigger"] == "stamina" and receipt["health_before"] == health
    assert (await host(world, journal, LIMITS).run(GOALS))["status"] == "completed"
    assert loop.records() == records


@pytest.mark.anyio
@pytest.mark.parametrize(("fault", "reason"), [
    ("unknown", "mine_descent_local_clearance_unverified"),
    ("mismatched_slot", "mine_descent_local_clearance_unverified"),
    ("stale_energy", "mine_descent_local_clearance_unverified"),
    ("slot_changed", "mine_descent_food_slot_changed"),
    ("unsettled", "mine_descent_local_clearance_timeout"),
])
async def test_stamina_wait_terminates_without_a_mine_write_when_proof_fails(tmp_path, fault, reason):
    world = StaminaWorld(fault=fault)
    result = await host(world, tmp_path / "mine.sqlite", LIMITS).run(GOALS)
    assert result["reason"] == reason and not world.writes
    assert world.servings == int(fault != "slot_changed")
    assert world.reads <= 17


@pytest.mark.anyio
@pytest.mark.parametrize(("threshold", "energy", "stock", "authorized"), [
    (None, 10, 1, True), (10, 10, 1, False), (10, 10, 0, True), (10, 11, 1, True),
])
async def test_stamina_limit_is_preserved_without_eligible_food(tmp_path, threshold, energy, stock, authorized):
    world = StaminaWorld(threshold=threshold, energy=energy, stock=stock, authorized=authorized)
    result = await host(world, tmp_path / "mine.sqlite", LIMITS).run(GOALS)
    assert result["reason"] == "mine_descent_stamina_limit" and not world.writes
    assert world.reads == 1 and world.servings == 0


@pytest.mark.anyio
async def test_six_hits_preserve_the_reserve_with_thirteen_energy(tmp_path):
    world = StaminaWorld(energy=13)
    assert (await host(world, tmp_path / "mine.sqlite", LIMITS).run(GOALS))["status"] == "completed"
    assert world.writes[0][2]["max_hits"] == 6
    assert world.state["player"]["energy"] == 1 and world.servings == 0


@pytest.mark.anyio
async def test_last_serving_is_verified_but_cannot_waive_the_stamina_budget(tmp_path):
    world = StaminaWorld(refill=12.0)
    loop = host(world, tmp_path / "mine.sqlite", LIMITS)
    result = await loop.run(GOALS)
    assert result["reason"] == "mine_descent_stamina_limit" and result["operation_id"] is None
    assert world.servings == 1 and world.cheese["quantity"] == 0 and not world.writes
    assert any(row["evidence"].get("verified_by") == "mine_survival" for row in loop.records())


@pytest.mark.anyio
async def test_standalone_pending_and_terminal_use_native_stamina_precision():
    world = StaminaWorld(refill=131.49994)
    before = (await world.call("observe", {}))["observation"]
    pending_frame = (await world.call("observe", {}))["observation"]
    pending = pending_frame["mine_survival"]["food"]["pending"]
    await world.call("observe", {})
    after = (await world.call("observe", {}))["observation"]
    serving = after["mine_survival"]["food"]["consumption"][0]
    pending["stamina_before"] = 6.499934673309326
    serving.update(stamina_before=6.4999347, native_stamina_before=6.4999347)
    before["player"]["energy"] = 6.499934673309326
    pending_frame["player"]["energy"] = before["player"]["energy"]
    after["player"]["energy"] = 131.49993896484375
    assert mine_food_same_serving(pending, serving)
    assert stamina_serving_proved(before, after) and stamina_serving_proved(pending_frame, after)
    after["player"]["energy"] = 131.4999542236328
    assert not stamina_serving_proved(pending_frame, after)
    serving["stamina_before"] = 6.4999352
    assert not mine_food_same_serving(pending, serving)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), 1e40, 10**400, True, "6.5"])
def test_native_stamina_rejects_non_finite_or_non_numeric_values(value):
    assert native_stamina(value) is None
