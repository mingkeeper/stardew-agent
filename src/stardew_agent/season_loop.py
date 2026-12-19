"""Host-side daily execution over the existing MCP tool boundary."""

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from itertools import accumulate
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from anyio import BrokenResourceError, ClosedResourceError, EndOfStream
from mcp import McpError
from mcp.types import CallToolResult

from .contracts import Inventory, InventoryItem, TileRef
from .host_economy import _bin_quantity, reconcile_wood, verify_purchase
from .season.contracts import SeasonPlan, date_order


Data = dict[str, Any]
CallTool = Callable[[str, Data], Awaitable[CallToolResult | Data]]
ReadTool = Callable[[str, Data], Awaitable[Data]]
TRANSPORT_ERRORS = (OSError, McpError, EndOfStream, BrokenResourceError, ClosedResourceError)
CONTROL_REASONS = {"player_takeover", "control_expired", "stopped", "stale_control", "control_busy"}
BLOCKED_TILE_REASONS = {"unreachable", "out_of_bounds", "obstacle_mismatch", "tool_level_low", "occupied",
                        "not_tillable", "placement_blocked", "not_water_source"}
SAVING_REASONS = {"save_not_loaded", "sample_timeout", "player_unavailable"}
COMPLETED_ACTION_STATUSES = {"observed", "verified"}
WOOD_PICKUP_MISSED = "wood_pickup_missed"


@dataclass(frozen=True)
class PlannedAction:
    goal_id: str | None
    tool: str
    arguments: Data
    metric: str | None = None
    metadata: Data = field(default_factory=dict)


Decide = Callable[[Data, SeasonPlan, list[Data], ReadTool], Awaitable[PlannedAction | None]]


class SeasonPaused(Exception):
    """A planner or game observation lacks a prerequisite for a safe write."""


def day_index(game_date: str) -> int:
    try:
        year, season, day = date_order(game_date)
    except ValueError as error:
        raise SeasonPaused("invalid_game_date") from error
    return (year - 1) * 112 + season * 28 + day


def ref(row: Data) -> TileRef:
    return TileRef(row["map_id"], row["x"], row["y"])


def tile_at(state: Data, target: Data) -> Data:
    return next((tile for tile in state["tiles"]
                 if tile.get("same_frame") is True and ref(tile) == ref(target)), {})


def crop_targets(records: list[Data], *, planted_only: bool = False) -> list[Data]:
    verified = {row["operation_id"] for row in records if row["status"] in COMPLETED_ACTION_STATUSES}
    tools = {"farm_plant"} if planted_only else {"farm_till", "farm_plant"}
    return [row["evidence"]["arguments"]["target"] for row in records
            if row["status"] == "intent" and row["evidence"]["tool"] in tools
            and (not planted_only or row["game_date"] == "Spring 1, Year 1")
            and row["operation_id"] in verified]


def quantity(items: list[Data], item_id: str, quality: int | None = None) -> int | None:
    inventory = Inventory(tuple(InventoryItem(
        row.get("item_id"), row.get("name", ""), row.get("quantity"), quality=row.get("quality"),
    ) for row in items))
    return inventory.quantity_of(item_id, quality=quality)


def _equivalent_item(item_id: str | None, expected: str) -> bool:
    return isinstance(item_id, str) and item_id.removeprefix("(O)") == expected.removeprefix("(O)")


def _inventory_change(before: Data, after: Data, item_id: str, expected: int, quality: int | None = None) -> bool:
    old = quantity(before["inventory"]["items"], item_id, quality)
    new = quantity(after["inventory"]["items"], item_id, quality)
    return old is not None and new is not None and new - old == expected


def _mature_parsnip(tile: Data) -> bool:
    crop = tile.get("crop") or {}
    return (_equivalent_item(crop.get("crop_id"), "(O)472") and crop.get("dead") is not True
            and crop.get("fully_grown") is True)


def _generic_mature_crop(tile: Data) -> Data | None:
    crop = tile.get("crop")
    if (isinstance(crop, dict) and crop.get("forage") is not True
            and crop.get("dead") is not True and crop.get("fully_grown") is True):
        return crop
    return None


def _ship_proved(intent: Data, after: Data, receipt: Data | None,
                 shipping_details: Data | None = None) -> bool:
    before, args = intent["evidence"]["before"], intent["evidence"]["arguments"]
    item_id, quality, count = args.get("item_id"), args.get("quality"), args.get("quantity")
    expected_shipped = args.get("expected_shipped")
    if (not isinstance(item_id, str) or type(quality) is not int or type(count) is not int or count <= 0
            or type(expected_shipped) is not int or before["map_id"] != after["map_id"]
            or not _inventory_change(before, after, item_id, -count, quality)):
        return False
    if shipping_details is not None:
        return (shipping_details.get("day") == args.get("day")
                and _bin_quantity(shipping_details, item_id, quality) == expected_shipped + count)
    if not receipt or receipt.get("status") != "succeeded":
        return False
    if any(receipt.get(key) != args.get(key) for key in ("operation_id", "session_id", "control_epoch")):
        return False
    reported_before = receipt.get("before") or {}
    reported_after = receipt.get("after") or {}
    bag_before = reported_before.get("inventory")
    bag_after = reported_after.get("inventory")
    return (reported_before.get("shipped") == expected_shipped
            and reported_after.get("shipped") == expected_shipped + count
            and reported_after.get("quantity") == count
            and type(bag_before) is int and type(bag_after) is int and bag_before - bag_after == count)


