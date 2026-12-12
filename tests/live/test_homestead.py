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
            assert "kitchen_fridge" in info["sources"]
            assert not any(item["item_id"] == "(O)176" for item in (await farm.read("observe"))["observation"]["inventory"]["items"])
            await farm.action("move_to", target=info["kitchen"])
        recipes = info["cooking" if cooking else "crafting"]
        specification = next(row for row in recipes if row["recipe"] == recipe)
        receipt = await farm.action("farm_craft", recipe=recipe, cooking=cooking)
        assert receipt["after"]["consumed"] == specification["ingredients"]
        assert receipt["after"]["item_id"] == item_id
        assert receipt["after"]["gained"] == specification["quantity"]
        if not cooking:
            missing = await farm.action("farm_craft", success=False, recipe=recipe, cooking=cooking)
            assert missing["reason"] == "missing_ingredients"
            assert missing["after"]["missing"] == specification["ingredients"]
        print("P6 recipe", json.dumps(receipt["after"], ensure_ascii=False))


async def test_wooden_chest_from_tree_drops_through_storage():
    if os.environ.get("STARDEW_M1_LIVE") != "chest_place":
        pytest.skip("仅在独立 P6Test 标准新档执行 p6_fixture chest_place 后启用")

    wood_id, chest_id = "(O)388", "(BC)130"

    def target(x, y=24):
        return {"map_id": "Farm", "x": x, "y": y}

    def quantity(items, item_id):
        return sum(item["quantity"] for item in items if item["item_id"] == item_id)

    def source(item):
        return {"source_slot": item["slot"], "item_id": item["item_id"], "quality": item["quality"]}

    async with _client() as client:
        farm = FarmClient(client)

        async def observe(*targets):
            return (await farm.read("observe", targets=list(targets)))["observation"]

        occupied, empty = target(55, 26), target(56, 26)
        trees = [target(x) for x in (44, 50, 56, 62, 68)]
        initial = await observe(*trees, occupied, empty)
        bag = initial["inventory"]["items"]
        assert initial["map_id"] == "Farm" and initial["menu_state"] is None
        assert (initial["player"]["x"], initial["player"]["y"]) == (43, 24)
        terrain = {(tile["x"], tile["y"]): tile for tile in initial["tiles"]}
        assert all(terrain[tree["x"], tree["y"]].get("obstacle") == "tree" for tree in trees)
        assert quantity(bag, chest_id) == quantity(bag, wood_id) == 0
        assert any(item["item_id"] == "(T)Axe" for item in bag)
        recipe = {"recipe": "Chest", "cooking": False}
        missing = await farm.action("farm_craft", success=False, **recipe)
        assert missing["reason"] == "missing_ingredients" and missing["after"]["missing"] == {"388": 50}

        collected = 0
        for tree in trees:
            x = tree["x"]
            await farm.action("move_to", target=target(x - 1))
            for _ in range(10):
                hit = await farm.action("farm_clear", success=False, target=tree, obstacle="tree")
                assert hit["reason"] == "obstacle_remains", hit
            # A fresh oak falls away from the farmer. Walk to the landing area for native pickup.
            await farm.action("move_to", target=target(x + 5, 25))
            async with asyncio.timeout(10):
                while True:
                    collected_now = quantity((await observe())["inventory"]["items"], wood_id)
                    if collected_now >= collected + 10:
                        break
                    await asyncio.sleep(0.15)
            collected = collected_now
            if collected >= 50:
                break

        await farm.action("move_to", target=target(56, 27))
        collected = quantity((await observe())["inventory"]["items"], wood_id)
        assert collected >= 50
        craft_id = uuid4().hex
        crafted = await farm.action("farm_craft", craft_id, **recipe)
        assert crafted["after"]["consumed"] == {"388": 50} and crafted["after"]["gained"] == 1
        assert await farm.action("farm_craft", craft_id, **recipe) == crafted
        backpack = (await observe())["inventory"]
        packed = backpack["items"]
        assert quantity(packed, wood_id) == collected - 50 and quantity(packed, chest_id) == 1
        chest = source(next(item for item in packed if item["item_id"] == chest_id))

        blocked = await farm.action("chest_place", success=False, target=occupied, **chest)
        assert blocked["reason"] == "placement_blocked"
        assert (await observe())["inventory"]["items"] == packed
        occupied_slots = {item["slot"] for item in packed}
        destination = next(slot for slot in range(backpack["capacity"]) if slot not in occupied_slots)
        await farm.action("inventory_move", destination_slot=destination, quantity=1, **chest)
        stale = await farm.action("chest_place", success=False, target=empty, **chest)
        assert stale["reason"] == "source_changed"
        moved = (await observe())["inventory"]["items"]
        assert quantity(moved, chest_id) == 1
        chest = source(next(item for item in moved if item["slot"] == destination))

        placement_id = uuid4().hex
        placed = await farm.action("chest_place", placement_id, target=empty, **chest)
        assert placed["reason"] == "chest_placed" and placed["target"] == empty
        assert placed["before"]["quantity"] - placed["after"]["quantity"] == 1
        assert await farm.action("chest_place", placement_id, target=empty, **chest) == placed
        retry = await farm.action("chest_place", success=False, target=empty, **chest)
        assert retry["reason"] == "placement_blocked"
        state = await observe(empty)
        assert quantity(state["inventory"]["items"], chest_id) == 0
        interaction, = [row for row in state["interactions"] if row["target"] == empty and row["kind"] == "chest"]
        assert interaction["id"] == placed["after"]["object_id"]
        await farm.action("interact", target=empty, object_id=interaction["id"])

        opening = await observe()
        menu = opening["menu_state"]
        assert menu["container"]["target"] == empty and menu["container"]["items"] == []
        sap_id = "(O)92"
        sap = next(item for item in opening["inventory"]["items"] if item["item_id"] == sap_id)
        transfer = {"target": empty, "menu_id": menu["id"], "quantity": 1}
        await farm.action("chest_transfer", direction="deposit", **transfer, **source(sap))
        stored = await observe()
        assert quantity(stored["inventory"]["items"], sap_id) == sap["quantity"] - 1
        stored_sap, = stored["menu_state"]["container"]["items"]
        assert stored_sap["quantity"] == 1 and stored_sap["item_id"] == sap_id
        await farm.action("chest_transfer", direction="withdraw", **transfer, **source(stored_sap))
        restored = await observe()
        assert restored["menu_state"]["container"]["items"] == []
        assert quantity(restored["inventory"]["items"], sap_id) == sap["quantity"]
        await farm.action("menu_close", menu_id=menu["id"])
        print("M1 chest", json.dumps({"wood_collected": collected, "wood_consumed": 50, "placement": placed}))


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


