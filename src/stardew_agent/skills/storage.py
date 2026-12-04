"""Storage policy and MCP orchestration over the native chest menu."""

from collections import Counter

STORAGE_CATEGORIES = ("fish", "ore", "materials", "seeds", "bait", "food", "crops", "forage", "artisan", "animal")
_ID = {"type": "string", "minLength": 1, "maxLength": 128}
_INT = {"type": "integer", "minimum": 0, "maximum": 999}
_CATEGORY = {"enum": list(STORAGE_CATEGORIES)}
_AREA_FIELDS = {"map_id": _ID, **{name: _INT for name in ("x1", "y1", "x2", "y2")}}
_AREA = {"type": "object", "properties": _AREA_FIELDS, "required": list(_AREA_FIELDS), "additionalProperties": False}
_ITEM_FIELDS = {"item_id": _ID, "quality": _INT, "quantity": {**_INT, "minimum": 1}}
_ITEM = {"type": "object", "properties": _ITEM_FIELDS, "required": list(_ITEM_FIELDS), "additionalProperties": False}
_KEEP = {"type": "array", "items": _ID, "maxItems": 48, "uniqueItems": True}
_PICKUP_FIELDS = {"keep": _KEEP, "carry": {"type": "array", "items": _ITEM, "maxItems": 48}}
PICKUP_OPTIONAL_FIELDS = dict.fromkeys(("move_to", "fish_once"), {"pickup": {
    "type": "object", "properties": _PICKUP_FIELDS, "required": list(_PICKUP_FIELDS), "additionalProperties": False,
}})

STORAGE_FIELDS = {
    "storage_configure": {"area": {"anyOf": [_AREA, {"type": "null"}]}, "keep": _KEEP},
    "storage_label": {"category": _CATEGORY},
    "storage_expand": {"category": _CATEGORY, "item_id": _ID, "quality": _INT,
                       "quantity": {**_INT, "minimum": 1}},
}
STORAGE_WORKFLOWS = {
    "storage_sort": {},
    "backpack_prepare": {
        "carry": {"type": "array", "items": _ITEM, "maxItems": 48},
        "keep": _KEEP,
        "empty_slots": {**_INT, "maximum": 48},
    },
}


def _position(chest):
    return chest["target"]["x"], chest["target"]["y"]


def assign_chests(chests):
    """Keep existing uses, then match unassigned categories to mixed boxes."""
    assigned = {}
    mixed = []
    for chest in chests:
        counts = Counter()
        for item in chest["items"]:
            counts[item.get("category")] += item["quantity"]
        position = _position(chest)
        if chest["category"]:
            assigned[position] = chest["category"]
        elif len(counts) == 1 and None not in counts:
            assigned[position] = next(iter(counts))
        else:
            mixed.extend((quantity, position, category) for category, quantity in counts.items() if category)
    used = set(assigned.values())
    for _, position, category in sorted(mixed, key=lambda entry: (-entry[0], entry[1], entry[2])):
        if position not in assigned and category not in used:
            assigned[position] = category
            used.add(category)
    return assigned


def item_key(item):
    return item["item_id"], item["quality"]


def backpack_difference(items, desired):
    counts = Counter()
    for item in items:
        counts[item_key(item)] += item["quantity"]
    missing = []
    for item in desired:
        key = item_key(item)
        quantity = item["quantity"]
        if counts[key] < quantity:
            missing.append({**item, "quantity": quantity - counts[key]})
        counts[key] = max(0, counts[key] - quantity)
    return missing
