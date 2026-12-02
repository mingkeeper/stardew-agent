"""P5 write checks for a disposable standard farm with the acceptance fixture."""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest

from .test_navigation import _client, anyio_backend


pytestmark = [pytest.mark.live, pytest.mark.anyio]


@asynccontextmanager
async def _drop_purchase_receipt(operation_id):
    dropped = []
    upstream_port = int(os.environ.get("STARDEW_BRIDGE_PORT", "10783"))

    async def relay(reader, writer):
        try:
            data = await reader.readline()
            if not data:
                return
            upstream_reader, upstream_writer = await asyncio.open_connection("127.0.0.1", upstream_port, limit=1024 * 1024)
            try:
                upstream_writer.write(data)
                await upstream_writer.drain()
                reply = await upstream_reader.readline()
            finally:
                upstream_writer.close()
                await upstream_writer.wait_closed()
            request = json.loads(data)
            receipt = json.loads(reply)
            if request.get("operation_id") == operation_id and receipt.get("status") == "succeeded" and not dropped:
                dropped.append(receipt)
                return
            writer.write(reply)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(relay, "127.0.0.1", 0) as server:
        yield {"STARDEW_BRIDGE_PORT": str(server.sockets[0].getsockname()[1])}, dropped


async def test_pierre_seed_purchase_and_chest_deposit():
    if os.environ.get("STARDEW_P5_LIVE") != "roundtrip":
        pytest.skip("在专用标准农场中准备普通箱子、500 金和种子，然后设置 STARDEW_P5_LIVE=roundtrip")
    operation_id = uuid4().hex
    async with _drop_purchase_receipt(operation_id) as (env, dropped), _client(env) as client:
        async def observe():
            reply = await client.call_tool("observe", {})
            assert not reply.isError, reply.structuredContent
            return reply.structuredContent["observation"]

        start = await observe()
        assert start["map_id"] == "Farm" and start["wallet"] >= 100

        async def action(name, operation_id=None, **args):
            result = await client.call_tool(name, {
                "session_id": start["session_id"], "control_epoch": start["control_epoch"],
                "operation_id": operation_id or uuid4().hex, **args,
            })
            return result.structuredContent

        def seed_count(items):
            return sum(item["quantity"] for item in items if item["item_id"] == "(O)472")

        def player_seeds(state):
            return seed_count(state["inventory"]["items"])

        async def interact(row):
            result = await action("interact", target=row["target"], object_id=row["id"])
            assert result["status"] == "succeeded", json.dumps(result, ensure_ascii=False)
            return (await observe())["menu_state"]

        chest = next(row for row in start["interactions"] if row["kind"] == "chest")
        box = await interact(chest)
        chest_before = seed_count(box["container"]["items"])
        assert (await action("menu_close", menu_id=box["id"]))["status"] == "succeeded"
        outbound = await action("travel_to", target={"map_id": "SeedShop", "x": 6, "y": 29})
        assert outbound["status"] == "succeeded", outbound
        inside = await observe()
        counter = next(row for row in inside["interactions"] if row["kind"] == "counter" and row["available"])
        menu = await interact(counter)
        offer = next(row for row in menu["shop"]["entries"] if row["item_id"] == "(O)472")
        price = offer["price"]
        quote = {"menu_id": menu["id"], "offer_id": offer["id"], "expected_unit_price": price}
        too_expensive = await action("shop_buy", quantity=start["wallet"] // price + 1, **quote)
        assert too_expensive["reason"] == "insufficient_funds", too_expensive

        bought = await action("shop_buy", operation_id, quantity=5, **quote)
        assert bought["status"] == "succeeded", json.dumps(bought, ensure_ascii=False)
        replay = await action("shop_buy", operation_id, quantity=5, **quote)
        assert bought == replay and len(dropped) == 1
        assert all(bought[key] == value for key, value in dropped[0].items())
        after_sale = await observe()
        assert after_sale["wallet"] == start["wallet"] - 5 * price
        assert player_seeds(after_sale) == player_seeds(start) + 5
        assert (await action("menu_close", menu_id=menu["id"]))["status"] == "succeeded"

        home = {key: start["player"][key] for key in ("map_id", "x", "y")}
        returned = await action("travel_to", target=home)
        assert returned["status"] == "succeeded", returned
        box = await interact(chest)
        seeds = next(row for row in (await observe())["inventory"]["items"] if row["item_id"] == "(O)472")
        transfer = {"target": chest["target"], "menu_id": box["id"], "direction": "deposit",
                    "source_slot": seeds["slot"], "quantity": 5, "item_id": seeds["item_id"], "quality": seeds["quality"]}
        stored = await action("chest_transfer", **transfer)
        assert stored["status"] == "succeeded", json.dumps(stored, ensure_ascii=False)
        final = await observe()
        chest_after = seed_count(final["menu_state"]["container"]["items"])
        assert chest_after - chest_before == 5
        assert player_seeds(final) == player_seeds(start)
        assert final["wallet"] == start["wallet"] - 5 * price
        assert (await action("menu_close", menu_id=box["id"]))["status"] == "succeeded"
        assert (await action("chest_transfer", **transfer))["reason"] == "stale_menu"
        print("P5 roundtrip", json.dumps({
            "wallet": [start["wallet"], final["wallet"]], "unit_price": price,
            "inventory_seeds": [player_seeds(start), player_seeds(after_sale), player_seeds(final)],
            "chest_seeds": [chest_before, chest_after], "dropped_native_receipt": len(dropped), "duplicate_receipt": bought == replay,
        }))


async def test_inventory_quality_split_equip_and_consume():
    if os.environ.get("STARDEW_P5_LIVE") != "inventory":
        pytest.skip("在专用存档准备普通和银星防风草及一双鞋，再设置 STARDEW_P5_LIVE=inventory")
    async with _client() as client:
        async def read():
            result = await client.call_tool("observe", {})
            assert not result.isError, result.structuredContent
            return result.structuredContent["observation"]

        start = await read()

        async def act(name, **fields):
            return (await client.call_tool(name, {
                "session_id": start["session_id"], "control_epoch": start["control_epoch"],
                "operation_id": uuid4().hex, **fields,
            })).structuredContent

        def expect(item):
            return {"source_slot": item["slot"], "item_id": item["item_id"], "quality": item["quality"]}

        items = start["inventory"]["items"]
        regular = next(row for row in items if row["item_id"] == "(O)24" and row["quality"] == 0)
        silver = next(row for row in items if row["item_id"] == "(O)24" and row["quality"] == 2)
        boots = next(row for row in items if row["item_id"].startswith("(B)"))
        empty = next(slot for slot in range(start["inventory"]["capacity"]) if slot not in {row["slot"] for row in items})

        blocked = await act("inventory_move", **expect(regular), destination_slot=silver["slot"], quantity=1)
        assert blocked["reason"] == "slot_blocked", blocked
        split = await act("inventory_move", **expect(regular), destination_slot=empty, quantity=1)
        assert split["status"] == "succeeded" and split["after"]["destination"]["quantity"] == 1, split
        merged = await act("inventory_move", **{**expect(regular), "source_slot": empty},
                           destination_slot=regular["slot"], quantity=1)
        assert merged["status"] == "succeeded" and merged["after"]["destination"]["quantity"] == regular["quantity"], merged

        invalid = await act("inventory_equip", **expect(boots), equipment_slot="hat")
        assert invalid["reason"] == "equipment_mismatch", invalid
        equipped = await act("inventory_equip", **expect(boots), equipment_slot="boots")
        assert equipped["status"] == "succeeded", equipped

        eaten = await act("inventory_use", **expect(regular))
        assert eaten["status"] == "succeeded", eaten
        end = await read()
        assert end["inventory"]["equipment"]["boots"]["item_id"] == boots["item_id"]
        assert end["player"]["energy"] > start["player"]["energy"]
        remaining = next(row for row in end["inventory"]["items"] if row["slot"] == regular["slot"])
        assert remaining["quantity"] == regular["quantity"] - 1
        assert next(row for row in end["inventory"]["items"] if row["slot"] == silver["slot"]) == silver
        print("P5 inventory", json.dumps({"qualities": [regular["quality"], silver["quality"]],
              "equipment": boots["item_id"], "quantity": [regular["quantity"], remaining["quantity"]],
              "stamina": [start["player"]["energy"], end["player"]["energy"]]}))


async def test_full_inventory_only_withdraws_available_stack_space():
    if os.environ.get("STARDEW_P5_LIVE") != "capacity":
        pytest.skip("在专用存档准备满背包、998 粒种子和箱内 10 粒种子，再设置 STARDEW_P5_LIVE=capacity")
    async with _client() as client:
        async def read():
            result = await client.call_tool("observe", {})
            assert not result.isError, result.structuredContent
            return result.structuredContent["observation"]

        start = await read()

        async def act(name, **fields):
            return (await client.call_tool(name, {
                "session_id": start["session_id"], "control_epoch": start["control_epoch"],
                "operation_id": uuid4().hex, **fields,
            })).structuredContent

        assert len(start["inventory"]["items"]) == start["inventory"]["capacity"]
        tools = [row for row in start["inventory"]["items"] if row["max_stack"] <= 1]
        blocked = await act("inventory_move", source_slot=tools[0]["slot"], destination_slot=tools[1]["slot"],
                            item_id=tools[0]["item_id"], quality=tools[0]["quality"], quantity=1)
        assert blocked["reason"] == "slot_blocked", blocked
        chest = next(row for row in start["interactions"] if row["kind"] == "chest")
        opened = await act("interact", target=chest["target"], object_id=chest["id"])
        assert opened["status"] == "succeeded", opened
        menu = (await read())["menu_state"]
        stock = next(row for row in menu["container"]["items"] if row["item_id"] == "(O)472")
        assert stock["quantity"] == 10
        args = {"target": chest["target"], "menu_id": menu["id"], "direction": "withdraw",
                "source_slot": stock["slot"], "item_id": stock["item_id"], "quality": stock["quality"], "quantity": 5}
        partial = await act("chest_transfer", **args)
        assert partial["reason"] == "partial" and partial["after"]["quantity"] == 1, partial
        full = await act("chest_transfer", **args)
        assert full["reason"] == "inventory_full", full
        final = await read()
        assert next(row for row in final["menu_state"]["container"]["items"] if row["item_id"] == "(O)472")["quantity"] == 9
        assert next(row for row in final["inventory"]["items"] if row["item_id"] == "(O)472")["quantity"] == 999
        assert (await act("menu_close", menu_id=menu["id"]))["status"] == "succeeded"
        print("P5 capacity", json.dumps({"moved": partial["after"]["quantity"], "full": full["reason"]}))


async def test_shop_finite_stock_and_partial_sale():
    if os.environ.get("STARDEW_P5_LIVE") != "sale":
        pytest.skip("在专用杂货店准备有限的防风草种子和可售的防风草，再设置 STARDEW_P5_LIVE=sale")
    async with _client() as client:
        async def read():
            result = await client.call_tool("observe", {})
            assert not result.isError, result.structuredContent
            return result.structuredContent["observation"]

        start = await read()

        async def act(name, **fields):
            return (await client.call_tool(name, {
                "session_id": start["session_id"], "control_epoch": start["control_epoch"],
                "operation_id": uuid4().hex, **fields,
            })).structuredContent

        if start["map_id"] != "SeedShop":
            arrived = await act("travel_to", target={"map_id": "SeedShop", "x": 6, "y": 29})
            assert arrived["status"] == "succeeded", arrived
        state = await read()
        counter = next(row for row in state["interactions"] if row["kind"] == "counter" and row["available"])
        opened = await act("interact", target=counter["target"], object_id=counter["id"])
        assert opened["status"] == "succeeded", opened
        menu = (await read())["menu_state"]
        offer = next(entry for entry in menu["shop"]["entries"] if entry["item_id"] == "(O)472")
        assert offer["stock"] == 2, offer
        buy = {"menu_id": menu["id"], "offer_id": offer["id"], "expected_unit_price": offer["price"]}
        unavailable = await act("shop_buy", quantity=3, **buy)
        assert unavailable["reason"] == "sold_out", unavailable
        bought = await act("shop_buy", quantity=1, **buy)
        assert bought["status"] == "succeeded" and bought["after"]["stock"] == 1, json.dumps(bought, ensure_ascii=False)
        last = await act("shop_buy", quantity=1, **buy)
        assert last["status"] == "succeeded" and last["after"]["stock"] == 0, json.dumps(last, ensure_ascii=False)
        sold_out = await act("shop_buy", quantity=1, **buy)
        assert sold_out["reason"] == "sold_out", sold_out
        in_store = await read()
        quote = next(row for row in in_store["menu_state"]["shop"]["sell_entries"]
                     if row["item_id"] == "(O)24" and row["quality"] == 0)
        slot = next(row for row in in_store["inventory"]["items"] if row["slot"] == quote["slot"])
        assert slot["quantity"] >= 2
        sold = await act("shop_sell", menu_id=menu["id"], source_slot=slot["slot"], item_id=slot["item_id"],
                         quality=slot["quality"], quantity=1, expected_unit_price=quote["price"])
        assert sold["status"] == "succeeded", json.dumps(sold, ensure_ascii=False)
        final = await read()
        assert final["wallet"] == in_store["wallet"] + quote["price"]
        assert next(row for row in final["inventory"]["items"] if row["slot"] == slot["slot"])["quantity"] == slot["quantity"] - 1
        async with asyncio.timeout(6):
            while not final["menu_state"]["closable"]:
                await asyncio.sleep(0.1)
                final = await read()
        closed = await act("menu_close", menu_id=final["menu_state"]["id"])
        assert closed["status"] == "succeeded", closed
        print("P5 shop", json.dumps({"stock": [2, bought["after"]["stock"], last["after"]["stock"]], "sale_price": quote["price"],
                                     "wallet": [in_store["wallet"], final["wallet"]]}))
