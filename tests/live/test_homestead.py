"""P6 end-to-end checks against an isolated standard farm."""

import asyncio
import json
import os
from uuid import uuid4

import pytest

from .test_navigation import _client, anyio_backend


pytestmark = [pytest.mark.live, pytest.mark.anyio]


class FarmClient:
    def __init__(self, client):
        self.client = client

    async def read(self, tool, **args):
        response = await self.client.call_tool(tool, args)
        assert not response.isError, json.dumps(response.structuredContent, ensure_ascii=False)
        return response.structuredContent

    async def action(self, tool, operation_id=None, *, success=True, **args):
        state = (await self.read("observe"))["observation"]
        response = await self.client.call_tool(tool, {
            "session_id": state["session_id"], "control_epoch": state["control_epoch"],
            "operation_id": operation_id or uuid4().hex, **args,
        })
        if success:
            assert not response.isError, json.dumps(response.structuredContent, ensure_ascii=False)
        return response.structuredContent

    async def details(self, section):
        return await self.read("farm_details", section=section)

    async def sleep(self):
        state = (await self.read("observe"))["observation"]
        if state["map_id"] != "FarmHouse":
            entry = next(exit["destination"] for exit in state["exits"] if exit["destination"]["map_id"] == "FarmHouse")
            await self.action("travel_to", target=entry)
        before = await self.details("shipping")
        bed = before["data"]["bed"]
        assert bed is not None
        await self.action("farm_sleep", day=before["day"], target=bed)
        async with asyncio.timeout(50):
            while True:
                response = await self.client.call_tool("farm_details", {"section": "shipping"})
                if not response.isError:
                    after = response.structuredContent
                    if after["day"] > before["day"]:
                        if after["data"]["pending_settlement"]:
                            settlement = await self.action("farm_settle", day=after["day"], menu_id=after["menu_id"])
                            return before, after, settlement
                        if not before["data"]["items"]:
                            return before, after, None
                await asyncio.sleep(0.5)

    async def return_to_farm(self):
        await self.action("travel_to", target={"map_id": "Farm", "x": 64, "y": 15})