def _observed_effect(intent: Data, after: Data, records: list[Data] | None = None) -> bool:
    tool, args, before = (intent["evidence"][key] for key in ("tool", "arguments", "before"))
    target = args.get("target")
    if tool == "farm_sleep":
        time = after.get("game_time")
        menu = after.get("menu")
        return (day_index(after["game_date"]) == day_index(before["game_date"]) + 1
                and menu != "SaveGameMenu"
                and (menu == "ShippingMenu" or isinstance(time, int) and 600 <= time < 900))
    if tool in {"farm_settle", "menu_close"}:
        return (before.get("menu_state") or {}).get("id") == args["menu_id"] and after.get("menu") is None
    if tool == "menu_choose":
        return ((before.get("menu_state") or {}).get("id") == args["menu_id"]
                and (after.get("menu_state") or {}).get("id") != args["menu_id"])
    if tool == "event_choose":
        old_ev = (before.get("social") or {}).get("event_state") or {}
        new_ev = (after.get("social") or {}).get("event_state") or {}
        return old_ev.get("page_id") == args["page_id"] and (
            new_ev.get("page_id") != args["page_id"] or new_ev.get("active") is False
        )
    if tool == "move_to" and (args.get("pickup") or _wood_drop_id(intent)):
        return _wood_move_evidence(records or [], intent, after) is not None
    if tool in {"move_to", "travel_to"}:
        return ref(after["player"]) == ref(target)
    if tool == "interact" and args["object_id"].startswith("starter_gift:"):
        old, new = before.get("interactions"), after.get("interactions")
        gift = args["object_id"]
        return (before["map_id"] == after["map_id"] and isinstance(old, list) and isinstance(new, list)
                and any(row["id"] == gift for row in old) and all(row["id"] != gift for row in new)
                and _inventory_change(before, after, "(O)472", 15))
    if tool == "farm_clear":
        new = tile_at(after, target)
        return (tile_at(before, target).get("obstacle") == args["obstacle"]
                and bool(new) and new.get("obstacle") != args["obstacle"])
    if tool == "chest_place":
        old, new = before.get("interactions"), after.get("interactions")
        return (isinstance(old, list) and isinstance(new, list)
                and all(row["target"] != target for row in old if row["kind"] == "chest")
                and any(row["target"] == target for row in new if row["kind"] == "chest")
                and _inventory_change(before, after, args["item_id"], -1))
    if tool == "chest_transfer":
        old_menu, new_menu = before.get("menu_state") or {}, after.get("menu_state") or {}
        old_box, new_box = old_menu.get("container") or {}, new_menu.get("container") or {}
        if (old_menu.get("id") != args["menu_id"] or old_box.get("target") != target
                or new_box.get("target") != target):
            return False
        item, quality = args["item_id"], args["quality"]
        old_count = quantity(old_box["items"], item, quality)
        new_count = quantity(new_box["items"], item, quality)
        delta = args["quantity"] * (1 if args["direction"] == "deposit" else -1)
        return (old_count is not None and new_count is not None and new_count - old_count == delta
                and _inventory_change(before, after, item, -delta, quality))
    if tool == "farm_harvest" and intent.get("metadata", {}).get("harvest_item_id") == "(O)24":
        old, new = tile_at(before, target), tile_at(after, target)
        old_count, new_count = (quantity(frame["inventory"]["items"], "(O)24") for frame in (before, after))
        return (before["map_id"] == after["map_id"] == target["map_id"] and _mature_parsnip(old)
                and "crop" in new and new["crop"] is None
                and old_count is not None and new_count is not None and new_count > old_count)
    if tool == "farm_harvest" and target is not None:
        old_crop = _generic_mature_crop(tile_at(before, target))
        new = tile_at(after, target)
        if old_crop is None or before["map_id"] != after["map_id"] or after["map_id"] != target["map_id"] or "crop" not in new:
            return False
        new_crop = new["crop"]
        harvested = new_crop is None or (isinstance(new_crop, dict) and new_crop.get("fully_grown") is False)
        if not harvested:
            return False
        harvest_id = intent.get("metadata", {}).get("harvest_item_id") or old_crop.get("harvest_id")
        if not isinstance(harvest_id, str) or not harvest_id:
            return False
        if not harvest_id.startswith("("):
            harvest_id = f"(O){harvest_id}"
        old_count, new_count = (quantity(frame["inventory"]["items"], harvest_id) for frame in (before, after))
        return old_count is not None and new_count is not None and new_count > old_count
    if tool == "farm_fertilize":
        item_id = args.get("item_id")
        quality = args.get("quality", 0)
        return isinstance(item_id, str) and _inventory_change(before, after, item_id, -1, quality)
    if tool == "inventory_use":
        item_id = args.get("item_id")
        quality = args.get("quality")
        count = args.get("quantity", 1)
        return (isinstance(item_id, str) and type(count) is int and count > 0
                and _inventory_change(before, after, item_id, -count, quality))
    if tool == "shop_sell":
        menu = before.get("menu_state") or {}
        if menu.get("id") != args.get("menu_id"):
            return False
        item_id, quality = args.get("item_id"), args.get("quality")
        count, price = args.get("quantity"), args.get("expected_unit_price")
        old_wallet, new_wallet = before.get("wallet"), after.get("wallet")
        return (isinstance(item_id, str) and type(count) is int and count > 0
                and type(price) is int and price >= 0
                and type(old_wallet) is int and type(new_wallet) is int
                and new_wallet - old_wallet == count * price
                and _inventory_change(before, after, item_id, -count, quality))
    if tool in {"farm_till", "farm_plant", "farm_water", "farm_fill"}:
        old, new = tile_at(before, target), tile_at(after, target)
        if tool == "farm_till":
            return old.get("has_hoe_dirt") is False and new.get("has_hoe_dirt") is True
        if tool == "farm_water":
            return old.get("watered") is False and new.get("watered") is True
        if tool == "farm_fill":
            left = before["player"].get("watering_can_water")
            remaining = after["player"].get("watering_can_water")
            return isinstance(left, int) and isinstance(remaining, int) and remaining > left
        seed = args["seed_id"]
        return (bool(old) and old.get("crop") is None
                and _equivalent_item((new.get("crop") or {}).get("crop_id"), seed)
                and _inventory_change(before, after, seed, -1))
    if tool == "shop_buy":
        menu = before.get("menu_state") or {}
        shop = menu.get("shop") or {}
        if menu.get("id") != args["menu_id"] or shop.get("currency") != 0:
            return False
        offer = next((row for row in shop.get("entries", []) if row.get("id") == args["offer_id"]), {})
        price = args["expected_unit_price"]
        return (offer.get("price") == price and not offer.get("trade_item")
                and isinstance(offer.get("item_id"), str)
                and verify_purchase(before, after, offer["item_id"], args) is True)
    return False


def _game_progress(state: Data) -> Data:
    return {key: state.get(key) for key in ("map_id", "player", "wallet", "inventory", "menu_state", "pickups")}


def _post_gift_departure_blocked(action: PlannedAction, before: Data, after: Data, records: list[Data]) -> bool:
    if (action.tool != "travel_to" or before["map_id"] != "FarmHouse"
            or before["game_date"] != "Spring 1, Year 1" or action.arguments["target"]["map_id"] != "Farm"):
        return False
    position = (after.get("special") or {}).get("position") or {}
    if (after["map_id"] == "FarmHouse" and not after.get("menu") and not after.get("menu_state")
            and position.get("ready") is not False):
        return False
    gifts = {row["operation_id"] for row in records if row["status"] == "intent" and row["game_date"] == before["game_date"]
             and row["evidence"]["tool"] == "interact"
             and row["evidence"]["arguments"]["object_id"].startswith("starter_gift:")}
    for row in reversed(records):
        if row["game_date"] != before["game_date"] or row["status"] not in COMPLETED_ACTION_STATUSES:
            continue
        if row["operation_id"] in gifts:
            return True
        if row["evidence"].get("tool") == "travel_to" and row["evidence"]["after"]["map_id"] == "Farm":
            return False
    return False


