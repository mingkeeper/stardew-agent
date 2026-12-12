from copy import deepcopy

import pytest

from stardew_agent.season.progress import summarize_progress
from stardew_agent.season_loop import SeasonLoop, SeasonPaused, spring2_watered_targets
from stardew_agent.season_m1_shopping import make_m1_shopping_decider
from stardew_agent.season_purchase import decide_spring_shopping
from stardew_agent.season_purchased_crops import decide_purchased_spring_crops

from test_season_farm_plots import BEAN, CAULIFLOWER, POTATO, point
from test_season_shopping_progress import DAY_TWO, TARGETS, journal, plan
from test_season_spring_planting import OLD_CROP, row_at, scenario


def test_existing_shopping_finishes_in_town_without_a_return_or_planting_action():
    goal_plan = plan(("shopping_targets_met", "eq", True))
    rows = journal(goal_plan)
    town = deepcopy(rows[-1]["evidence"]["after"])
    town["exits"] = [{"available": True, "target": {"map_id": "Town", "x": 0, "y": 55},
                      "destination": {"map_id": "BusStop", "x": 36, "y": 11}}]
    assert decide_spring_shopping(town, rows[:-1], TARGETS, budget=goal_plan.shopping.budget,
                                  reserve_gold=goal_plan.shopping.reserve_gold,
                                  goal_id=goal_plan.shopping.goal_id, operation_id="r:shopping:purchase") is None

RUN = "r"
PARSNIP = "(O)472"
PURCHASED = (BEAN, CAULIFLOWER, POTATO)
ENTRIES = {"Farm": point(1, 2), "BusStop": point(36, 11, "BusStop"),
           "Town": point(0, 55, "Town"), "SeedShop": point(6, 29, "SeedShop")}
COUNTER = {"kind": "counter", "id": "pierre", "available": True, "target": point(6, 5, "SeedShop")}


def exit_row(source, destination):
    return {"target": point(0, 0, source), "destination": ENTRIES[destination], "available": True}


def after_shop(state, goal_plan, records):
    return decide_purchased_spring_crops(state, goal_plan, records, run_id=RUN)


def departed():
    goal_plan = plan(("shopping_targets_met", "eq", True))
    rows = journal(goal_plan)[:-1]
    stock = deepcopy(rows[-1]["evidence"]["after"])

    def row(status, operation, tool, *, metadata=None, **evidence):
        return {**rows[0], "status": status, "operation_id": operation, "game_date": DAY_TWO, "goal_id": None,
                "metadata": metadata or {}, "evidence": {"tool": tool, "ref": f"log#{len(rows)}", **evidence}}

    close_metadata = {"purchase_departure": "r:shopping:purchase"}
    before_close = {**stock, "seq": 8, "menu_state": {**stock["menu_state"], "kind": "shop"}}
    closed = {**before_close, "seq": 9, "menu_state": None, "exits": [exit_row("SeedShop", "Town")]}
    rows.append(row("intent", "close", "menu_close", metadata=close_metadata,
                    arguments={"menu_id": before_close["menu_state"]["id"]}, before=before_close))
    rows.append(row("observed", "close", "menu_close", metadata=close_metadata,
                    verified_by="observation", after=closed))
    town = {**closed, "seq": 11, "map_id": "Town", "player": {"farmer_id": "f", **ENTRIES["Town"]},
            "exits": [exit_row("Town", "BusStop")]}
    rows.append(row("intent", "exit", "travel_to", before={**closed, "seq": 10},
                    arguments={"target": ENTRIES["Town"]}))
    rows.append(row("observed", "exit", "travel_to", verified_by="observation", after=deepcopy(town)))
    return deepcopy(town), goal_plan, rows


