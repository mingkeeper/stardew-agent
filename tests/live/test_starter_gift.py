"""Check the native starter gift and first planting in an isolated standard farm."""

import asyncio
import json
import os
from uuid import uuid4

import pytest

from .test_homestead import FarmClient
from .test_navigation import _client, anyio_backend


pytestmark = [pytest.mark.live, pytest.mark.anyio]
SEED = "(O)472"
PLOT_COUNT = 15
FIRST_WATERING = 5


def seed_count(state):
    return sum(item["quantity"] for item in state["inventory"]["items"] if item["item_id"] == SEED)


@pytest.mark.parametrize("mode", ["starter_gift", "starter_crops"])
async def test_starter_gift_claim_and_replay(mode):
    if os.environ.get("STARDEW_M1_LIVE") != mode:
        pytest.skip(f"仅在独立原版标准新档载入农舍后设置 STARDEW_M1_LIVE={mode}")

    async with _client({"STARDEW_BRIDGE_RADIUS": "6"} if mode == "starter_crops" else None) as client:
        farm = FarmClient(client)

        async def observe(targets=()):
            return (await farm.read("observe", targets=list(targets)))["observation"]

        start = await observe()
        assert start["game_date"] == "Spring 1, Year 1"
        assert start["map_id"] == "FarmHouse" and start["menu_state"] is None and seed_count(start) == 0
        gift, = [entry for entry in start["interactions"] if entry["kind"] == "starter_gift"]
        assert gift["available"]
        assert [entry["kind"] for entry in start["interactions"] if entry["target"] == gift["target"]] == ["starter_gift"]

        args = {
            "session_id": start["session_id"], "control_epoch": start["control_epoch"],
            "operation_id": uuid4().hex, "target": gift["target"], "object_id": gift["id"],
        }
        response = await client.call_tool("interact", args)
        assert not response.isError, response.structuredContent
        claimed = response.structuredContent
        assert claimed["reason"] == "starter_gift_claimed"
        assert claimed["before"] == {"item_id": SEED, "quantity": 0, "gift_present": True}
        assert claimed["after"] == {"item_id": SEED, "quantity": PLOT_COUNT, "gift_present": False}
        assert (await client.call_tool("interact", args)).structuredContent == claimed

        async with asyncio.timeout(12):
            while True:
                state = await observe()
                menu = state["menu_state"]
                if menu and menu["kind"] == "dialogue" and menu["closable"]:
                    break
                await asyncio.sleep(0.1)
        closed = await client.call_tool("menu_close", {
            "session_id": state["session_id"], "control_epoch": state["control_epoch"],
            "operation_id": uuid4().hex, "menu_id": menu["id"],
        })
        assert not closed.isError, closed.structuredContent

        async with _client() as restarted:
            repeated = await restarted.call_tool("interact", {**args, "operation_id": uuid4().hex})
            assert repeated.isError and repeated.structuredContent["reason"] == "interaction_changed"
        end = await observe()
        assert seed_count(end) == PLOT_COUNT
        assert all(entry["id"] != gift["id"] for entry in end["interactions"])
        assert end["save_key"] == start["save_key"] and end["seq"] > start["seq"]
        if mode == "starter_crops":
            await plant_starter_crops(farm, observe, end)


def tile_ref(tile):
    return {key: tile[key] for key in ("map_id", "x", "y")}


def tile_at(state, target):
    return next(tile for tile in state["tiles"] if tile_ref(tile) == target)


async def till_observed_plots(farm, observe, origin):
    page = await farm.read("farm_snapshot", page_size=256)
    candidates = []
    while True:
        candidates.extend(tile_ref(tile) for tile in page["tiles"] if tile["map_id"] == "Farm" and tile["tillable"])
        if not page["next_cursor"]:
            break
        page = await farm.read("farm_snapshot", page_size=256, cursor=page["next_cursor"])
    candidates.sort(key=lambda tile: abs(tile["x"] - origin["x"]) + abs(tile["y"] - origin["y"]))

    plots = []
    for index in range(0, len(candidates), 16):
        targets = candidates[index:index + 16]
        sample = await observe(targets)
        for target in targets:
            tile = tile_at(sample, target)
            if tile["tillable"] is not True or tile["walkable"] is not True or tile["kind"] == "obstacle":
                continue
            tilled = await farm.action("farm_till", target=target, success=False)
            if tilled["status"] == "failed" and tilled["reason"] in {"unreachable", "occupied", "not_tillable"}:
                continue
            assert tilled["status"] == "succeeded" and tilled["reason"] == "completed", tilled
            plots.append(target)
            if len(plots) == PLOT_COUNT:
                return plots
    pytest.fail(f"标准农场只找到 {len(plots)} 格可耕且可达的地")


