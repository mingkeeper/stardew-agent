"""Observation-driven opening for the supported M1 goal metrics."""

from asyncio import sleep
from typing import Any

from .contracts import TileRef
from .season_wood_route import wood_route
from .season.contracts import M1_METRICS, SeasonPlan
from .season.layout import CHEST_SLOTS, FIELDS, STANDARD_LAYOUT
from .season_loop import (
    COMPLETED_ACTION_STATUSES, WOOD_PICKUP_MISSED, Data, PlannedAction, ReadTool, SeasonLoop, SeasonPaused,
    crop_targets, day_index, quantity, ref, spring2_watered_targets,
)


SEED = "(O)472"
WOOD = "(O)388"
CHEST = "(BC)130"
PLANT = "parsnip_tiles_planted"
WATER = "parsnip_tiles_watered"
NEXT_WATER = "spring_2_parsnip_tiles_watered"
GIFT = "parsnip_seeds_claimed"
CRAFT = "wood_chests_crafted"
PLACE = "wood_chests_placed"
TRANSFER = "chest_round_trips"
NEXT_DAY = "spring_2_reached"
NATIVE_WOOD_DROP = "native_wood_drop"
_MAX_WOOD_PICKUP_MISSES = 3


def _distance(left: Data, right: Data) -> int:
    return abs(left["x"] - right["x"]) + abs(left["y"] - right["y"])


def _parsnip(tile: Data) -> bool:
    crop = tile.get("crop") or {}
    return crop.get("crop_id") in {"472", SEED} and crop.get("dead") is not True


def _tillable(tile: Data) -> bool:
    return (tile.get("tillable") is True and tile.get("has_hoe_dirt") is False
            and tile.get("walkable") is True and tile.get("kind") != "obstacle" and not tile.get("obstacle"))


async def _find_tile(read: ReadTool, targets: list[Data], condition) -> Data | None:
    # observe accepts up to sixteen explicit coordinates per frame.
    for i in range(0, len(targets), 16):
        batch = targets[i:i + 16]
        sample = (await read("observe", {"targets": batch}))["observation"]
        scoped = {ref(tile): tile for tile in sample["tiles"] if tile.get("same_frame") is True}
        for target in batch:
            tile = scoped.get(ref(target), {})
            if condition(tile):
                return tile
    return None


async def _farm_ground(read: ReadTool, state: Data, blocked: set, standard: bool) -> Data | None:
    candidates = []
    cursor = None
    for _ in range(32):
        args = {"page_size": 256, **({"cursor": cursor} if cursor else {})}
        page = await read("farm_snapshot", args)
        candidates.extend(ref(tile).to_dict() for tile in page["tiles"]
                          if tile.get("map_id") == state["map_id"] and tile.get("tillable") is True
                          and (not standard or ref(tile) in FIELDS)
                          and ("farm_till", ref(tile)) not in blocked)
        cursor = page.get("next_cursor")
        if not cursor:
            break
    candidates.sort(key=lambda tile: _distance(tile, state["player"]))
    return await _find_tile(read, candidates, _tillable)