async def test_p6_fertilizer_retry_after_using_the_last_item():
    if os.environ.get("STARDEW_P6_LIVE") != "fertilizer_retry":
        pytest.skip("需要在隔离存档中执行 p6_fixture fertilizer_retry")
    async with _client() as client:
        farm = FarmClient(client)
        plot = {"map_id": "Farm", "x": 64, "y": 16}
        other_plot = {"map_id": "Farm", "x": 63, "y": 15}
        fertilizer = {"source_slot": 7, "item_id": "(O)368", "quality": 0}

        first = await farm.action("farm_fertilize", target=plot, **fertilizer)
        assert first["before"]["quantity"] == 1
        assert first["after"]["quantity"] == 0
        repeat = await farm.action("farm_fertilize", target=plot, **fertilizer)
        assert repeat["operation_id"] != first["operation_id"]
        assert repeat["reason"] == "already_satisfied"
        assert repeat["after"] == first["after"]

        missing = await farm.action("farm_fertilize", success=False, target=other_plot, **fertilizer)
        assert missing["status"] == "failed"
        assert missing["reason"] == "fertilizer_missing"


async def test_p6_clear_only_the_requested_weed_tile():
    if os.environ.get("STARDEW_P6_LIVE") != "weeds":
        pytest.skip("需要在隔离存档中执行 p6_fixture weeds")

    async with _client() as client:
        farm = FarmClient(client)
        weed = {"map_id": "Farm", "x": 63, "y": 15}
        neighbor = {"map_id": "Farm", "x": 63, "y": 16}
        grass = {"map_id": "Farm", "x": 64, "y": 16}

        async def obstacles():
            state = (await farm.read("observe", targets=[weed, neighbor, grass]))["observation"]
            return {(tile["x"], tile["y"]): tile.get("obstacle") for tile in state["tiles"]}

        before = await obstacles()
        assert all(before[target["x"], target["y"]] == "weed" for target in [weed, neighbor, grass])
        operation_id = uuid4().hex
        receipt = await farm.action("farm_clear", operation_id, target=weed, obstacle="weed")
        assert receipt["after"]["cleared"]
        assert await farm.action("farm_clear", operation_id, target=weed, obstacle="weed") == receipt
        assert (await farm.action("farm_clear", target=grass, obstacle="weed"))["after"]["cleared"]
        after = await obstacles()
        assert after[63, 15] is None and after[64, 16] is None
        assert after[63, 16] == "weed"


