"""以 AgentControl 的门禁、柜台与报价观测驱动采购决策。"""

from copy import deepcopy

import pytest

from stardew_agent.contracts import InventoryItem, TileRef
from stardew_agent.season_loop import SeasonLoop, SeasonPaused
from stardew_agent.season_purchase import decide_spring_shopping


POTATO = "(O)475"
GOALS = {"source_text": "春二采购土豆种子", "goals": [], "start_date": None, "end_date": None,
         "constraints": [], "unrecognized": ["春二采购土豆种子"]}
DOOR = TileRef("Town", 43, 56)
SHOP = TileRef("SeedShop", 6, 29)
TOWN = TileRef("Town", 43, 57)
COUNTER = TileRef("SeedShop", 8, 17)


@pytest.fixture
def anyio_backend():
    return "asyncio"


class ShopWorld:
    def __init__(self, *, opened=True):
        self.opened = opened
        self.actions = []
        self.state = {
            "save_key": "save", "session_id": "session", "control_epoch": 0, "seq": 0,
            "game_date": "Spring 2, Year 1", "game_time": 850, "wallet": 500,
            "map_id": "Town", "player": {"farmer_id": "farmer", **TOWN.to_dict()},
            "inventory": {"items": [], "capacity": 12}, "tiles": [],
            "menu": None, "menu_state": None,
        }

    def observe(self):
        self.state["seq"] += 1
        if self.state["map_id"] == "Town":
            self.state.update(exits=[{"id": "exit:43:56", "kind": "door", "target": DOOR.to_dict(),
                                      "destination": SHOP.to_dict(), "available": self.opened}], interactions=[])
        else:
            self.state.update(exits=[{"id": "exit:6:29", "kind": "warp", "target": SHOP.to_dict(),
                                      "destination": TOWN.to_dict(), "available": True}],
                              interactions=[{"id": "counter:8:17", "kind": "counter", "target": COUNTER.to_dict(),
                                             "available": True, "approach": TileRef("SeedShop", 8, 18).to_dict()}])
        return {"ok": True, "observation": deepcopy(self.state)}

    async def call(self, name, args):
        if name == "observe":
            return self.observe()
        self.actions.append((name, args))
        if name == "travel_to":
            target = args["target"]
            assert target == (SHOP if self.state["map_id"] == "Town" else TOWN).to_dict()
            assert self.state["map_id"] != "Town" or self.opened
            self.state["map_id"] = target["map_id"]
            self.state["player"].update(target)
        elif name == "interact":
            assert args["object_id"] == "counter:8:17" and args["target"] == COUNTER.to_dict()
            self.state.update(menu="ShopMenu", menu_state={
                "id": "live-menu", "kind": "shop", "closable": True, "object_id": "counter:8:17",
                "shop": {"currency": 0, "balance": self.state["wallet"], "entries": [
                    {"id": "live-offer", "item_id": POTATO, "price": 60, "quality": 0, "stock": 20,
                     "available": True, "supported": True},
                ]},
            })
        elif name == "shop_buy":
            assert args["menu_id"] == "live-menu" and args["offer_id"] == "live-offer"
            assert args["expected_unit_price"] == 60
            quantity = args["quantity"]
            self.state["wallet"] -= 60 * quantity
            self.state["menu_state"]["shop"]["balance"] = self.state["wallet"]
            self.state["inventory"]["items"] = [InventoryItem(POTATO, "Potato Seeds", quantity, 0, 0, 999).to_dict()]
        else:
            assert name == "menu_close" and args["menu_id"] == "live-menu"
            self.state.update(menu=None, menu_state=None)
        return {"status": "succeeded", "operation_id": args["operation_id"]}


def loop(world, path, targets, *, budget):
    async def decide(state, plan, records, read):
        return decide_spring_shopping(state, records, targets, budget=budget, reserve_gold=350, operation_id="spring2")
    return SeasonLoop(world.call, path, run_id="test", decide=decide)


@pytest.mark.anyio
@pytest.mark.parametrize(("target", "budget", "bought"), [(2, 250, 2), (3, 70, 1), (3, 500, 2)])
async def test_shop_uses_observed_gate_counter_quote_budget_and_exit(tmp_path, target, budget, bought):
    world = ShopWorld()

    result = await loop(world, tmp_path / "run.sqlite", {POTATO: target}, budget=budget).run(GOALS)

    assert result["status"] == "completed"
    assert [name for name, _ in world.actions] == ["travel_to", "interact", "shop_buy", "menu_close", "travel_to"]
    assert world.actions[2][1]["quantity"] == bought
    assert world.state["wallet"] == 500 - 60 * bought
    assert world.state["map_id"] == "Town"
    if target == bought:
        assert decide_spring_shopping(world.observe()["observation"], [], {POTATO: target},
                                      budget=budget, operation_id="new-round") is None


@pytest.mark.anyio
async def test_closed_gate_defers_until_a_new_observation_shows_it_is_open(tmp_path):
    world = ShopWorld(opened=False)
    path = tmp_path / "run.sqlite"

    result = await loop(world, path, {POTATO: 1}, budget=100).run(GOALS)

    assert result["reason"] == "purchase_shop_closed"
    assert world.actions == []
    world.opened = True
    world.state["game_time"] = 910
    assert (await loop(world, path, {POTATO: 1}, budget=100).run(GOALS))["status"] == "completed"
    assert world.state["wallet"] == 440


@pytest.mark.anyio
async def test_text_without_an_explicit_quantity_does_not_travel_or_buy(tmp_path):
    world = ShopWorld()

    assert (await loop(world, tmp_path / "run.sqlite", None, budget=300).run(GOALS))["status"] == "completed"
    assert world.actions == []


def test_route_from_farm_uses_the_observed_destination():
    state = ShopWorld().observe()["observation"]
    entry = TileRef("BusStop", 1, 25).to_dict()
    state.update(map_id="Farm", exits=[{"destination": entry, "available": True}])

    action = decide_spring_shopping(state, [], {POTATO: 1}, budget=100, operation_id="spring2")

    assert (action.tool, action.arguments) == ("travel_to", {"target": entry})


@pytest.mark.anyio
async def test_unavailable_counter_and_unrelated_menu_cannot_start_a_purchase():
    world = ShopWorld()
    world.state["map_id"] = "SeedShop"
    state = world.observe()["observation"]
    state["interactions"][0]["available"] = False

    with pytest.raises(SeasonPaused, match="purchase_counter_unavailable"):
        decide_spring_shopping(state, [], {POTATO: 1}, budget=100, operation_id="spring2")

    await world.call("interact", {"target": COUNTER.to_dict(), "object_id": "counter:8:17", "operation_id": "counter"})
    state = world.observe()["observation"]
    state["menu_state"]["object_id"] = "other-counter"
    with pytest.raises(SeasonPaused, match="purchase_shop_menu_unknown"):
        decide_spring_shopping(state, [], {POTATO: 1}, budget=100, operation_id="spring2")
    assert world.state["wallet"] == 500
