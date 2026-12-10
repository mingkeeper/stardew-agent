"""P7 MCP mutations on the isolated P7Test save."""

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from .test_navigation import _client, anyio_backend

pytestmark = [pytest.mark.live, pytest.mark.anyio]


@pytest.fixture(autouse=True)
def isolated_save():
    if os.environ.get("STARDEW_P7_LIVE") != "1" or not os.environ.get("STARDEW_P7_FIXTURE_REQUEST"):
        pytest.skip("requires the isolated P7 fixture and its request path")


async def prepare(scene):
    path = Path(os.environ["STARDEW_P7_FIXTURE_REQUEST"])
    staged = path.with_suffix(".tmp")
    staged.write_text(scene)
    staged.replace(path)
    async with asyncio.timeout(8):
        while path.exists():
            await asyncio.sleep(0.05)


async def observe(client, predicate=lambda state: True):
    async with asyncio.timeout(10):
        while True:
            result = await client.call_tool("observe", {})
            assert not result.isError, result.structuredContent
            state = result.structuredContent["observation"]
            assert state["social"]["source"] == "game"
            if predicate(state):
                return state
            await asyncio.sleep(0.1)


async def action(client, state, name, op=None, **fields):
    result = await client.call_tool(name, {
        "session_id": state["session_id"], "control_epoch": state["control_epoch"],
        "operation_id": op or uuid4().hex, **fields,
    })
    assert result.structuredContent, result.content
    return result.structuredContent


async def close_menu(client):
    state = await observe(client, lambda current: current["menu"] is None or current["menu_state"]["closable"])
    if state["menu"] is not None:
        closed = await action(client, state, "menu_close", menu_id=state["menu_state"]["id"])
        assert closed["reason"] == "menu_closed", closed
    return await observe(client, lambda current: current["social"]["event_state"]["controllable"])


def abigail(state):
    return next(row for row in state["social"]["npcs"] if row["npc_id"] == "Abigail")


def quantity(state, slot):
    return next((item["quantity"] for item in state["inventory"]["items"] if item["slot"] == slot), 0)


def wallet(state):
    return state["wallet"]


def evidence(scene, **data):
    if path := os.environ.get("STARDEW_P7_EVIDENCE"):
        with Path(path).open("a", encoding="utf-8") as output:
            output.write(json.dumps({"scenario": scene, **data}, ensure_ascii=False) + "\n")


async def test_locate_talk_gift_limits_and_exact_slot():
    async with _client() as client:
        reference = await client.call_tool("npc_info", {"npc_id": "Pierre"})
        assert not reference.isError, reference.structuredContent
        facts = reference.structuredContent
        assert facts["source"] == "game_data" and facts["game_version"].startswith("1.6.15")
        assert facts["birthday"] == {"season": "spring", "day": 26} and facts["schedule_rules"]
        await prepare("social")
        initial = await observe(client, lambda state: abigail(state)["interactable"])
        person = abigail(initial)
        assert person["approach"]["map_id"] == "Town"
        await prepare("npc_moved")
        assert (await action(client, initial, "talk_to", npc_id="Abigail",
                             target=person["target"]))["reason"] == "npc_moved"
        now = await observe(client)
        talk = await action(client, now, "talk_to", npc_id="Abigail", target=abigail(now)["target"])
        assert talk["reason"] == "talked", json.dumps(talk)
        assert abigail(await observe(client))["talked_today"]
        now = await close_menu(client)
        gift_args = {"npc_id": "Abigail", "target": abigail(now)["target"], "slot": 4, "item_id": "(O)24", "quality": 2}
        op = uuid4().hex
        gift = await action(client, now, "give_gift", op, **gift_args)
        assert gift["reason"] == "gift_given", json.dumps(gift)
        assert await action(client, now, "give_gift", op, **gift_args) == gift
        assert (await action(client, now, "give_gift", op, **{**gift_args, "slot": 3}))["reason"] == "operation_conflict"
        after = await close_menu(client)
        assert quantity(after, 3) == quantity(now, 3) and quantity(after, 4) == quantity(now, 4) - 1
        assert abigail(after)["gifts_today"] == 1
        assert (await action(client, after, "give_gift", **gift_args))["reason"] == "daily_gift_limit"
        await prepare("weekly_limit")
        assert (await action(client, after, "give_gift", **gift_args))["reason"] == "weekly_gift_limit"
        evidence("talk_and_gift", before_seq=now["seq"], after_seq=after["seq"], gift=gift, talk=talk)


async def test_board_delivery_and_claim_once():
    async with _client() as client:
        await prepare("social")
        await prepare("board")
        board = await observe(client, lambda state: state["social"]["quest_offer"] is not None)
        offer = board["social"]["quest_offer"]
        accepted = await action(client, board, "quest_accept", page_id=offer["page_id"], quest_id=offer["quest_id"])
        assert accepted["reason"] == "quest_accepted", accepted
        before = await close_menu(client)
        delivered = await action(client, before, "quest_deliver", quest_id=offer["quest_id"], npc_id="Abigail",
                                 target=abigail(before)["target"], slot=4, quality=2, item_id="(O)24")
        assert delivered["reason"] == "quest_delivered", delivered
        complete = await close_menu(client)
        assert quantity(before, 4) - quantity(complete, 4) == 2
        op = uuid4().hex
        claimed = await action(client, complete, "quest_claim", op, quest_id=offer["quest_id"])
        assert claimed["reason"] == "reward_claimed" and claimed["after"]["gold_gained"] > 0, claimed
        assert await action(client, complete, "quest_claim", op, quest_id=offer["quest_id"]) == claimed
        assert (await action(client, complete, "quest_claim", quest_id=offer["quest_id"]))["reason"] == "already_claimed"
        assert wallet(await observe(client)) - wallet(complete) == claimed["after"]["gold_gained"]
        evidence("quest", accepted=accepted, delivered=delivered, claimed=claimed)


