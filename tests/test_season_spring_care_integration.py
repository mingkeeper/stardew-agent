"""Exercise the actual daily wrapper, farm phase and harvest recovery on one journal."""

import json
import sqlite3
from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import SeasonLoop, quantity, tile_at
from stardew_agent.season_spring_care import decide_spring_crop_day
from stardew_agent.season_spring_daily import make_spring_daily_decider

from test_season_farm_plots import BEAN, POTATO, point
from test_season_loop import World
from test_season_m2_purchased_crops import PLANTING, add_goal
from test_season_purchased_crops import departed
from test_season_spring_care import BEAN_TILE, CROPS, HANDOFF, OUTSIDE, crop_field
from test_season_spring_daily import BED, DATES
from test_season_shopping_progress import TARGETS


ENTRY = point(7, 12)
DOOR = point(3, 11, "FarmHouse")
HOUSE = point(4, 10, "FarmHouse")
PLOTS = [*CROPS, (point(5, 2), POTATO, "(O)192")]


def planted_history():
    state, plan, rows = departed()
    add_goal(plan, "grow", PLANTING, state["game_date"])
    plan.end_date = DATES[9]
    rows[0]["evidence"]["goals"] = plan.model_dump(mode="json")
    state.update(map_id="Farm", tiles=[{**crop_field(target, seed), "crop": None} for target, seed, _ in PLOTS])
    state["player"].update(ENTRY, watering_can_water=40)
    metadata = {"spring_planting_batch": "r:shopping:purchase:purchased-crops", "spring_planting_quantities": TARGETS}

    def record(tool, args, apply):
        operation = f"prepare:{len(rows)}"
        before = deepcopy(state)
        intent = {**rows[0], "operation_id": operation, "game_date": state["game_date"],
                  "goal_id": "grow", "metadata": metadata}
        rows.append({**intent, "status": "intent", "evidence": {
            "tool": tool, "ref": f"prepare#{len(rows)}", "before": before, "arguments": {
                **args, "operation_id": operation, "session_id": state["session_id"], "control_epoch": state["control_epoch"],
            },
        }})
        apply()
        state["seq"] += 1
        rows.append({**intent, "status": "verified", "evidence": {
            "tool": tool, "ref": f"prepare#{len(rows)}", "after": deepcopy(state), "verified_by": "observation",
        }})

    def sow(field, target, seed):
        field["crop"] = crop_field(target, seed)["crop"]
        next(item for item in state["inventory"]["items"] if item["item_id"] == seed)["quantity"] -= 1

    for field, (target, seed, _) in zip(state["tiles"], PLOTS):
        record("farm_plant", {"target": target, "seed_id": seed}, lambda: sow(field, target, seed))
        record("farm_water", {"target": target}, lambda: field.update(watered=True))
    return state, plan, rows


