"""Public schemas for P5 actions. Slot expectations bind writes to observed items."""

_SLOT = {"type": "integer", "minimum": 0, "maximum": 255}
_ID = {"type": "string", "minLength": 1, "maxLength": 128}
_QUANTITY = {"type": "integer", "minimum": 1, "maximum": 999}
_PRICE = {"type": "integer", "minimum": 0, "maximum": 2147483647}
_ITEM = {"source_slot": _SLOT, "item_id": _ID, "quality": {"type": "integer", "minimum": 0}}

ECONOMY_FIELDS = {
    "inventory_move": {**_ITEM, "destination_slot": _SLOT, "quantity": _QUANTITY},
    "inventory_equip": {**_ITEM, "equipment_slot": {"enum": ["hat", "boots", "left_ring", "right_ring", "shirt", "pants"]}},
    "inventory_use": _ITEM,
    "chest_transfer": {**_ITEM, "quantity": _QUANTITY, "direction": {"enum": ["deposit", "withdraw"]}},
    "shop_buy": {"offer_id": _ID, "quantity": _QUANTITY, "expected_unit_price": _PRICE},
    "shop_sell": {**_ITEM, "quantity": _QUANTITY, "expected_unit_price": _PRICE},
}

ECONOMY_OPTIONAL_FIELDS = {"chest_transfer": {"reserve_empty": {"type": "integer", "minimum": 0, "maximum": 48}}}