@pytest.mark.parametrize(("invalid", "reason"), [
    ("no_checkout", "spring_purchase_checkout_unverified"),
    ("no_departure", "spring_purchase_departure_unverified"),
    ("missing_exit_sample", "spring_purchase_departure_unverified"),
    ("closed_return_exit", "spring_purchase_return_unavailable"),
    ("missing_stock", "spring_purchased_seed_stock_changed"),
])
def test_handoff_stops_when_purchase_departure_stock_or_return_is_unproved(invalid, reason):
    town, goal_plan, rows = departed()
    if invalid == "no_checkout":
        rows.pop(-3)
    elif invalid == "no_departure":
        rows.pop()
    elif invalid == "missing_exit_sample":
        rows[-2]["evidence"]["before"]["exits"] = []
    elif invalid == "closed_return_exit":
        town["exits"][0]["available"] = False
    elif invalid == "missing_stock":
        town["inventory"]["items"][0]["quantity"] = 0
    with pytest.raises(SeasonPaused, match=reason):
        after_shop(town, goal_plan, rows)


def test_return_chooses_the_observed_available_farm_entry():
    town, goal_plan, rows = departed()
    drive = after_shop(town, goal_plan, rows)
    assert drive.tool == "travel_to" and drive.arguments["target"] == ENTRIES["BusStop"]
    bus = {**town, "map_id": "BusStop", "exits": [exit_row("BusStop", "Farm")]}
    drive = after_shop(bus, goal_plan, rows)
    assert drive.tool == "travel_to" and drive.arguments["target"] == ENTRIES["Farm"]


