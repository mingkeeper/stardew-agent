"""Schemas for fishing operations owned by the game-thread controller."""

_SLOT = {"type": "integer", "minimum": 0, "maximum": 255}
_ID = {"type": "string", "minLength": 1, "maxLength": 128}
_COORDINATE = {"type": "integer", "minimum": 0, "maximum": 2147483647}
_ROD = {"rod_slot": _SLOT, "rod_id": _ID}
_ITEM = {"source_slot": _SLOT, "item_id": _ID, "quality": {"type": "integer", "minimum": 0}}

FISHING_FIELDS = {
    "fish_once": {
        **_ROD, "stand_x": _COORDINATE, "stand_y": _COORDINATE,
        "cast_power": {"type": "integer", "minimum": 10, "maximum": 100},
        "bite_timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 60},
    },
    "fishing_attach": {**_ROD, **_ITEM, "attachment_slot": _SLOT},
    "fishing_detach": {**_ROD, "attachment_slot": _SLOT, "item_id": _ID},
    "crab_pot_place": _ITEM,
    "crab_pot_bait": _ITEM,
    "crab_pot_collect": {},
}
FISHING_TARGETS = {"fish_once", "crab_pot_place", "crab_pot_bait", "crab_pot_collect"}
