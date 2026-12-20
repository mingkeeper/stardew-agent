"""Dynamic whole-season spring intraday policy driven by profit, weather, inventory, stamina, and gold."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..contracts import TileRef
from ..season_loop import (
    COMPLETED_ACTION_STATUSES,
    Data,
    Decide,
    PlannedAction,
    ReadTool,
    SeasonPaused,
    quantity,
    ref,
)
from ..season_runner import day_replan_context
from .contracts import SeasonPlan, date_order
from .guide import guide_options_from_plan

PARSNIP_SEED = "(O)472"
BEAN_SEED = "(O)473"
CAULIFLOWER_SEED = "(O)474"
POTATO_SEED = "(O)475"
SPRING_SEEDS = (POTATO_SEED, CAULIFLOWER_SEED, PARSNIP_SEED, BEAN_SEED)
SPRING_PRODUCE = {"(O)24", "(O)188", "(O)190", "(O)192"}
EDIBLE_FORAGE = ("(O)399", "(O)20", "(O)22", "(O)16")


@dataclass(frozen=True)
class SeedEconomics:
    seed_id: str
    growth_days: int
    unit_cost: int
    expected_sell: float
    min_days_remaining: int

    @property
    def profit_per_day(self) -> float:
        return (self.expected_sell - self.unit_cost) / self.growth_days


# Vanilla 1.6 Spring crop economics ranked for dynamic profit/time selection.
SPRING_SEED_CATALOG: tuple[SeedEconomics, ...] = (
    SeedEconomics(POTATO_SEED, growth_days=6, unit_cost=50, expected_sell=100.0, min_days_remaining=6),
    SeedEconomics(CAULIFLOWER_SEED, growth_days=12, unit_cost=80, expected_sell=175.0, min_days_remaining=12),
    SeedEconomics(PARSNIP_SEED, growth_days=4, unit_cost=20, expected_sell=35.0, min_days_remaining=4),
)

_TO_SHOP_ROUTE: dict[str, str] = {
    "FarmHouse": "Farm",
    "Farm": "BusStop",
    "BusStop": "Town",
    "Town": "SeedShop",
}
_FROM_SHOP_ROUTE: dict[str, str] = {
    "SeedShop": "Town",
    "Town": "BusStop",
    "BusStop": "Farm",
}


def choose_profitable_spring_seed(
    *,
    days_remaining: int,
    wallet: int,
    reserve_gold: int,
    max_quantity: int,
) -> tuple[SeedEconomics, int] | None:
    """Pick the highest profit-per-day spring seed that can still mature before Spring 28."""
    available_gold = wallet - reserve_gold
    if available_gold <= 0 or max_quantity <= 0 or days_remaining < 4:
        return None
    candidates = [
        seed
        for seed in SPRING_SEED_CATALOG
        if days_remaining >= seed.min_days_remaining and available_gold >= seed.unit_cost
    ]
    if not candidates:
        return None
    best = max(candidates, key=lambda seed: (seed.profit_per_day, -seed.growth_days))
    qty = min(max_quantity, available_gold // best.unit_cost)
    return (best, qty) if qty > 0 else None


def _distance(left: Data, right: Data) -> int:
    return abs(left["x"] - right["x"]) + abs(left["y"] - right["y"])


def _tillable(tile: Data) -> bool:
    return (
        tile.get("tillable") is True
        and tile.get("has_hoe_dirt") is False
        and tile.get("walkable") is True
        and tile.get("kind") != "obstacle"
        and not tile.get("obstacle")
    )


async def _find_tile(read: ReadTool, targets: list[Data], predicate) -> Data | None:
    for idx in range(0, len(targets), 16):
        batch = targets[idx : idx + 16]
        sample = (await read("observe", {"targets": batch}))["observation"]
        scoped = {ref(tile): tile for tile in sample["tiles"] if tile.get("same_frame") is True}
        for target in batch:
            tile = scoped.get(ref(target), {})
            if predicate(tile):
                return tile
    return None


async def _scan_farm(
    read: ReadTool, state: Data, blocked: set[tuple[str, TileRef]],
) -> tuple[list[Data], list[Data], list[Data]]:
    mature: list[Data] = []
    dry: list[Data] = []
    tillable: list[Data] = []
    cursor = None
    for _ in range(32):
        args = {"page_size": 256, **({"cursor": cursor} if cursor else {})}
        page = await read("farm_snapshot", args)
        for tile in page["tiles"]:
            if tile.get("map_id") != "Farm":
                continue
            target = ref(tile).to_dict()
            if tile.get("mature") is True:
                mature.append(target)
            elif tile.get("needs_water") is True:
                dry.append(target)
            elif tile.get("tillable") is True and ("farm_till", ref(tile)) not in blocked:
                tillable.append(target)
        cursor = page.get("next_cursor")
        if not cursor:
            break
    origin = state["player"]
    mature.sort(key=lambda tile: _distance(tile, origin))
    dry.sort(key=lambda tile: _distance(tile, origin))
    tillable.sort(key=lambda tile: _distance(tile, origin))
    return mature, dry, tillable


async def _find_water_source(read: ReadTool, state: Data, blocked: set[tuple[str, TileRef]]) -> Data | None:
    origin = state["player"]
    probes = [
        TileRef("Farm", x, y).to_dict()
        for y in range(0, 65, 2)
        for x in range(0, 80, 2)
        if ("farm_fill", TileRef("Farm", x, y)) not in blocked
    ]
    probes.sort(key=lambda tile: _distance(tile, origin))
    return await _find_tile(read, probes, lambda tile: tile.get("water_source") is True)


def _exit_to(state: Data, destination: str) -> Data | None:
    return next(
        (
            row["destination"]
            for row in state.get("exits") or ()
            if row.get("available") is True and row["destination"]["map_id"] == destination
        ),
        None,
    )


def _seed_in_bag(state: Data, days_remaining: int) -> str | None:
    items = state["inventory"]["items"]
    # Prefer fastest-maturing seed that can finish before Spring 28; on Spring 1 plant starter parsnips first.
    growth = {PARSNIP_SEED: 4, POTATO_SEED: 6, BEAN_SEED: 10, CAULIFLOWER_SEED: 12}
    for seed_id in (PARSNIP_SEED, POTATO_SEED, CAULIFLOWER_SEED, BEAN_SEED):
        if days_remaining >= growth[seed_id] and (quantity(items, seed_id) or 0) > 0:
            return seed_id
    return None


def _shopped_today(date: str, records: list[Data]) -> bool:
    return any(
        row["game_date"] == date
        and row["status"] in COMPLETED_ACTION_STATUSES
        and row["evidence"].get("tool") == "shop_buy"
        for row in records
    )


def _shop_visit_aborted_today(date: str, records: list[Data]) -> bool:
    return any(
        row["game_date"] == date
        and row["status"] in COMPLETED_ACTION_STATUSES
        and (row.get("metadata") or {}).get("intraday_shop_done") is True
        for row in records
    )


def make_spring_intraday_decider(
    *,
    reserve_gold: int | None = None,
    allow_shipping: bool | None = None,
    allow_shopping: bool | None = None,
    retain_one_each: bool | None = None,
    max_active_plots: int = 24,
) -> Decide:
    """Create a dynamic spring intraday policy that replans on profit, weather, inventory, stamina, and gold.

    Never emits farm_sleep, farm_settle, or exit_to_title; returning None hands bedtime
    and cross-day transitions to season_runner.make_season_decider.
    """

    async def decide_day(state: Data, plan: SeasonPlan, records: list[Data], read: ReadTool) -> PlannedAction | None:
        opts = guide_options_from_plan(plan)
        eff_reserve = int(opts["reserve_gold"]) if reserve_gold is None else reserve_gold
        eff_ship = bool(opts["allow_shipping"]) if allow_shipping is None else allow_shipping
        eff_shop = bool(opts["allow_shopping"]) if allow_shopping is None else allow_shopping
        eff_retain = bool(opts["retain_one_each"]) if retain_one_each is None else retain_one_each

        date = state["game_date"]
        year, season_idx, day_num = date_order(date)
        if (year, season_idx) != (1, 0):
            raise SeasonPaused("outside_first_spring")

        ctx = day_replan_context(state, plan, records)
        days_remaining = ctx["days_remaining_in_season"]
        clock = ctx["game_time"]
        energy = ctx["energy"]
        wallet = ctx["wallet"] if ctx["wallet"] is not None else 0
        raining = ctx["is_raining"] is True
        festival_day = ctx["is_festival_day"]

        # 1) Handle active cutscene dialogue (e.g. Spring 5 morning event) safely without festival activity.
        event_state = (state.get("social") or {}).get("event_state") or {}
        if event_state.get("active") is True:
            page_id = event_state.get("page_id")
            options = event_state.get("options") or []
            # Prefer "continue"; if a yes/no prompt appears (like pet adoption that opens NamingMenu),
            # choose the second option (decline) so autonomous execution is never blocked by text input.
            chosen = next((opt for opt in options if opt.get("id") == "continue" and opt.get("available") is True), None)
            if chosen is None and len(options) >= 2 and options[1].get("available") is True:
                chosen = options[1]
            if chosen is None:
                chosen = next((opt for opt in options if opt.get("available") is True), None)
            if page_id and chosen is not None:
                return PlannedAction(None, "event_choose", {"page_id": page_id, "choice_id": chosen["id"]})
            raise SeasonPaused("menu_not_ready")

        # 2) Handle open menus (dialogue / shop).
        menu = state.get("menu_state") or {}
        if menu:
            if menu.get("kind") == "shop" and state["map_id"] == "SeedShop":
                if not _shopped_today(date, records) and not _shop_visit_aborted_today(date, records):
                    shop = menu.get("shop") or {}
                    entries = shop.get("entries") or []
                    choice = choose_profitable_spring_seed(
                        days_remaining=days_remaining,
                        wallet=wallet,
                        reserve_gold=eff_reserve,
                        max_quantity=min(max_active_plots, 15),
                    )
                    if choice is not None:
                        seed_econ, qty = choice
                        offer = next(
                            (row for row in entries if row.get("item_id") == seed_econ.seed_id and not row.get("trade_item")),
                            None,
                        )
                        if offer is not None and type(offer.get("price")) is int and offer["price"] > 0:
                            affordable = max(0, (wallet - eff_reserve) // offer["price"])
                            buy_qty = min(qty, affordable)
                            if buy_qty > 0:
                                return PlannedAction(
                                    None,
                                    "shop_buy",
                                    {
                                        "menu_id": menu["id"],
                                        "offer_id": offer["id"],
                                        "quantity": buy_qty,
                                        "expected_unit_price": offer["price"],
                                    },
                                    metadata={
                                        "replan": {
                                            "reason": "buy_profitable_spring_seeds",
                                            "seed_id": seed_econ.seed_id,
                                            "quantity": buy_qty,
                                            "days_remaining": days_remaining,
                                        }
                                    },
                                )
                if menu.get("closable") is True:
                    return PlannedAction(
                        None,
                        "menu_close",
                        {"menu_id": menu["id"]},
                        metadata={"intraday_shop_done": True},
                    )
                raise SeasonPaused("menu_not_ready")

            proceed = next(
                (opt for opt in menu.get("options", []) if opt.get("id") == "continue" and opt.get("available") is True),
                None,
            )
            if menu.get("kind") == "dialogue" and proceed:
                return PlannedAction(None, "menu_choose", {"menu_id": menu["id"], "option_id": proceed["id"]})
            if menu.get("closable") is True:
                return PlannedAction(None, "menu_close", {"menu_id": menu["id"]})
            if menu.get("kind") == "dialogue":
                raise SeasonPaused("menu_not_ready")
            raise SeasonPaused(f"intraday_unhandled_menu:{state.get('menu')}")

        # 3) Day 1 starter gift inside FarmHouse.
        if day_num == 1 and state["map_id"] == "FarmHouse":
            gift = next(
                (
                    row
                    for row in state.get("interactions") or ()
                    if row.get("kind") == "starter_gift" and row.get("available") is True
                ),
                None,
            )
            if gift is not None:
                return PlannedAction("claim_starter_gift", "interact", {"object_id": gift["id"], "target": gift["target"]})

        # 4) Return to Farm if currently on a town/shop trip that is finished (or late/low stamina).
        shop_done = _shopped_today(date, records) or _shop_visit_aborted_today(date, records)
        if state["map_id"] in _FROM_SHOP_ROUTE:
            if shop_done or (clock is not None and clock >= 1700) or festival_day:
                dest = _exit_to(state, _FROM_SHOP_ROUTE[state["map_id"]])
                if dest is not None:
                    return PlannedAction(None, "travel_to", {"target": dest})
                return None
            if state["map_id"] == "SeedShop":
                counter = next(
                    (row for row in state.get("interactions") or () if row.get("kind") == "counter" and row.get("available") is True),
                    None,
                )
                if counter is not None:
                    return PlannedAction(None, "interact", {"target": counter["target"], "object_id": counter["id"]})
                dest = _exit_to(state, "Town")
                if dest is not None:
                    return PlannedAction(None, "travel_to", {"target": dest}, metadata={"intraday_shop_done": True})
                return None
            next_map = _TO_SHOP_ROUTE.get(state["map_id"])
            if next_map:
                dest = _exit_to(state, next_map)
                if dest is not None:
                    return PlannedAction(None, "travel_to", {"target": dest})
                back = _exit_to(state, _FROM_SHOP_ROUTE[state["map_id"]])
                if back is not None:
                    return PlannedAction(None, "travel_to", {"target": back}, metadata={"intraday_shop_done": True})
            return None

        # 5) Leave FarmHouse once per day to inspect/work the farm.
        if state["map_id"] == "FarmHouse":
            visited_farm = any(
                row["status"] in COMPLETED_ACTION_STATUSES
                and row["game_date"] == date
                and row["evidence"].get("tool") == "travel_to"
                and (row["evidence"].get("after") or {}).get("map_id") == "Farm"
                for row in records
            )
            if not visited_farm:
                dest = _exit_to(state, "Farm")
                if dest is None:
                    raise SeasonPaused("missing_exit_to_Farm")
                return PlannedAction(None, "travel_to", {"target": dest})
            return None

        if state["map_id"] != "Farm":
            return None

        # 6) Time and stamina replanning guards.
        if clock is not None and clock >= 2130:
            return None
        if isinstance(energy, (int, float)) and energy <= 28:
            # Replan: eat an available edible forage item if below stamina reserve and still early.
            for food_id in EDIBLE_FORAGE:
                stacks = [row for row in state["inventory"]["items"] if row.get("item_id") == food_id and (row.get("quantity") or 0) > 0]
                total = sum(row["quantity"] for row in stacks)
                if total > (1 if eff_retain else 0):
                    stack = stacks[0]
                    return PlannedAction(
                        None,
                        "inventory_use",
                        {"item_id": food_id, "quality": stack.get("quality", 0), "source_slot": stack["slot"], "quantity": 1},
                        metadata={"replan": {"reason": "eat_for_stamina", "energy": energy}},
                    )
        if isinstance(energy, (int, float)) and energy <= 12:
            return None

        blocked = {
            (row["evidence"]["tool"], ref(row["evidence"]["target"]))
            for row in records
            if row["status"] == "blocked" and row["game_date"] == date
        }

        mature_tiles, dry_tiles, tillable_tiles = await _scan_farm(read, state, blocked)

        # 7) Harvest mature crops first (frees plots + earns cash).
        if mature_tiles:
            return PlannedAction(None, "farm_harvest", {"target": mature_tiles[0]})

        # 8) Plant any valid spring seeds already in inventory (then water if sunny).
        seed_to_plant = _seed_in_bag(state, days_remaining)
        if seed_to_plant is not None:
            nearby_tiles = [t for t in state["tiles"] if t.get("in_bounds") is True and t.get("same_frame") is True]
            empty_tilled = [t for t in nearby_tiles if t.get("has_hoe_dirt") is True and not t.get("crop")]
            if empty_tilled:
                return PlannedAction(
                    None,
                    "farm_plant",
                    {"target": ref(empty_tilled[0]).to_dict(), "seed_id": seed_to_plant},
                )
            if tillable_tiles:
                ground = await _find_tile(read, tillable_tiles, _tillable)
                if ground is not None:
                    return PlannedAction(None, "farm_till", {"target": ref(ground).to_dict()})

        # 9) Water dry growing crops unless raining (weather replanning!).
        if dry_tiles and not raining:
            if state["player"].get("watering_can_water") == 0:
                source = await _find_water_source(read, state, blocked)
                if source is None:
                    raise SeasonPaused("water_source_not_observed")
                return PlannedAction(None, "farm_fill", {"target": ref(source).to_dict()})
            return PlannedAction(None, "farm_water", {"target": dry_tiles[0]})

        # 10) Ship surplus produce for overnight cash flow (respecting retain_one_each).
        if eff_ship:
            for produce_id in sorted(SPRING_PRODUCE):
                stacks = [
                    row
                    for row in state["inventory"]["items"]
                    if row.get("item_id") == produce_id and (row.get("quantity") or 0) > 0
                ]
                total = sum(row["quantity"] for row in stacks)
                keep = 1 if eff_retain else 0
                if total > keep:
                    stack = stacks[0]
                    ship_qty = min(stack["quantity"], total - keep)
                    details = await read("farm_details", {"section": "shipping"})
                    bin_target = details["data"]["shipping_bin"]
                    already = sum(
                        row["quantity"]
                        for row in details["data"].get("items", ())
                        if row.get("item_id") == produce_id and row.get("quality") == stack["quality"]
                    )
                    return PlannedAction(
                        None,
                        "farm_ship",
                        {
                            "target": bin_target,
                            "day": details["day"],
                            "expected_shipped": already,
                            "item_id": produce_id,
                            "quality": stack["quality"],
                            "source_slot": stack["slot"],
                            "quantity": ship_qty,
                        },
                        metadata={
                            "replan": {
                                "reason": "spring28_closeout_ship" if day_num == 28 else "ship_surplus_produce",
                                "item_id": produce_id,
                                "quantity": ship_qty,
                            }
                        },
                    )

        # 11) Dynamic seed reinvestment at Pierre's on open non-Wednesday, non-festival days!
        is_wednesday = (day_num % 7) == 3
        free_slots = ctx["inventory_free_slots"]
        if (
            eff_shop
            and day_num >= 2
            and not festival_day
            and not is_wednesday
            and not shop_done
            and clock is not None
            and 900 <= clock <= 1530
            and (free_slots is None or free_slots >= 1)
            and len(dry_tiles) < max_active_plots
        ):
            choice = choose_profitable_spring_seed(
                days_remaining=days_remaining,
                wallet=wallet,
                reserve_gold=eff_reserve,
                max_quantity=min(max_active_plots - len(dry_tiles), 15),
            )
            if choice is not None:
                dest = _exit_to(state, "BusStop")
                if dest is not None:
                    return PlannedAction(
                        None,
                        "travel_to",
                        {"target": dest},
                        metadata={
                            "replan": {
                                "reason": "depart_for_seed_reinvestment",
                                "seed_id": choice[0].seed_id,
                                "planned_qty": choice[1],
                            }
                        },
                    )

        return None

    return decide_day