async def test_p6_scythe_swings_across_tiles_in_one_operation():
    if os.environ.get("STARDEW_P6_LIVE") != "scythe_sweep":
        pytest.skip("需要在隔离存档中执行 p6_fixture scythe_sweep")

    async with _client() as client:
        farm = FarmClient(client)
        target = {"map_id": "Farm", "x": 64, "y": 16}
        nearby = [{**target, "x": x} for x in (63, 64, 65)]
        far = {**target, "x": 70, "y": 20}
        operation_id = uuid4().hex
        before = (await farm.read("observe", targets=[*nearby, far]))["observation"]
        weeds = {(tile["x"], tile["y"]) for tile in before["tiles"] if tile.get("obstacle") == "weed"}
        assert {(tile["x"], tile["y"]) for tile in [*nearby, far]} <= weeds

        result = await farm.action("farm_scythe", operation_id, target=target)
        after = result["after"]
        assert after["swings"] == 1
        assert target in after["cleared"]
        assert any(tile in nearby and tile != target for tile in after["outside_target"])
        assert all(tile in after["swept_tiles"] for tile in after["cleared"])
        assert await farm.action("farm_scythe", operation_id, target=target) == result
        final = (await farm.read("observe", targets=[*nearby, far]))["observation"]
        obstacles = {(tile["x"], tile["y"]): tile.get("obstacle") for tile in final["tiles"]}
        assert all(obstacles[tile["x"], tile["y"]] is None for tile in after["cleared"])
        assert obstacles[70, 20] == "weed"


async def test_p6_animal_daily_actions():
    if os.environ.get("STARDEW_P6_LIVE") != "animals":
        pytest.skip("需要准备有成年奶牛、空饲槽、干草和挤奶桶的隔离畜棚")
    async with _client() as client:
        farm = FarmClient(client)
        state = await farm.details("animals")
        cow = next(row for row in state["data"]["animals"] if row["produce"] == "184")
        trough = next(row for row in state["data"]["troughs"] if not row["stocked"])
        async def animal_action(tool):
            for _ in range(8):
                current = await farm.details("animals")
                subject = next(row for row in current["data"]["animals"] if row["id"] == cow["id"])
                result = await farm.action(tool, success=False, day=current["day"],
                                           animal_id=subject["id"], target=subject["target"])
                if result["reason"] not in {"animal_moved", "animal_out_of_reach", "unreachable"}:
                    assert result["status"] == "succeeded", result
                    return result
            pytest.fail("动物移动后重读八次仍未到达可交互位置")

        pet = await animal_action("animal_pet")
        assert pet["after"]["petted"]
        assert (await animal_action("animal_pet"))["reason"] == "already_satisfied"
        feed_args = {"day": state["day"], "target": trough["target"], "source_slot": 6, "item_id": "(O)178", "quality": 0}
        feed = await farm.action("animal_feed", **feed_args)
        assert feed["after"]["stocked"] and feed["before"]["hay"] - feed["after"]["hay"] == 1
        assert (await farm.action("animal_feed", **feed_args))["reason"] == "already_satisfied"
        milk = await animal_action("animal_collect")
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


async def test_p6_construction_finishes_after_native_days():
    if os.environ.get("STARDEW_P6_LIVE") != "building_days":
        pytest.skip("需要先在同一隔离存档下单鸡舍，再回到农场")
    async with _client() as client:
        farm = FarmClient(client)
        orders = await farm.details("orders")
        original = next(row for row in orders["data"]["buildings"] if row["id"] == "Coop")
        assert not original["completed"] and original["construction_days"] > 0
        for _ in range(original["construction_days"] + 1):
            await farm.sleep()
            current = await farm.details("orders")
            building = next(row for row in current["data"]["buildings"] if row["target"] == original["target"])
            if building["completed"]:
                break
        assert building["completed"] and building["construction_days"] == 0
        assert current["day"] > orders["day"]
        print("P6 completed building", json.dumps({
            "before_day": orders["day"], "after_day": current["day"], "before": original, "after": building,
        }, ensure_ascii=False))


