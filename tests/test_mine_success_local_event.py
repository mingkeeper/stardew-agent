"""A settled native action remains distinct from the next local protection event."""

from copy import deepcopy
from dataclasses import replace

import pytest

from test_mine_food_pending import recovering_with_cheese, settle_cheese
from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, terrain, tile


@pytest.mark.anyio
@pytest.mark.parametrize(("tool", "timing"), [
    ("mine_scythe", "active"), ("mine_scythe", "duplicate"), ("mine_scythe", "calm"),
    ("mine_scythe", "changed_duplicate"), ("mine_scythe", "reopen"),
    ("mine_scythe", "takeover"), ("mine_scythe", "missing_receipt"),
    ("mine_reward", "active"), ("mine_reward", "food"), ("mine_reward", "food_reopen"),
    ("mine_reward", "food_calm"), ("mine_reward", "wrong_binding"),
    ("mine_reward", "calm"), ("mine_reward", "unmarked_calm"),
    ("mine_transition", "active"), ("mine_transition", "calm"), ("mine_transition", "reopen"),
    ("mine_transition", "wrong_binding"), ("mine_transition", "takeover"), ("mine_transition", "reopen_takeover"),
    ("mine_node", "active"), ("mine_node", "calm"), ("mine_node", "reopen"),
])
async def test_native_completion_and_local_event_are_settled_separately(tmp_path, tool, timing):
    world = DescentWorld()
    food_event = timing in {"food", "food_reopen", "food_calm"}
    disconnect = timing in {"reopen", "reopen_takeover", "food_reopen"}
    floor = {"mine_scythe": 81, "mine_node": 82, "mine_reward": 82}.get(tool, 80)
    world.reenter(floor)
    state, watch = world.state, world.state["mine_survival"]
    state["mining"]["nodes"].clear()
    state["pickups"].clear()
    if tool != "mine_reward":
        state["mining"]["rewards"].clear()
    else:
        state["mining"]["rewards"] = [{"id": "coal_bag", "kind": "coal_bag", "target": tile(floor, 2, 1),
                                       "approach": tile(floor, 2, 0), "state": "available"}]
        world.ladder()
    watch.update(clearance_supported=True, min_health=30, interrupted_operation_id=None,
                 recovered_epoch=None, reason=None)
    if tool == "mine_node":
        state["player"].update(tile(82, 4, 6))
        state["tiles"] = [terrain(82, 4, y, "n" if y == 8 else ".") for y in range(6, 12)]
        mine = state["mining"]
        target = tile(82, 4, 8)
        mine["nodes"] = [{"id": "stone", "item_id": "(O)760", "target": target, "remaining_durability": 3}]
        mine["monsters"] = [{"id": "near", "health": 160, "target": tile(82, 4, 12)}]
        mine["engagement_node_routes"] = [{
            "visit_id": "visit-82", "control_epoch": 0, "start": tile(82, 4, 6), "stand": tile(82, 4, 7),
            "target": target, "target_id": "stone", "path": [tile(82, 4, 7)], "monster_id": "near",
            "engagement_stand": tile(82, 4, 11), "engagement_path": [tile(82, 4, y) for y in range(7, 12)],
            "required_hits": 1, "hit_stamina": 2,
        }]
    if food_event:
        state["inventory"]["items"].extend(deepcopy(recovering_with_cheese().state["inventory"]["items"][-2:]))
        for slot, entry in enumerate(state["inventory"]["items"][-2:], 3):
            entry["slot"] = slot
        state["inventory"]["items"][-2]["quantity"] = 5
        watch["food"] = {"food_allowlist": [{"item_id": "(O)424", "reserve": 1}], "pending": None, "consumption": []}
        state["player"]["health"] = 55
    first_id = None
    first_sample = None
    reads = 0
    native = world.call
    destination = floor + 1 if tool == "mine_transition" else floor

    def clear():
        state["control_epoch"] = 2
        state["mining"]["monsters"].clear()
        if food_event:
            settle_cheese(state)
        watch.update(state="watching", recovered_epoch=None if timing == "unmarked_calm" else 2,
                     reason=None, remaining_ms=57_000)

    async def call(command, args):
        nonlocal first_id, first_sample, reads
        if command == "observe":
            if first_id is not None:
                reads += 1
                if reads == 2 and timing in {"duplicate", "changed_duplicate"}:
                    stale = deepcopy(first_sample)
                    if timing == "changed_duplicate":
                        stale["observation"]["mine_survival"]["remaining_ms"] -= 1
                    return stale
                if reads == 2 and disconnect:
                    raise ConnectionError("offline capture stopped after the first active frame")
                if reads == 3 and timing == "reopen_takeover":
                    state["control_epoch"] = 2
                    watch.update(enabled=False, state="disabled", reason="player_takeover", remaining_ms=0)
                if reads >= (3 if disconnect or timing == "duplicate" else 2) and watch["state"] in {
                    "defending", "recovering",
                }:
                    clear()
            snapshot = await native(command, args)
            if reads == 1:
                first_sample = deepcopy(snapshot)
            return snapshot
        if first_id is not None:
            assert args["operation_id"] != first_id
            assert args["control_epoch"] == 2
            return await native(command, args)
        assert command == tool
        first_id = args["operation_id"]
        energy = state["player"]["energy"]
        receipt = await native(command, args)
        if tool == "mine_reward":
            receipt["reason"] = "mine_reward_collected"
            bound = {"floor": floor, "visit_id": args["visit_id"], "target_id": args["target_id"],
                     "target": args["target"], "reward_kind": "coal_bag"}
            receipt["before"].update(bound, reward_state="available")
            receipt["after"].update(bound, inventory_gain=1)
        if tool == "mine_transition":
            receipt["before"]["position"] = tile(floor, 0, 0)
            receipt["after"].update(position=tile(destination, 0, 0), target_id=args["target_id"])
            state["mining"]["nodes"].clear()
            world.node("gold", "(O)764", 1, 3)
        if tool == "mine_node":
            receipt["before"].update(node_present=True, hits=0, remaining_durability=3, stamina=energy)
            receipt["after"].update(remaining_durability=None, stamina=energy - 2)
            state["mining"]["nodes"].append(
                {"id": "gold", "item_id": "(O)764", "target": tile(82, 5, 7), "remaining_durability": 3}
            )
        if timing == "wrong_binding":
            receipt["after"]["visit_id"] = "foreign-visit"
        state["control_epoch"] = 1
        watch.update(state="defending", reason="approaching_threat", remaining_ms=59_000)
        if not food_event and tool != "mine_node":
            state["mining"]["monsters"] = [{"id": "near", "health": 160,
                                            "target": tile(destination, state["player"]["x"] + 4, 0)}]
        if food_event:
            pending = deepcopy(recovering_with_cheese().state["mine_survival"]["food"]["pending"])
            pending.update(slot=3, visit_id=f"visit-{floor}")
            state["inventory"]["items"][-3]["quantity"] = 4
            watch["food"]["pending"] = pending
            watch.update(state="recovering", reason="mine_survival_food")
        if timing in {"calm", "unmarked_calm", "food_calm"}:
            clear()
        if timing == "takeover":
            watch.update(enabled=False, state="disabled", reason="player_takeover", remaining_ms=0)
        if timing == "missing_receipt":
            raise ConnectionError("native receipt missing")
        return receipt

    world.call = call
    goal_floor = destination if tool == "mine_transition" else floor + 1
    limits = replace(LIMITS, start_floor=floor, finish_floor=goal_floor)
    path = tmp_path / "journal.sqlite"
    loop = host(world, path, limits)
    result = await loop.run(GOALS)
    if disconnect:
        assert result["reason"] == "disconnected", result
        loop = host(world, path, limits)
        result = await loop.run(GOALS)
    rows = [row for row in loop.records() if row["operation_id"] == first_id]
    assert sum(row["status"] == "intent" for row in rows) == 1
    assert sum(args["operation_id"] == first_id for _, _, args in world.writes) == 1
    if timing in {"wrong_binding", "takeover", "unmarked_calm", "missing_receipt", "changed_duplicate", "reopen_takeover"}:
        assert result["status"] == "paused" and len(world.writes) == 1
        expected = int(timing in {"changed_duplicate", "reopen_takeover"})
        assert sum(row["status"] == "observed" for row in rows) == expected
    else:
        assert sum(row["status"] == "observed" for row in rows) == 1, result
        assert len(world.writes) > 1, result
