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
_LADDER_CLEARANCE_FIELDS = {
    "kind": {"enum": ["stone", "weed"]}, "target_id": _ID, "target": _TILE, "stand": _TILE,
    "path": {"type": "array", "maxItems": 40, "items": _TILE},
}
_LADDER_ROUTE_FIELDS = {
    **_TARGET, "control_epoch": _COORDINATE, "start": _TILE, "target": _TILE,
    "destination_level": {"type": "integer", "minimum": 1, "maximum": 120},
    "status": {"enum": ["clear", "clearance"]},
    "path": {"type": "array", "maxItems": 96, "items": _TILE},
    "blocker_ids": {"type": "array", "maxItems": 0, "items": _ID},
}
_LADDER_ROUTE = {
    "type": "object", "description": "原样传入当前观测中的远梯路线或首块清障证明",
    "properties": {**_LADDER_ROUTE_FIELDS, "clearance": {
        "type": ["object", "null"], "properties": _LADDER_CLEARANCE_FIELDS,
        "required": list(_LADDER_CLEARANCE_FIELDS), "additionalProperties": False,
    }}, "required": list(_LADDER_ROUTE_FIELDS), "additionalProperties": False,
}
_TARGET_IDENTITY_FIELDS = {
    "item_id": _ID, "remaining_durability": {"type": "integer", "minimum": 1},
}
_COMPACT_TARGET_FIELDS = {
    **_TARGET, "control_epoch": _COORDINATE, "start": _TILE, "target": _TILE, "stand": _TILE,
    "target_kind": {"enum": ["node", "chest", "coal_bag"]}, "status": {"enum": ["clear", "clearance"]},
    "path": {"type": "array", "maxItems": 96, "items": _TILE}, "cost": _COORDINATE,
}
_TARGET_CLEARANCE_FIELDS = {**_LADDER_CLEARANCE_FIELDS, "item_id": _ID, "remaining_durability": _COORDINATE}
_TARGET_ROUTE = {
    "type": "object", "description": "原样传入当前观测中的矿点、奖励或首块清障路线",
    "properties": {**_COMPACT_TARGET_FIELDS, **{
        key: {**value, "type": [value["type"], "null"]} for key, value in _TARGET_IDENTITY_FIELDS.items()
    }, "clearance": {
        "type": ["object", "null"], "properties": _TARGET_CLEARANCE_FIELDS,
        "required": list(_TARGET_CLEARANCE_FIELDS), "additionalProperties": False,
        "if": {"properties": {"kind": {"const": "stone"}}},
        "then": {"properties": {"remaining_durability": _TARGET_IDENTITY_FIELDS["remaining_durability"]}},
    }},
    "required": list(_COMPACT_TARGET_FIELDS), "additionalProperties": False,
}
MINING_OPTIONAL_FIELDS = {
    "mine_node": {"ladder_route": _LADDER_ROUTE, "target_route": _TARGET_ROUTE, "isolated_route": {
        "type": "object", "description": "原样传入当前 observe 为同一矿点给出的 mining.isolated_node_routes 条目",
        "properties": _ISOLATED_ROUTE_FIELDS, "required": list(_ISOLATED_ROUTE_FIELDS), "additionalProperties": False,
    }, "engagement_route": {
        "type": "object", "description": "原样传入同一矿点的原生接敌清障证明，每次只敲击一次",
        "properties": {**_ENGAGEMENT_ROUTE_FIELDS,
                       "guarded_approach": {"type": "array", "maxItems": 13, "uniqueItems": True, "items": _TILE},
                       "blockers": {
            "type": "array", "minItems": 1, "maxItems": 2, "items": {
                "type": "object", "properties": _ENGAGEMENT_BLOCKER_FIELDS,
                "required": list(_ENGAGEMENT_BLOCKER_FIELDS), "additionalProperties": False,
            },
        }}, "required": list(_ENGAGEMENT_ROUTE_FIELDS), "additionalProperties": False,
    }},
    "mine_transition": {"ladder_route": _LADDER_ROUTE},
    "mine_scythe": {"ladder_route": _LADDER_ROUTE, "target_route": _TARGET_ROUTE},
    "mine_reward": {"target_route": _TARGET_ROUTE},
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
