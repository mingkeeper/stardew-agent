import asyncio
from dataclasses import replace
from uuid import uuid4

from stardew_agent.backends.agentcontrol import _build_observation
from stardew_agent.backends.fake import FakeBackend
from stardew_agent.contracts import ActionRequest, TileRef
from stardew_agent.skills.farming import run_action


def test_older_bridge_omits_social_and_new_bridge_keeps_same_frame_state():
    payload = {"player": {"farmer_id": "farmer", "map_id": "Town", "x": 4, "y": 5}}
    assert "social" not in _build_observation(payload).to_dict()
    payload["social"] = {"source": "game", "npcs": [{"npc_id": "Abigail"}], "quests": []}
    assert _build_observation(payload).to_dict()["social"] == payload["social"]


def request(game, command, target=None, **args):
    return ActionRequest(command, game.observe().session_id, game.epoch, uuid4().hex, target, action_args=args)


def submit(game, action):
    receipt = game.action(action)
    return game.action(action, poll=True) if receipt["status"] == "running" else receipt


def test_talk_and_gift_bind_person_and_slot_with_retry():
    game = FakeBackend()
    here = TileRef(**game.npc["target"])
    talk = request(game, "talk_to", here, npc_id="Abigail")
    game.npc["target"]["x"] += 1
    assert submit(game, talk)["reason"] == "npc_moved"
    game.npc["target"] = here.to_dict()
    assert submit(game, replace(talk, operation_id="again"))["reason"] == "talked"
    assert game.observe().social["npcs"][0]["talked_today"]

    gift = request(game, "give_gift", here, npc_id="Abigail", slot=4, item_id="(O)24", quality=2)
    assert submit(game, replace(gift, operation_id="wrong-quality", action_args={**gift.action_args, "quality": 0}))[
        "reason"] == "slot_changed"
    receipt = submit(game, gift)
    assert receipt["reason"] == "gift_given"
    assert receipt["before"]["slot"]["quantity"] - receipt["after"]["slot"]["quantity"] == 1
    assert submit(game, gift) == receipt
    assert submit(game, replace(gift, action_args={**gift.action_args, "slot": 3}))["reason"] == "operation_conflict"
    assert submit(game, replace(gift, operation_id="daily"))["reason"] == "daily_gift_limit"
    game.npc.update(gifts_today=0, gifts_this_week=2)
    assert submit(game, replace(gift, operation_id="weekly"))["reason"] == "weekly_gift_limit"
    assert {item.slot: item.quantity for item in game.inventory.items if item.item_id == "(O)24"} == {3: 2, 4: 2}


def test_quest_accept_deliver_and_claim_only_once():
    game = FakeBackend()
    game.social_page = "board"
    accept = request(game, "quest_accept", quest_id="board:0", page_id="board")
    assert submit(game, replace(accept, operation_id="stale", action_args={
        **accept.action_args, "page_id": "old",
    }))["reason"] == "stale_menu"
    assert submit(game, accept)["reason"] == "quest_accepted"
    game.social_page = None
    here = TileRef(**game.npc["target"])
    give = request(game, "give_gift", here, npc_id="Abigail", slot=4, item_id="(O)24", quality=2)
    assert submit(game, give)["reason"] == "quest_intercepts_gift"
    delivery = request(game, "quest_deliver", here, quest_id="board:0", **give.action_args)
    game.quest["days_left"] = 0
    assert submit(game, replace(delivery, operation_id="expired"))["reason"] == "delivery_requirements_changed"
    game.quest["days_left"] = 1
    assert submit(game, delivery)["reason"] == "quest_delivered"
    claim = request(game, "quest_claim", quest_id="board:0")
    receipt = submit(game, claim)
    assert receipt["after"]["wallet"] - receipt["before"]["wallet"] == 105
    assert submit(game, claim) == receipt
    assert submit(game, replace(claim, operation_id="fresh-claim"))["reason"] == "already_claimed"
    assert game.wallet == 605


def test_event_bundle_joja_and_unlock_state():
    game = FakeBackend()
    game.event_active, game.social_page = True, "event"
    event = request(game, "event_choose", page_id="event", choice_id="response:0")
    assert submit(game, replace(event, operation_id="unknown", action_args={
        **event.action_args, "choice_id": "response:9",
    }))["reason"] == "invalid_event_choice"
    assert submit(game, event)["after"]["social"]["event_state"]["controllable"]

    game.social_page = "bundle"
    bundle = request(game, "bundle_donate", page_id="bundle", bundle_id=0, ingredient_index=0,
                     slot=3, item_id="(O)24", quality=0)
    assert submit(game, bundle)["after"]["social"]["progression"]["bundle_progress"] == {"0": [True]}
    game.joja_member = True
    assert submit(game, replace(bundle, operation_id="joja-route"))["reason"] == "bundle_unavailable"
    game.social_page = "joja"
    purchase = request(game, "joja_purchase", page_id="joja", project_id="Vault", price=40000)
    assert submit(game, replace(purchase, operation_id="low-wallet"))["reason"] == "insufficient_funds"
    game.wallet = 42000
    assert submit(game, purchase)["after"]["wallet"] == 2000

    game.social_page = None
    gate = TileRef("BoatTunnel", 4, 8)
    game.player = replace(game.player, ref=gate)
    boat = request(game, "island_depart", gate, price=1000)
    assert submit(game, replace(boat, operation_id="locked"))["reason"] == "island_locked"
    game.boat_repaired = True
    arrived = submit(game, boat)
    assert arrived["reason"] == "island_arrived"
    assert arrived["position"]["map_id"] == game.observe().player.ref.map_id == "IslandSouth"
    assert arrived["after"]["wallet"] == 1000


def test_response_lost_after_social_mutation_resolves_by_receipt():
    game = FakeBackend()
    here = TileRef(**game.npc["target"])
    sent = request(game, "give_gift", here, npc_id="Abigail", slot=4, item_id="(O)24", quality=2)
    receipt = submit(game, sent)
    args = sent.to_dict()
    assert asyncio.run(run_action(game, sent.command, {**args, **args["action_args"]})) == receipt
