"""Read-only Spring 28 / Summer 1 cash, retention and seed reserve evidence."""

from collections.abc import Sequence

from .contracts import Inventory, TileRef
from .host_economy import _chest_inventory, _inventory, _mapping, _newer, _number, _rows, _same_context
from .season_loop import Data, ReadTool, SeasonPaused

_DAYS = {"Spring 28, Year 1": 27, "Summer 1, Year 1": 28}


def _target(raw: object) -> TileRef | None:
    row = _mapping(raw)
    map_id = row.get("map_id")
    x, y = _number(row.get("x")), _number(row.get("y"))
    if not isinstance(map_id, str) or not map_id or x is None or y is None:
        return None
    return TileRef(map_id, x, y)


def _items(inventory: Inventory | None, *, slots: bool = True) -> list[Data] | None:
    if inventory is None:
        return None
    return [{"item_id": item.item_id, "quality": item.quality, "quantity": item.quantity,
             **({"slot": item.slot} if slots else {})} for item in inventory.items]


def _shipping(before: Data, state: Data, details: Data) -> Data:
    data = _mapping(details.get("data"))
    wallet = _number(state.get("wallet"))
    menu_id = _mapping(state.get("menu_state")).get("id")
    pending = data.get("pending_settlement")
    if (details.get("ok") is not True or details.get("section") != "shipping"
            or _number(details.get("day")) != _DAYS[state["game_date"]]
            or details.get("map_id") != state.get("map_id") or before.get("map_id") != state.get("map_id")
            or wallet is None or _number(data.get("wallet")) != wallet or _number(before.get("wallet")) != wallet
            or details.get("menu_id") != menu_id or _mapping(before.get("menu_state")).get("id") != menu_id
            or before.get("menu") != state.get("menu") or type(pending) is not bool
            or pending != (state.get("menu") == "ShippingMenu")):
        return {"pending_settlement": None, "menu_total": None, "items": None}
    return {
        "pending_settlement": pending,
        "menu_total": _number(data.get("shipping_income")) if pending else None,
        "items": _items(_inventory({"items": data.get("items")}), slots=False),
    }


def _inventory_observation(
    state: Data, known_chests: Sequence[TileRef],
) -> tuple[Inventory | None, TileRef | None, Inventory | None, list[TileRef]]:
    backpack = _inventory(state.get("inventory"))
    menu = _mapping(state.get("menu_state"))
    opened = _target(_mapping(menu.get("container")).get("target")) if menu.get("kind") == "container" else None
    chest_stock = None
    if opened is not None and opened.map_id == state.get("map_id"):
        chest_stock = _inventory(_chest_inventory(state, opened))
    chests = set(known_chests)
    if opened is not None:
        chests.add(opened)
    rows = _rows(state.get("interactions")) or ()
    storage = _rows(_mapping(state.get("storage")).get("chests")) or ()
    for row in [*(row for row in rows if row.get("kind") == "chest"), *storage]:
        if (target := _target(row.get("target"))) is not None:
            chests.add(target)
    return backpack, opened, chest_stock, sorted(chests, key=lambda tile: (tile.map_id, tile.x, tile.y))


async def read_spring_closeout(
    read: ReadTool, *, retain_item_ids: Sequence[str] = (), known_chests: Sequence[TileRef] = (),
    reserve_gold: int | None = None,
) -> Data:
    """Read one closeout report from the current farmer and date.

    Supply the item IDs whose retention matters and any known chest locations.
    Only a chest open in the final observation can contribute its contents.
    Other storage remains unknown. reserve_gold is the explicit summer seed
    reserve supplied by the caller.
    The shipping menu total can already be reflected in the observed wallet.
    A Summer 1 report verifies the current observation, with save reload and
    season acceptance outside the scope of this read.
    """
    if (reserve_gold is not None and _number(reserve_gold) is None
            or any(not isinstance(item, str) or not item.strip() for item in retain_item_ids)):
        raise ValueError("春末盘点需要有效物品 ID 与非负留款")

    async def observe() -> Data:
        return dict(_mapping((await read("observe", {})).get("observation")))

    before = await observe()
    if not _same_context(before, before) or _number(before.get("seq")) is None:
        raise SeasonPaused("spring_closeout_observation_unverified")
    if before["game_date"] not in _DAYS:
        raise SeasonPaused("outside_spring_closeout_dates")
    try:
        details = await read("farm_details", {"section": "shipping"})
    except SeasonPaused:
        details = {}
    state = await observe()
    if not _newer(before, state):
        raise SeasonPaused("spring_closeout_context_changed")

    wallet = _number(state.get("wallet"))
    backpack, opened, chest_stock, chests = _inventory_observation(state, known_chests)

    retention = {}
    for item in retain_item_ids:
        bag_count = backpack.quantity_of(item) if backpack is not None else None
        chest_count = chest_stock.quantity_of(item) if chest_stock is not None else None
        retained = any(count is not None and count > 0 for count in (bag_count, chest_count))
        retention[item] = {"backpack_quantity": bag_count, "observed_chest_quantity": chest_count,
                           "verified": True if retained else None}

    shortfall = max(0, reserve_gold - wallet) if wallet is not None and reserve_gold is not None else None
    reserve_status = ("amount_unspecified" if reserve_gold is None else "wallet_unknown" if shortfall is None
                      else "shortfall" if shortfall else "covered")
    return {
        "save_id": state["save_key"], "farmer_id": state["player"]["farmer_id"], "game_date": state["game_date"],
        "session_id": state["session_id"], "seq": state["seq"], "control_epoch": state["control_epoch"],
        "wallet": wallet, "shipping": _shipping(before, state, details),
        "inventory": {
            "backpack": _items(backpack),
            "chests": [{"target": chest.to_dict(), "items": _items(chest_stock) if chest == opened else None}
                       for chest in chests],
        },
        "keep_one": retention,
        "reserve": {"amount": reserve_gold, "shortfall": shortfall, "status": reserve_status},
        "season_completion": "not_evaluated",
    }