def test_a_stock_only_goal_does_not_generate_a_trip_or_a_planting_batch():
    goal_plan = plan(("shopping_targets_met", "eq", True))
    rows = journal(goal_plan, existing=True)
    assert after_shop(rows[-1]["evidence"]["after"], goal_plan, rows) is None


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["complete", "already_enough_potatoes", "lost_return_reply", "protected_first_slot"])
async def test_existing_shopping_policy_returns_and_sows_only_the_net_purchases(tmp_path, case):
    goal_plan = plan(("shopping_targets_met", "eq", True), budget=300, reserve=200)
    goal_plan.shopping.targets = {BEAN: 2, CAULIFLOWER: 1, POTATO: 2 if case == "already_enough_potatoes" else 3}
    expected = [BEAN, CAULIFLOWER] if case == "already_enough_potatoes" else list(PURCHASED)
    state = scenario()
    farm_tiles = state["tiles"]
    row_at(state, OLD_CROP)["crop"] = {"crop_id": PARSNIP, "dead": False}
    preexisting_quality = 1 if case == "protected_first_slot" else 0
    state.update(save_key="s", wallet=500, exits=[exit_row("Farm", "BusStop")],
                 inventory={"items": [{"item_id": BEAN, "quality": preexisting_quality, "quantity": 1, "slot": 0, "max_stack": 999},
                                      {"item_id": POTATO, "quality": 0, "quantity": 2, "slot": 1, "max_stack": 999},
                                      {"item_id": PARSNIP, "quality": 0, "quantity": 1, "slot": 2, "max_stack": 999}],
                            "capacity": 12})
    state["player"].update(farmer_id="f", watering_can_water=5)
    pack = state["inventory"]["items"]
    writes = []
    buying = make_m1_shopping_decider(RUN)
    lost = False

    async def policy(observation, plan, records, read):
        completed_checkout = any(row["status"] == "observed" and row.get("metadata", {}).get("purchase_departure")
                                 for row in records)
        if completed_checkout and observation["map_id"] != "SeedShop":
            return after_shop(observation, plan, records)
        return await buying(observation, plan, records, read)

    async def call(tool, args):
        nonlocal lost
        if tool == "observe":
            state["seq"] += 1
            return {"ok": True, "observation": deepcopy(state)}

        writes.append((state["map_id"], tool, deepcopy(args)))
        if tool == "travel_to":
            origin = state["map_id"]
            destination = args["target"]["map_id"]
            assert args["target"] in [row["destination"] for row in state["exits"]]
            neighbors = {"Town": ("SeedShop", "BusStop"), "BusStop": ("Town", "Farm"),
                         "SeedShop": ("Town",), "Farm": ("BusStop",)}
            state["player"].update(args["target"])
            state.update(map_id=destination, tiles=farm_tiles if destination == "Farm" else [],
                         exits=[exit_row(destination, dest) for dest in neighbors[destination]],
                         interactions=[COUNTER] if destination == "SeedShop" else [])
            if case == "lost_return_reply" and origin == "Town" and destination == "BusStop" and not lost:
                lost = True
                raise ConnectionError("return arrived before the reply was received")
        elif tool == "interact":
            state.update(menu="ShopMenu", menu_state={
                "id": "shop", "kind": "shop", "object_id": "pierre", "closable": True,
                "shop": {"currency": 0, "balance": state["wallet"], "entries": [
                    {"id": seed, "item_id": seed, "available": True, "supported": True,
                     "price": 50, "quality": 0, "stock": 20} for seed in PURCHASED
                ]},
            })
        elif tool == "shop_buy":
            assert args["quantity"] == 1
            seed = args["offer_id"]
            item = next((item for item in pack if item["item_id"] == seed and item["quality"] == 0), None)
            if item is None:
                item = {"item_id": seed, "quality": 0, "quantity": 0, "slot": len(pack), "max_stack": 999}
                pack.append(item)
            item["quantity"] += 1
            state["wallet"] -= 50
            state["menu_state"]["shop"]["balance"] = state["wallet"]
        elif tool == "menu_close":
            state.update(menu=None, menu_state=None)
        else:
            row = row_at(state, args["target"])
            if tool == "farm_till":
                assert row["crop"] is None
                row.update(kind="soil", has_hoe_dirt=True, watered=False)
            elif tool == "farm_plant":
                seed = args["seed_id"]
                assert seed in PURCHASED and row["crop"] is None
                item = next(item for item in pack if item["item_id"] == seed and item["quantity"])
                item["quantity"] -= 1
                row["crop"] = {"crop_id": seed, "dead": False}
                row["walkable"] = seed != BEAN
            elif tool == "farm_water":
                assert row["crop"]["crop_id"] in PURCHASED and not row["watered"]
                row["watered"] = True
                state["player"]["watering_can_water"] -= 1
            else:
                pytest.fail(f"unexpected tool {tool}")
        return {"status": "succeeded", "operation_id": args["operation_id"]}

    path = tmp_path / "purchase-and-plant.sqlite"
    loop = SeasonLoop(call, path, run_id=RUN, decide=policy, observe_interval=0)
    result = await loop.run(goal_plan)
    if case == "lost_return_reply":
        assert result["reason"] == "disconnected"
        loop = SeasonLoop(call, path, run_id=RUN, decide=policy, observe_interval=0)
        result = await loop.run(goal_plan)
    assert [(origin, args["target"]["map_id"]) for origin, tool, args in writes if tool == "travel_to"] == [
        ("Farm", "BusStop"), ("BusStop", "Town"), ("Town", "SeedShop"), ("SeedShop", "Town"),
        ("Town", "BusStop"), ("BusStop", "Farm"),
    ]
    assert [args["offer_id"] for _, tool, args in writes if tool == "shop_buy"] == expected
    planted = [args["seed_id"] for _, tool, args in writes if tool == "farm_plant"]
    if case == "protected_first_slot":
        assert result["reason"] == "spring_purchased_seed_reserve_conflict"
        assert not planted and pack[0]["quantity"] == 1
        return
    assert result == {"status": "completed", "game_date": DAY_TWO}
    assert planted == expected
    assert {item["item_id"]: item["quantity"] for item in pack} == {BEAN: 1, CAULIFLOWER: 0, POTATO: 2, PARSNIP: 1}
    assert row_at(state, OLD_CROP)["watered"] is False
    records = loop.records()
    assert spring2_watered_targets(records) == set()
    progress = summarize_progress(goal_plan, records, run_id=RUN, save_id="s", farmer_id="f", game_date=DAY_TWO)
    assert progress["shopping"]["status"] == "achieved"