def _source_matches(action: PlannedAction, state: Data) -> bool:
    if "spring_onion_search_source" in action.metadata:
        from .season_spring_onion import spring_onion_search_source_matches

        return spring_onion_search_source_matches(action, state)
    night = action.metadata.get("spring_daily_night") or action.metadata.get("season_runner_night")
    if night is not None and action.tool in {"farm_sleep", "farm_settle"}:
        if state["map_id"] != "FarmHouse":
            return False
        if action.tool == "farm_sleep":
            return night == state["game_date"] and state.get("menu") is None and not state.get("menu_state")
        return (day_index(night) + 1 == day_index(state["game_date"]) and state.get("menu") == "ShippingMenu"
                and (state.get("menu_state") or {}).get("id") == action.arguments["menu_id"])
    if action.tool == "farm_water":
        return tile_at(state, action.arguments["target"]).get("watered") is False
    if action.tool == "farm_harvest" and action.metadata.get("harvest_item_id") == "(O)24":
        return _mature_parsnip(tile_at(state, action.arguments["target"]))
    if action.tool == "farm_harvest" and "spring_crop_harvest" in action.metadata:
        from .season_spring_harvest import spring_crop_harvest_source_matches

        return spring_crop_harvest_source_matches(action, state)
    if action.tool not in {"chest_place", "chest_transfer", "farm_ship", "shop_sell", "inventory_use", "farm_fertilize"}:
        return True
    args = action.arguments
    if "source_slot" not in args:
        return True
    items = state["inventory"]["items"]
    if action.tool == "chest_transfer":
        menu = state.get("menu_state") or {}
        container = menu.get("container") or {}
        if menu.get("id") != args["menu_id"] or container.get("target") != args["target"]:
            return False
        if args["direction"] == "withdraw":
            items = container["items"]
    if action.tool == "shop_sell" and (state.get("menu_state") or {}).get("id") != args.get("menu_id"):
        return False
    return any(item["slot"] == args["source_slot"] and item["item_id"] == args["item_id"]
               and (args.get("quality") is None or item.get("quality") == args["quality"])
               and type(item.get("quantity")) is int
               and item["quantity"] >= args.get("quantity", 1)
               for item in items)


def _wood_drop_id(intent: Data) -> str | None:
    metadata = intent.get("metadata", {})
    return metadata.get("wood_drop_id") or metadata.get("native_wood_drop")


def _wood_delta(before: Data, after: Data) -> int:
    old, new = (quantity(frame["inventory"]["items"], "(O)388") for frame in (before, after))
    return new - old if before["map_id"] == after["map_id"] and old is not None and new is not None else 0


def _wood_candidate(state: Data, drop_id: str, target: Data) -> Data | None:
    return next((drop for drop in state.get("pickups") or () if drop.get("id") == drop_id
                 and drop.get("target") == target and drop.get("item_id") == "(O)388"), None)


def _farmer_wood_events(before: Data, after: Data) -> list[Data]:
    if any(before[key] != after[key] for key in ("session_id", "control_epoch")):
        return []
    return [event for event in _wood_pickup_events(before, after) or ()
            if event.get("farmer_id") == before["player"]["farmer_id"]]


def _wood_move_evidence(records: list[Data], intent: Data, after: Data) -> Data | None:
    before = intent["evidence"]["before"]
    delta = _wood_delta(before, after)
    if delta <= 0:
        return None
    drop_id = _wood_drop_id(intent)
    if not drop_id:
        return {}
    candidate = _wood_candidate(before, drop_id, intent["evidence"]["arguments"]["target"])
    if not candidate:
        return None
    if "wood_pickups" in before or "wood_pickups" in after:
        events = _farmer_wood_events(before, after)
        source = _wood_pickup_origin(records, before, after, candidate, events, delta) if events else {}
        return {"drop_id": drop_id, **source} if source.get("source_operation_id") else None
    if not isinstance(after.get("pickups"), list):
        return None
    # Older bridges expose no receipts. Check the selected GUID and exclude a competing change in visible wood.
    old, new = ({drop["id"]: drop.get("quantity") for drop in frame["pickups"] if drop.get("item_id") == "(O)388"}
                for frame in (before, after))
    old_count, remaining = old.pop(drop_id), new.pop(drop_id, 0)
    if (type(old_count) is int and type(remaining) is int and old_count - remaining >= delta
            and all(new.get(other_id) == count for other_id, count in old.items())):
        return {"drop_id": drop_id}
    return None


def _wood_pickup_events(before: Data, after: Data) -> list[Data] | None:
    old, new = before.get("wood_pickups"), after.get("wood_pickups")
    if not isinstance(old, dict) or not isinstance(new, dict):
        return None
    for batch in (old, new):
        if (type(batch.get("dropped_through")) is not int or batch["dropped_through"] < 0
                or not isinstance(batch.get("events"), list)):
            return None
        if any(not isinstance(event, dict) or type(event.get("event_id")) is not int or event["event_id"] != expected
               for expected, event in enumerate(batch["events"], batch["dropped_through"] + 1)):
            return None
    # The preflight frames have already been checked to belong to the same session.
    old_floor, new_floor = old["dropped_through"], new["dropped_through"]
    cursor = old_floor + len(old["events"])
    if not old_floor <= new_floor <= cursor:
        return None
    already_read = cursor - new_floor
    if new["events"][:already_read] != old["events"][new_floor - old_floor:]:
        return None
    return new["events"][already_read:]


def _wood_pickup_origin(records: list[Data], before: Data, after: Data, candidate: Data,
                        events: list[Data], delta: int) -> Data:
    keys = ("origin", "source_operation_id", "source_target")
    source = {key: events[0].get(key) for key in keys}
    unknown = {"origin": None, "source_operation_id": None}
    if (source["origin"] not in ("tree", "branch") or not isinstance(source["source_operation_id"], str)
            or not source["source_operation_id"] or not isinstance(source["source_target"], dict)
            or any(event.get("item_id") != "(O)388" or not isinstance(event.get("drop_id"), str) or not event["drop_id"]
                   or type(event.get("quantity")) is not int or event["quantity"] <= 0
                   or type(event.get("quality")) is not int or event["quality"] != candidate.get("quality")
                   or any(event.get(key) != source[key] for key in keys) for event in events)
            or sum(event["quantity"] for event in events) != delta):
        return unknown
    drop_ids = {event["drop_id"] for event in events}
    if (candidate["id"] not in drop_ids
            or any(drop.get(key) not in (None, source[key]) for frame in (before, after)
                   for drop in frame.get("pickups") or () if drop.get("id") in drop_ids for key in keys)):
        return unknown
    event_ids = {event["event_id"] for event in events}
    for row in records:
        details = row["evidence"]
        claimed = details.get("craft_wood_pickup", details)
        if (not event_ids.isdisjoint(claimed.get("event_ids", ()))
                and details["after"]["session_id"] == before["session_id"]):
            return unknown
    operation_id = source["source_operation_id"]
    intent = next((row["evidence"] for row in records if row["operation_id"] == operation_id
                   and row["status"] == "intent" and row["evidence"].get("tool") == "farm_clear"), None)
    receipt = next((row["evidence"]["receipt"] for row in records if row["operation_id"] == operation_id
                    and row["status"] == "receipt"), {})
    if (not intent or receipt.get("status") not in {"succeeded", "partial"}
            or receipt.get("session_id") != before["session_id"] or receipt.get("control_epoch") != before["control_epoch"]):
        return unknown
    clearance, args = intent["before"], intent["arguments"]
    if (args.get("target") != source["source_target"]
            or {"tree": "tree", "twig": "branch"}.get(args.get("obstacle")) != source["origin"]
            or clearance["player"]["farmer_id"] != before["player"]["farmer_id"]
            or any(clearance[key] != before[key] for key in ("save_key", "session_id", "control_epoch", "game_date", "map_id"))
            or clearance["seq"] >= before["seq"]):
        return unknown
    return {**source, "event_ids": [event["event_id"] for event in events]}


