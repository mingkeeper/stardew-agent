"""Offline Spring 13 recovery against a fault-injected loopback bridge."""

import asyncio
import json

import pytest

from stardew_agent.backends.agentcontrol import AgentControlBackend, AgentControlConfig
from stardew_agent.contracts import ActionRequest, BackendError
from stardew_agent.season.festival import recover_spring13_purchase

from test_mcp_server import anyio_backend

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(("fault", "reason"), [
    (None, "purchased"),
    ("receipt_lost_again", "purchase_receipt_unverified"),
    ("receipt_missing", "purchase_receipt_unverified"),
    ("owner_changed", "purchase_receipt_unverified"),
    ("cash_mismatch", "purchase_state_unverified"),
    ("seed_mismatch", "purchase_state_unverified"),
    ("session_changed", "purchase_receipt_unverified"),
    ("observation_missing", "save_not_loaded"),
])
async def test_spring13_recovers_without_resubmitting_payment(fault, reason):
    seed = "(O)745"
    request = ActionRequest("shop_buy", "spring13-session", 0, "buy-strawberries", menu_id="egg-shop",
                            action_args={"offer_id": "strawberry", "quantity": 2, "expected_unit_price": 100})
    wallet, seeds = 500, 0
    calls = []
    submissions = []
    original_receipt = {
        "schema": 1, "operation_id": request.operation_id, "session_id": request.session_id,
        "control_epoch": request.control_epoch, "status": "succeeded", "reason": "purchased",
        "before": {"wallet": 500, "inventory": 0},
        "after": {"wallet": 300, "inventory": 2, "quantity": 2, "unit_price": 100, "total": 200},
    }

    async def bridge(reader, writer):
        nonlocal wallet, seeds
        try:
            payload = json.loads(await reader.readline())
            calls.append(payload)
            if payload["op"] == "observe":
                reported_wallet = wallet + (10 if submissions and fault == "cash_mismatch" else 0)
                reported_seeds = seeds - (1 if submissions and fault == "seed_mismatch" else 0)
                session = "reload" if submissions and fault == "session_changed" else request.session_id
                reply = {
                    "schema": 1, "ok": True, "session_id": session, "control_epoch": 0,
                    "save_key": "festival-fixture", "seq": len(calls), "wallet": reported_wallet,
                    "game_date": {"year": 1, "season": "spring", "day": 13}, "game_time": 1000,
                    "player": {"farmer_id": "Fixture", "map_id": "Temp", "x": 20, "y": 54},
                    "special": {"festival": {"id": "festival_spring13", "activity": "eggFestival"}},
                    "inventory": [{"slot": 0, "item_id": seed, "quantity": reported_seeds, "quality": 0,
                                   "max_stack": 999}] if reported_seeds else [],
                    "inventory_capacity": 12, "tiles": [],
                    "menu_state": {"id": "egg-shop", "kind": "shop", "shop": {
                        "currency": 0, "balance": reported_wallet, "entries": [
                            {"id": "strawberry", "item_id": seed, "price": 100, "quality": 0,
                             "infinite": True, "available": True, "supported": True},
                        ],
                    }},
                }
                if submissions and fault == "observation_missing":
                    reply = {"schema": 1, "ok": False, "error": "save_not_loaded"}
            elif not payload["poll"]:
                submissions.append(payload)
                wallet -= 200
                seeds += 2
                return  # Purchase committed. Close the connection before delivering the receipt.
            elif fault == "session_changed":
                reply = {**original_receipt, "status": "failed", "reason": "stale_session"}
            elif fault == "receipt_lost_again":
                return
            elif fault == "receipt_missing" or payload["owner"] != submissions[0]["owner"]:
                reply = {**original_receipt, "status": "unknown", "reason": "operation_missing"}
            else:
                reply = original_receipt
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        config = AgentControlConfig(port=listener.sockets[0].getsockname()[1])
        client = AgentControlBackend(config=config, owner="original-owner")
        before = await asyncio.to_thread(client.observe)
        with pytest.raises(BackendError) as interrupted:
            await asyncio.to_thread(client.action, request)
        assert interrupted.value.reason == "disconnected"

        owner = "replacement-owner" if fault == "owner_changed" else client.owner
        reconnected = AgentControlBackend(config=config, owner=owner)
        recovered = await asyncio.to_thread(recover_spring13_purchase, reconnected, request, before)

    assert recovered["operation_id"] == request.operation_id
    assert recovered["status"] == ("verified" if fault is None else "paused")
    assert recovered["reason"] == reason
    evidence = recovered["evidence"]
    if fault != "observation_missing":
        assert evidence["wallet"] == [500, 310 if fault == "cash_mismatch" else 300]
        assert evidence["seeds"] == [0, 1 if fault == "seed_mismatch" else 2]
        assert evidence["seqs"] == [1, 4]
    if fault in (None, "cash_mismatch", "seed_mismatch", "observation_missing"):
        assert evidence["receipt"] == original_receipt
    assert len(submissions) == 1 and (wallet, seeds) == (300, 2)
    assert [call["op"] for call in calls] == ["observe", "shop_buy", "shop_buy", "observe"]
    assert calls[2] == {**calls[1], "owner": owner, "poll": True}
