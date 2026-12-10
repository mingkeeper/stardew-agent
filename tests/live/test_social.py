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
        gift_args = {"npc_id": "Abigail", "target": abigail(now)["target"], "slot": 4.0, "item_id": "(O)24", "quality": 2.0}
        op = uuid4().hex
        gift = await action(client, now, "give_gift", op, **gift_args)
        assert gift["reason"] == "gift_given", json.dumps(gift)
        assert await action(client, now, "give_gift", op, **gift_args) == gift
        assert (await action(client, now, "give_gift", op, **{**gift_args, "slot": 3}))["reason"] == "operation_conflict"
        after = await close_menu(client)
        assert quantity(after, 3) == quantity(now, 3) and quantity(after, 4) == quantity(now, 4) - 1
        assert abigail(after)["gifts_today"] == 1
        for reason in ("daily_gift_limit", "weekly_gift_limit"):
            if reason == "weekly_gift_limit":
                await prepare("weekly_limit")
            before_limit = await observe(client)
            assert (await action(client, before_limit, "give_gift", **gift_args))["reason"] == reason
            after_limit = await observe(client)
            assert after_limit["inventory"] == before_limit["inventory"]
            for key in ("gifts_today", "gifts_this_week", "friendship_points"):
                assert abigail(after_limit)[key] == abigail(before_limit)[key]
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
        quest = next(row for row in before["social"]["quests"] if row["quest_id"] == offer["quest_id"])
        assert quest["status"] == "active" and quest["days_left"] == 2
        delivered = await action(client, before, "quest_deliver", quest_id=offer["quest_id"], npc_id="Abigail",
                                 target=abigail(before)["target"], slot=4, quality=2, item_id="(O)24")
        assert delivered["reason"] == "quest_delivered", delivered
        complete = await close_menu(client)
        assert quantity(before, 4) - quantity(complete, 4) == 2
        op = uuid4().hex
        claimed = await action(client, complete, "quest_claim", op, quest_id=offer["quest_id"])
        assert claimed["reason"] == "reward_claimed" and claimed["after"]["gold_gained"] == 105, claimed
        assert await action(client, complete, "quest_claim", op, quest_id=offer["quest_id"]) == claimed
        assert (await action(client, complete, "quest_claim", quest_id=offer["quest_id"]))["reason"] == "already_claimed"
        assert wallet(await observe(client)) - wallet(complete) == 105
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
        town = await observe(client, lambda state: state["map_id"] == "Town")
        entrance = next(row for row in town["exits"] if row["destination"]["map_id"] == "CommunityCenter")
        assert not entrance["available"]
        denied = await action(client, town, "travel_to", target=entrance["destination"])
        assert denied["reason"] == "exit_closed" and denied["position"]["map_id"] == "Town", denied
        await prepare("bundle_unlock")
        town = await observe(client, lambda state: state["social"]["event_state"]["controllable"])
        entrance = next(row for row in town["exits"] if row["destination"]["map_id"] == "CommunityCenter")
        assert entrance["available"]
        arrival = await action(client, town, "interact", target=entrance["target"], object_id=entrance["id"])
        assert arrival["reason"] == "location_changed" and arrival["position"]["map_id"] == "CommunityCenter", arrival
        inside = await observe(client, lambda state: state["social"]["event_state"]["controllable"])
        note = next(row for row in inside["interactions"] if row["kind"] == "bundle_note"
                    and row["target"]["x"] < 22 and row["target"]["y"] < 11)
        opened = await action(client, inside, "interact", target=note["target"], object_id=note["id"])
        assert opened["reason"] == "menu_opened", opened

        donations = []
        for slot, item_id in ((4, "(O)24"), (5, "(O)188")):
            state = await observe(client, lambda current: current["social"]["progression"]["bundle_page"] is not None)
            page = state["social"]["progression"]["bundle_page"]
            bundle = next(bundle for bundle in page["bundles"] if bundle["bundle_id"] == 0)
            ingredient = next(ingredient for ingredient in bundle["ingredients"] if ingredient["item_id"] == item_id)
            donation = await action(client, state, "bundle_donate", page_id=page["page_id"], bundle_id=bundle["bundle_id"],
                                    ingredient_index=ingredient["ingredient_index"], slot=slot, item_id=item_id, quality=0)
            assert donation["reason"] == "bundle_donated", json.dumps(donation)
            donations.append(donation)
            detail = await observe(client)
            assert quantity(state, slot) - quantity(detail, slot) == ingredient["quantity"]
            page = detail["social"]["progression"]["bundle_page"]
            assert page["bundle_id"] == 0
            assert not next(bundle for bundle in page["bundles"] if bundle["bundle_id"] == 0)["complete"]
        back = await action(client, detail, "menu_close", menu_id=detail["menu_state"]["id"])
        assert back["reason"] == "menu_changed", back
        overview = await observe(client)
        assert overview["social"]["progression"]["bundle_page"]["bundle_id"] is None
        assert (await close_menu(client))["social"]["event_state"]["controllable"]
        evidence("community_center_native", entrance=arrival, note=opened, donations=donations, back=back)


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