async def test_p6_harvest_machine_ship_and_receive_next_day_income():
    if os.environ.get("STARDEW_P6_LIVE") != "crossday":
        pytest.skip("需要准备 P6 隔离农场的成熟防风草和空果酱罐")

    async with _client() as client:
        farm = FarmClient(client)
        snapshot = await farm.read("farm_snapshot", page_size=256)
        assert "Farm" in snapshot["regions"]
        assert snapshot["region_summaries"]["Farm"]["mature"] >= 1
        second = await farm.read("farm_snapshot", page_size=1, cursor=snapshot["next_cursor"])
        assert second["snapshot_id"] == snapshot["snapshot_id"]
        crop_info = await farm.read("crop_info", seed_id="(O)472")
        assert crop_info["source"] == "Data/Crops"
        assert crop_info["days_to_maturity"] == 4
        assert crop_info["seasons"] == ["spring"]
        harvest = await farm.action("farm_harvest", target={"map_id": "Farm", "x": 64, "y": 16})
        assert harvest["after"]["item_id"] == "(O)24"
        assert harvest["after"]["quantity"] - harvest["before"]["quantity"] == 1
        stale = await client.call_tool("farm_snapshot", {"cursor": snapshot["next_cursor"]})
        assert stale.isError and stale.structuredContent["reason"] == "snapshot_changed"

        machine = next(row for row in (await farm.details("production"))["data"] if row["item_id"] == "(BC)15")
        assert machine["state"] == "idle", machine
        state = (await farm.read("observe"))["observation"]
        parsnip = next(item for item in state["inventory"]["items"] if item["item_id"] == "(O)24")
        stack = {"source_slot": parsnip["slot"], "item_id": parsnip["item_id"], "quality": parsnip["quality"]}
        machine_args = {"machine_id": machine["item_id"], "target": machine["target"]}
        loaded = await farm.action("machine_load", **machine_args, **stack)
        assert loaded["after"]["consumed"] == 1
        assert (await farm.action("machine_load", success=False, **machine_args, **stack))["reason"] == "machine_occupied"
        assert (await farm.action("machine_collect", success=False, **machine_args))["reason"] == "machine_not_ready"

        days = []
        for _ in range(4):
            _, now, _ = await farm.sleep()
            days.append(now["day"])
            await farm.return_to_farm()
            machine = next(row for row in (await farm.details("production"))["data"] if row["item_id"] == "(BC)15")
            if machine["state"] == "ready":
                break
        assert machine["state"] == "ready", machine
        collected = await farm.action("machine_collect", **machine_args)
        assert collected["after"]["gained"] == 1
        assert (await farm.action("machine_collect", success=False, **machine_args))["reason"] == "machine_empty"

        item_id = collected["after"]["item_id"]
        state = (await farm.read("observe"))["observation"]
        item = next(row for row in state["inventory"]["items"] if row["item_id"] == item_id)
        shipping = await farm.details("shipping")
        ship_args = {"source_slot": item["slot"], "item_id": item["item_id"], "quality": item["quality"]}
        ship_id = uuid4().hex
        shipped = await farm.action("farm_ship", ship_id, target=shipping["data"]["shipping_bin"], quantity=1, day=shipping["day"], expected_shipped=0, **ship_args)
        assert shipped["after"]["shipped"] - shipped["before"]["shipped"] == 1
        replay = await farm.action("farm_ship", ship_id, target=shipping["data"]["shipping_bin"], quantity=1, day=shipping["day"], expected_shipped=0, **ship_args)
        assert replay == shipped
        new_client = await farm.action("farm_ship", success=False, target=shipping["data"]["shipping_bin"],
                                       quantity=1, day=shipping["day"], expected_shipped=0, **ship_args)
        assert new_client["reason"] in {"item_mismatch", "shipping_changed"}

        before, after, settlement = await farm.sleep()
        assert settlement is not None
        next_day = (await farm.details("shipping"))["data"]
        income = after["data"]["shipping_income"]
        assert income > 0 and next_day["wallet"] - before["data"]["wallet"] == income
        assert not next_day["items"]
        print("P6 crossday", json.dumps({
            "harvest": harvest["after"], "load": loaded["after"], "processing_days": days,
            "product": collected["after"], "ship": shipped["after"], "income": income,
            "wallet_before": before["data"]["wallet"], "wallet_after": next_day["wallet"],
            "snapshot_seq": snapshot["seq"], "day": after["day"],
        }, ensure_ascii=False))


@pytest.mark.parametrize("cooking,recipe,item_id", [
    (False, "Chest", "(BC)130"),
    (True, "Fried Egg", "(O)194"),
])
async def test_p6_craft_and_cook(cooking, recipe, item_id):
    if os.environ.get("STARDEW_P6_LIVE") != ("cooking" if cooking else "craft"):
        pytest.skip("需要在隔离存档中准备已学配方、材料和对应地点")

    async with _client() as client:
        farm = FarmClient(client)
        info = (await farm.details("recipes"))["data"]
        if cooking:
            await farm.action("move_to", target=info["kitchen"])
        recipes = info["cooking" if cooking else "crafting"]
        specification = next(row for row in recipes if row["recipe"] == recipe)
        receipt = await farm.action("farm_craft", recipe=recipe, cooking=cooking)
        assert receipt["after"]["consumed"] == specification["ingredients"]
        assert receipt["after"]["item_id"] == item_id
        assert receipt["after"]["gained"] == specification["quantity"]
        print("P6 recipe", json.dumps(receipt["after"], ensure_ascii=False))