class SpringCareWorld(World):
    def __init__(self, *, shipping, harvest, planted=True, exit_available=True, crops_present=True):
        super().__init__()
        self.day = 5
        self.shipping = shipping
        self.harvest = harvest
        self.exit_available = exit_available
        if planted:
            self.state, self.plan, self.history = planted_history()
        else:
            self.history = []
            self.plan = SeasonPlan.model_validate({
                "source_text": "春五至春六", "start_date": DATES[5], "end_date": DATES[6],
                "goals": [], "constraints": [], "unrecognized": ["没有委托采种作物"],
            })
        self.fields = self.state["tiles"] if planted else []
        if planted:
            if crops_present:
                self.fields.append(crop_field(OUTSIDE, BEAN, mature=True))
            else:
                for field in self.fields:
                    field["crop"] = None
        self.state.update(game_date=DATES[5], game_time=600, menu=None, menu_state=None)
        self.move(ENTRY)

    def move(self, target):
        state = self.state
        state["player"].update(target)
        if target["map_id"] == "Farm":
            state.update(map_id="Farm", tiles=self.fields,
                         exits=[{"target": ENTRY, "destination": HOUSE, "available": True}])
        else:
            assert target == HOUSE
            state.update(map_id="FarmHouse", tiles=[], exits=[
                {"target": point(0, 1, "Other"), "destination": point(0, 0), "available": True},
                {"target": DOOR, "destination": ENTRY, "available": self.exit_available},
            ])

    async def call(self, tool, args):
        state = self.state
        if tool == "observe":
            return await super().call(tool, args)
        if tool == "farm_details":
            assert args == {"section": "shipping"}
            pending = state["menu"] == "ShippingMenu"
            return {"ok": True, "section": "shipping", "map_id": state["map_id"], "day": self.day - 1,
                    "menu_id": "shipping" if pending else None,
                    "data": {"bed": BED, "pending_settlement": pending, "settlement_ready": pending}}

        self.writes.append((self.day, tool, deepcopy(args)))
        if tool == "travel_to":
            assert state["menu"] is None
            assert any(exit["available"] and exit["target"]["map_id"] == state["map_id"]
                       and exit["destination"] == args["target"] for exit in state["exits"])
            self.move(args["target"])
        elif tool == "farm_sleep":
            assert state["map_id"] == "FarmHouse" and state["tiles"] == [] and state["menu"] is None
            assert args["target"] == BED and args["day"] == self.day - 1
            self.day += 1
            state.update(game_date=DATES[self.day], game_time=600,
                         menu="ShippingMenu" if self.shipping else None,
                         menu_state={"id": "shipping"} if self.shipping else None)
            for field in self.fields:
                field["watered"] = self.day != 7
            if self.fields and self.fields[0]["crop"] is not None:
                assert self.fields[0]["crop"]["crop_id"] == BEAN
                self.fields[0]["crop"]["fully_grown"] = self.day in {6, 9}
        elif tool == "farm_settle":
            assert state["menu"] == "ShippingMenu" and args["menu_id"] == "shipping"
            state.update(menu=None, menu_state=None)
        elif tool == "farm_water":
            field = self.target(args["target"])
            assert state["map_id"] == "Farm" and field["watered"] is False
            field["watered"] = True
        elif tool == "farm_harvest":
            assert state["map_id"] == "Farm" and args["target"] == BEAN_TILE
            relevant = self.target(OUTSIDE if self.harvest == "wrong_tile" else args["target"])
            assert relevant["crop"]["fully_grown"] is True
            relevant["crop"]["fully_grown"] = False
            if self.harvest != "no_gain":
                state["inventory"]["items"].append({"item_id": "(O)188", "quantity": 1, "quality": 0})
            if self.day == 6 and self.harvest != "normal":
                raise ConnectionError("harvest response dropped")
        else:
            pytest.fail(f"unexpected action {tool}")
        return {"status": "succeeded", "operation_id": args["operation_id"]}

    def target(self, target):
        return next(field for field in self.fields if all(field[key] == target[key] for key in ("map_id", "x", "y")))

    def host(self, journal):
        async def earlier(state, plan, records, read):
            assert state["game_date"] == DATES[5]
            return None

        schedule = {date: decide_spring_crop_day for day, date in DATES.items() if 6 <= day <= 9}
        return SeasonLoop(self.call, journal, run_id="r", observe_interval=0,
                          decide=make_spring_daily_decider(earlier, schedule=schedule))

    def seed(self, journal):
        if self.history:
            host = self.host(journal)
            with sqlite3.connect(journal) as db:
                db.executemany("INSERT INTO journal(record) VALUES (?)", [(json.dumps(row),) for row in self.history])
            host._append(self.history, self.state, "resumed", after=self.state)