def _chest_craft_evidence(records: list[Data], intent: Data, after: Data, receipt: Data | None) -> Data | None:
    before = intent["evidence"]["before"]
    if not _inventory_change(before, after, "(BC)130", 1):
        return None
    if "wood_pickups" not in before and "wood_pickups" not in after:
        events = []
    else:
        events = _wood_pickup_events(before, after)
    if events == []:
        return {} if _inventory_change(before, after, "(O)388", -50) else None
    if (not events or not receipt or any(before[key] != after[key]
            for key in ("save_key", "session_id", "control_epoch", "game_date", "map_id"))
            or before["seq"] >= after["seq"] or before["player"]["farmer_id"] != after["player"]["farmer_id"]
            or any(event.get("farmer_id") != before["player"]["farmer_id"]
                   or type(event.get("quantity")) is not int or event["quantity"] <= 0 for event in events)):
        return None
    wood = quantity(before["inventory"]["items"], "(O)388", 0)
    ingredients, reported = receipt.get("before"), receipt.get("after")
    if (wood is None or wood < 50 or quantity(before["inventory"]["items"], "(O)388") != wood
            or any(receipt.get(key) != value for key, value in {
                "operation_id": intent["operation_id"], "session_id": before["session_id"],
                "control_epoch": before["control_epoch"], "status": "succeeded",
            }.items())
            or not isinstance(ingredients, dict)
            or not any(ingredients.get("ingredients") == {"388": count}
                       for count in accumulate((event["quantity"] for event in events), initial=wood))
            or not isinstance(reported, dict) or reported.get("cooking") is not False
            or type(reported.get("gained")) is not int
            or any(reported.get(key) != value for key, value in {
                "recipe": "Chest", "consumed": {"388": 50}, "item_id": "(BC)130", "gained": 1,
            }.items())):
        return None
    amount = sum(event["quantity"] for event in events)
    if not all(_inventory_change(before, after, "(O)388", amount - 50, grade) for grade in (None, 0)):
        return None
    first_drop = {"id": events[0].get("drop_id"), "quality": 0}
    source = _wood_pickup_origin(records, before, after, first_drop, events, amount)
    if not source.get("source_operation_id"):
        return None
    source_rows = [row for row in records if row["operation_id"] == source["source_operation_id"]]
    received = [row["evidence"]["receipt"] for row in source_rows if row["status"] == "receipt"]
    if (len(received) != 1 or received[0].get("operation_id") != source["source_operation_id"]
            or received[0].get("target") != source["source_target"]
            or not _wood_clearance_observed(source_rows, before, source, events)):
        return None
    return {"craft_wood_pickup": {**source, "drop_id": first_drop["id"], "quantity": amount}}


def _wood_clearance_observed(source_rows: list[Data], before: Data, source: Data, events: list[Data]) -> bool:
    clearance = next(row["evidence"] for row in source_rows if row["status"] == "intent")
    outcomes = [row["evidence"]["after"] for row in source_rows if row["status"] in COMPLETED_ACTION_STATUSES
                and row["evidence"].get("tool") == "farm_clear"]
    start = clearance["before"]
    guids = {event["drop_id"] for event in events}
    if len(outcomes) != 1:
        return False
    cleared = outcomes[0]
    return (start["seq"] < cleared["seq"] <= before["seq"]
            and all(cleared[key] == before[key] for key in ("save_key", "session_id", "control_epoch", "game_date", "map_id"))
            and cleared["player"]["farmer_id"] == before["player"]["farmer_id"]
            and tile_at(start, source["source_target"]).get("obstacle") == clearance["arguments"]["obstacle"]
            and not any(drop.get("id") in guids for drop in start.get("pickups") or ()))


def _incidental_wood_evidence(records: list[Data], intent: Data, after: Data,
                              receipt: Data | None) -> tuple[Data, Data] | None:
    before, args = (intent["evidence"][key] for key in ("before", "arguments"))
    requested = args["target"]
    drop_id = _wood_drop_id(intent)
    if not drop_id or not receipt or any(receipt.get(key) != value for key, value in {
        "status": "succeeded", "reason": "arrived", "operation_id": intent["operation_id"],
        "target": requested, "position": requested,
        "session_id": before["session_id"], "control_epoch": before["control_epoch"],
    }.items()):
        return None
    details = receipt.get("after")
    if details is not None and (not isinstance(details, dict) or details.get("pending_items") not in (None, [])):
        return None
    matches = [[drop for drop in frame.get("pickups") or () if drop.get("id") == drop_id] for frame in (before, after)]
    if any(len(drops) != 1 for drops in matches):
        return None
    [candidate], [remaining] = matches
    if (candidate.get("target") != requested or any(drop.get("item_id") != "(O)388" for drop in (candidate, remaining))
            or type(candidate.get("quantity")) is not int or candidate["quantity"] <= 0
            or any(candidate.get(key) != remaining.get(key) for key in ("quantity", "quality", "chunk_count"))):
        return None
    next_target = remaining.get("target")
    if (not isinstance(next_target, dict) or next_target.get("map_id") != after["map_id"]
            or any(type(next_target.get(axis)) is not int or next_target[axis] < 0 for axis in ("x", "y"))):
        return None
    if any(before[key] != after[key] for key in ("session_id", "control_epoch")):
        return None
    events = _wood_pickup_events(before, after)
    delta = _wood_delta(before, after)
    quality = candidate.get("quality")
    if (not events or delta <= 0 or type(quality) is not int or quality < 0
            or any(event.get("drop_id") == drop_id or event.get("farmer_id") != before["player"]["farmer_id"]
                   for event in events) or not _inventory_change(before, after, "(O)388", delta, quality)):
        return None
    first_drop = {"id": events[0].get("drop_id"), "quality": quality}
    source = _wood_pickup_origin(records, before, after, first_drop, events, delta)
    if (not source.get("source_operation_id") or any(frame.get(key) != source[key]
            for frame in (candidate, remaining) for key in ("source_operation_id", "source_target", "origin"))):
        return None
    source_rows = [row for row in records if row["operation_id"] == source["source_operation_id"]]
    if not _wood_clearance_observed(source_rows, before, source, events):
        return None
    frames = {"before": before, "after": after}
    missed = {**frames, "tool": "move_to", "drop_id": drop_id, "next_target": next_target, "receipt": receipt}
    incidental = {**frames, **source, "drop_id": first_drop["id"], "target": source["source_target"],
                  "incidental_move_operation_id": intent["operation_id"]}
    return missed, incidental


