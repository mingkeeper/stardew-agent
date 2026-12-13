"""Public schemas for actions bound to an observed mine visit."""

_ID = {"type": "string", "minLength": 1, "maxLength": 128}
_TARGET = {"visit_id": _ID, "target_id": _ID}
_COORDINATE = {"type": "integer", "minimum": 0}
_TILE = {
    "type": "object", "additionalProperties": False, "required": ["map_id", "x", "y"],
    "properties": {"map_id": _ID, "x": _COORDINATE, "y": _COORDINATE},
}
_ISOLATED_ROUTE_FIELDS = {
    **_TARGET, "control_epoch": _COORDINATE, "start": _TILE, "target": _TILE, "stand": _TILE,
    "path": {"type": "array", "items": _TILE},
    "monster_ids": {"type": "array", "minItems": 1, "uniqueItems": True, "items": _ID},
}
_ENGAGEMENT_ROUTE_FIELDS = {
    **_TARGET, "control_epoch": _COORDINATE, "start": _TILE, "target": _TILE, "stand": _TILE,
    "path": {"type": "array", "items": _TILE}, "monster_id": _ID, "engagement_stand": _TILE,
    "engagement_path": {"type": "array", "minItems": 1, "items": _TILE},
    "required_hits": {"type": "integer", "minimum": 1}, "hit_stamina": {"type": "number", "minimum": 0},
}
_ENGAGEMENT_BLOCKER_FIELDS = {key: _ENGAGEMENT_ROUTE_FIELDS[key]
                              for key in ("target_id", "target", "required_hits", "hit_stamina")}
MINING_OPTIONAL_FIELDS = {
    "mine_node": {"isolated_route": {
        "type": "object", "description": "原样传入当前 observe 为同一矿点给出的 mining.isolated_node_routes 条目",
        "properties": _ISOLATED_ROUTE_FIELDS, "required": list(_ISOLATED_ROUTE_FIELDS), "additionalProperties": False,
    }, "engagement_route": {
        "type": "object", "description": "原样传入同一矿点的原生接敌清障证明，每次只敲击一次",
        "properties": {**_ENGAGEMENT_ROUTE_FIELDS, "blockers": {
            "type": "array", "minItems": 1, "maxItems": 2, "items": {
                "type": "object", "properties": _ENGAGEMENT_BLOCKER_FIELDS,
                "required": list(_ENGAGEMENT_BLOCKER_FIELDS), "additionalProperties": False,
            },
        }}, "required": list(_ENGAGEMENT_ROUTE_FIELDS), "additionalProperties": False,
    }},
}

MINING_FIELDS = {
    "mine_node": {**_TARGET, "max_hits": {"type": "integer", "minimum": 1, "maximum": 12}},
    "mine_pickup": _TARGET,
    "mine_reward": _TARGET,
    "mine_engage": {**_TARGET, "min_health": {"type": "integer", "minimum": 1, "maximum": 999},
                    "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 25}},
    "mine_transition": {**_TARGET, "destination_level": {"type": "integer", "minimum": 0, "maximum": 120}},
    "mine_scythe": {**_TARGET, "tool_slot": {"type": "integer", "minimum": 0}, "tool_item_id": _ID},
}
