"""P6 input schemas and bounded batches over existing operation receipts."""

_ITEM = {"type": "string", "minLength": 1, "maxLength": 128}
_SLOT = {"type": "integer", "minimum": 0, "maximum": 255}
_QUALITY = {"type": "integer", "minimum": 0, "maximum": 4}
_QUANTITY = {"type": "integer", "minimum": 1, "maximum": 999}
_DAY = {"type": "integer", "minimum": 0}
_STACK = {"source_slot": _SLOT, "item_id": _ITEM, "quality": _QUALITY}

HOMESTEAD_FIELDS = {
    "farm_clear": {"obstacle": {"enum": ["forage", "weed", "twig", "tree", "stone"]}},
    "farm_scythe": {},
    "farm_fill": {},
    "farm_fertilize": _STACK,
    "farm_harvest": {},
    "machine_load": {**_STACK, "machine_id": _ITEM},
    "machine_collect": {"machine_id": _ITEM},
    "farm_ship": {**_STACK, "quantity": _QUANTITY, "day": _DAY, "expected_shipped": _DAY},
    "farm_craft": {"recipe": _ITEM, "cooking": {"type": "boolean"}},
    "chest_place": {**_STACK, "item_id": {"enum": ["(BC)130"]}},
    "animal_pet": {"animal_id": _ITEM, "day": _DAY},
    "animal_feed": {"day": _DAY, **_STACK},
    "animal_collect": {"animal_id": _ITEM, "day": _DAY},
    "farm_sleep": {"day": _DAY},
    "farm_settle": {"day": _DAY},
    "farm_build_order": {"blueprint_id": _ITEM},
    "tool_upgrade_order": {"offer_id": _ITEM, "expected_unit_price": {"type": "integer", "minimum": 0}},
    "tool_upgrade_collect": {"item_id": _ITEM},
}

HOMESTEAD_OPTIONAL_FIELDS = {"farm_clear": {"route_clearance": {"enum": ["weed", "stone"]}}}

BATCH_ACTIONS = ("farm_till", "farm_water", "farm_harvest")


TARGETLESS_COMMANDS = ("farm_craft", "farm_settle", "tool_upgrade_order", "tool_upgrade_collect")
MENU_COMMANDS = ("farm_settle", "farm_build_order", "tool_upgrade_order")