def _spring2_water_action(intent: Data, after: Data, receipt: Data | None) -> bool:
    if receipt and (receipt.get("reason") == "already_satisfied" or receipt.get("status") == "failed"):
        return False
    if receipt and receipt.get("status") == "succeeded":
        return True
    before = intent["evidence"]["before"]
    old, new = (frame["player"].get("watering_can_water") for frame in (before, after))
    return (all(before[key] == after[key] for key in ("session_id", "control_epoch"))
            and type(old) is int and type(new) is int and old - new == 1)


def spring2_watered_targets(records: list[Data]) -> set[TileRef]:
    planted = {ref(target) for target in crop_targets(records, planted_only=True)}
    outcomes = {row["operation_id"]: row["evidence"]["after"] for row in records
                if row["status"] in COMPLETED_ACTION_STATUSES and row.get("game_date") == "Spring 2, Year 1"
                and row["evidence"].get("tool") == "farm_water" and row["evidence"].get("verified_by") == "observation"}
    receipts = {row["operation_id"]: row["evidence"]["receipt"] for row in records if row["status"] == "receipt"}
    watered = set()
    for row in records:
        operation = row["operation_id"]
        if row["status"] != "intent" or operation not in outcomes:
            continue
        target = row["evidence"]["arguments"]["target"]
        after = outcomes[operation]
        if (ref(target) in planted and _equivalent_item((tile_at(after, target).get("crop") or {}).get("crop_id"), "(O)472")
                and _spring2_water_action(row, after, receipts.get(operation))):
            watered.add(ref(target))
    return watered


def _metrics(intent: Data, state: Data, records: list[Data]) -> Data:
    metric = intent["evidence"].get("metric")
    if metric in {"spring_2_reached", "spring_2_parsnip_tiles_watered"} and (
        state["game_date"] != "Spring 2, Year 1" or state.get("menu") is not None
    ):
        return {}
    prior = {}
    for row in records:
        if row["status"] == "verified" and row["goal_id"] == intent["goal_id"]:
            prior.update(row["evidence"].get("metrics", {}))
            if row["game_date"] != state["game_date"]:
                prior.pop("parsnip_tiles_watered", None)
    if metric == "spring_2_parsnip_tiles_watered":
        target = intent["evidence"]["arguments"].get("target")
        if (intent["evidence"]["tool"] != "farm_water" or target not in crop_targets(records, planted_only=True)
                or not _equivalent_item((tile_at(state, target).get("crop") or {}).get("crop_id"), "(O)472")):
            return {}
        return {**prior, metric: len(spring2_watered_targets(records) | {ref(target)})}
    if metric in {"parsnip_tiles_planted", "parsnip_tiles_watered"}:
        return {**prior, metric: sum(
            _equivalent_item((tile.get("crop") or {}).get("crop_id"), "(O)472")
            and tile.get("same_frame") is True
            and (metric == "parsnip_tiles_planted" or tile.get("watered") is True)
            for tile in state["tiles"]
        )}
    if metric == "parsnip_seeds_claimed":
        return {**prior, metric: 15}
    if metric == "spring_2_reached":
        return {**prior, metric: True}
    if metric:
        return {**prior, metric: prior.get(metric, 0) + 1}
    return {}


def _wood_accounting(records: list[Data], state: Data) -> Data | None:
    box = (state.get("menu_state") or {}).get("container") or {}
    if not box.get("target"):
        return None
    craft = next((row for row in reversed(records) if row["status"] == "intent"
                  and row["evidence"].get("metric") == "wood_chests_crafted"), None)
    place = next((row for row in reversed(records) if row["status"] == "intent"
                  and row["evidence"].get("metric") == "wood_chests_placed"), None)
    if not craft or not place or box["target"] != place["evidence"]["arguments"]["target"]:
        return None
    receipt = next((row["evidence"]["receipt"] for row in records if row["status"] == "receipt"
                    and row["operation_id"] == craft["operation_id"]), None)
    gathering = []
    for row in records[:records.index(craft)]:
        if row["game_date"] != craft["game_date"]:
            continue
        status, evidence = row["status"], row["evidence"]
        if status == "wood_pickup_observed":
            gathering.extend((evidence["before"], evidence["after"]))
        elif status == "started" or (status in COMPLETED_ACTION_STATUSES | {"intent"}
                                     and evidence.get("tool") in {"farm_clear", "move_to"}):
            gathering.append(evidence["before" if status == "intent" else "after"])
    gathering.append(craft["evidence"]["before"])
    picked_during_craft = next((row["evidence"]["craft_wood_pickup"]["quantity"] for row in records
                               if row["operation_id"] == craft["operation_id"]
                               and row["status"] in COMPLETED_ACTION_STATUSES
                               and "craft_wood_pickup" in row["evidence"]), 0)
    return reconcile_wood(gathering, state, ref(box["target"]), receipt,
                          wood_picked_up_during_craft=picked_during_craft)["evidence"]


class _JournalChanged(Exception):
    pass


