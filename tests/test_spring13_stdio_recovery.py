"""Verify Spring 13 receipt recovery across MCP stdio subprocesses."""

import asyncio
import json
from contextlib import suppress
from uuid import uuid4

import pytest

from stardew_agent.host_economy import verify_purchase

from test_mcp_server import anyio_backend, connect

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(("fault", "reason"), [
    (None, "purchased"),
    ("reordered_args", "purchased"),
    ("wrong_owner", "operation_missing"),
    ("default_owner", "operation_missing"),
    ("stale_session", "stale_session"),
    ("reloaded_current_session", "operation_missing"),
    ("stale_control", "stale_control"),
    ("cached_before_takeover", "purchased"),
    ("wallet_mismatch", "purchased"),
    ("unknown_id", "operation_missing"),
    ("different_args", "operation_conflict"),
    ("in_progress", "in_progress"),
    ("in_progress_conflict", "operation_conflict"),
    ("query_disconnected", "disconnected"),
])
async def test_spring13_restarted_stdio_client_never_resubmits_payment(fault, reason):
    purchase = {
        "session_id": "spring13-session", "control_epoch": 0, "operation_id": "buy-strawberries",
        "menu_id": "egg-shop", "offer_id": "strawberry", "quantity": 2, "expected_unit_price": 100,
    }
    wallet, seeds = 500, 0
    calls = []
    waiting_for_receipt = asyncio.Event()
    restarted = False
    owner = uuid4().hex
    current_epoch = int(fault in {"stale_control", "cached_before_takeover"})
    reloaded = fault in {"stale_session", "reloaded_current_session"}
    current_session = "new-game-session" if reloaded else purchase["session_id"]
    pending_purchase = fault in {"in_progress", "in_progress_conflict"}
    lease_deadline = None

    def compact_args(request):
        return json.dumps(request["action_args"], separators=(",", ":"), ensure_ascii=False)

    async def bridge(reader, writer):
        nonlocal wallet, seeds, lease_deadline
        try:
            request = json.loads(await reader.readline())
            calls.append(request)
            if request["op"] == "observe":
                reply = {
                    "schema": 1, "ok": True, "action_protocol": 1, "extra_actions": ["shop_buy"],
                    "session_id": current_session if restarted else purchase["session_id"],
                    "control_epoch": current_epoch if restarted else 0,
                    "seq": 1 if restarted and reloaded else len(calls),
                    "save_key": "festival-fixture",
                    "wallet": wallet + (10 if restarted and fault == "wallet_mismatch" else 0),
                    "game_date": {"year": 1, "season": "spring", "day": 13}, "game_time": 1000,
                    "player": {"farmer_id": "Fixture", "map_id": "Temp", "x": 20, "y": 54},
                    "special": {"festival": {"id": "festival_spring13"}},
                    "inventory": [{"slot": 0, "item_id": "(O)745", "quantity": seeds}] if seeds else [],
                    "inventory_capacity": 12, "tiles": [],
                }
            elif not restarted:
                if not request["poll"]:
                    if pending_purchase:
                        lease_deadline = 2500
                    else:
                        wallet -= 200
                        seeds += 2
                else:
                    waiting_for_receipt.set()
                reply = {
                    "schema": 1, "status": "running", "reason": "in_progress",
                    "session_id": purchase["session_id"], "operation_id": purchase["operation_id"],
                }
            else:
                if not request["poll"]:
                    wallet -= 200
                    seeds += 2
                if fault == "query_disconnected":
                    return
                submitted = calls[1]
                key = ("owner", "operation_id")
                if request["session_id"] != current_session:
                    status, detail = "failed", "stale_session"
                elif not reloaded and all(request[field] == submitted[field] for field in key):
                    same_args = (request == {**submitted, "poll": True}
                                 and compact_args(request) == compact_args(submitted))
                    if not same_args:
                        status, detail = "failed", "operation_conflict"
                    elif pending_purchase:
                        # Model an active job at simulated time 1000 ms, without completing it.
                        lease_deadline = 1000 + 2500
                        status, detail = "running", "in_progress"
                    else:
                        status, detail = "succeeded", "purchased"
                elif request["control_epoch"] != current_epoch:
                    status, detail = "failed", "stale_control"
                else:
                    status, detail = "unknown", "operation_missing"
                reply = {
                    "schema": 1, "status": status, "reason": detail,
                    "operation_id": request["operation_id"], "session_id": current_session,
                    "control_epoch": submitted["control_epoch"] if status == "succeeded" else current_epoch,
                }
                if status == "succeeded":
                    reply["after"] = {"wallet": wallet, "inventory": seeds, "total": 200}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1])}
        original_env = {**env, "STARDEW_MCP_CONTROL_OWNER": owner}
        async with connect("--bridge", "agentcontrol", env=original_env) as original:
            before = (await original.call_tool("observe")).structuredContent["observation"]
            pending = asyncio.create_task(original.call_tool("shop_buy", purchase))
            try:
                async with asyncio.timeout(5):
                    await waiting_for_receipt.wait()
                assert not pending.done()
            finally:
                pending.cancel()
                with suppress(asyncio.CancelledError):
                    await pending
        restart_env = original_env
        if fault == "wrong_owner":
            restart_env = {**env, "STARDEW_MCP_CONTROL_OWNER": uuid4().hex}
        elif fault == "default_owner":
            restart_env = env
        query = dict(purchase)
        if fault in {"unknown_id", "stale_control"}:
            query["operation_id"] = "not-submitted"
        elif fault in {"different_args", "in_progress_conflict"}:
            query["quantity"] = 1
        elif fault == "reloaded_current_session":
            query["session_id"] = current_session
        elif fault == "reordered_args":
            query = json.loads(json.dumps(purchase, sort_keys=True))
            assert list(query) != list(purchase)
        recovery_start = len(calls)
        original_deadline = lease_deadline
        restarted = True
        async with connect("--bridge", "agentcontrol", env=restart_env) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            receipt_tool = tools["shop_buy_receipt"]
            assert receipt_tool.annotations.readOnlyHint
            assert receipt_tool.inputSchema == tools["shop_buy"].inputSchema
            assert {"owner", "poll"}.isdisjoint(receipt_tool.inputSchema["properties"])
            if fault is None:
                injected = await client.call_tool("shop_buy_receipt", {**query, "owner": "untrusted"})
                assert injected.isError
            result = await client.call_tool("shop_buy_receipt", query)
            after = (await client.call_tool("observe")).structuredContent["observation"]

    paid_wallet = 500 if pending_purchase else 300
    observed_wallet = 310 if fault == "wallet_mismatch" else paid_wallet
    assert [before["wallet"], after["wallet"]] == [500, observed_wallet]
    assert before["inventory"]["items"] == []
    expected_items = [] if pending_purchase else [("(O)745", 2)]
    assert [(row["item_id"], row["quantity"]) for row in after["inventory"]["items"]] == expected_items
    receipt = result.structuredContent
    assert receipt["reason"] == reason
    assert result.isError is (reason != "purchased")
    if fault != "query_disconnected":
        assert receipt["session_id"] == current_session
        assert receipt["control_epoch"] == (purchase["control_epoch"] if reason == "purchased" else current_epoch)
    if reloaded:
        assert before["session_id"] != after["session_id"] and after["seq"] == 1
    assert all("owner" not in payload for payload in (before, receipt, after))
    assert owner not in json.dumps([before, receipt, after])
    verified = (
        not result.isError and receipt["operation_id"] == purchase["operation_id"]
        and verify_purchase(before, after, "(O)745", purchase) is True
    )
    recovery_status = "verified" if verified else "paused"
    assert recovery_status == ("verified" if fault in {None, "reordered_args"} else "paused")
    purchases = [request for request in calls if request["op"] == "shop_buy"]
    submitted = [request for request in purchases if not request["poll"]]
    assert len(submitted) == 1 and len(purchases) >= 3 and (wallet, seeds) == (paid_wallet, 0 if pending_purchase else 2)
    assert lease_deadline == (3500 if fault == "in_progress" else original_deadline)
    if fault == "reordered_args":
        assert compact_args(purchases[-1]) == compact_args(submitted[0])
    assert purchases[0]["owner"] == owner
    assert all(request == {**submitted[0], "poll": True} for request in purchases[1:-1])
    if fault == "default_owner":
        assert purchases[-1]["owner"] != owner
    else:
        assert purchases[-1]["owner"] == restart_env["STARDEW_MCP_CONTROL_OWNER"]
    assert len(calls[recovery_start:]) == 2
    assert calls[-2] == purchases[-1]
    assert calls[-1]["op"] == "observe"


async def test_invalid_stdio_control_owner_is_rejected_without_echoing_it():
    invalid_owner = "invalid-identity-that-must-not-be-echoed"
    async with connect("--bridge", "agentcontrol", env={"STARDEW_MCP_CONTROL_OWNER": invalid_owner}) as client:
        report = (await client.call_tool("doctor")).structuredContent
    assert report["status"] == "config_invalid"
    assert invalid_owner not in json.dumps(report)