async def test_p6_refill_uses_the_observed_water_source():
    if os.environ.get("STARDEW_P6_LIVE") != "water":
        pytest.skip("需要准备空水壶并把农夫放在可装水的岸边")
    async with _client() as client:
        farm = FarmClient(client)
        state = (await farm.read("observe"))["observation"]
        origin = state["player"]
        water = next(tile for tile in state["tiles"] if tile.get("water_source")
                     and abs(tile["x"] - origin["x"]) + abs(tile["y"] - origin["y"]) == 1)
        target = {key: water[key] for key in ("map_id", "x", "y")}
        receipt = await farm.action("farm_fill", target=target)
        assert receipt["before"]["water"] == 0 and receipt["after"]["water"] > 0
        assert (await farm.action("farm_fill", target=target))["reason"] == "already_satisfied"
        print("P6 refill", json.dumps(receipt["after"], ensure_ascii=False))


@pytest.mark.parametrize("full", [False, True])
async def test_p6_forage_verifies_inventory(full):
    if os.environ.get("STARDEW_P6_LIVE") != ("forage_full" if full else "forage"):
        pytest.skip("需要准备隔离农场的可拾取物和对应背包容量")
    async with _client() as client:
        farm = FarmClient(client)
        target = {"map_id": "Farm", "x": 63, "y": 15}
        state = (await farm.read("observe", targets=[target]))["observation"]
        assert any(tile.get("obstacle") == "forage" for tile in state["tiles"]
                   if (tile["x"], tile["y"]) == (63, 15))
        result = await farm.action("farm_clear", target=target, obstacle="forage", success=not full)
        if full:
            assert result["reason"] == "inventory_full"
        else:
            assert result["after"]["picked_up"] == {"(O)16": 1}
        print("P6 forage", result["reason"], json.dumps(result["after"], ensure_ascii=False))


async def test_p6_upgrade_becomes_ready_after_two_native_days():
    if os.environ.get("STARDEW_P6_LIVE") != "upgrade_days":
        pytest.skip("需要先用铁匠菜单下单铜斧，然后回到同一个隔离农场")
    async with _client() as client:
        farm = FarmClient(client)
        before = await farm.details("orders")
        tool = before["data"]["tool_upgrade"]
        assert tool["item_id"] == "(T)CopperAxe" and tool["remaining_days"] == 2
        for _ in range(tool["remaining_days"]):
            await farm.sleep()
        ready = await farm.details("orders")
        assert ready["data"]["tool_upgrade"] == {**tool, "remaining_days": 0}
        print("P6 tool upgrade ready", json.dumps({"before": before["day"], "after": ready["day"], "tool": ready["data"]["tool_upgrade"]}))


async def test_p6_collects_the_completed_tool_at_blacksmith():
    if os.environ.get("STARDEW_P6_LIVE") != "upgrade_collect":
        pytest.skip("需要在同一隔离存档将农夫放到铁匠柜台，等待铜斧到期")
    async with _client() as client:
        farm = FarmClient(client)
        orders = await farm.details("orders")
        assert orders["data"]["tool_upgrade"] == {"item_id": "(T)CopperAxe", "remaining_days": 0}
        received = await farm.action("tool_upgrade_collect", item_id="(T)CopperAxe")
        assert received["after"]["quantity"] - received["before"]["quantity"] == 1
        assert not received["after"]["pending"]
        print("P6 tool upgrade collected", json.dumps(received["after"], ensure_ascii=False))


async def test_p6_open_regions_match_their_page_details():
    if os.environ.get("STARDEW_P6_LIVE") != "regions":
        pytest.skip("需要在隔离农场开放温室及姜岛西部")
    async with _client() as client:
        farm = FarmClient(client)
        page_args = {"page_size": 256}
        sample = await farm.read("farm_snapshot", **page_args)
        assert set(sample["regions"]) == {"Farm", "Greenhouse", "IslandWest"}
        totals = {name: dict.fromkeys(sample["summary"], 0) for name in sample["regions"]}
        page = sample
        while True:
            for tile in page["tiles"]:
                for key in sample["summary"]:
                    totals[tile["map_id"]][key] += int(tile[key])
            if not page["next_cursor"]:
                break
            page = await farm.read("farm_snapshot", cursor=page["next_cursor"], **page_args)
            assert page["snapshot_id"] == sample["snapshot_id"]
        assert totals == sample["region_summaries"]
        for key, count in sample["summary"].items():
            assert count == sum(region[key] for region in totals.values())
        print("P6 regions", json.dumps(totals, ensure_ascii=False))


