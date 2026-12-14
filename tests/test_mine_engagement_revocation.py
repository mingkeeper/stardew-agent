"""A revoked engagement route can settle only on native no-strike evidence."""

from copy import deepcopy
from dataclasses import replace

import pytest

from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, terrain, tile


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["natural", "pickup", "reopen", "old", "unknown", "wrong_visit",
                                 "changed_tool", "hits", "takeover", "bounded", "still_near", "no_same_epoch",
                                 "early", "early-moved", "early-spent", "early-takeover"])
async def test_revoked_route_waits_for_native_engagement(tmp_path, case):
    world = DescentWorld()
    world.reenter(82)
    frame, mine = world.state, world.state["mining"]
    watch = frame["mine_survival"]
    frame["player"].update(tile(82, 4, 6))
    frame["tiles"] = [terrain(82, 4, y, "n" if y == 8 else ".") for y in range(6, 12)]
    watch.update(clearance_supported=True, remaining_ms=60_000, min_health=35, recovered_epoch=None,
                 interrupted_operation_id=None, reason=None)
    actor = {"id": "slime", "health": 205, "target": tile(82, 4, 12)}
    mine["monsters"] = [actor]
    mine["nodes"] = [{"id": "stone", "item_id": "(O)760", "target": tile(82, 4, 8), "remaining_durability": 4}]
    route = {"visit_id": "visit-82", "control_epoch": 0, "start": tile(82, 4, 6), "stand": tile(82, 4, 7),
             "target": tile(82, 4, 8), "target_id": "stone", "path": [tile(82, 4, 7)], "monster_id": "slime",
             "engagement_stand": tile(82, 4, 11), "engagement_path": [tile(82, 4, y) for y in range(7, 12)],
             "required_hits": 2, "hit_stamina": 2}
    mine["engagement_node_routes"] = [route]
    native = world.call
    original = None
    reads = 0

    async def call(tool, args):
        nonlocal original, reads
        if tool == "observe" and original is not None:
            reads += 1
            watch["remaining_ms"] -= 100
            if case == "reopen" and reads == 2:
                raise ConnectionError("offline pause after journaling native no-strike sample")
            if reads == 1 and (case == "no_same_epoch" or case.startswith("early")) or reads == 2 and case not in {"bounded", "reopen"}:
                frame["control_epoch"] = 1
                watch.update(state="defending", reason="approaching_threat")
            if reads == 2 and case in {"takeover", "early-takeover"}:
                watch.update(enabled=False, state="disabled", reason="player_takeover", remaining_ms=0)
            if reads == 3 and case not in {"bounded", "takeover"}:
                frame["control_epoch"] = 2
                watch.update(state="watching", reason=None, recovered_epoch=2)
                if case == "still_near":
                    mine["engagement_node_routes"] = [{
                        **route, "start": tile(82, 4, 7), "path": [], "control_epoch": 2,
                        "engagement_path": route["engagement_path"][1:],
                    }]
                else:
                    mine["monsters"] = []
                    mine["nodes"].append({"id": "gold", "item_id": "(O)764", "target": tile(82, 5, 7),
                                          "remaining_durability": 3})
                    frame["tiles"].append(terrain(82, 5, 7, "n"))
            return await native(tool, args)
        if tool == "observe" or original is not None:
            return await native(tool, args)
        original = args["operation_id"]
        assert tool == "mine_node" and args["engagement_route"] == route
        world.writes.append((82, tool, deepcopy(args)))
        frame["player"].update(tile(82, 4, 7))
        mine["engagement_node_routes"] = []
        if case == "wrong_visit":
            mine["visit_id"] = "other-visit"
        if case == "changed_tool":
            mine["pickaxe"]["hit_damage"] += 1
        bound = {"floor": 82, "visit_id": "visit-82", "target_id": "stone", "hits": 0,
                 "node_present": True, "remaining_durability": 4,
                 "picked_up": [], "pickup_batches": [], "inventory_gains": [], "ground": []}
        after = {**bound, "position": tile(82, 4, 7)}
        if case != "old":
            after["node_strike"] = "not_invoked"
        if case.startswith("early"):
            bound["stamina"] = frame["player"]["energy"]
            after.update(position=tile(82, 4, 6), stamina=bound["stamina"] - int(case == "early-spent"))
        if case == "hits":
            after["hits"] = 1
        if case == "pickup":
            world.gain("(O)390", 1)
            after["inventory_gains"] = [{"item_id": "(O)390", "quality": 0, "quantity": 1}]
        return {**{key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")},
                "status": "unknown" if case == "unknown" else "failed", "reason": "mine_engagement_route_unverified",
                "before": {**bound, "position": tile(82, 4, 6)}, "after": after,
                "route": [tile(82, 4, 7)] if case == "early-moved" else []}

    world.call = call
    limits = replace(LIMITS, start_floor=82, finish_floor=83, max_actions=2)
    journal = tmp_path / "mine.sqlite"
    loop = host(world, journal, limits)
    result = await loop.run(GOALS)
    if case == "reopen":
        assert result["reason"] == "disconnected"
        loop = host(world, journal, limits)
        result = await loop.run(GOALS)
    settled = [row for row in loop.records() if row["operation_id"] == original and row["status"] == "deferred"]
    assert sum(args["operation_id"] == original for _, _, args in world.writes) == 1
    if case in {"natural", "pickup", "reopen", "still_near", "early"}:
        settlement, = settled
        assert settlement["evidence"]["reason"] == "mine_descent_cancelled_no_hit"
        assert settlement["evidence"]["revocation_observed"]["player"]["y"] == 7
        if case == "still_near":
            assert len(world.writes) == 1
        else:
            assert world.writes[1][2]["target_id"] == "gold" and world.writes[1][2]["control_epoch"] == 2
        if case == "pickup":
            assert any(item["item_id"] == "(O)390" for item in settlement["evidence"]["after"]["inventory"]["items"])
    else:
        assert not settled and len(world.writes) == 1 and result["operation_id"] == original
        if case == "bounded":
            assert result["reason"] == "mine_descent_local_clearance_timeout" and reads == 17