class SeasonLoop:
    """Run an observed daily policy with a durable, single-run SQLite journal.

    The default policy covers the Spring 1–2 opening. A caller can inject another policy
    or bind a replacement MCP session on restart using the same path and run ID.
    """

    def __init__(self, call_tool: CallTool, journal_path: Path, *, run_id: str,
                 mode: Literal["live", "synthetic"] = "synthetic",
                 decide: Decide | None = None, observe_interval: float = 0.5,
                 max_actions: int | None = None, max_actions_per_day: int | None = None):
        if decide is None:
            from .season_m1 import decide_m1
            decide = decide_m1
        if max_actions is not None and (type(max_actions) is not int or max_actions <= 0):
            raise ValueError("max_actions must be a positive integer")
        if max_actions_per_day is not None and (type(max_actions_per_day) is not int or max_actions_per_day <= 0):
            raise ValueError("max_actions_per_day must be a positive integer")
        self.call_tool = call_tool
        self.path = journal_path.resolve()
        self.run_id = run_id
        if mode not in {"live", "synthetic"}:
            raise ValueError("mode must be live or synthetic")
        self.mode = mode
        self.decide = decide
        self.observe_interval = observe_interval
        self.max_actions = max_actions
        self.max_actions_per_day = max_actions_per_day
        self._shipping_recovery: Data | None = None
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS journal (seq INTEGER PRIMARY KEY, record TEXT NOT NULL)")

    def records(self) -> list[Data]:
        with closing(sqlite3.connect(self.path)) as db:
            return [json.loads(row[0]) for row in db.execute("SELECT record FROM journal ORDER BY seq")]

    def _append(self, records: list[Data], state: Data, status: str, *, intent: Data | None = None,
                companion: tuple[str, Data] | None = None, **evidence: Any) -> Data:
        evidence["ref"] = f"{self.path}#journal:{len(records) + 1}"
        record = {
            "mode": self.mode, "run_id": self.run_id, "save_id": state["save_key"],
            "farmer_id": state["player"]["farmer_id"],
            "game_date": state["game_date"], "goal_id": intent["goal_id"] if intent else None,
            "operation_id": intent["operation_id"] if intent else None, "status": status, "evidence": evidence,
            "metadata": intent.get("metadata", {}) if intent else {},
        }
        additions = [record]
        if companion is not None:
            companion_status, details = companion
            additions.append({**record, "status": companion_status, "operation_id": None, "goal_id": None,
                              "metadata": {}, "evidence": {**details, "ref": f"{self.path}#journal:{len(records) + 2}"}})
        raw = [json.dumps(row, ensure_ascii=False) for row in additions]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT COALESCE(MAX(seq), 0) FROM journal").fetchone()[0] != len(records):
                raise _JournalChanged
            db.executemany("INSERT INTO journal(record) VALUES (?)", [(row,) for row in raw])
        saved = [json.loads(row) for row in raw]
        records.extend(saved)
        return saved[0]

    async def _call(self, tool: str, args: Data) -> Data:
        response = await self.call_tool(tool, args)
        payload = response if isinstance(response, dict) else response.structuredContent
        if not isinstance(payload, dict):
            raise SeasonPaused("missing_structured_result")
        return payload

    async def _read(self, tool: str, args: Data) -> Data:
        payload = await self._call(tool, args)
        if payload.get("ok") is not True:
            raise SeasonPaused(payload.get("reason") or "observation_unavailable")
        return payload

    async def _observe(self, targets: list[Data] | None = None) -> Data:
        payload = await self._read("observe", {"targets": targets} if targets else {})
        if self.mode == "live" and (payload.get("backend") != "live"
                                    or not (payload.get("capabilities") or {}).get("bridge_build")):
            raise SeasonPaused("live_source_unverified")
        state = payload["observation"]
        if (not all(state.get(key) for key in ("save_key", "session_id", "game_date"))
                or not state.get("player", {}).get("farmer_id")
                or not isinstance(state.get("control_epoch"), int)
                or not isinstance(state.get("seq"), int)):
            raise SeasonPaused("observation_incomplete")
        day_index(state["game_date"])
        return state

    async def _observe_after_sleep(self) -> Data:
        for attempt in range(100):
            try:
                return await self._observe()
            except SeasonPaused as error:
                if str(error) not in SAVING_REASONS or attempt == 99:
                    raise
                await asyncio.sleep(self.observe_interval)

    @staticmethod
    def _guard(previous: Data, current: Data, *, overnight: bool = False, resume: bool = False) -> None:
        if (previous["save_key"] != current["save_key"]
                or previous["player"]["farmer_id"] != current["player"]["farmer_id"]):
            raise SeasonPaused("save_mismatch")
        delta = day_index(current["game_date"]) - day_index(previous["game_date"])
        if delta < 0 or delta > int(overnight):
            raise SeasonPaused("date_mismatch")
        old_time, new_time = previous.get("game_time"), current.get("game_time")
        if (not overnight and previous.get("menu") != "ShippingMenu" and delta == 0
                and isinstance(old_time, int) and isinstance(new_time, int) and new_time < old_time):
            raise SeasonPaused("game_time_rollback")
        if previous["session_id"] != current["session_id"]:
            if not resume:
                raise SeasonPaused("session_changed")
        else:
            if previous["control_epoch"] != current["control_epoch"] and not resume:
                raise SeasonPaused("control_changed")
            if current["seq"] <= previous["seq"]:
                raise SeasonPaused("stale_observation")

    async def _recover_purchase(self, intent: Data, state: Data) -> tuple[Data, Data]:
        before = intent["evidence"]["before"]
        args = intent["evidence"]["arguments"]
        self._guard(before, state)
        for attempt in range(6):
            receipt = await self._call("shop_buy_receipt", dict(args))
            if not all(receipt.get(key) == args[key] for key in ("operation_id", "session_id", "control_epoch")):
                raise SeasonPaused("receipt_mismatch")
            if receipt.get("status") != "running" or attempt == 5:
                break
            await asyncio.sleep(self.observe_interval)
            observed = await self._observe()
            self._guard(state, observed)
            state = observed
        if receipt.get("status") != "succeeded":
            raise SeasonPaused("effect_unverified")
        observed = await self._observe()
        self._guard(state, observed)
        reported_before, reported_after = receipt.get("before") or {}, receipt.get("after") or {}
        old_stock, new_stock = reported_before.get("inventory"), reported_after.get("inventory")
        if (reported_before.get("wallet") != before.get("wallet")
                or reported_after.get("wallet") != observed.get("wallet")
                or reported_after.get("quantity") != args["quantity"]
                or reported_after.get("unit_price") != args["expected_unit_price"]
                or reported_after.get("total") != args["quantity"] * args["expected_unit_price"]
                or type(old_stock) is not int or type(new_stock) is not int
                or new_stock - old_stock != args["quantity"]):
            raise SeasonPaused("effect_unverified")
        return receipt, observed

    async def _recover_shipping(self, intent: Data, state: Data, *, resume: bool) -> tuple[Data | None, Data]:
        before = intent["evidence"]["before"]
        args = intent["evidence"]["arguments"]
        self._guard(before, state, resume=resume)
        item_id, quality, count = args.get("item_id"), args.get("quality"), args.get("quantity")
        expected_shipped = args.get("expected_shipped")
        if (not isinstance(item_id, str) or type(quality) is not int or type(count) is not int or count <= 0
                or type(expected_shipped) is not int):
            return None, state
        details = await self._read("farm_details", {"section": "shipping"})
        observed = await self._observe()
        self._guard(state, observed)
        if (details.get("day") == args.get("day")
                and _bin_quantity(details, item_id, quality) == expected_shipped + count
                and _inventory_change(before, observed, item_id, -count, quality)):
            return details, observed
        return None, observed

    async def _targeted(self, state: Data, targets: list[Data], *, overnight: bool = False) -> Data:
        missing = list({ref(target): target for target in targets
                        if target["map_id"] == state["map_id"] and not tile_at(state, target)}.values())
        if not missing:
            return state
        same_map = list({ref(target): target for target in targets if target["map_id"] == state["map_id"]}.values())
        sampled = await self._observe(same_map[:16])
        self._guard(state, sampled, overnight=overnight)
        return sampled

    def _record_natural_wood_pickup(self, records: list[Data], before: Data, after: Data,
                                    drop_id: str, target: Data) -> bool:
        if not isinstance(after.get("pickups"), list):
            return False
        candidate = _wood_candidate(before, drop_id, target)
        delta = _wood_delta(before, after)
        if not candidate or delta <= 0:
            return False
        events = _farmer_wood_events(before, after)
        origin = {"origin": None, "source_operation_id": None}
        if events:
            origin = _wood_pickup_origin(records, before, after, candidate, events, delta)
        collected = any(event.get("drop_id") == drop_id and event.get("item_id") == "(O)388" for event in events)
        if not collected and any(drop.get("id") == drop_id for drop in after["pickups"]):
            return False
        self._append(records, after, "wood_pickup_observed", before=before, after=after, drop_id=drop_id,
                     target=target, **origin)
        return True

    async def _recover_mine_shortcut(self, records: list[Data], stopped: Data, current: Data) -> None:
        from .season_mine_materials import mine_shortcut_proved

        if "mine_shortcut" not in stopped["metadata"]:
            raise SeasonPaused("no_progress")
        operation = stopped["operation_id"]
        intent = next((row for row in records if row["operation_id"] == operation and row["status"] == "intent"), None)
        receipts = [row["evidence"]["receipt"] for row in records
                    if row["operation_id"] == operation and row["status"] == "receipt"]
        historical = stopped["evidence"]["after"]
        if (intent is None or len(receipts) != 1 or not mine_shortcut_proved(intent, receipts[0], historical)
                or not mine_shortcut_proved(intent, receipts[0], current)):
            raise SeasonPaused("no_progress")
        await self._finish_intent(records, intent, historical, receipts[0], resume=False)

    async def _finish_intent(self, records: list[Data], intent: Data, state: Data, receipt: Data | None,
                             *, resume: bool) -> Data:
        shipping_details = self._shipping_recovery
        self._shipping_recovery = None
        details = intent["evidence"]
        before = details["before"]
        tool = details["tool"]
        overnight = tool == "farm_sleep"
        self._guard(before, state, overnight=overnight, resume=resume)
        same_control = (before["session_id"], before["control_epoch"]) == (state["session_id"], state["control_epoch"])
        if receipt and receipt.get("reason") in CONTROL_REASONS and not resume:
            raise SeasonPaused(receipt["reason"])
        gift = tool == "interact" and details["arguments"]["object_id"].startswith("starter_gift:")
        parsnip_harvest = tool == "farm_harvest" and intent.get("metadata", {}).get("harvest_item_id") == "(O)24"
        spring_harvest = tool == "farm_harvest" and "spring_crop_harvest" in intent["metadata"]
        tracked_wood_move = tool == "move_to" and bool(_wood_drop_id(intent))
        pickup = tracked_wood_move or (tool == "move_to" and bool(details["arguments"].get("pickup")))
        wait = overnight and (receipt is None or receipt.get("status") in {"unknown", "succeeded"})
        if wait or gift or pickup:
            for _ in range(100 if overnight else 24):
                if _observed_effect(intent, state, records) and (not gift or state.get("menu") is not None):
                    break
                await asyncio.sleep(self.observe_interval)
                try:
                    observed = await self._observe()
                except SeasonPaused as error:
                    if str(error) in SAVING_REASONS:
                        continue
                    raise
                self._guard(before, observed, overnight=overnight, resume=resume)
                self._guard(state, observed, overnight=overnight)
                state = observed
        target = details["arguments"].get("target")
        chest_craft = tool == "farm_craft" and details["arguments"]["recipe"] == "Chest" and not details["arguments"]["cooking"]
        mine_shortcut = tool == "mine_node" and "mine_shortcut" in intent["metadata"]
        if mine_shortcut:
            from .season_mine_materials import mine_shortcut_proved

            effect_evidence = None
            proved = mine_shortcut_proved(intent, receipt, state)
        elif chest_craft:
            # Use the first inventory observation before any unrelated tile refresh can widen the event window.
            effect_evidence = _chest_craft_evidence(records, intent, state, receipt)
            proved = effect_evidence is not None
        else:
            targets = ([target] if target else []) + crop_targets(records)
            state = await self._targeted(state, list({ref(tile): tile for tile in targets}.values()), overnight=overnight)
            if spring_harvest:
                from .season_spring_harvest import spring_crop_harvest_evidence

                effect_evidence = spring_crop_harvest_evidence(intent, state)
                proved = effect_evidence is not None
            elif tool == "farm_ship":
                effect_evidence = {"shipping_recovery": shipping_details} if shipping_details is not None else None
                proved = _ship_proved(intent, state, receipt, shipping_details)
            else:
                effect_evidence = _wood_move_evidence(records, intent, state) if pickup else None
                proved = effect_evidence is not None if pickup else _observed_effect(intent, state)
        receipted = receipt is not None and receipt.get("status") == "succeeded"
        reason = receipt.get("reason") if receipt else None
        temporarily_blocked = (
            reason == "player_busy" and tool in {"travel_to", "farm_till", "farm_plant", "farm_water",
                                                  "farm_clear", "farm_fill", "move_to", "farm_sleep",
                                                  "farm_harvest", "farm_ship"}
            or reason == "settlement_not_ready" and tool == "farm_settle"
            or reason == "menu_not_ready" and tool in {"menu_choose", "menu_close", "event_choose"}
            or reason in {"source_changed", "slot_changed", "stale_menu"}
            and tool in {"chest_place", "chest_transfer"}
        )
        if receipt and receipt.get("status") == "failed" and temporarily_blocked:
            retries = sum(row["status"] == "deferred" and row["game_date"] == state["game_date"]
                          and row["evidence"]["tool"] == tool for row in records)
            if retries >= 12:
                raise SeasonPaused(reason)
            self._append(records, state, "deferred", intent=intent, after=state, tool=tool, reason=reason)
            await asyncio.sleep(self.observe_interval)
            return state
        if (receipt and receipt.get("status") == "failed" and reason in BLOCKED_TILE_REASONS
                and target and tool in {"farm_clear", "farm_till", "farm_fill", "move_to", "chest_place"}):
            self._append(records, state, "blocked", intent=intent, after=state, reason=reason,
                         tool=tool, target=target)
            return state
        partial_clear = tool == "farm_clear" and receipt and receipt.get("status") == "partial" and reason == "obstacle_remains"
        if tracked_wood_move and not proved:
            incidental = _incidental_wood_evidence(records, intent, state, receipt)
            if incidental is not None:
                missed, pickup = incidental
                self._append(records, state, WOOD_PICKUP_MISSED, intent=intent,
                             companion=("wood_pickup_observed", pickup), **missed)
                return state
        requires_postcondition = (gift or parsnip_harvest or spring_harvest or tracked_wood_move or mine_shortcut
                                  or bool(details["arguments"].get("pickup"))
                                  or (tool == "farm_ship" and "fishing_shipping" not in intent.get("metadata", {}))
                                  or tool in {"farm_till", "farm_plant", "farm_water", "farm_sleep",
                                              "farm_craft", "chest_place", "chest_transfer", "shop_buy",
                                              "shop_sell", "inventory_use", "farm_fertilize"})
        progressed = proved or _game_progress(before) != _game_progress(state)
        if not proved and (not same_control or requires_postcondition or (not receipted and not partial_clear)):
            if receipted and not progressed and not (overnight or gift or tracked_wood_move or parsnip_harvest or spring_harvest
                                                     or chest_craft or mine_shortcut):
                self._append(records, state, "no_progress", intent=intent, after=state)
                raise SeasonPaused("no_progress")
            raise SeasonPaused("effect_unverified")
        wood = _wood_accounting(records, state)
        if wood is not None and wood["unaccounted_wood"] != 0:
            raise SeasonPaused("wood_accounting_unverified")
        status = ("verified" if intent["goal_id"] is not None else "observed") if progressed else "no_progress"
        apparent_watering = (tool == "farm_water" and state["game_date"] == "Spring 2, Year 1" and proved
                             and not _spring2_water_action(intent, state, receipt))
        if apparent_watering:
            status = "observed"
        self._append(records, state, status, intent=intent,
                     **(effect_evidence or {}),
                     after=state, verified_by="observation" if proved else "receipt",
                     metrics=_metrics(intent, state, records) if proved and not apparent_watering else {},
                     tool=tool, wood_accounting=wood)
        if not progressed:
            raise SeasonPaused("no_progress")
        return state

    async def run(self, goals: SeasonPlan | Mapping[str, Any], *, resume_control: bool = False) -> Data:
        """Run until the policy finishes, or return a pause reason with the journal intact."""
        plan = goals if isinstance(goals, SeasonPlan) else SeasonPlan.model_validate(goals)
        goal_document = plan.model_dump(mode="json")
        records = self.records()
        state = None
        pending = None
        anchor = None
        try:
            if records and records[0]["run_id"] != self.run_id:
                raise SeasonPaused("run_mismatch")
            if records and records[0]["mode"] != self.mode:
                raise SeasonPaused("mode_mismatch")
            if records and records[0]["evidence"]["goals"] != goal_document:
                raise SeasonPaused("goals_mismatch")
            state = await self._observe()
            if not records:
                self._append(records, state, "started", goals=goal_document, after=state)
                anchor = state
            else:
                last = next(row for row in reversed(records) if row["status"] != "paused")
                if last["status"] in {"intent", "receipt"}:
                    pending = next(row for row in reversed(records)
                                   if row["status"] == "intent" and row["operation_id"] == last["operation_id"])
                    anchor = pending["evidence"]["before"]
                    receipt = last["evidence"].get("receipt")
                    self._shipping_recovery = None
                    if pending["evidence"]["tool"] == "shop_buy":
                        receipt, state = await self._recover_purchase(pending, state)
                        self._append(records, state, "receipt", intent=pending, receipt=receipt, source="shop_buy_receipt")
                    elif (pending["evidence"]["tool"] == "farm_ship" and receipt is None
                          and "fishing_shipping" not in pending.get("metadata", {})):
                        self._shipping_recovery, state = await self._recover_shipping(pending, state, resume=resume_control)
                    try:
                        state = await self._finish_intent(records, pending, state, receipt, resume=resume_control)
                    finally:
                        self._shipping_recovery = None
                    verified = state
                    state = await self._observe()
                    self._guard(verified, state)
                    self._append(records, state, "resumed", intent=pending, before=verified, after=state)
                    pending = None
                else:
                    previous = last["evidence"]["after"]
                    anchor = previous
                    self._guard(previous, state, resume=resume_control)
                    if last["status"] == "completed":
                        return {"status": "completed", "game_date": state["game_date"]}
                    if last["status"] == "no_progress":
                        await self._recover_mine_shortcut(records, last, state)
                    self._append(records, state, "resumed", before=previous, after=state)
            anchor = state
            day_date = state["game_date"]
            day_actions = 0
            if self.max_actions_per_day is not None:
                total_limit = self.max_actions if self.max_actions is not None else self.max_actions_per_day * 32
            else:
                total_limit = self.max_actions if self.max_actions is not None else 192
            for _ in range(total_limit):
                if state["game_date"] != day_date:
                    day_date = state["game_date"]
                    day_actions = 0
                if self.max_actions_per_day is not None and day_actions >= self.max_actions_per_day:
                    raise SeasonPaused("action_limit")
                day_actions += 1
                state = await self._targeted(state, crop_targets(records))
                # The final attempt lets the policy handle a menu revealed by the last preflight.
                for attempt in range(25):
                    try:
                        action = await self.decide(state, plan, records, self._read)
                    except SeasonPaused as error:
                        if str(error) not in {"menu_not_ready", "settlement_not_ready"} or attempt >= 23:
                            raise
                        await asyncio.sleep(self.observe_interval)
                        observed = await self._observe()
                        self._guard(state, observed)
                        state = observed
                        continue
                    if action is None:
                        break
                    target = action.arguments.get("target")
                    planned_from = state
                    observed = await self._observe()
                    self._guard(state, observed)
                    targets = crop_targets(records)
                    if target:
                        if "spring_onion_search_source" in action.metadata:
                            targets.insert(0, target)
                        else:
                            targets.append(target)
                    state = await self._targeted(observed, targets)
                    if not _post_gift_departure_blocked(action, planned_from, state, records):
                        break
                    if attempt >= 11 and not (attempt == 11 and state.get("menu_state")):
                        raise SeasonPaused("starter_gift_travel_not_ready")
                    await asyncio.sleep(self.observe_interval)
                if action is None:
                    self._append(records, state, "completed", after=state)
                    return {"status": "completed", "game_date": state["game_date"]}
                if action.tool == "move_to":
                    drop_id = action.metadata.get("wood_drop_id") or action.metadata.get("native_wood_drop")
                    if drop_id:
                        picked_up = self._record_natural_wood_pickup(records, planned_from, state, drop_id, target)
                        if picked_up or not any(drop.get("id") == drop_id and drop.get("target") == target
                                                and drop.get("item_id") == "(O)388" for drop in state.get("pickups") or ()):
                            anchor = state
                            continue
                if not _source_matches(action, state):
                    if "spring_onion_search_source" in action.metadata:
                        raise SeasonPaused("spring_onion_search_source_changed")
                    if action.metadata.get("spring_daily_night") and action.tool in {"farm_sleep", "farm_settle"}:
                        raise SeasonPaused("spring_daily_night_source_changed")
                    if action.metadata.get("season_runner_night") and action.tool in {"farm_sleep", "farm_settle"}:
                        raise SeasonPaused("season_night_source_changed")
                    if action.tool == "farm_harvest" and "spring_crop_harvest" in action.metadata:
                        raise SeasonPaused("spring_crop_harvest_source_changed")
                    continue
                args = {**action.arguments, "operation_id": uuid4().hex,
                        "session_id": state["session_id"], "control_epoch": state["control_epoch"]}
                anchor = state
                pending = self._append(records, state, "intent",
                                       intent={"goal_id": action.goal_id, "operation_id": args["operation_id"],
                                               "metadata": action.metadata},
                                       before=state, tool=action.tool, arguments=args, metric=action.metric)
                receipt = await self._call(action.tool, args)
                if receipt.get("operation_id") != args["operation_id"]:
                    raise SeasonPaused("receipt_mismatch")
                self._append(records, state, "receipt", intent=pending, receipt=receipt)
                observed = await (self._observe_after_sleep() if action.tool == "farm_sleep" else self._observe())
                state = await self._finish_intent(records, pending, observed, receipt, resume=False)
                anchor = state
                pending = None
            raise SeasonPaused("action_limit")
        except _JournalChanged:
            reason = "journal_changed"
        except TRANSPORT_ERRORS:
            reason = "disconnected"
        except SeasonPaused as error:
            reason = str(error)
        if anchor is not None and reason != "journal_changed":
            try:
                self._append(records, anchor, "paused", intent=pending, reason=reason, observed=state)
            except _JournalChanged:
                reason = "journal_changed"
        return {"status": "paused", "reason": reason, "game_date": state["game_date"] if state else None,
                "operation_id": pending["operation_id"] if pending else None}
