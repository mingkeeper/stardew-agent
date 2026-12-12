"""Exercise the independent donation goal on SeasonLoop's real SQLite journal."""

from copy import deepcopy

import pytest

from stardew_agent.season_loop import SeasonLoop
from stardew_agent.season_spring_foraging import SPRING_FORAGING_METRIC, make_spring_foraging_policy

from test_mcp_server import anyio_backend
from test_season_community_center import PLAN

pytestmark = pytest.mark.anyio

DAY = "Spring 8, Year 1"
CENTER = "CommunityCenter"
ITEMS = ("(O)16", "(O)18", "(O)20", "(O)22")
ONION = "(O)399"
BUNDLE = 13
NOTE = {"map_id": CENTER, "x": 14, "y": 23}
OBJECT = "bundle_note:14:23"
GOALS = {**PLAN, "source_text": "巫师解读后完成春季采集包，背包每种留一份",
         "start_date": "Spring 5, Year 1", "end_date": "Spring 12, Year 1",
         "goals": [{**PLAN["goals"][0], "id": "spring_bundle", "deadline": "Spring 10, Year 1",
                    "success": [{"metric": SPRING_FORAGING_METRIC, "operator": "eq", "value": True}]}]}


def tile(map_id, x=1, y=2):
    return {"map_id": map_id, "x": x, "y": y}


def item(slot, item_id, quantity, quality=0):
    return {"slot": slot, "item_id": item_id, "quantity": quantity, "quality": quality}


class CraftsRoom:
    def __init__(self):
        self.place = "WizardHouse"
        self.seq = 0
        self.day = DAY
        self.flags = [False] * 4
        self.ingredients = [{"ingredient_index": i, "item_id": name, "quantity": 1, "quality": 0,
                             "complete": False, "category": None, "preserves_id": None}
                            for i, name in enumerate(ITEMS)]
        self.bag = {i: item(i, name, 2) for i, name in enumerate((*ITEMS, ONION))}
        self.writes = []
        self.menu = self.detail = False
        self.wrong_delta = self.joja = self.preflight_stock_change = False
        self.can_donate = self.wizard = self.deciphered = True
        self.disconnect = None
        self.lose_observe = False

    @property
    def page_id(self):
        return "details" if self.detail else "overview"

    async def call(self, tool, args):
        if tool == "observe":
            if self.lose_observe:
                self.lose_observe = False
                raise ConnectionError("lost first observation after the native donation")
            self.seq += 1
            if self.preflight_stock_change and self.seq == 2:
                self.bag[0]["quantity"] = 1
            routes = {"WizardHouse": "Forest", "Forest": "Farm", "Farm": "BusStop", "BusStop": "Town",
                      "Town": CENTER}
            target = tile(routes[self.place]) if self.place in routes else None
            entries = deepcopy(self.ingredients)
            for entry in entries:
                entry["complete"] = self.flags[entry["ingredient_index"]]
            page = {"page_id": self.page_id, "bundle_id": BUNDLE if self.detail else None,
                    "can_donate": self.can_donate,
                    "bundles": [{"bundle_id": BUNDLE, "name": "Localized Bundle", "complete": all(self.flags),
                                 "ingredients": entries}]} if self.menu else None
            return {"ok": True, "observation": deepcopy({
                "seq": self.seq, "session_id": "original-load", "control_epoch": 1, "save_key": "synthetic",
                "game_date": self.day, "game_time": 1130, "map_id": self.place,
                "inventory": {"items": list(self.bag.values()), "capacity": 12},
                "player": {**tile(self.place), "farmer_id": "forager"},
                "social": {"event_state": {"active": False, "controllable": not self.menu}, "progression": {
                    "community_center_available": True, "community_center_wizard_intro_seen": self.wizard,
                    "community_center_scroll_deciphered": self.deciphered, "route": "joja" if self.joja else "undecided",
                    "joja_member": self.joja, "bundle_page": page,
                    "bundle_progress": {str(BUNDLE): self.flags + [all(self.flags)] * 8},
                }},
                "menu": "JunimoNoteMenu" if self.menu else None,
                "menu_state": {"id": self.page_id, "kind": "JunimoNoteMenu", "object_id": OBJECT} if self.menu else None,
                "exits": [{"available": True, "target": tile(self.place), "destination": target}] if target else [],
                "interactions": [{"id": OBJECT, "kind": "bundle_note", "target": NOTE, "available": True}]
                if self.place == CENTER else [],
                "tiles": [{**row, "same_frame": True} for row in args.get("targets", []) if row["map_id"] == self.place],
            })}
        self.writes.append((tool, dict(args)))
        receipt = {"status": "succeeded", **{key: args[key] for key in ("operation_id", "control_epoch", "session_id")}}
        if tool == "travel_to":
            self.place = args["target"]["map_id"]
        elif tool == "interact":
            assert args["target"] == NOTE and args["object_id"] == OBJECT
            self.menu = True
        else:
            assert tool == "bundle_donate" and args["page_id"] == self.page_id and args["bundle_id"] == BUNDLE
            index, slot = args["ingredient_index"], args["slot"]
            assert not self.flags[index] and args["item_id"] == ITEMS[index]
            before = dict(self.bag[slot])
            assert before["item_id"] == args["item_id"] and before["quality"] == args["quality"]
            left = before["quantity"] - self.ingredients[index]["quantity"] + int(self.wrong_delta)
            after = {**before, "quantity": left} if left else item(slot, None, 0, None)
            if left:
                self.bag[slot] = after
            else:
                self.bag.pop(slot)
            self.flags[index] = True
            self.detail = True
            common = {"bundle_id": BUNDLE, "ingredient_index": index}
            receipt.update(reason="bundle_donated", before={**common, "complete": False, "slot": before},
                           after={**common, "complete": True, "slot": after})
            if self.disconnect == "receipt":
                raise ConnectionError("lost the original donation receipt")
            if self.disconnect == "observe":
                self.disconnect, self.lose_observe = None, True
        return receipt

    async def run(self, path, plan=GOALS):
        decide, call, report = make_spring_foraging_policy(self.call, run_id="forage", goal_id="spring_bundle")
        loop = SeasonLoop(call, path, run_id="forage", decide=decide, observe_interval=0)
        return report(await loop.run(plan), loop.records())