@pytest.mark.parametrize("warp,reason", [("npc_warp", "npc_moved"), ("player_warp", "map_changed")])
async def test_social_approach_stops_after_map_change(warp, reason):
    async with _client() as client:
        await prepare("social")
        await prepare("distant_npc")
        baseline = await observe(client, lambda state: abigail(state)["interactable"])
        npc = abigail(baseline)
        pending = asyncio.create_task(action(client, baseline, "give_gift", npc_id=npc["npc_id"],
                                             target=npc["target"], slot=4, quality=2, item_id="(O)24"))
        await observe(client, lambda state: state["player"]["x"] != baseline["player"]["x"])
        await prepare(warp)
        refused = await pending
        assert refused["reason"] == reason, refused
        after = await observe(client, lambda state: state["map_id"] == ("Farm" if warp == "player_warp" else "Town"))
        assert quantity(after, 4) == quantity(baseline, 4) and abigail(after)["gifts_today"] == 0
        evidence(warp, stopped=refused)


async def test_sleeping_and_mounted_block_gifts_and_deliveries():
    async with _client() as client:
        await prepare("social")
        await prepare("board")
        board = await observe(client, lambda state: state["social"]["quest_offer"] is not None)
        offer = board["social"]["quest_offer"]
        assert (await action(client, board, "quest_accept", page_id=offer["page_id"], quest_id=offer["quest_id"]))[
            "reason"] == "quest_accepted"
        await close_menu(client)
        for fixture, reason in (("sleeping", "npc_unavailable"), ("mounted", "player_mounted")):
            await prepare(fixture)
            before = await observe(client)
            npc = abigail(before)
            assert not npc["interactable"]
            args = {"npc_id": npc["npc_id"], "target": npc["target"], "slot": 4, "quality": 2, "item_id": "(O)24"}
            gift = await action(client, before, "give_gift", **args)
            delivery = await action(client, before, "quest_deliver", quest_id=offer["quest_id"], **args)
            assert gift["reason"] == delivery["reason"] == reason, (gift, delivery)
            after = await observe(client)
            assert after["inventory"] == before["inventory"]
            assert after["social"]["quests"] == before["social"]["quests"]
            for key in ("gifts_today", "gifts_this_week", "friendship_points"):
                assert abigail(after)[key] == npc[key]
            evidence(fixture, gift=gift, delivery=delivery)
        await prepare("dismount")


async def test_only_matching_special_order_intercepts_gift():
    async with _client() as client:
        for scene, slot, item_id, expected in (
            ("special_other", 5, "(O)388", "gift_given"),
            ("special_abigail", 5, "(O)388", "quest_intercepts_gift"),
            ("special_abigail", 3, "(O)24", "gift_given"),
        ):
            await prepare("social")
            await prepare(scene)
            before = await observe(client, lambda state: abigail(state)["interactable"])
            receipt = await action(client, before, "give_gift", npc_id="Abigail", target=abigail(before)["target"],
                                   slot=slot, quality=0, item_id=item_id)
            assert receipt["reason"] == expected, json.dumps(receipt)
            after = await close_menu(client)
            assert quantity(before, slot) - quantity(after, slot) == (expected == "gift_given")
            evidence(scene, gift=receipt)
        await prepare("special_clear")


async def test_ticket_takeover_before_and_after_payment():
    async with _client() as client:
        await prepare("boat")
        dock = await observe(client, lambda state: state["social"]["progression"]["island"]["controllable"])
        boat = dock["social"]["progression"]["island"]
        args = {"target": boat["ticket_target"], "price": boat["ticket_price"]}
        poll = asyncio.create_task(action(client, dock, "island_depart", **args))
        await prepare("ticket_takeover_before")
        early = await poll
        assert (early["status"], early["reason"]) == ("cancelled", "player_takeover"), early
        assert early["after"]["ticket_phase"] == "awaiting_confirmation" and early["after"]["gold_spent"] == 0
        prompt_id = early["after"]["ticket_prompt"]["id"]
        prompt = await observe(client, lambda state: state["menu_state"] and any(
            option["available"] for option in state["menu_state"]["options"]))
        assert prompt["menu_state"]["id"] == prompt_id and wallet(prompt) == wallet(dock)
        no = next(option for option in prompt["menu_state"]["options"] if option["key"] == "No")
        assert (await action(client, prompt, "menu_choose", menu_id=prompt_id, option_id=no["id"]))[
            "reason"] == "menu_closed"
        ready = await observe(client, lambda state: state["social"]["progression"]["island"]["controllable"])
        poll = asyncio.create_task(action(client, ready, "island_depart", **args))
        await prepare("ticket_takeover_after")
        late = await poll
        assert (late["status"], late["reason"]) == ("unknown", "player_takeover"), late
        assert late["after"]["ticket_phase"] == "voyage_in_progress" and late["after"]["gold_spent"] == 1000
        async with asyncio.timeout(60):
            while True:
                arrived = await observe(client)
                if arrived["map_id"] == "IslandSouth" and arrived["social"]["event_state"]["controllable"]:
                    break
                await asyncio.sleep(.25)
        assert wallet(dock) - wallet(arrived) == 1000
        evidence("ticket_takeover", before_payment=early, after_payment=late,
                 landed=arrived["social"]["progression"]["island"])