async def refill_from_observation(farm, observe, state):
    origin = state["player"]
    # Probe the standard layout at three-tile intervals if no nearby source is reachable.
    survey = sorted(
        ({"map_id": "Farm", "x": x, "y": y} for y in range(0, 80, 3) for x in range(0, 96, 3)),
        key=lambda tile: abs(tile["x"] - origin["x"]) + abs(tile["y"] - origin["y"]),
    )
    visited = set()
    batches = [[], *(survey[index:index + 16] for index in range(0, len(survey), 16))]
    for targets in batches:
        sample = await observe(targets) if targets else state
        for tile in sample["tiles"]:
            coords = (tile["x"], tile["y"])
            if tile.get("water_source") is not True or coords in visited:
                continue
            visited.add(coords)
            receipt = await farm.action("farm_fill", target=tile_ref(tile), success=False)
            if receipt["status"] == "failed" and receipt["reason"] == "unreachable":
                continue
            assert receipt["status"] == "succeeded" and receipt["reason"] == "completed", receipt
            return receipt
    pytest.fail("标准农场未观测到可到达的补水点")


async def plant_starter_crops(farm, observe, claimed):
    exit_to_farm = next(exit["destination"] for exit in claimed["exits"] if exit["available"]
                        and exit["destination"]["map_id"] == "Farm")
    await farm.action("travel_to", target=exit_to_farm)
    outdoors = await observe()
    origin = outdoors["player"]
    assert outdoors["map_id"] == "Farm" and origin["watering_can_water"] == 40
    obstacle = next((tile for tile in outdoors["tiles"] if tile["kind"] == "obstacle"), None)
    assert obstacle is not None, "农舍出口附近缺少障碍对照格"

    plots = await till_observed_plots(farm, observe, origin)
    control = tile_ref(obstacle)
    assert len({(plot["x"], plot["y"]) for plot in plots}) == PLOT_COUNT and control not in plots
    before = await observe([*plots, control])
    assert seed_count(before) == PLOT_COUNT and tile_at(before, control) == obstacle
    for plot in plots:
        tile = tile_at(before, plot)
        assert tile["same_frame"] and tile["has_hoe_dirt"] and tile["crop"] is None and tile["watered"] is False
    for index, plot in enumerate(plots):
        operation_id = uuid4().hex
        planted = await farm.action("farm_plant", operation_id, target=plot, seed_id=SEED)
        if index == 0:
            assert await farm.action("farm_plant", operation_id, target=plot, seed_id=SEED) == planted
    for plot in plots[:FIRST_WATERING]:
        await farm.action("farm_water", target=plot)
    partial = await observe(plots)
    assert seed_count(partial) == 0
    for index, plot in enumerate(plots):
        tile = tile_at(partial, plot)
        assert tile["same_frame"] and tile["crop"]["crop_id"] in ("472", SEED)
        assert tile["watered"] == (index < FIRST_WATERING)
    assert partial["player"]["watering_can_water"] == 40 - FIRST_WATERING

    refill = await refill_from_observation(farm, observe, partial)
    filled = await observe(plots)
    assert refill["before"]["water"] == partial["player"]["watering_can_water"]
    assert refill["after"]["water"] == filled["player"]["watering_can_water"] == 40
    for plot in plots[FIRST_WATERING:]:
        await farm.action("farm_water", target=plot)
    end = await observe([*plots, control])
    for plot in plots:
        tile = tile_at(end, plot)
        assert tile["same_frame"] and tile["watered"] is True
        assert tile["crop"]["crop_id"] in ("472", SEED) and tile["crop"]["dead"] is False
    assert seed_count(end) == 0 and tile_at(end, control) == obstacle
    assert end["player"]["watering_can_water"] == 40 - (PLOT_COUNT - FIRST_WATERING)
    for key in ("session_id", "save_key", "game_date"):
        assert end[key] == claimed[key]
    assert end["player"]["farmer_id"] == claimed["player"]["farmer_id"]
    assert claimed["seq"] < before["seq"] < partial["seq"] < filled["seq"] < end["seq"]
    print("M1 starter crops", json.dumps({
        "plots": plots, "obstacle": control, "water_source": refill["target"],
        "seeds": [seed_count(claimed), seed_count(before), seed_count(end)],
        "water": [state["player"]["watering_can_water"] for state in (before, partial, filled, end)],
        "sequences": [state["seq"] for state in (claimed, before, partial, filled, end)],
    }, ensure_ascii=False))
