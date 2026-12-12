"""Public schemas for actions bound to an observed mine visit."""

_ID = {"type": "string", "minLength": 1, "maxLength": 128}
_TARGET = {"visit_id": _ID, "target_id": _ID}

MINING_FIELDS = {
    "mine_node": {**_TARGET, "max_hits": {"type": "integer", "minimum": 1, "maximum": 12}},
    "mine_pickup": _TARGET,
    "mine_reward": _TARGET,
    "mine_engage": {**_TARGET, "min_health": {"type": "integer", "minimum": 1, "maximum": 999},
                    "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 25}},
    "mine_transition": {**_TARGET, "destination_level": {"type": "integer", "minimum": 0, "maximum": 120}},
    "mine_scythe": {**_TARGET, "tool_slot": {"type": "integer", "minimum": 0}, "tool_item_id": _ID},
}
