"""Bounded MCP write calls. The bridge owns input and caches operation receipts."""

import asyncio
from typing import Any

from ..contracts import ActionBackend, ActionRequest, BackendError, TileRef
from .fishing import FISHING_FIELDS
from .inventory import ECONOMY_FIELDS


async def run_action(
    backend: ActionBackend, command: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    raw = arguments.get("target")
    fields = FISHING_FIELDS.get(command, ECONOMY_FIELDS.get(command))
    request = ActionRequest(
        command,
        arguments["session_id"],
        int(arguments["control_epoch"]),
        arguments["operation_id"],
        TileRef(raw["map_id"], int(raw["x"]), int(raw["y"])) if raw else None,
        arguments.get("seed_id"),
        arguments.get("object_id"),
        arguments.get("menu_id"),
        arguments.get("option_id"),
        {key: arguments[key] for key in fields} if fields is not None else None,
    )
    long_action = command in {"travel_to", "fish_once"}
    poll = False
    last_reason = "action_timeout"
    try:
        async with asyncio.timeout(125 if long_action else 35):
            for _ in range(600 if long_action else 150):
                try:
                    receipt = await asyncio.to_thread(backend.action, request, poll=poll)
                except BackendError as error:
                    # A submission can have reached the game even if its response was lost.
                    last_reason = error.reason
                else:
                    if receipt["status"] != "running":
                        return receipt
                    poll = True
                await asyncio.sleep(0.2)
    except TimeoutError:
        pass
    return {"status": "unknown", "reason": last_reason, "operation_id": request.operation_id}
