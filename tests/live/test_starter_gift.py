"""Claim the untouched vanilla starter gift in an isolated standard farm."""

import asyncio
import os
from uuid import uuid4

import pytest

from .test_navigation import _client, anyio_backend


pytestmark = [pytest.mark.live, pytest.mark.anyio]


async def test_starter_gift_claim_and_replay():
    if os.environ.get("STARDEW_M1_LIVE") != "starter_gift":
        pytest.skip("仅在独立原版标准新档载入农舍后设置 STARDEW_M1_LIVE=starter_gift")

    async with _client() as client:
        async def observe():
            response = await client.call_tool("observe", {})
            assert not response.isError, response.structuredContent
            return response.structuredContent["observation"]

        def seed_count(state):
            return sum(item["quantity"] for item in state["inventory"]["items"] if item["item_id"] == "(O)472")

        start = await observe()
        date = start["game_date"]
        assert (date["year"], date["season"], date["day"]) == (1, "spring", 1)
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
        assert claimed["before"] == {"item_id": "(O)472", "quantity": 0, "gift_present": True}
        assert claimed["after"] == {"item_id": "(O)472", "quantity": 15, "gift_present": False}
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
        assert seed_count(end) == 15
        assert all(entry["id"] != gift["id"] for entry in end["interactions"])
        assert end["save_key"] == start["save_key"] and end["seq"] > start["seq"]
