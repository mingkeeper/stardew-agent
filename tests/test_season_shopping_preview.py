import json
import subprocess
import sysconfig
from copy import deepcopy
from pathlib import Path

import pytest

from stardew_agent.season.shopping_preview import preview_shopping


POTATO, CAULIFLOWER, BEAN = "(O)475", "(O)474", "(O)473"


@pytest.fixture
def request_data():
    context = {"save_key": "save", "player": {"farmer_id": "farmer"}, "session_id": "session",
               "control_epoch": 0, "game_date": "Spring 2, Year 1"}
    return {
        "farm": {**context, "map_id": "Farm", "seq": 4, "tiles": [
            {"map_id": "Farm", "x": x, "y": 0, "same_frame": True, "in_bounds": True,
             "walkable": True, "tillable": True, "crop": None} for x in range(5)
        ]},
        "shop": {**context, "map_id": "SeedShop", "seq": 9, "wallet": 500,
                 "inventory": {"capacity": 3, "items": [
                     {"slot": 0, "item_id": POTATO, "quality": 0, "quantity": 1, "max_stack": 999},
                 ]}, "menu_state": {"id": "shop", "kind": "shop", "shop": {"currency": 0, "balance": 500,
                     "entries": [{"id": item, "item_id": item, "price": price, "quality": 0,
                                  "available": True, "supported": True, "stock": 20}
                                 for item, price in ((POTATO, 61), (CAULIFLOWER, 83), (BEAN, 57))]}}},
        "plots": [{"x": x, "y": 0, "trellis": x == 4} for x in range(5)],
        "goal_id": "spring_seeds", "budget": 300, "reserve_gold": 200,
        "explicit_targets": {}, "flexible": [POTATO, CAULIFLOWER, BEAN],
    }


def test_read_only_reuses_backpack_inventory_and_reserves_gold(request_data):
    before = deepcopy(request_data)
    result = preview_shopping(request_data)
    assert request_data == before
    assert result["shopping"] == {"targets": {POTATO: 3, CAULIFLOWER: 1, BEAN: 1},
                                  "budget": 300, "reserve_gold": 200, "goal_id": "spring_seeds"}
    assert result["estimated_spend"] == 262
    assert result["estimated_wallet"] == 238
    assert result["allocations"][POTATO]["existing"] == 1
    assert result["allocations"][POTATO]["buy"] == 2
    assert result["allocations"][BEAN]["plots"] == [{"map_id": "Farm", "x": 4, "y": 0}]


def test_explicit_quantity_gets_plots_and_budget_first(request_data):
    request_data["explicit_targets"] = {CAULIFLOWER: 2}
    request_data["plots"].pop(3)
    result = preview_shopping(request_data)
    assert result["shopping"]["targets"] == {POTATO: 1, CAULIFLOWER: 2, BEAN: 1}
    assert result["estimated_spend"] == 223


def test_shared_slot_does_not_emit_shopping(request_data):
    request_data["shop"]["inventory"]["capacity"] = 2
    result = preview_shopping(request_data)
    assert result["shopping"] is None
    assert any(item["reason"] == "backpack_space" for item in result["shortfalls"])


def test_price_change_updates_preview_but_does_not_reduce_explicit_target(request_data):
    request_data["shop"]["menu_state"]["shop"]["entries"][0]["price"] = 90
    result = preview_shopping(request_data)
    assert result["shopping"]["targets"][POTATO] == 2
    assert result["estimated_spend"] == 230
    request_data["explicit_targets"] = {POTATO: 3, CAULIFLOWER: 1, BEAN: 1}
    result = preview_shopping(request_data)
    assert result["shopping"] is None
    assert any(item["reason"] == "budget" and item["missing"] == 1 for item in result["shortfalls"])


def test_missing_farm_trellis_and_reserve_evidence(request_data):
    request_data["plots"][-1]["trellis"] = False
    assert any(item["reason"] == "trellis_plot" for item in preview_shopping(request_data)["shortfalls"])
    request_data.pop("reserve_gold")
    assert preview_shopping(request_data)["reason"] == "reserve_gold_unknown"
    request_data["reserve_gold"] = 200
    request_data["farm"]["session_id"] = "stale"
    assert preview_shopping(request_data)["reason"] == "farm_snapshot_unverified"


def test_low_budget_or_unavailable_seed_exposes_a_shortfall(request_data):
    request_data["budget"] = 130
    result = preview_shopping(request_data)
    assert result["shopping"] is None
    assert result["estimated_spend"] <= 130
    assert any(item["reason"] == "budget" for item in result["shortfalls"])
    request_data["budget"] = 300
    request_data["shop"]["menu_state"]["shop"]["entries"][-1]["available"] = False
    assert any(item["reason"] == "quote_unavailable" for item in preview_shopping(request_data)["shortfalls"])


def test_duplicate_plots_do_not_add_capacity(request_data):
    request_data.update(budget=400, reserve_gold=100)
    request_data["plots"].append(request_data["plots"][0])
    assert preview_shopping(request_data)["shopping"]["targets"] == {POTATO: 3, CAULIFLOWER: 1, BEAN: 1}


def test_cli_writes_only_a_preview_from_saved_observations(tmp_path, request_data):
    path = tmp_path / "preview.json"
    path.write_text(json.dumps(request_data), encoding="utf-8")
    entrypoint = Path(sysconfig.get_path("scripts")) / "stardew-season"
    result = subprocess.run([str(entrypoint), "preview-shopping", str(path)], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)["shopping"]["targets"][POTATO] == 3
    assert list(tmp_path.iterdir()) == [path]
