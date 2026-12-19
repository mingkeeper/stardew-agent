"""Bounded MCP write calls. The bridge owns input and caches operation receipts."""

import asyncio
import json
from hashlib import sha256
from typing import Any

from ..contracts import ActionBackend, ActionRequest, BackendError, TileRef
from .fishing import FISHING_FIELDS
from .inventory import ECONOMY_FIELDS, ECONOMY_OPTIONAL_FIELDS
from .homestead import HOMESTEAD_FIELDS, HOMESTEAD_OPTIONAL_FIELDS
from .storage import PICKUP_OPTIONAL_FIELDS, STORAGE_FIELDS
from .mining import MINING_FIELDS, MINING_OPTIONAL_FIELDS
from .special import SPECIAL_FIELDS
from .quests import QUEST_FIELDS
from .social import SOCIAL_FIELDS

ACTION_FIELDS = (FISHING_FIELDS | ECONOMY_FIELDS | HOMESTEAD_FIELDS | STORAGE_FIELDS
                 | MINING_FIELDS | SOCIAL_FIELDS | QUEST_FIELDS | SPECIAL_FIELDS)
OPTIONAL_FIELDS = (ECONOMY_OPTIONAL_FIELDS | PICKUP_OPTIONAL_FIELDS | HOMESTEAD_OPTIONAL_FIELDS | MINING_OPTIONAL_FIELDS)


def action_request(command: str, arguments: dict[str, Any]) -> ActionRequest:
    raw = arguments.get("target")
    fields = ACTION_FIELDS.get(command)
    normalized_fields = SOCIAL_FIELDS.get(command, QUEST_FIELDS.get(command, {}))
    if fields is not None and (command in MINING_FIELDS or command in {"fish_once", "crab_pot_bait", "chest_place"}):
        # JSON Schema accepts integral floats as integers, while the bridge requires integer tokens.
        normalized_fields = {
            key: schema for key, schema in fields.items()
            if isinstance(value := arguments.get(key), float) and value.is_integer()
        }
    optional = OPTIONAL_FIELDS.get(command, {})
    return ActionRequest(
        command,
        arguments["session_id"],
        int(arguments["control_epoch"]),
        arguments["operation_id"],
        TileRef(raw["map_id"], int(raw["x"]), int(raw["y"])) if raw else None,
        arguments.get("seed_id"),
        arguments.get("object_id"),
        arguments.get("menu_id"),
        arguments.get("option_id"),
        ({**{key: int(arguments[key]) if normalized_fields.get(key, {}).get("type") == "integer" else arguments[key]
             for key in fields or ()}, **{key: arguments[key] for key in optional if key in arguments}}
         if fields is not None or any(key in arguments for key in optional) else None),
    )


async def run_action(
    backend: ActionBackend, command: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    return await run_action_request(backend, action_request(command, arguments),
                                    poll=command == "travel_to" and arguments.get("receipt_only") is True)


async def run_action_request(backend: ActionBackend, request: ActionRequest, *, poll: bool = False) -> dict[str, Any]:
    long_action = request.command in {"travel_to", "fish_once", "island_depart", "special_choose"}
    last_reason = "action_timeout"
    try:
        async with asyncio.timeout(125 if long_action else 35):
            for attempt in range(600 if long_action else 150):
                delay = 0.2
                try:
                    receipt = await asyncio.to_thread(backend.action, request, poll=poll)
                    # One early receipt check for short actions within the first 200 ms.
                    if attempt == 0 and receipt["status"] == "running" and request.command in {
                        "interact", "menu_close", "chest_transfer", "storage_label", "farm_work",
                    }:
                        poll = True
                        await asyncio.sleep(0.03)
                        receipt = await asyncio.to_thread(backend.action, request, poll=True)
                        delay = 0.17
                except BackendError as error:
                    # A submission can have reached the game even if its response was lost.
                    last_reason = error.reason
                    if request.command in {"farm_work", "travel_to"}:
                        poll = True
                else:
                    if receipt["status"] != "running":
                        return receipt
                    poll = True
                await asyncio.sleep(delay)
    except TimeoutError:
        pass
    return {"status": "unknown", "reason": last_reason, "operation_id": request.operation_id}


async def run_batch(
    backend: ActionBackend, arguments: dict[str, Any], plans: dict[tuple[str, str], str]
) -> dict[str, Any]:
    action = arguments["action"]
    targets = arguments["targets"]
    operation_id = arguments["operation_id"]
    key = (arguments["session_id"], operation_id)
    signature = json.dumps(arguments, sort_keys=True)
    if key not in plans:
        if len(plans) >= 512:
            return {"status": "failed", "reason": "receipt_limit", "operation_id": operation_id}
        plans[key] = signature
    elif plans[key] != signature:
        return {"status": "failed", "reason": "operation_conflict", "operation_id": operation_id}

    completed = []
    receipts = []
    reason = "completed"
    status = "succeeded"
    for index, target in enumerate(targets):
        digest = sha256(f"{operation_id}:{index}".encode()).hexdigest()
        receipt = await run_action(backend, action, {
            "session_id": arguments["session_id"],
            "control_epoch": arguments["control_epoch"],
            "operation_id": f"batch:{digest}",
            "target": target,
        })
        receipts.append(receipt)
        if receipt["status"] != "succeeded":
            reason = receipt["reason"]
            status = "partial" if completed else receipt["status"]
            break
        completed.append(target)
    return {
        "status": status, "reason": reason, "operation_id": operation_id,
        "completed": completed, "remaining": targets[len(completed):], "receipts": receipts,
    }
