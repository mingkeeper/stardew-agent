"""Exercise the durable purchase path with an unmodified MCP SDK client."""

import asyncio
import json
from uuid import uuid4

import pytest

from stardew_agent.season_loop import PlannedAction, SeasonLoop

from test_mcp_server import anyio_backend, connect
from test_season_loop import GOALS

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(("fault", "reason", "recovery_ops"), [
    (None, None, ["observe", "shop_buy", "observe", "observe"]),
    ("owner", "effect_unverified", ["observe", "shop_buy"]),
    ("epoch", "control_changed", ["observe"]),
    ("wallet", "effect_unverified", ["observe", "shop_buy", "observe"]),
    ("inventory", "effect_unverified", ["observe", "shop_buy", "observe"]),
])
async def test_season_loop_recovers_purchase_over_stdio(tmp_path, fault, reason, recovery_ops):
    owner = uuid4().hex
    replacement_owner = uuid4().hex if fault == "owner" else owner
    session, epoch = "spring-shop-session", 7
    seed = "(O)472"
    purchase = {"expected_unit_price": 20, "quantity": 2, "offer_id": "parsnip", "menu_id": "seed-shop"}
    wallet, seeds = 500, 0
    calls = []
    purchases = []
    recovering = False

    async def bridge(reader, writer):
        nonlocal wallet, seeds
        try:
            request = json.loads(await reader.readline())
            calls.append(request)
            if request["op"] == "observe":
                if purchases and not recovering:
                    # Lose the first post-purchase sample so the durable intent remains open.
                    reply = {"schema": 1, "ok": False, "error": "sample_timeout"}
                else:
                    cash = wallet + (10 if recovering and fault == "wallet" else 0)
                    stock = seeds - (1 if recovering and fault == "inventory" else 0)
                    reply = {
                        "schema": 1, "ok": True, "action_protocol": 1, "extra_actions": ["shop_buy"],
                        "session_id": session, "control_epoch": epoch + int(recovering and fault == "epoch"),
                        "seq": len(calls), "save_key": "shop-fixture", "wallet": cash,
                        "game_date": {"year": 1, "season": "spring", "day": 1}, "game_time": 900,
                        "player": {"farmer_id": "Fixture", "map_id": "SeedShop", "x": 3, "y": 4},
                        "inventory": [{"slot": 0, "item_id": seed, "quantity": stock, "quality": 0}] if stock else [],
                        "inventory_capacity": 12, "tiles": [], "menu": "ShopMenu",
                        "menu_state": {"id": "seed-shop", "kind": "shop", "shop": {
                            "currency": 0, "balance": cash,
                            "entries": [{"id": "parsnip", "item_id": seed, "price": 20}],
                        }},
                    }
            else:
                reply = {"schema": 1, "session_id": session, "control_epoch": epoch,
                         "operation_id": request["operation_id"]}
                if not request["poll"]:
                    purchases.append(request)
                    wallet -= 40
                    seeds += 2
                    reply.update(status="running", reason="in_progress")
                elif request["owner"] != purchases[0]["owner"]:
                    reply.update(status="unknown", reason="operation_missing")
                elif (request != {**purchases[0], "poll": True}
                      or list(request["action_args"]) != list(purchases[0]["action_args"])):
                    reply.update(status="failed", reason="operation_conflict")
                else:
                    reply.update(status="succeeded", reason="purchased",
                                 before={"wallet": 500, "inventory": 0},
                                 after={"wallet": wallet, "inventory": seeds,
                                        "quantity": 2, "unit_price": 20, "total": 40})
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def decide(state, plan, records, read):
        if any(row["status"] == "verified" for row in records):
            return None
        return PlannedAction("purchase", "shop_buy", purchase)

    path = tmp_path / "run.sqlite"
    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]),
               "STARDEW_MCP_CONTROL_OWNER": owner}
        async with connect("--bridge", "agentcontrol", env=env) as original:
            loop = SeasonLoop(original.call_tool, path, run_id="m1", decide=decide)
            interrupted = await loop.run(GOALS)
            assert (interrupted["status"], interrupted["reason"]) == ("paused", "sample_timeout")
            assert [row["status"] for row in loop.records()] == ["started", "intent", "receipt", "paused"]

        recovery_start = len(calls)
        recovering = True
        async with connect("--bridge", "agentcontrol", env={**env, "STARDEW_MCP_CONTROL_OWNER": replacement_owner}) as client:
            loop = SeasonLoop(client.call_tool, path, run_id="m1", decide=decide)
            result = await loop.run(GOALS, resume_control=True)

    assert len(purchases) == 1 and (wallet, seeds) == (460, 2)
    submitted, = purchases
    assert (submitted["owner"], submitted["session_id"], submitted["control_epoch"], submitted["menu_id"]) == (
        owner, session, epoch, purchase["menu_id"],
    )
    assert list(submitted["action_args"].items()) == [
        ("offer_id", "parsnip"), ("quantity", 2), ("expected_unit_price", 20),
    ]
    assert submitted["operation_id"] == interrupted["operation_id"]
    assert [request["op"] for request in calls[:recovery_start]] == [
        "observe", "observe", "shop_buy", "shop_buy", "observe",
    ]
    assert calls[3] == {**submitted, "poll": True}
    recovery_calls = calls[recovery_start:]
    assert [request["op"] for request in recovery_calls] == recovery_ops
    if fault != "epoch":
        query = recovery_calls[1]
        assert query == {**submitted, "owner": replacement_owner, "poll": True}
        assert list(query["action_args"]) == list(submitted["action_args"])

    records = loop.records()
    assert records[2]["evidence"]["receipt"]["status"] == "succeeded"
    if reason:
        assert (result["status"], result["reason"], result["operation_id"]) == (
            "paused", reason, submitted["operation_id"],
        )
        assert not any(row["status"] in {"verified", "resumed", "completed"} for row in records)
    else:
        assert result == {"status": "completed", "game_date": "Spring 1, Year 1"}
        recovery, verified, resumed, completed = records[-4:]
        assert [row["status"] for row in (recovery, verified, resumed, completed)] == [
            "receipt", "verified", "resumed", "completed",
        ]
        assert recovery["evidence"]["source"] == "shop_buy_receipt"
        assert recovery["evidence"]["receipt"]["status"] == "succeeded"
        assert recovery["operation_id"] == verified["operation_id"] == submitted["operation_id"]
        assert verified["evidence"]["verified_by"] == "observation"
        observed = verified["evidence"]["after"]
        assert observed["seq"] == recovery_start + 3
        assert observed["wallet"] == 460
        assert [(row["item_id"], row["quantity"]) for row in observed["inventory"]["items"]] == [(seed, 2)]