def donations(world):
    return [args for tool, args in world.writes if tool == "bundle_donate"]


async def test_wizard_to_four_verified_donations_never_donates_onion_or_replays(tmp_path):
    world, path = CraftsRoom(), tmp_path / "spring.sqlite"
    result = await world.run(path)
    assert result["status"] == "completed" and result["bundle_complete"], result
    assert [row["item_id"] for row in result["donations"]] == list(ITEMS)
    assert [action["item_id"] for action in donations(world)] == list(ITEMS)
    assert all(world.bag[i]["quantity"] == 1 for i in range(4)) and world.bag[4]["quantity"] == 2
    assert all(action["quantity"] == 1 for action in result["donations"])
    assert [args["target"]["map_id"] for tool, args in world.writes if tool == "travel_to"] == [
        "Forest", "Farm", "BusStop", "Town", CENTER,
    ]
    assert await world.run(path) == result and len(donations(world)) == 4
    assert "reward" not in result


async def test_uses_actual_quality_and_quantity_and_keeps_one_in_another_stack(tmp_path):
    world = CraftsRoom()
    world.flags[1:] = [True] * 3
    world.ingredients[0].update(quality=2, quantity=2)
    world.bag[0] = item(0, ITEMS[0], 1, 0)
    world.bag[5] = item(5, ITEMS[0], 2, 2)
    world.bag[6] = item(6, ITEMS[0], 2, 4)
    result = await world.run(tmp_path / "quality.sqlite")
    assert result["status"] == "completed" and result["donations"][0]["quantity"] == 2, result
    [action] = donations(world)
    assert action["slot"] == 5 and action["quality"] == 2
    assert 5 not in world.bag and world.bag[0]["quantity"] == 1 and world.bag[6]["quantity"] == 2


@pytest.mark.parametrize(("change", "expected"), [
    ("onion", "ingredients_missing"), ("keep_one", "keep_one"),
    ("quality", "ingredients_missing"), ("split", "single_stack_required"),
])
async def test_reports_the_unmet_requirements_before_spending_any_stack(tmp_path, change, expected):
    world = CraftsRoom()
    if change == "onion":
        world.bag[2] = item(2, ONION, 12)
    elif change == "keep_one":
        world.bag[2]["quantity"] = 1
    elif change == "quality":
        world.ingredients[2]["quality"] = 2
    else:
        world.ingredients[2]["quantity"] = 2
        world.bag[2]["quantity"] = 1
        world.bag[5] = item(5, ITEMS[2], 1)
        world.bag[6] = item(6, ITEMS[2], 1)
    result = await world.run(tmp_path / "missing.sqlite")
    assert result["reason"] == "spring_foraging_missing_items" and not donations(world), result
    [missing] = result["missing"]
    assert missing["reason"] == expected and missing["item_id"] == ITEMS[2] and missing["reserve"] == 1


