"""One bounded, day-bound operation against the standard-farm layout."""

from ..contracts import ActionRequest, TileRef

_ID = {"type": "string", "minLength": 1, "maxLength": 128}
_COUNT = {"type": "integer", "minimum": 1, "maximum": 999}
_SLOT = {"type": "integer", "minimum": 0, "maximum": 255}
_QUALITY = {"type": "integer", "minimum": 0, "maximum": 4}
_SOURCE = {"quality": _QUALITY, "source_slot": _SLOT, "stack": _COUNT, "stack_id": _ID}
_STACK = {"item_id": _ID, **_SOURCE}
_AMOUNT = {**_STACK, "quantity": _COUNT}
_BUILDING = {"building_id": _ID}
_OUTPUT = {"item_id": _ID, "quality": _QUALITY}
_CHEST = {**_AMOUNT, "chest_id": _ID}

# Schema discovery and the adapter deliberately share one definition.
FARM_TASKS = {
    "depot_expand": {**_STACK, "wood_floor": {"type": "integer", "minimum": 0}},
    "depot_deposit": {**_CHEST, "merge_only": {"type": "boolean"}},
    "depot_withdraw": {**_CHEST, "reserve_empty": {"type": "integer", "minimum": 0, "maximum": 48}},
    "farm_clear": {"obstacle": {"enum": ["forage", "weed", "twig", "tree", "stone"]}},
    "farm_till": {},
    "farm_fertilize": _STACK,
    "farm_plant": {"seed_id": _ID, **_SOURCE},
    "farm_water": {},
    "farm_harvest": {},
    "farm_fill": {},
    "animal_pet": {"animal_id": _ID},
    "animal_collect": {"animal_id": _ID},
    "animal_feed": _STACK,
    "animal_door": _BUILDING,
    "hay_take": {"quantity": _COUNT},
    "ground_collect": _OUTPUT,
    "slime_water": {},
    "slime_collect": {},
    "pond_collect": {**_BUILDING, **_OUTPUT},
    "output_collect": {**_BUILDING, **_AMOUNT},
    "mill_load": {**_BUILDING, **_AMOUNT},
    "machine_load": {"machine_id": _ID, **_AMOUNT},
    "machine_collect": {"machine_id": _ID, "output_id": _ID},
    "farm_ship": {**_BUILDING, **_AMOUNT, "expected_shipped": {"type": "integer", "minimum": 0}},
    "shrine_note": {},
    "obelisk_use": {**_BUILDING, "destination": {"enum": ["Mountain", "Beach", "Desert", "IslandSouth"]}},
    "horse_mount": {"horse_id": _ID},
    "horse_dismount": {"horse_id": _ID},
}
_HELD_CHEST = {**_STACK, "chest_slot": _SLOT, "chest_stack_id": _ID, "chest_item_id": {
    "enum": ["(BC)130", "(BC)232", "(BC)BigChest", "(BC)BigStoneChest"],
}}


def farm_schema(identity, target):
    options = []
    for name, fields in [*FARM_TASKS.items(), ("depot_expand", _HELD_CHEST)]:
        properties = {"task": {"const": name}, **fields}
        options.append({"type": "object", "properties": properties, "required": list(properties),
                        "additionalProperties": False})
    required = {**identity, "target": target, "day": {"type": "integer", "minimum": 0}, "work": {"oneOf": options}}
    return {"type": "object", "properties": {**required, "receipt_only": {"type": "boolean"}},
            "required": list(required), "additionalProperties": False}


def farm_request(arguments: dict) -> ActionRequest:
    tile = arguments["target"]
    work = {key: int(value) if type(value) is float else value for key, value in sorted(arguments["work"].items())}
    return ActionRequest("farm_work", arguments["session_id"], int(arguments["control_epoch"]),
                         arguments["operation_id"], TileRef(tile["map_id"], int(tile["x"]), int(tile["y"])),
                         action_args={"day": int(arguments["day"]), **work})
