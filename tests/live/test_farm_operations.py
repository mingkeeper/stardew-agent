"""Opt-in acceptance against a restored, disposable farm. See docs/validation/farm-operations.md."""

import os
from uuid import uuid4

import pytest

from stardew_agent.farm_policy import amounts, source

from .test_navigation import _client, anyio_backend


pytestmark = [pytest.mark.live, pytest.mark.anyio]


def target(x, y, map_id="Farm"):
    return {"map_id": map_id, "x": x, "y": y}


def selected(data, item_id):
    return next(s for s in data["inventory"] if s["item_id"] == item_id and s["quality"] == 0 and not s["reserved"])


@pytest.mark.parametrize("profile", ["layout", "storage", "crops", "animals", "production"])
async def test_disposable_farm_work(profile):
    if (os.getenv("STARDEW_FARM_PROFILE") != profile or not os.getenv("STARDEW_BRIDGE_PORT")
            or not os.getenv("STARDEW_FARM_TEST_SAVE") or not os.getenv("STARDEW_FARM_TEST_SESSION")):
        pytest.skip("由验收方在独立副本设置场景、桥端口、专用存档标识和当次会话")
    async with _client() as client:
        async def call(name, **fields):
            reply = await client.call_tool(name, fields)
            assert not reply.isError, reply.structuredContent
            return reply.structuredContent

        initial = (await call("observe"))["observation"]
        assert str(initial["save_key"]) == os.environ["STARDEW_FARM_TEST_SAVE"]
        assert initial["session_id"] == os.environ["STARDEW_FARM_TEST_SESSION"] and initial["map_id"] == "Farm"
        layout = await call("farm_details", section="layout")
        identity = {k: initial[k] for k in ("session_id", "control_epoch")}
        assert all(layout[k] == value for k, value in identity.items())
        day, seq = layout["day"], layout["seq"]
        slots = layout["data"]["depot_slots"]
        assert slots == [target(x, y) for y in (20, 22) for x in range(69, 77)]
        assert len(layout["data"]["categories"]) == 8

        async def read():
            nonlocal seq
            response = await call("farm_details", section="operations")
            assert all(response[k] == value for k, value in identity.items())
            assert response["day"] == day and response["seq"] > seq
            seq = response["seq"]
            return response["data"]

        async def act(tile, task, **fields):
            args = dict(**identity, day=day, operation_id=uuid4().hex, target=tile, work=dict(task=task, **fields))
            result = await call("farm_work", **args)
            assert result["status"] == "succeeded"
            assert result == await call("farm_work", receipt_only=True, **args)
            print(profile, task, tile, result["reason"], result["before"], result["after"])
            return await read()

        start = await read()
        assert len(start["fields"]) == 594 and not start["busy"]
        if profile == "layout":
            assert all(box["target"] in slots for box in start["depot"]["chests"])
            return
        if profile == "storage":
            assert not start["depot"]["chests"] and not any(i["item_id"] == "(BC)130" for i in start["inventory"])
            assert amounts(start["inventory"])["(O)388:0"] == 50 and amounts(start["inventory"])["(O)24:0"] == 2
            tile = start["depot"]["candidates"]["produce"][0]
            product = selected(start, "(O)24")
            denied = await client.call_tool("farm_work", dict(**identity, day=day, operation_id=uuid4().hex,
                target=target(62, 20), work=dict(task="depot_expand", **source(product), wood_floor=0)))
            assert denied.isError and denied.structuredContent["reason"] == "farm_target_changed"
            expanded = await act(tile, "depot_expand", **source(product), wood_floor=0)
            box, = expanded["depot"]["chests"]
            assert box["target"] == tile and tile in slots and box["category"] == "produce"
            assert not amounts(expanded["inventory"])["(O)388:0"]
            deposited = await act(tile, "depot_deposit", **source(selected(expanded, "(O)24")),
                                  chest_id=box["chest_id"], quantity=2, merge_only=False)
            item, = deposited["depot"]["chests"][0]["items"]
            assert item["quantity"] == 2 and not amounts(deposited["inventory"])["(O)24:0"]
            restocked = await act(tile, "depot_withdraw", **source(item), chest_id=box["chest_id"],
                                  reserve_empty=1, quantity=1)
            assert amounts(restocked["inventory"])["(O)24:0"] == 1
            assert restocked["depot"]["chests"][0]["items"][0]["quantity"] == 1
        elif profile == "crops":
            tile = target(54, 19)

            def bed(data):
                return next(row for row in data["fields"] if row["target"] == tile)

            assert not start["rain"] and not bed(start)["blocked"] and not bed(start)["tilled"]
            assert start["season"] == "spring" and start["water"] > 0 and not bed(start)["obstacle"]
            tilled = await act(tile, "farm_till")
            assert bed(tilled)["tilled"]
            fertilized = await act(tile, "farm_fertilize", **source(selected(tilled, "(O)368")))
            assert bed(fertilized)["fertilizer"] in {"368", "(O)368"}
            seed = source(selected(fertilized, "(O)472"))
            seed["seed_id"] = seed.pop("item_id")
            planted = await act(tile, "farm_plant", **seed)
            assert bed(planted)["crop"]
            watered = await act(tile, "farm_water")
            assert bed(watered)["wet"] and watered["water"] == start["water"] - 1
        elif profile == "animals":
            coop = next(b for b in start["buildings"] if b["ready"] and b["kind"] == "coop")
            assert not coop["door_open"] and start["can_graze"]
            opened = await act(coop["animal_door"], "animal_door", building_id=coop["building_id"])
            assert next(b for b in opened["buildings"] if b["building_id"] == coop["building_id"])["door_open"]
            arrival = await call("travel_to", **identity, operation_id=uuid4().hex, target=coop["entry"])
            assert arrival["position"] == coop["entry"]
            house = await read()
            trough = next(t["target"] for t in house["troughs"] if not t["stocked"])
            fed = await act(trough, "animal_feed", **source(selected(house, "(O)178")))
            assert next(t["stocked"] for t in fed["troughs"] if t["target"] == trough)
            egg = next(item for item in fed["ground"] if item["item_id"] == "(O)176")
            picked = await act(egg["target"], "ground_collect", item_id=egg["item_id"], quality=egg["quality"])
            assert not any(o["target"] == egg["target"] for o in picked["ground"])
        else:
            tile = target(62, 20)

            def keg(data):
                return next(m for m in data["machines"] if m["target"] == tile and m["machine_id"] == "(BC)12")

            assert keg(start)["state"] == "ready" and keg(start)["output_id"] == "(O)348"
            collected = await act(tile, "machine_collect", machine_id="(BC)12", output_id="(O)348")
            assert keg(collected)["state"] == "idle"
            started = await act(tile, "machine_load", machine_id="(BC)12", quantity=1,
                                **source(selected(collected, "(O)400")))
            assert keg(started)["state"] == "processing"
            assert amounts(started["inventory"])["(O)400:0"] == amounts(start["inventory"])["(O)400:0"] - 1
        print(profile, "sample sequence", layout["seq"], seq)