@pytest.mark.anyio
@pytest.mark.parametrize("shipping", [False, True], ids=["quiet-morning", "settlement-menu"])
async def test_daily_policy_exits_farmhouse_and_recovers_green_bean_once(tmp_path, shipping):
    world = SpringCareWorld(shipping=shipping, harvest="lost")
    journal = tmp_path / "daily.sqlite"
    world.seed(journal)
    first = await world.host(journal).run(world.plan)
    assert first["reason"] == "disconnected" and first["game_date"] == DATES[6]

    assert await world.host(journal).run(world.plan) == {"status": "completed", "game_date": DATES[9]}
    writes = [(day, tool) for day, tool, _ in world.writes]
    assert [day for day, tool in writes if tool == "farm_sleep"] == [5, 6, 7, 8]
    assert [day for day, tool in writes if tool == "farm_settle"] == ([6, 7, 8, 9] if shipping else [])
    assert [day for day, tool, args in world.writes if tool == "travel_to" and args["target"] == ENTRY] == [6, 7, 8, 9]
    assert [day for day, tool in writes if tool == "farm_harvest"] == [6, 9]
    assert [day for day, tool in writes if tool == "farm_water"] == [7] * len(PLOTS)
    if shipping:
        assert writes.index((6, "farm_settle")) < writes.index((6, "travel_to"))
    assert quantity(world.state["inventory"]["items"], "(O)188") == 2
    assert world.target(OUTSIDE)["crop"]["fully_grown"] is True

    rows = world.host(journal).records()
    proof, = [row for row in rows if row["operation_id"] == first["operation_id"] and row["status"] == "observed"]
    assert proof["evidence"]["verified_by"] == "observation"
    assert proof["evidence"][HANDOFF] == {"seed_id": BEAN, "item_id": "(O)188", "quantity": 1}
    frame = proof["evidence"]["after"]
    assert tile_at(frame, BEAN_TILE)["crop"] == {"crop_id": BEAN, "fully_grown": False, "dead": False}
    assert quantity(frame["inventory"]["items"], "(O)188") == 1
    assert not any(row["operation_id"] == first["operation_id"] and row["status"] == "receipt" for row in rows)
    assert [row["game_date"] for row in rows if row["status"] == "completed"] == [DATES[9]]


@pytest.mark.anyio
@pytest.mark.parametrize("harvest", ["no_gain", "wrong_tile"])
async def test_daily_policy_halts_unproved_harvest_without_retry_or_sleep(tmp_path, harvest):
    world = SpringCareWorld(shipping=False, harvest=harvest)
    journal = tmp_path / "daily.sqlite"
    world.seed(journal)
    first = await world.host(journal).run(world.plan)
    assert first["reason"] == "disconnected"
    writes = list(world.writes)
    for _ in range(2):
        resume = await world.host(journal).run(world.plan)
        assert resume["reason"] == "effect_unverified" and resume["operation_id"] == first["operation_id"]
    assert world.writes == writes
    assert [(day, tool) for day, tool, _ in writes if tool in {"farm_sleep", "farm_harvest"}] == [
        (5, "farm_sleep"), (6, "farm_harvest"),
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("shipping", [False, True])
async def test_no_authorized_crops_hands_back_without_leaving_the_farmhouse(tmp_path, shipping):
    world = SpringCareWorld(shipping=shipping, harvest="normal", planted=False)
    assert await world.host(tmp_path / "daily.sqlite").run(world.plan) == {"status": "completed", "game_date": DATES[6]}
    assert [(day, tool) for day, tool, _ in world.writes] == [
        (5, "travel_to"), (5, "farm_sleep"), *([(6, "farm_settle")] if shipping else []),
    ]


@pytest.mark.anyio
async def test_farmhouse_exit_must_be_observed_and_available(tmp_path):
    world = SpringCareWorld(shipping=False, harvest="normal", exit_available=False)
    journal = tmp_path / "daily.sqlite"
    world.seed(journal)
    paused = await world.host(journal).run(world.plan)
    assert paused["reason"] == "spring_crop_farm_exit_unavailable" and paused["game_date"] == DATES[6]
    assert [(day, tool) for day, tool, _ in world.writes] == [(5, "travel_to"), (5, "farm_sleep")]


@pytest.mark.anyio
async def test_observed_empty_purchased_plots_finish_without_another_night(tmp_path):
    world = SpringCareWorld(shipping=False, harvest="normal", crops_present=False)
    world.plan.end_date = DATES[6]
    world.history[0]["evidence"]["goals"] = world.plan.model_dump(mode="json")
    journal = tmp_path / "daily.sqlite"
    world.seed(journal)

    assert await world.host(journal).run(world.plan) == {"status": "completed", "game_date": DATES[6]}
    assert [(day, tool) for day, tool, _ in world.writes] == [(5, "travel_to"), (5, "farm_sleep"), (6, "travel_to")]