async def _water_source(read: ReadTool, state: Data, blocked: set) -> Data | None:
    origin = state["player"]
    stride = 3
    reach = 54
    x0, y0 = (origin[key] // stride * stride for key in ("x", "y"))
    probes = (TileRef(state["map_id"], x, y)
              for y in range(max(0, y0 - reach), y0 + reach + 1, stride)
              for x in range(max(0, x0 - reach), x0 + reach + 1, stride))
    targets = sorted((probe.to_dict() for probe in probes if ("farm_fill", probe) not in blocked),
                     key=lambda tile: _distance(tile, origin))
    return await _find_tile(read, targets, lambda tile: tile.get("water_source") is True)


def _travel(state: Data, map_id: str, goal: str | None) -> PlannedAction:
    destination = next((row["destination"] for row in state.get("exits") or ()
                        if row.get("available") is True and row["destination"]["map_id"] == map_id), None)
    if destination is None:
        raise SeasonPaused(f"missing_exit_to_{map_id}")
    return PlannedAction(goal, "travel_to", {"target": destination})


def _menu_action(menu: Data, goal: str | None) -> PlannedAction:
    proceed = next((row for row in menu.get("options", []) if row.get("id") == "continue"
                    and row.get("available") is True), None)
    if menu.get("kind") == "dialogue" and proceed:
        return PlannedAction(goal, "menu_choose", {"menu_id": menu["id"], "option_id": proceed["id"]})
    if menu.get("kind") in {"dialogue", "container"} and menu.get("closable") is True:
        return PlannedAction(goal, "menu_close", {"menu_id": menu["id"]})
    raise SeasonPaused("menu_not_ready" if menu.get("kind") == "dialogue" else "unexpected_menu")


async def decide_m1(state: Data, plan: SeasonPlan, records: list[Data],
                    read: ReadTool) -> PlannedAction | None:
    today = day_index(state["game_date"])
    first = day_index("Spring 1, Year 1")
    start = day_index(plan.start_date) if plan.start_date else first
    end = day_index(plan.end_date) if plan.end_date else first + 1
    if not first <= today <= first + 1 or not start <= today <= end:
        raise SeasonPaused("outside_m1_dates")
    goals = {}
    for goal in sorted(plan.goals, key=lambda row: (
        day_index(row.deadline) if row.deadline else end, row.priority,
    )):
        if goal.unsupported_metrics:
            continue
        for check in goal.success:
            metric = check.metric
            if metric in M1_METRICS and (not goal.deadline or day_index(goal.deadline) >= today):
                if metric in {PLANT, WATER, NEXT_WATER} and (
                    type(check.value) is not int or not 1 <= check.value <= 15 or check.operator == "lte"
                ):
                    raise SeasonPaused("unsupported_parsnip_target")
                goals.setdefault(metric, (goal.id, check.value))
    if not goals and today == first:
        raise SeasonPaused("no_supported_m1_goal")
    verified = [row for row in records if row["status"] in COMPLETED_ACTION_STATUSES]
    evidence = {metric: value for row in verified for metric, value in row["evidence"].get("metrics", {}).items()}
    blocked = {(row["evidence"]["tool"], ref(row["evidence"]["target"]))
               for row in records if row["status"] == "blocked" and row["game_date"] == state["game_date"]}
    items = state["inventory"]["items"]
    menu = state.get("menu_state") or {}
    player = state["player"]
    first_day = today == first

    def goal_id(metric: str) -> str | None:
        return goals.get(metric, (None, None))[0]

    if state.get("menu") == "ShippingMenu":
        shipping = await read("farm_details", {"section": "shipping"})
        if not shipping["data"].get("settlement_ready") or not shipping.get("menu_id"):
            raise SeasonPaused("settlement_not_ready")
        slept = any(row["game_date"] == state["game_date"] and row["evidence"].get("tool") == "farm_sleep"
                    for row in verified)
        return PlannedAction(goal_id(NEXT_DAY), "farm_settle", {"day": shipping["day"], "menu_id": shipping["menu_id"]},
                             NEXT_DAY if slept else None)

    need_gift = first_day and (GIFT in goals or PLANT in goals or WATER in goals)
    need_chest = first_day and bool({CRAFT, PLACE, TRANSFER} & goals.keys())
    need_plant = first_day and bool({PLANT, WATER} & goals.keys())
    planted = any(row["evidence"].get("tool") == "farm_plant" for row in verified)
    water_metric = WATER if first_day else NEXT_WATER
    need_water = WATER in goals if first_day else NEXT_WATER in goals or PLANT in goals or planted
    next_water_count = goals.get(NEXT_WATER, (None, None))[1]
    if state["map_id"] == "FarmHouse":
        if menu:
            return _menu_action(menu, goal_id(GIFT))
        if need_gift and GIFT not in evidence:
            gift = next((row for row in state.get("interactions") or () if row.get("kind") == "starter_gift"), None)
            if gift and gift.get("available") is True:
                return PlannedAction(goal_id(GIFT) or goal_id(PLANT), "interact",
                                     {"object_id": gift["id"], "target": gift["target"]}, GIFT)
            if GIFT in goals or not quantity(items, SEED):
                raise SeasonPaused("starter_gift_not_observed")

    work_on_farm = (need_plant or need_chest or need_water)
    if work_on_farm and state["map_id"] != "Farm":
        already_done = first_day and any(
            row["game_date"] == state["game_date"] and row["evidence"].get("tool") == "travel_to"
            and row["evidence"]["after"]["map_id"] == "FarmHouse" for row in verified
        )
        if not already_done:
            return _travel(state, "Farm", goal_id(PLANT) or goal_id(WATER) or goal_id(CRAFT))
    if need_chest and CRAFT not in evidence and state["map_id"] == "Farm":
        state = await _wait_for_native_wood(state, records, read)
        items, menu, player = state["inventory"]["items"], state.get("menu_state") or {}, state["player"]
    tiles = sorted((tile for tile in state["tiles"] if tile.get("in_bounds") is True and tile.get("same_frame") is True),
                   key=lambda tile: (_distance(tile, player), tile["y"], tile["x"]))
    standard = STANDARD_LAYOUT in plan.constraints
    field_tiles = [tile for tile in tiles if ref(tile) in FIELDS] if standard else tiles
    crops = [tile for tile in field_tiles if _parsnip(tile)]
    dry_crops = [tile for tile in crops if tile.get("watered") is False]
    if not first_day:
        planted_targets = {ref(target) for target in crop_targets(records, planted_only=True)}
        crops = [tile for tile in crops if ref(tile) in planted_targets]
        wet_targets = {ref(tile) for tile in crops if tile.get("watered") is True}
        wet_required = next_water_count if next_water_count is not None else len(planted_targets)
        watered_targets = spring2_watered_targets(records) if next_water_count is not None else set()
        needs_actions = next_water_count is not None and len(watered_targets) < next_water_count
        dry_crops = [tile for tile in crops if tile.get("watered") is False
                     and (ref(tile) not in watered_targets if needs_actions else len(wet_targets) < wet_required)]

    def tile_action(metric: str, tool: str, tile: Data, **args: Any) -> PlannedAction:
        return PlannedAction(goal_id(metric), tool, {"target": ref(tile).to_dict(), **args},
                             metric if tool in {"farm_plant", "farm_water", "chest_place"} else None)

    if state["map_id"] == "Farm":
        if menu and not (need_chest and menu.get("kind") == "container"):
            return _menu_action(menu, goal_id(PLACE))
        if dry_crops and (need_water or need_plant) and not menu:
            if player.get("watering_can_water") == 0:
                source = next((tile for tile in tiles if tile.get("water_source") is True
                               and ("farm_fill", ref(tile)) not in blocked), None)
                if source is None:
                    source = await _water_source(read, state, blocked)
                if source is None:
                    raise SeasonPaused("water_source_not_observed")
                return tile_action(water_metric, "farm_fill", source)
            return tile_action(water_metric, "farm_water", dry_crops[0])
        if need_plant and not menu:
            count = max(goals.get(PLANT, (None, 0))[1], goals.get(WATER, (None, 0))[1])
            empty = [tile for tile in field_tiles if not tile.get("crop") and tile.get("has_hoe_dirt") is True]
            if len(crops) + len(empty) < count:
                ground = next((tile for tile in field_tiles if _tillable(tile)
                               and ("farm_till", ref(tile)) not in blocked), None)
                if ground is None:
                    ground = await _farm_ground(read, state, blocked, standard)
                if ground:
                    return tile_action(PLANT, "farm_till", ground)
                return _explore(state, records, tiles, goal_id(PLANT))
            if len(crops) < count:
                if not quantity(items, SEED):
                    raise SeasonPaused("parsnip_seeds_unavailable")
                return tile_action(PLANT, "farm_plant", empty[0], seed_id=SEED)
        if need_chest:
            if standard and CRAFT in evidence and PLACE not in evidence and (PLACE in goals or TRANSFER in goals):
                slots = [target.to_dict() for target in CHEST_SLOTS
                         if target != ref(player) and ("chest_place", target) not in blocked]
                site = await _find_tile(read, slots, lambda tile: (
                    tile.get("in_bounds") is True and tile.get("walkable") is True
                    and tile.get("has_hoe_dirt") is False and not tile.get("obstacle")
                    and not tile.get("crop") and not tile.get("water_source")
                ))
                if site is None:
                    raise SeasonPaused("standard_chest_slots_unavailable")
                tiles = [site]
            action = _chest_action(state, records, tiles, blocked, evidence, goals)
            if action is not None:
                return action

    if not first_day:
        if need_water and (not planted_targets or len(wet_targets) < wet_required):
            raise SeasonPaused("parsnip_tiles_not_observed")
        if needs_actions:
            raise SeasonPaused("spring_2_watering_not_observed")
        return None
    if end == first:
        return None
    if state["map_id"] != "FarmHouse":
        return _travel(state, "FarmHouse", goal_id(NEXT_DAY))
    shipping = await read("farm_details", {"section": "shipping"})
    bed = shipping["data"].get("bed")
    if bed is None:
        raise SeasonPaused("bed_not_observed")
    return PlannedAction(goal_id(NEXT_DAY), "farm_sleep", {"target": bed, "day": shipping["day"]}, NEXT_DAY)


async def _wait_for_native_wood(state: Data, records: list[Data], read: ReadTool) -> Data:
    arrival = next((row for row in reversed(records) if row["status"] in COMPLETED_ACTION_STATUSES), None)
    if (not arrival or arrival["game_date"] != state["game_date"]
            or not arrival.get("metadata", {}).get(NATIVE_WOOD_DROP)):
        return state
    intent = next(row for row in reversed(records)
                  if row["status"] == "intent" and row["operation_id"] == arrival["operation_id"])
    before = quantity(intent["evidence"]["before"]["inventory"]["items"], WOOD)
    for attempt in range(13):
        current = quantity(state["inventory"]["items"], WOOD)
        if before is None or current is None:
            raise SeasonPaused("wood_inventory_unknown")
        if current > before:
            return state
        if attempt == 12:
            break
        await sleep(0.25)
        observed = (await read("observe", {}))["observation"]
        SeasonLoop._guard(state, observed)
        if observed["map_id"] != state["map_id"]:
            raise SeasonPaused("map_changed")
        state = observed
    raise SeasonPaused("wood_pickup_not_observed")


def _chest_action(state: Data, records: list[Data], tiles: list[Data], blocked: set,
                  evidence: Data, goals: Data) -> PlannedAction | None:
    items = state["inventory"]["items"]
    menu = state.get("menu_state") or {}
    craft_goal = goals.get(CRAFT, goals.get(PLACE, goals.get(TRANSFER)))[0]
    place_goal = goals.get(PLACE, goals.get(TRANSFER, (craft_goal, None)))[0]
    transfer_goal = goals.get(TRANSFER, (None, None))[0]

    def action(goal: str | None, tool: str, args: Data, metric: str | None = None) -> PlannedAction:
        return PlannedAction(goal, tool, args, metric)

    if CRAFT not in evidence:
        wood = quantity(items, WOOD)
        if wood is None:
            raise SeasonPaused("wood_inventory_unknown")
        usable = any(row.get("item_id") in {"(O)92", "(O)390", "(O)771"} for row in items)
        if wood >= (51 if transfer_goal and not usable else 50):
            return action(craft_goal, "farm_craft", {"recipe": "Chest", "cooking": False}, CRAFT)
        native_drops = {row.get("metadata", {}).get(NATIVE_WOOD_DROP)
                        for row in records if row["status"] == "intent" and row["game_date"] == state["game_date"]}
        missed: dict[str, set[TileRef]] = {}
        for row in records:
            details = row["evidence"]
            if (row["status"] == WOOD_PICKUP_MISSED and row["game_date"] == state["game_date"]
                    and details["after"]["session_id"] == state["session_id"]):
                missed.setdefault(details["drop_id"], set()).add(ref(details["receipt"]["target"]))
        stalled = False
        drops = []
        for drop in state.get("pickups") or ():
            if drop.get("item_id") != WOOD:
                continue
            goal = drop.get("target")
            if goal and ("move_to", ref(goal)) not in blocked:
                attempted = missed.get(drop["id"], ())
                if ref(goal) in attempted or len(attempted) >= _MAX_WOOD_PICKUP_MISSES:
                    stalled = True
                    continue
                drops.append(drop)
        timber = [tile for tile in tiles if tile.get("obstacle") in {"twig", "tree"}
                  and ("farm_clear", ref(tile)) not in blocked]
        if not (drops or timber):
            if stalled:
                raise SeasonPaused("wood_pickup_replan_exhausted")
            return _explore(state, records, tiles, craft_goal)
        index, clearance = wood_route(state, tiles, [drop["target"] for drop in drops] or timber,
                                      blocked, timber=not drops)
        if clearance:
            kind = clearance["obstacle"]
            return action(craft_goal, "farm_clear", {"target": ref(clearance).to_dict(),
                                                     "obstacle": kind, "route_clearance": kind})
        if drops:
            drop = drops[index]
            goal = drop["target"]
            if drop.get("chunk_count", 1) > 1 or drop["id"] in native_drops:
                return PlannedAction(craft_goal, "move_to", {"target": goal},
                                     metadata={NATIVE_WOOD_DROP: drop["id"]})
            return PlannedAction(craft_goal, "move_to", {"target": goal, "pickup": {"keep": [WOOD], "carry": [
                {"item_id": WOOD, "quality": drop["quality"], "quantity": drop["quantity"]},
            ]}}, metadata={"wood_drop_id": drop["id"]})
        target = timber[index]
        return action(craft_goal, "farm_clear", {"target": ref(target).to_dict(), "obstacle": target["obstacle"]})
    if PLACE not in goals and TRANSFER not in goals:
        return None
    if PLACE not in evidence:
        slot = next((item for item in items if item.get("item_id") == CHEST), None)
        ground = next((tile for tile in tiles if tile.get("walkable") is True and not tile.get("obstacle")
                       and not tile.get("has_hoe_dirt") and ref(tile) != ref(state["player"])
                       and ("chest_place", ref(tile)) not in blocked), None)
        if slot is None:
            raise SeasonPaused("crafted_chest_not_observed")
        if ground is None:
            return _explore(state, records, tiles, place_goal)
        return action(place_goal, "chest_place", {"target": ref(ground).to_dict(), "item_id": CHEST,
                                                 "source_slot": slot["slot"], "quality": slot["quality"]}, PLACE)
    if TRANSFER not in goals:
        return None
    if TRANSFER in evidence:
        return _menu_action(menu, transfer_goal) if menu else None
    place = next(row for row in reversed(records) if row["status"] == "intent" and row["evidence"]["tool"] == "chest_place")
    target = place["evidence"]["arguments"]["target"]
    container = menu.get("container") or {}
    if not menu:
        chest = next((row for row in state.get("interactions") or () if row.get("kind") == "chest"
                      and row["target"] == target and row.get("available") is True), None)
        if not chest:
            raise SeasonPaused("placed_chest_not_observed")
        return action(transfer_goal, "interact", {"target": target, "object_id": chest["id"]})
    if container.get("target") != target:
        raise SeasonPaused("unexpected_container")
    deposit = next((row for row in reversed(records) if row["status"] == "intent"
                    and row["evidence"]["tool"] == "chest_transfer"
                    and row["evidence"]["arguments"]["direction"] == "deposit"), None)
    if deposit:
        args = deposit["evidence"]["arguments"]
        source = next((row for row in container["items"] if row["item_id"] == args["item_id"]
                       and row["quality"] == args["quality"]), None)
    else:
        source = next((row for row in items if row.get("item_id") in {WOOD, "(O)92", "(O)390", "(O)771"}
                       and row.get("quantity", 0) > 0), None)
    if source is None:
        raise SeasonPaused("chest_transfer_item_unavailable")
    return action(transfer_goal, "chest_transfer", {"target": target, "menu_id": menu["id"],
                  "source_slot": source["slot"], "item_id": source["item_id"], "quality": source["quality"],
                  "quantity": 1, "direction": "withdraw" if deposit else "deposit"}, TRANSFER if deposit else None)


def _explore(state: Data, records: list[Data], tiles: list[Data], goal_id: str | None) -> PlannedAction:
    visited = [state["player"], *(row["evidence"]["arguments"]["target"] for row in records
               if row["status"] == "intent" and row["game_date"] == state["game_date"]
               and row["evidence"]["tool"] == "move_to" and not row["evidence"]["arguments"].get("pickup"))]
    candidates = [(min(_distance(tile, previous) for previous in visited), tile) for tile in tiles
                  if tile.get("walkable") is True and not tile.get("obstacle")]
    distance, target = max(candidates, key=lambda candidate: candidate[0], default=(0, None))
    if distance == 0 or target is None:
        raise SeasonPaused("no_observed_farm_route")
    return PlannedAction(goal_id, "move_to", {"target": ref(target).to_dict()})