async def test_p6_batch_stops_at_low_energy():
    if os.environ.get("STARDEW_P6_LIVE") != "batch":
        pytest.skip("需要准备仅够浇一次的体力与两块干地")
    async with _client() as client:
        farm = FarmClient(client)
        tiles = [{"map_id": "Farm", "x": x, "y": 18} for x in (64, 65)]
        result = await farm.action("farm_batch", success=False, action="farm_water", targets=tiles)
        assert result["status"] == "partial" and result["reason"] == "energy_low", result
        assert result["completed"] == tiles[:1] and result["remaining"] == tiles[1:]
        readback = (await farm.read("observe", targets=tiles))["observation"]["tiles"]
        assert {tile["x"]: tile["watered"] for tile in readback if tile["y"] == 18 and tile["x"] in (64, 65)} == {
            64: True, 65: False,
        }
        print("P6 batch", result["reason"], json.dumps(result["completed"], ensure_ascii=False))


async def test_p6_rejects_a_stump_above_the_tool_level():
    if os.environ.get("STARDEW_P6_LIVE") != "clump":
        pytest.skip("需要准备大树桩及普通斧头")
    async with _client() as client:
        farm = FarmClient(client)
        result = await farm.action("farm_clear", success=False, obstacle="tree",
                                   target={"map_id": "Farm", "x": 63, "y": 15})
        assert result["reason"] == "tool_level_low", result


async def test_p6_ready_machine_keeps_product_when_inventory_full():
    if os.environ.get("STARDEW_P6_LIVE") != "machine_full":
        pytest.skip("需要准备有成品的果酱罐与无兼容堆叠的满背包")
    async with _client() as client:
        farm = FarmClient(client)
        machine = next(row for row in (await farm.details("production"))["data"] if row["item_id"] == "(BC)15")
        assert machine["state"] == "ready"
        result = await farm.action("machine_collect", success=False, machine_id=machine["item_id"], target=machine["target"])
        assert result["reason"] == "inventory_full"
        assert machine in (await farm.details("production"))["data"]


async def test_p6_reconnect_does_not_ship_the_second_stacked_item():
    if os.environ.get("STARDEW_P6_LIVE") != "ship_reconnect":
        pytest.skip("需要起始空出货箱与一堆两件腌菜")
    async with _client() as client:
        farm = FarmClient(client)
        initial = await farm.details("shipping")
        args = {
            "target": initial["data"]["shipping_bin"], "day": initial["day"], "source_slot": 10,
            "item_id": "(O)342", "quality": 0, "quantity": 1, "expected_shipped": 0,
        }
        operation = uuid4().hex
        first = await farm.action("farm_ship", operation, **args)
        assert first["after"]["inventory"] == 1 and first["after"]["shipped"] == 1
    async with _client() as client:
        farm = FarmClient(client)
        retry = await farm.action("farm_ship", operation, success=False, **args)
        assert retry["reason"] == "shipping_changed", retry
        state = await farm.details("shipping")
        assert state["data"]["items"] == [{"item_id": "(O)342", "quality": 0, "quantity": 1}]
        before, after, _ = await farm.sleep()
        assert before["day"] + 1 == after["day"]
        await farm.return_to_farm()
        stale = await farm.action("farm_ship", success=False, **args)
        assert stale["reason"] == "stale_day", stale
        assert not (await farm.details("shipping"))["data"]["items"]


async def test_p6_scythe_harvest_reports_wheat_drops():
    if os.environ.get("STARDEW_P6_LIVE") != "scythe":
        pytest.skip("需要准备成熟小麦和镰刀")
    async with _client() as client:
        farm = FarmClient(client)
        result = await farm.action("farm_harvest", target={"map_id": "Farm", "x": 64, "y": 16})
        assert result["after"]["item_id"] == "(O)262" and not result["after"]["mature"]
        assert result["after"]["new_debris"] > 0 or result["after"]["quantity"] > result["before"]["quantity"]
        print("P6 scythe", json.dumps(result["after"], ensure_ascii=False))