async def test_p6_clear_and_fertilize():
    if os.environ.get("STARDEW_P6_LIVE") != "field":
        pytest.skip("需要在隔离存档中准备树枝、成熟作物和肥料")
    async with _client() as client:
        farm = FarmClient(client)
        twig = {"map_id": "Farm", "x": 63, "y": 15}
        wrong = await farm.action("farm_clear", success=False, target=twig, obstacle="stone")
        assert wrong["reason"] == "obstacle_mismatch"
        cleared = await farm.action("farm_clear", target=twig, obstacle="twig")
        assert cleared["after"]["cleared"]
        plot = {"map_id": "Farm", "x": 64, "y": 16}
        await farm.action("farm_harvest", target=plot)
        fertilizer = {"source_slot": 7, "item_id": "(O)368", "quality": 0}
        fertilized = await farm.action("farm_fertilize", target=plot, **fertilizer)
        assert fertilized["before"]["quantity"] - fertilized["after"]["quantity"] == 1
        repeat = await farm.action("farm_fertilize", target=plot, **fertilizer)
        assert repeat["reason"] == "already_satisfied"
        print("P6 field", json.dumps({"clear": cleared["after"], "fertilize": fertilized["after"]}, ensure_ascii=False))


async def test_p6_animal_daily_actions():
    if os.environ.get("STARDEW_P6_LIVE") != "animals":
        pytest.skip("需要准备有成年奶牛、空饲槽、干草和挤奶桶的隔离畜棚")
    async with _client() as client:
        farm = FarmClient(client)
        state = await farm.details("animals")
        cow = next(row for row in state["data"]["animals"] if row["produce"] == "184")
        trough = next(row for row in state["data"]["troughs"] if not row["stocked"])
        identity = {"day": state["day"], "animal_id": cow["id"], "target": cow["target"]}
        pet = await farm.action("animal_pet", **identity)
        assert pet["after"]["petted"]
        assert (await farm.action("animal_pet", **identity))["reason"] == "already_satisfied"
        feed_args = {"day": state["day"], "target": trough["target"], "source_slot": 6, "item_id": "(O)178", "quality": 0}
        feed = await farm.action("animal_feed", **feed_args)
        assert feed["after"]["stocked"] and feed["before"]["hay"] - feed["after"]["hay"] == 1
        assert (await farm.action("animal_feed", **feed_args))["reason"] == "already_satisfied"
        cow = next(row for row in (await farm.details("animals"))["data"]["animals"] if row["id"] == cow["id"])
        milk = await farm.action("animal_collect", **{**identity, "target": cow["target"]})
        assert milk["after"]["item_id"] == "(O)184" and milk["after"]["gained"] == 1
        print("P6 animals", json.dumps({"pet": pet["after"], "feed": feed["after"], "milk": milk["after"]}, ensure_ascii=False))


async def test_p6_order_construction():
    if os.environ.get("STARDEW_P6_LIVE") != "building":
        pytest.skip("需要在隔离存档中打开木匠建造菜单并准备足够的钱和材料")
    async with _client() as client:
        farm = FarmClient(client)
        orders = await farm.details("orders")
        coop = next(row for row in orders["data"]["blueprints"] if row["id"] == "Coop")
        target = {"map_id": "Farm", "x": 58, "y": 22}
        result = await farm.action("farm_build_order", menu_id=orders["menu_id"], blueprint_id="Coop", target=target)
        assert result["after"]["cost"] == coop["cost"]
        assert result["after"]["remaining_days"] > 0
        building = next(row for row in (await farm.details("orders"))["data"]["buildings"] if row["target"] == target)
        assert building["id"] == "Coop" and not building["completed"]
        print("P6 construction order", json.dumps(result["after"], ensure_ascii=False))


async def test_p6_order_tool_upgrade():
    if os.environ.get("STARDEW_P6_LIVE") != "upgrade":
        pytest.skip("需要在隔离存档中打开铁匠升级菜单并准备基础斧、铜锭和金币")
    async with _client() as client:
        farm = FarmClient(client)
        menu = (await farm.read("observe"))["observation"]["menu_state"]
        offer = next(row for row in menu["shop"]["entries"] if row["item_id"] == "(T)CopperAxe")
        result = await farm.action("tool_upgrade_order", menu_id=menu["id"], offer_id=offer["id"],
                                   expected_unit_price=offer["price"])
        assert result["after"]["item_id"] == offer["item_id"]
        assert result["after"]["remaining_days"] > 0
        print("P6 tool upgrade order", json.dumps(result["after"], ensure_ascii=False))