@pytest.mark.parametrize(("condition", "reason"), [
    ("no_opt_in", "spring_foraging_not_authorized"),
    ("wizard_not_seen", "spring_foraging_access_unverified"),
    ("decipher_unknown", "spring_foraging_access_unverified"),
    ("joja", "spring_foraging_access_unverified"),
    ("expired", "spring_foraging_outside_dates"),
    ("wrong_bundle", "spring_foraging_bundle_unavailable"),
    ("not_ready", "menu_not_ready"),
])
async def test_unproven_unlock_or_page_never_donates(tmp_path, condition, reason):
    world = CraftsRoom()
    plan = deepcopy(GOALS)
    if condition == "no_opt_in":
        plan["goals"][0]["success"][0]["metric"] = "unsupported_bundle_donated"
    elif condition == "wizard_not_seen":
        world.wizard = False
    elif condition == "decipher_unknown":
        world.deciphered = None
    elif condition == "joja":
        world.joja = True
    elif condition == "expired":
        world.day = "Spring 11, Year 1"
    elif condition == "wrong_bundle":
        world.ingredients[0]["item_id"] = ONION
    else:
        world.can_donate = False
    result = await world.run(tmp_path / "unavailable.sqlite", plan)
    assert result["status"] == "paused" and result["reason"] == reason, result
    assert not donations(world)
    if condition not in {"wrong_bundle", "not_ready"}:
        assert not world.writes


@pytest.mark.parametrize("part", ["receipt", "observe"])
async def test_reconnect_continues_only_when_original_receipt_is_persisted(tmp_path, part):
    world, path = CraftsRoom(), tmp_path / "interrupted.sqlite"
    world.disconnect = part
    result = await world.run(path)
    assert result["reason"] == "disconnected" and len(donations(world)) == 1
    result = await world.run(path)
    if part == "receipt":
        assert result["reason"] == "spring_foraging_receipt_missing" and len(donations(world)) == 1
    else:
        assert result["status"] == "completed" and len(donations(world)) == 4
        assert len({row["operation_id"] for row in result["donations"]}) == 4


async def test_wrong_inventory_delta_does_not_authorize_the_next_donation(tmp_path):
    world = CraftsRoom()
    world.wrong_delta = True
    result = await world.run(tmp_path / "wrong-delta.sqlite")
    assert result["status"] == "paused" and result["reason"] == "spring_foraging_donation_unverified", result
    assert len(donations(world)) == 1


async def test_last_preflight_checks_the_still_reserved_item(tmp_path):
    world = CraftsRoom()
    world.place, world.menu, world.preflight_stock_change = CENTER, True, True
    result = await world.run(tmp_path / "preflight.sqlite")
    assert result["reason"] == "spring_foraging_preflight_changed" and world.writes == []


async def test_already_complete_native_bundle_does_not_claim_rewards(tmp_path):
    world = CraftsRoom()
    world.place, world.menu, world.flags = CENTER, True, [True] * 4
    result = await world.run(tmp_path / "already.sqlite")
    assert result["status"] == "completed" and result["bundle_complete"]
    assert result["donations"] == [] and world.writes == []


async def test_first_observation_of_completion_after_goal_deadline_is_not_on_time(tmp_path):
    world = CraftsRoom()
    world.place, world.menu, world.flags = CENTER, True, [True] * 4
    world.day = "Spring 11, Year 1"  # the plan still runs through Spring 12
    result = await world.run(tmp_path / "late-first.sqlite")
    assert result["status"] == "paused" and result["reason"] == "spring_foraging_outside_dates", result
    assert "bundle_complete" not in result and world.writes == []


async def test_recovery_after_deadline_preserves_original_completion_without_replay(tmp_path):
    world, path = CraftsRoom(), tmp_path / "on-time.sqlite"
    world.day = GOALS["goals"][0]["deadline"]
    initial = await world.run(path)
    assert initial["status"] == "completed" and initial["bundle_complete"], initial
    writes = list(world.writes)
    world.day, world.menu, world.place = "Spring 11, Year 1", False, "Farm"

    resumed = await world.run(path)
    assert resumed["status"] == "completed" and resumed["bundle_complete"], resumed
    assert resumed["game_date"] == world.day and resumed["completion_date"] == GOALS["goals"][0]["deadline"]
    assert resumed["completion_ref"] == initial["completion_ref"]
    assert resumed["donations"] == initial["donations"] and world.writes == writes


async def test_legacy_late_completion_record_is_not_accepted_on_recovery(tmp_path):
    world, path = CraftsRoom(), tmp_path / "legacy-late.sqlite"
    world.place, world.menu, world.flags = CENTER, True, [True] * 4
    world.day = "Spring 11, Year 1"

    async def legacy_decide(*_):
        return None

    legacy = SeasonLoop(world.call, path, run_id="forage", decide=legacy_decide, observe_interval=0)
    assert (await legacy.run(GOALS))["status"] == "completed"
    result = await world.run(path)
    assert result["status"] == "paused" and result["reason"] == "spring_foraging_outside_dates", result
    assert "bundle_complete" not in result and world.writes == []
