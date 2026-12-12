"""Spring 13 round trip starting from a freshly created disposable P10Test save."""

import os
from uuid import uuid4

import pytest

from .test_navigation import _client, anyio_backend
from .test_special_audit import call, count, observe, prepare, success, tile, until

pytestmark = [pytest.mark.live, pytest.mark.anyio]

SEED = "(O)745"
PLOTS = [tile("Farm", 63, 18), tile("Farm", 64, 18)]


async def read_plots(client):
    result = await client.call_tool("observe", {"targets": PLOTS})
    assert not result.isError, result.structuredContent
    state = result.structuredContent["observation"]
    return state, [
        next(row for row in state["tiles"] if all(row[key] == value for key, value in plot.items()))
        for plot in PLOTS
    ]


async def open_site(client, state, kind):
    entries = [row for row in state["special"]["entries"] if row["kind"] == kind and row["available"]]
    assert entries, state["special"]
    for row in entries:
        target = row["target"]
        for dx, dy in ((0, 1), (1, 0), (-1, 0), (0, -1)):
            approach = tile(target["map_id"], target["x"] + dx, target["y"] + dy)
            moved = await call(client, state, "move_to", target=approach)
            if moved["status"] == "succeeded":
                return await success(client, state, "special_open", target=target, entry_id=row["id"])
            assert moved["reason"] in {"unreachable", "out_of_bounds"}, moved
    pytest.fail(f"No reachable approach for {kind}: {entries}")


async def test_spring13_round_trip():
    if os.getenv("STARDEW_SPRING13_LIVE") != "1" or not os.getenv("STARDEW_P10_FIXTURE_REQUEST"):
        pytest.skip("requires a fresh isolated P10Test save and fixture request path")
    assert os.getenv("STARDEW_BRIDGE_PORT") not in (None, "10783", "29887", "29889"), "use a dedicated bridge port"

    async with _client() as client:
        fresh = await observe(client)
        assert fresh["game_date"] == "Spring 1, Year 1" and count(fresh, SEED) == 0
        await prepare("spring13_farm")
        start = await until(client, lambda s: (
            s["map_id"] == "Farm" and s["special"]["position"]["ready"] and s["game_date"] == "Spring 13, Year 1"
        ))
        for plot in PLOTS:
            tilled = await call(client, start, "farm_till", target=plot)
            assert tilled["reason"] == "completed", repr(tilled)
        town = tile("Town", 15, 56)
        entered = await call(client, start, "travel_to", target=town)
        assert entered["status"] == "failed" and entered["reason"] == "festival_redirected", repr(entered)
        assert entered["target"] == town and entered["position"] != town
        assert entered["after"]["position"] == entered["position"]
        assert [step["destination"]["map_id"] for step in entered["route"]] == ["BusStop", "Town"]
        arrived = await until(client, lambda s: (s["special"]["festival"] or {}).get("activity") == "eggFestival")
        assert arrived["special"]["festival"]["id"] == entered["after"]["festival_id"] == "festival_spring13"
        assert arrived["session_id"] == start["session_id"] and arrived["seq"] > start["seq"]
        festival_position = arrived["special"]["position"]["target"]
        already_inside = await call(client, arrived, "travel_to", target=festival_position)
        assert already_inside["status"] == "failed" and already_inside["reason"] == "player_busy", repr(already_inside)

        opened = await open_site(client, arrived, "festival_shop")
        shopping = await until(client, lambda s: (s["menu_state"] or {}).get("kind") == "shop")
        shop = shopping["menu_state"]
        offer = next(row for row in shop["shop"]["entries"] if row["item_id"] == SEED)
        price = offer["price"]
        assert price > 0 and offer["available"] and offer["supported"], offer
        operation = uuid4().hex
        args = dict(menu_id=shop["id"], offer_id=offer["id"], expected_unit_price=price, quantity=len(PLOTS))
        bought = await success(client, shopping, "shop_buy", operation_id=operation, **args)
        # Replay the same operation as if the host lost the first response.
        replay = await success(client, shopping, "shop_buy", operation_id=operation, **args)
        assert replay == bought
        purchased = await until(client, lambda s: s["seq"] > shopping["seq"])
        money_before = shopping["special"]["position"]["money"]
        money_after = purchased["special"]["position"]["money"]
        assert money_before - money_after == price * len(PLOTS)
        assert count(purchased, SEED) - count(shopping, SEED) == len(PLOTS)
        await success(client, purchased, "special_close", menu_id=shop["id"])

        at_festival = await until(client, lambda s: s["menu_state"] is None)
        await open_site(client, at_festival, "festival_exit")
        confirming = await until(client, lambda s: any(
            option["id"] == "confirm" and option["available"]
            for option in (s["special"]["menu"] or {}).get("options", [])
        ))
        left = await success(client, confirming, "special_choose",
                             menu_id=confirming["special"]["menu"]["id"], option_id="confirm")
        farm = await until(client, lambda s: s["map_id"] == "Farm" and s["special"]["position"]["ready"])
        assert farm["special"]["festival"] is None and farm["game_date"] == start["game_date"]
        assert 2200 <= farm["game_time"] < 2600

        _, plots_before = await read_plots(client)
        for plot, before in zip(PLOTS, plots_before, strict=True):
            assert before["has_hoe_dirt"] and before["crop"] is None and before["watered"] is False, before
            await success(client, farm, "farm_plant", target=plot, seed_id=SEED)
            await success(client, farm, "farm_water", target=plot)
        done, plots_after = await read_plots(client)
        assert done["save_key"] == start["save_key"] and done["game_date"] == start["game_date"]
        assert farm["game_time"] <= done["game_time"] < 2600
        assert count(done, SEED) == count(shopping, SEED)
        for planted in plots_after:
            assert planted["crop"]["crop_id"] == "745" and planted["watered"] is True, planted
        print("Spring 13", {
            "entry": entered["reason"], "entry_position": entered["position"],
            "festival_id": entered["after"]["festival_id"], "festival_position": festival_position,
            "already_inside": already_inside["reason"], "shop": opened["after"]["menu"]["object_id"],
            "price": price, "wallet": [money_before, money_after], "quantity": len(PLOTS),
            "seed_count": [count(shopping, SEED), count(purchased, SEED), count(done, SEED)],
            "purchase_operation": operation, "exit": left["after"]["position"]["target"], "plots": PLOTS,
            "sequences": [start["seq"], arrived["seq"], shopping["seq"], purchased["seq"], farm["seq"], done["seq"]],
            "times": [start["game_time"], farm["game_time"], done["game_time"]],
        })