async def test_letter_quest_offer():
    async with _client() as client:
        await prepare("social")
        await prepare("letter")
        state = await observe(client, lambda current: current["social"]["quest_offer"] is not None)
        offer = state["social"]["quest_offer"]
        assert offer["quest_id"] == "quest:26"
        accepted = await action(client, state, "quest_accept", quest_id=offer["quest_id"], page_id=offer["page_id"])
        assert accepted["reason"] == "quest_accepted", accepted
        assert any(quest["source"] == "journal" and quest["quest_id"] == offer["quest_id"]
                   for quest in (await observe(client))["social"]["quests"])
        evidence("letter", accepted=accepted)


async def test_f8_during_npc_approach_preserves_gift():
    async with _client() as client:
        await prepare("social")
        await prepare("distant_npc")
        state = await observe(client, lambda current: abigail(current)["interactable"])
        op = uuid4().hex
        args = {"npc_id": "Abigail", "target": abigail(state)["target"], "slot": 4, "item_id": "(O)24", "quality": 2}
        pending = asyncio.create_task(action(client, state, "give_gift", op, **args))
        await observe(client, lambda current: current["player"]["x"] != state["player"]["x"])
        await prepare("takeover")
        cancelled = await pending
        assert cancelled["status"] == "cancelled" and cancelled["reason"] == "player_takeover", cancelled
        after = await observe(client)
        assert after["control_epoch"] == state["control_epoch"] + 1
        assert quantity(after, 4) == quantity(state, 4) and abigail(after)["gifts_today"] == 0
        assert await action(client, state, "give_gift", op, **args) == cancelled
        evidence("takeover", cancelled=cancelled)


async def test_event_choice_restores_control():
    async with _client() as client:
        await prepare("social")
        await prepare("event")
        start = await observe(client, lambda state: any(option["available"] for option in state["social"]["event_state"]["options"]))
        event = start["social"]["event_state"]
        assert len(event["options"]) == 2 and not event["controllable"]
        selected = await action(client, start, "event_choose", page_id=event["page_id"], choice_id=event["options"][1]["id"])
        assert selected["reason"] == "event_page_changed" and selected["after"]["text"] == "P7-second", selected
        branch = await observe(client)
        next_page = branch["social"]["event_state"]
        ended = await action(client, branch, "event_choose", page_id=next_page["page_id"], choice_id="continue")
        assert ended["reason"] == "event_finished", ended
        assert (await observe(client))["social"]["event_state"]["controllable"]
        evidence("event_branch", selected=selected, ended=ended)


async def test_community_center_bundle():
    async with _client() as client:
        await prepare("bundle")
        start = await observe(client, lambda state: state["social"]["progression"]["bundle_page"] is not None)
        page = start["social"]["progression"]["bundle_page"]
        bundle, ingredient = next(
            (bundle, ingredient) for bundle in page["bundles"] for ingredient in bundle["ingredients"]
            if ingredient["item_id"] in {"24", "(O)24"} and not ingredient["complete"]
        )
        donation = await action(client, start, "bundle_donate", page_id=page["page_id"], bundle_id=bundle["bundle_id"],
                                ingredient_index=ingredient["ingredient_index"], slot=4, item_id="(O)24", quality=0)
        assert donation["reason"] == "bundle_donated", json.dumps(donation)
        funded = await observe(client)
        assert quantity(start, 4) - quantity(funded, 4) == ingredient["quantity"]
        evidence("community_center", donation=donation)


async def test_joja_project():
    async with _client() as client:
        await prepare("joja")
        joja = await observe(client, lambda state: state["social"]["progression"]["joja_page_id"] is not None)
        progress = joja["social"]["progression"]
        assert progress["route"] == "joja" and not progress["community_center_available"]
        project = next(project for project in progress["projects"] if project["project_id"] == "Vault")
        purchase = await action(client, joja, "joja_purchase", page_id=progress["joja_page_id"],
                                project_id="Vault", price=project["price"])
        assert purchase["reason"] == "project_purchased", purchase
        after = await observe(client)
        assert wallet(joja) - wallet(after) == project["price"]
        assert next(p for p in after["social"]["progression"]["projects"] if p["project_id"] == "Vault")["purchased"]
        evidence("joja", purchase=purchase)


async def test_boat_locked_and_island_arrival():
    async with _client() as client:
        await prepare("social")
        await prepare("locked")
        start = await observe(client)
        locked = await action(client, start, "island_depart", price=1000,
                              target={key: start["player"][key] for key in ("map_id", "x", "y")})
        assert locked["reason"] == "island_locked", locked
        await prepare("boat")
        dock = await observe(client, lambda state: state["social"]["progression"]["island"]["ticket_target"] is not None
                             and state["social"]["progression"]["island"]["controllable"])
        boat = dock["social"]["progression"]["island"]
        arrived = await action(client, dock, "island_depart", target=boat["ticket_target"], price=boat["ticket_price"])
        assert arrived["reason"] == "island_arrived", arrived
        after = await observe(client)
        assert after["map_id"] == "IslandSouth" and wallet(dock) - wallet(after) == boat["ticket_price"]
        evidence("island", locked=locked, arrived=arrived)
