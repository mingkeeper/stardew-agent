from copy import deepcopy

import pytest

from stardew_agent.season_loop import PlannedAction, SeasonLoop


GOALS = {"source_text": "春一照料农场，春二继续", "goals": [], "start_date": None, "end_date": None,
         "constraints": [], "unrecognized": ["照料农场"]}
TILE = {"map_id": "Farm", "x": 2, "y": 2}


class World:
    def __init__(self):
        self.writes = []
        self.lookups = []
        self.receipt_override = {}
        self.apply = lambda tool, args: None
        self.state = {
            "save_key": "save", "session_id": "session", "control_epoch": 0, "seq": 0,
            "game_date": "Spring 1, Year 1", "game_time": 600, "map_id": "Farm",
            "wallet": 500, "menu": None, "menu_state": None,
            "player": {"farmer_id": "farmer", "map_id": "Farm", "x": 1, "y": 2,
                       "watering_can_water": 40},
            "inventory": {"items": [], "capacity": 12},
            "tiles": [{**TILE, "same_frame": True, "in_bounds": True, "tillable": True,
                       "has_hoe_dirt": False, "crop": None, "watered": None}],
        }

    async def call(self, tool, args):
        if tool == "observe":
            self.state["seq"] += 1
            return {"ok": True, "observation": deepcopy(self.state)}
        if tool == "shop_buy_receipt":
            self.lookups.append(args)
            return {"status": "succeeded", "operation_id": args["operation_id"],
                    "session_id": self.state["session_id"], "control_epoch": self.state["control_epoch"],
                    "before": {"wallet": 500, "inventory": 0},
                    "after": {"wallet": 460, "inventory": 2, "quantity": 2, "unit_price": 20, "total": 40},
                    **self.receipt_override}
        self.writes.append((tool, args))
        self.apply(tool, args)
        return {"status": "succeeded", "operation_id": args["operation_id"]}


@pytest.mark.anyio
@pytest.mark.parametrize("receipt_lost", [False, True], ids=["exit-blocked", "receipt-lost"])
async def test_pending_farmhouse_warp_is_not_reissued_on_resume(tmp_path, receipt_lost):
    world = World()
    house = {"map_id": "FarmHouse", "x": 4, "y": 7}
    approach = {**house, "x": 3, "y": 11}
    farm = {"map_id": "Farm", "x": 64, "y": 15}
    world.state["map_id"] = house["map_id"]
    world.state["player"].update(house)
    world.state["special"] = {"position": {"ready": True}}

    async def decide(state, goals, records, read):
        if state["map_id"] == "FarmHouse":
            return PlannedAction(None, "travel_to", {"target": farm})

    async def call(tool, args):
        if tool == "observe":
            return await world.call(tool, args)
        assert tool == "travel_to" and not world.writes
        world.writes.append((tool, args))
        world.state["player"].update(approach)
        world.state["special"]["position"]["ready"] = False
        if receipt_lost:
            raise ConnectionError("lost after native Warp request")
        return {
            "operation_id": args["operation_id"], "session_id": args["session_id"],
            "control_epoch": args["control_epoch"], "status": "failed", "reason": "exit_blocked",
            "position": approach, "route": [], "target": farm,
            "after": {"id": "exit:3:12", "target": {**approach, "y": 12},
                      "destination": farm, "approach": approach, "kind": "warp", "available": True},
        }

    journal = tmp_path / "travel.sqlite"

    def host():
        return SeasonLoop(call, journal, run_id="warp-replay", decide=decide, observe_interval=0)

    first = await host().run(GOALS)
    assert first["reason"] == ("disconnected" if receipt_lost else "effect_unverified")
    restarted = await host().run(GOALS)
    assert restarted["reason"] == "effect_unverified"
    assert restarted["operation_id"] == first["operation_id"]

    # Hypothetical later native completion, with no additional tool call.
    world.state["map_id"] = farm["map_id"]
    world.state["player"].update(farm)
    world.state["special"]["position"]["ready"] = True
    assert (await host().run(GOALS))["status"] == "completed"
    rows = [row for row in host().records() if row["operation_id"] == first["operation_id"]]
    assert [row["status"] for row in rows].count("intent") == 1
    assert [row["status"] for row in rows].count("observed") == 1
    assert rows[-2]["evidence"]["verified_by"] == "observation"
    assert len(world.writes) == 1


@pytest.mark.anyio
async def test_reconnect_reconciles_purchase_without_replay(tmp_path):
    world = World()
    world.state["menu_state"] = {"id": "shop", "shop": {
        "currency": 0, "entries": [{"id": "offer:0", "item_id": "(O)472", "price": 20}],
    }}
    path = tmp_path / "run.sqlite"
    metadata = {"purchase_round": {"id": "first", "budget": 40, "opening_wallet": 500}}

    async def decide(state, goals, records, read):
        if not state["inventory"]["items"]:
            return PlannedAction("buy", "shop_buy", {
                "menu_id": "shop", "offer_id": "offer:0", "quantity": 2, "expected_unit_price": 20,
            }, metadata=metadata)
        intent = next(row for row in records if row["status"] == "intent")
        assert intent["metadata"] == metadata
        return None

    def disconnect(tool, args):
        saved = SeasonLoop(world.call, path, run_id="run").records()[-1]
        assert saved["status"] == "intent"
        assert saved["metadata"] == metadata
        assert "metadata" not in args and "purchase_round" not in args
        world.state["wallet"] -= 40
        world.state["inventory"]["items"] = [{"item_id": "(O)472", "slot": 0, "quantity": 2}]
        raise ConnectionError("lost after debit")

    world.apply = disconnect
    assert (await SeasonLoop(world.call, path, run_id="run", decide=decide).run(GOALS))["reason"] == "disconnected"
    resumed = SeasonLoop(world.call, path, run_id="run", decide=decide)
    assert (await resumed.run(GOALS))["status"] == "completed"
    assert len(world.writes) == 1
    assert world.lookups == [world.writes[0][1]]
    assert list(world.lookups[0]) == list(world.writes[0][1])
    applied = next(row for row in resumed.records() if row["status"] == "verified")
    assert applied["operation_id"] == world.writes[0][1]["operation_id"]
    assert applied["metadata"] == metadata
    assert applied["evidence"]["after"]["wallet"] == 460


@pytest.mark.anyio
@pytest.mark.parametrize(("fault", "reason", "lookups"), [
    ("no_inventory", "effect_unverified", 1),
    ("current_epoch", "control_changed", 0),
    ("receipt_epoch", "receipt_mismatch", 1),
    ("running", "effect_unverified", 6),
])
async def test_unknown_purchase_with_only_debit_stays_paused(tmp_path, fault, reason, lookups):
    world = World()
    world.state["menu_state"] = {"id": "shop", "shop": {
        "currency": 0, "entries": [{"id": "offer:0", "item_id": "(O)472", "price": 20}],
    }}

    async def decide(state, goals, records, read):
        return PlannedAction("buy", "shop_buy", {
            "menu_id": "shop", "offer_id": "offer:0", "quantity": 2, "expected_unit_price": 20,
        })

    def disconnect(tool, args):
        world.state["wallet"] -= 40
        raise ConnectionError("lost")

    world.apply = disconnect
    loop = SeasonLoop(world.call, tmp_path / "run.sqlite", run_id="run", decide=decide, observe_interval=0)
    assert (await loop.run(GOALS))["reason"] == "disconnected"
    if fault == "current_epoch":
        world.state["control_epoch"] += 1
    if fault == "receipt_epoch":
        world.receipt_override = {"control_epoch": 1}
    if fault == "running":
        world.receipt_override = {"status": "running"}
    assert (await loop.run(GOALS, resume_control=True))["reason"] == reason
    assert world.state["wallet"] == 460
    assert len(world.writes) == 1
    assert len(world.lookups) == lookups

@pytest.mark.anyio
@pytest.mark.parametrize(("natural_pickup", "wrong_water_row", "onion_outing"), [
    pytest.param(False, False, None, id="delayed-pickup"),
    pytest.param(True, False, None, id="natural-pickup-before-dispatch"),
    pytest.param(True, True, None, id="same-column-watering-does-not-verify"),
    pytest.param(False, False, "target", id="spring-onion-target"),
    pytest.param(False, False, "attempt", id="spring-onion-partial-attempt"),
    pytest.param(False, False, "required", id="spring-onion-required-shortfall"),
    pytest.param(False, False, "late", id="spring-onion-time-budget"),
    pytest.param(False, False, "no_time", id="spring-onion-no-time-to-depart"),
    pytest.param(False, False, "pick_lost", id="spring-onion-lost-pick-receipt"),
    pytest.param(False, False, "sleep_lost", id="spring-onion-lost-sleep-receipt"),
])
async def test_m1_observes_two_days_and_reconciles_starter_gift(tmp_path, natural_pickup, wrong_water_row, onion_outing):
    from mcp.types import CallToolResult

    from stardew_agent.contracts import TileRef
    from stardew_agent.season.contracts import SeasonPlan
    from stardew_agent.season.progress import summarize_progress
    from stardew_agent.season_m1 import decide_m1
    from stardew_agent.season_m1_spring_onion import SpringOnionOuting, make_m1_spring_onion_decider
    from test_season_spring_onion import StandardForest

    day1, day2 = "Spring 1, Year 1", "Spring 2, Year 1"
    plan = SeasonPlan.model_validate({
        "source_text": "领取礼盒，种好并浇湿15格，采木制箱放置并存取。大葱行程另行授权，睡觉后春2浇一格。",
        "start_date": day1, "end_date": day2, "constraints": [], "unrecognized": [],
        "goals": [
            {"id": name, "priority": priority, "deadline": deadline, "prerequisites": [], "alternatives": [],
             "success": [{"metric": metric, "operator": "eq", "value": count} for metric, count in checks]}
            for priority, (name, deadline, checks) in enumerate([
                ("gift", day1, [("parsnip_seeds_claimed", 15)]),
                ("crops", day1, [("parsnip_tiles_planted", 15), ("parsnip_tiles_watered", 15)]),
                ("storage", day1, [("wood_chests_crafted", 1), ("wood_chests_placed", 1), ("chest_round_trips", 1)]),
                ("next_day", day2, [("spring_2_reached", True), ("spring_2_parsnip_tiles_watered", 1)]),
                ("unknown", day2, [("unknown_metric", 1)]),
                ("wrong_type", day2, [("spring_2_reached", 1)]),
            ], 1)
        ],
    })
    world = World()
    state = world.state
    forest = StandardForest(
        {"pick_lost": "lost", "late": "late_auto"}.get(onion_outing, "auto"), TileRef("Forest", 72, 70),
    )
    forest.state = state
    if onion_outing:
        state["game_time"] = 2030 if onion_outing == "no_time" else 900
        state["player"]["energy"] = 100
    bed = {"map_id": "FarmHouse", "x": 8, "y": 4}
    gift = {"map_id": "FarmHouse", "x": 7, "y": 4}
    gift_id = "starter_gift:7:4"
    farm_entry = {"map_id": "Farm", "x": 1, "y": 2}
    farm_tiles = [
        {**TILE, "x": i, "same_frame": True, "in_bounds": True, "walkable": True,
         "tillable": True, "has_hoe_dirt": False, "crop": None, "watered": None}
        for i in (*range(2, 18), 19, 20, 21)
    ]
    obstacle = farm_tiles[2]
    obstacle.update(kind="obstacle", walkable=False, tillable=True, obstacle="stone")
    tree = {**farm_tiles[0], "x": 18, "walkable": False, "tillable": False, "obstacle": "tree"}
    farm_tiles.append(tree)
    other_row = {**farm_tiles[1], "y": 3, "walkable": False, "tillable": False,
                 "has_hoe_dirt": True, "watered": False}
    water_sources = [{**farm_tiles[0], "x": x, "y": y, "water_source": True, "tillable": False}
                     for x, y in [(0, 0), (3, 0), (0, 3), (12, 12)]]
    water_queries = []
    snapshot_pages = []
    house_tile = {**bed, "same_frame": True}
    chest_target = None
    claimed = False
    gift_animation = 0
    wood_in_flight = 0
    natural_pickup_pending = False
    noticed_occupied = False
    placement_attempts = 0
    waking = True
    wood = "(O)388"
    transfer_item = "(O)92" if natural_pickup else wood
    craft_balance = 50 if natural_pickup else 52
    drop = {"id": "drop", "target": {"map_id": "Farm", "x": 18, "y": 2},
            "item_id": wood, "quantity": 38 if natural_pickup else 52, "quality": 0}
    if natural_pickup:
        drop["chunk_count"] = 38
    stale_drop = {**drop, "id": "natural-single", "target": {**drop["target"], "x": 19},
                  "quantity": 1, "chunk_count": 1}
    remainder = {**drop, "id": "remaining-batch", "target": {**drop["target"], "x": 20},
                 "quantity": 11, "chunk_count": 11}

    def enter(position):
        state.update(map_id=position["map_id"], tiles=farm_tiles if position["map_id"] == "Farm" else [
            house_tile, {**gift, "same_frame": True},
        ])
        state["player"].update(position)
        state["exits"] = [{"available": True, "destination": bed if position["map_id"] == "Farm" else farm_entry}]
        if position["map_id"] == "Farm":
            state["exits"].append({"available": True, "target": TileRef("Farm", 41, 65).to_dict(),
                                   "destination": forest.entry.to_dict()})
            state["interactions"] = [] if chest_target is None else [{
                "id": "chest:placed", "kind": "chest", "available": True, "target": chest_target,
            }]
        else:
            state["interactions"] = [] if claimed else [{
                "id": gift_id, "kind": "starter_gift", "available": True, "target": gift,
            }]

    def inventory(item_id, count, slot=0):
        items = state["inventory"]["items"]
        items[:] = [item for item in items if item["item_id"] != item_id]
        if count:
            items.append({"item_id": item_id, "name": item_id, "quantity": count, "slot": slot, "quality": 0})

    def wood_count(snapshot):
        return sum(item["quantity"] for item in snapshot["inventory"]["items"] if item["item_id"] == wood)

    def find_tile(tiles, target):
        return next(tile for tile in tiles if all(tile[key] == target[key] for key in ("map_id", "x", "y")))

    async def farm(snapshot, goals, records, read):
        nonlocal natural_pickup_pending
        action = await decide_m1(snapshot, goals, records, read)
        if action and action.metadata.get("wood_drop_id") == stale_drop["id"]:
            assert wood_count(snapshot) == 38
            natural_pickup_pending = True
        return action

    outing = SpringOnionOuting(
        operation_id="spring1:onion", target_count=2 if onion_outing in {"attempt", "required"} else 1,
        required=onion_outing not in {"attempt", "late", "no_time"},
        return_by=2400, return_reserve_minutes=240, stamina_reserve=10,
    ) if onion_outing else None
    decide = make_m1_spring_onion_decider(farm, outing=outing)

    enter(bed)
    state["player"]["watering_can_water"] = 5

    async def call(tool, args):
        nonlocal claimed, chest_target, gift_animation, wood_in_flight, noticed_occupied, placement_attempts, waking
        nonlocal natural_pickup_pending
        if state["map_id"] == "Forest" or tool == "travel_to" and args["target"] == forest.entry.to_dict():
            response = await forest.call(tool, args)
            if state["map_id"] == "Farm":
                enter(state["player"])
            return response
        if tool == "observe":
            if gift_animation:
                gift_animation -= 1
                if not gift_animation:
                    state.update(menu="DialogueBox", menu_state={
                        "id": "intro", "kind": "dialogue", "options": [{"id": "continue", "available": True}],
                    })
            if wood_in_flight:
                wood_in_flight -= 1
                if not wood_in_flight:
                    inventory(wood, drop["quantity"])
                    state["pickups"] = [stale_drop, remainder] if natural_pickup else []
                    if natural_pickup:
                        inventory(transfer_item, 2, slot=3)
            if natural_pickup_pending:
                # Replay the observed 38 -> 39 transition at preflight, without a write or live data.
                natural_pickup_pending = False
                inventory(wood, 39)
                state["pickups"] = [remainder]
            payload = await world.call(tool, args)
            sample = payload["observation"]
            targets = args.get("targets", [])
            assert len(targets) <= 16
            if state["map_id"] == "Farm":
                coords = {(tile["x"], tile["y"]) for tile in targets}
                if state["player"]["watering_can_water"] == 0 and coords:
                    water_queries.append(coords)
                sample["tiles"] = [deepcopy(tile) for tile in farm_tiles + water_sources if (
                    abs(tile["x"] - state["player"]["x"]) <= 3 and abs(tile["y"] - state["player"]["y"]) <= 3
                    or (tile["x"], tile["y"]) in coords
                )]
            return CallToolResult(content=[], structuredContent=payload)
        if tool == "farm_snapshot":
            cursor = args.get("cursor")
            snapshot_pages.append(cursor)
            return {"ok": True, "tiles": farm_tiles[8:] if cursor else farm_tiles[:8],
                    "next_cursor": None if cursor else "next"}
        if tool == "farm_details":
            return {"ok": True, "day": 0 if state["game_date"] == day1 else 1,
                    "menu_id": (state["menu_state"] or {}).get("id"),
                    "data": {"bed": bed, "settlement_ready": True}}
        world.writes.append((tool, deepcopy(args)))
        target = args.get("target")
        if tool == "interact" and args["object_id"] == gift_id:
            assert not claimed
            claimed = True
            state["interactions"] = []
            inventory("(O)472", 15)
            gift_animation = 6
            raise ConnectionError("lost after gift")
        if tool == "travel_to":
            assert not gift_animation and not state["menu"]
            if state["game_date"] == day2 and waking:
                waking = False
                return {"status": "failed", "reason": "player_busy", "operation_id": args["operation_id"]}
            enter(target)
        elif tool in {"menu_choose", "menu_close", "farm_settle"}:
            state.update(menu=None, menu_state=None)
        elif tool in {"farm_till", "farm_plant", "farm_water"}:
            tile = find_tile(farm_tiles, target)
            if tool == "farm_till":
                assert tile is not obstacle
                if tile["x"] == 5 and not noticed_occupied:
                    noticed_occupied = True
                    tile.update(walkable=False, obstacle="stone")
                    return {"status": "failed", "reason": "occupied", "operation_id": args["operation_id"]}
                tile.update(has_hoe_dirt=True, watered=False)
            elif tool == "farm_plant":
                tile["crop"] = {"crop_id": "472", "dead": False}
                seeds = next(item["quantity"] for item in state["inventory"]["items"] if item["item_id"] == "(O)472")
                inventory("(O)472", seeds - 1)
            else:
                assert state["player"]["watering_can_water"] > 0
                state["player"]["watering_can_water"] -= 1
                watered_tile = other_row if wrong_water_row and state["game_date"] == day2 else tile
                watered_tile["watered"] = True
        elif tool == "farm_fill":
            if target != {"map_id": "Farm", "x": 12, "y": 12}:
                return {"status": "failed", "reason": "unreachable", "operation_id": args["operation_id"]}
            state["player"]["watering_can_water"] = 40
            state["player"].update(target)
        elif tool == "farm_clear":
            assert args["obstacle"] == "tree"
            tree.update(obstacle=None, walkable=True)
            state["pickups"] = [drop]
        elif tool == "move_to":
            state["player"].update(target)
            visible_drops = state.get("pickups", [])
            if args.get("pickup") or (natural_pickup and target == drop["target"] and drop in visible_drops):
                assert target == drop["target"] and not wood_in_flight
                wood_in_flight = 6
                raise ConnectionError("arrived while wood was still moving")
            if natural_pickup and target == remainder["target"] and remainder in visible_drops:
                assert wood_count(state) == 39
                assert "pickup" not in args
                inventory(wood, 50)
                state["pickups"] = []
        elif tool == "farm_craft":
            assert wood_count(state) == craft_balance
            inventory(wood, craft_balance - 50)
            inventory("(BC)130", 1, slot=1)
            return {"status": "succeeded", "operation_id": args["operation_id"], "session_id": state["session_id"],
                    "after": {"recipe": "Chest", "cooking": False, "item_id": "(BC)130",
                              "gained": 1, "consumed": {"388": 50}}}
        elif tool == "chest_place":
            placement_attempts += 1
            if placement_attempts == 1:
                assert args["source_slot"] == 1
                inventory("(BC)130", 1, slot=2)
                return {"status": "failed", "reason": "source_changed", "operation_id": args["operation_id"]}
            assert args["source_slot"] == 2
            if placement_attempts == 2:
                occupied = next(tile for tile in farm_tiles if tile["x"] == target["x"] and tile["y"] == target["y"])
                occupied.update(walkable=False, obstacle="stone")
                return {"status": "failed", "reason": "placement_blocked", "operation_id": args["operation_id"]}
            inventory("(BC)130", 0)
            chest_target = target
            enter(state["player"])
        elif tool == "interact":
            state.update(menu="ItemGrabMenu", menu_state={"id": "box", "kind": "container", "closable": True,
                         "container": {"target": target, "items": []}})
        elif tool == "chest_transfer":
            box = state["menu_state"]["container"]["items"]
            assert args["item_id"] == transfer_item and args["quantity"] == 1
            slot = 3 if natural_pickup else 0
            if args["direction"] == "deposit":
                inventory(transfer_item, 1, slot=slot)
                box.append({"item_id": transfer_item, "quantity": 1, "slot": 0, "quality": 0})
            else:
                inventory(transfer_item, 2, slot=slot)
                box.clear()
        elif tool == "farm_sleep":
            for tile in farm_tiles:
                if tile["crop"]:
                    tile["watered"] = False
            farm_tiles[0]["watered"] = True
            farm_tiles.insert(0, other_row)
            state.update(game_date=day2, menu="ShippingMenu", menu_state={"id": "shipping"})
            if onion_outing == "sleep_lost":
                raise ConnectionError("overnight landed before the receipt")
        else:
            pytest.fail(f"unexpected MCP tool {tool}")
        return {"status": "succeeded", "operation_id": args["operation_id"]}

    path = tmp_path / "m1.sqlite"
    for _ in range(2):
        interrupted = SeasonLoop(call, path, run_id="m1", mode="synthetic", decide=decide, observe_interval=0)
        paused = await interrupted.run(plan)
        assert (paused["status"], paused["reason"]) == ("paused", "disconnected")
    loop = SeasonLoop(call, path, run_id="m1", mode="synthetic", decide=decide, observe_interval=0)
    result = await loop.run(plan)
    if onion_outing in {"sleep_lost", "pick_lost"}:
        assert result["reason"] == "disconnected"
        loop = SeasonLoop(call, path, run_id="m1", decide=decide, observe_interval=0)
        result = await loop.run(plan)
    rows = loop.records()
    if onion_outing:
        from stardew_agent.season_closeout_evidence import derive_spring_closeout_inputs

        ledger = derive_spring_closeout_inputs(rows, run_id="m1", save_id="save", farmer_id="farmer")
        expected_pick = onion_outing not in {"late", "no_time"}
        assert ("(O)399" in ledger["retain_item_ids"]) == (expected_pick and onion_outing != "pick_lost")
        picks = [row for row in rows if row["status"] == "intent" and row["evidence"]["tool"] == "farm_harvest"]
        if not expected_pick:
            assert not picks
        else:
            pick, = picks
            assert all(rows.index(row) < rows.index(pick) for row in rows
                       if row["status"] == "intent" and row["game_date"] == day1
                       and row["evidence"]["tool"] in {"farm_plant", "farm_water", "farm_clear", "farm_craft", "chest_place", "chest_transfer"})
        sleeps = [row for row in rows if row["status"] == "intent" and row["evidence"]["tool"] == "farm_sleep"]
        if onion_outing in {"required", "pick_lost"}:
            assert not sleeps and result["status"] == "paused"
            assert result["reason"] == ("spring_onion_search_exhausted" if onion_outing == "required" else "effect_unverified")
            assert state["map_id"] == ("Farm" if onion_outing == "required" else "Forest")
            assert (await loop.run(plan))["reason"] == result["reason"]
            assert len([op for op, _ in forest.writes if op == "farm_harvest"]) == 1
            return
        sleep, = sleeps
        handoff, = (row for row in rows if row["status"] == "intent" and "m1_spring_onion_handoff" in row["metadata"])
        assert rows.index(handoff) <= rows.index(sleep)
        if onion_outing == "no_time":
            assert not forest.writes
        else:
            home, = (row for row in rows if row["status"] in {"verified", "observed"}
                     and row["game_date"] == day1 and row["evidence"].get("tool") == "travel_to"
                     and row["evidence"]["after"]["map_id"] == "Farm"
                     and row["metadata"].get("return_reason"))
            assert rows.index(home) < rows.index(handoff)
        stop_reason = {"late": "spring_onion_time_reserved", "no_time": "spring_onion_time_reserved",
                       "attempt": "spring_onion_search_exhausted"}
        assert handoff["metadata"]["m1_spring_onion_handoff"] == {
            "picked": int(expected_pick), "target_count": outing.target_count,
            "reason": stop_reason.get(onion_outing, "target_met"),
        }
    else:
        assert not forest.writes
    spring2_water, = (row for row in rows if row["status"] == "intent" and row["game_date"] == day2
                      and row["evidence"]["tool"] == "farm_water")
    watered_target = spring2_water["evidence"]["arguments"]["target"]
    assert (other_row["map_id"], other_row["x"]) == (watered_target["map_id"], watered_target["x"])
    assert other_row["y"] != watered_target["y"]
    assert any(row["status"] == "intent" and row["game_date"] == day1 and row["evidence"]["tool"] == "farm_plant"
               and row["evidence"]["arguments"]["target"] == watered_target for row in rows)
    before_tiles = spring2_water["evidence"]["before"]["tiles"]
    assert find_tile(before_tiles, watered_target)["watered"] is False
    assert find_tile(before_tiles, other_row)["watered"] is False
    if wrong_water_row:
        assert other_row["watered"] is True and find_tile(farm_tiles, watered_target)["watered"] is False
        assert result == {"status": "paused", "reason": "effect_unverified", "game_date": day2,
                          "operation_id": spring2_water["operation_id"]}
        assert not any(row["status"] == "completed"
                       or row["status"] == "verified" and row["operation_id"] == spring2_water["operation_id"]
                       for row in rows)
        return
    assert result == {"status": "completed", "game_date": day2}
    tools = [tool for tool, _ in world.writes]
    assert sum(args.get("object_id") == gift_id for _, args in world.writes) == 1
    assert tools.count("farm_till") == 16 and tools.count("farm_plant") == 15
    assert tools.count("farm_water") == 16
    assert tools.count("farm_sleep") == tools.count("farm_settle") == 1
    assert tools.count("farm_craft") == 1
    assert sum(tool == "move_to" and bool(args.get("pickup")) for tool, args in world.writes) == int(not natural_pickup)
    assert tools[-4:] == ["farm_settle", "travel_to", "travel_to", "farm_water"]
    refills = [args["target"] for tool, args in world.writes if tool == "farm_fill"]
    assert len(refills) == 4 and refills[-1] == {"map_id": "Farm", "x": 12, "y": 12}
    assert len({(target["x"], target["y"]) for target in refills}) == 4
    assert len(water_queries) > 1 and any((12, 12) in page for page in water_queries)
    assert None in snapshot_pages and "next" in snapshot_pages
    assert obstacle["obstacle"] == "stone" and not obstacle["has_hoe_dirt"]
    assert placement_attempts == 3
    assert rows[-1]["status"] == "completed"
    assert sum(row["status"] == "completed" for row in rows) == 1
    assert len({args["operation_id"] for _, args in world.writes}) == len(world.writes)
    assert [args["direction"] for tool, args in world.writes if tool == "chest_transfer"] == ["deposit", "withdraw"]
    if natural_pickup:
        assert not any(row["status"] == "intent" and row["metadata"].get("wood_drop_id") == stale_drop["id"]
                       for row in rows)
        observed, = (row for row in rows if row["status"] == "wood_pickup_observed")
        assert observed["operation_id"] is None
        evidence = observed["evidence"]
        assert evidence["drop_id"] == stale_drop["id"]
        assert evidence["origin"] is evidence["source_operation_id"] is None
        assert (wood_count(evidence["before"]), wood_count(evidence["after"])) == (38, 39)
        assert [drop["id"] for drop in evidence["before"]["pickups"]] == [stale_drop["id"], remainder["id"]]
        assert [drop["id"] for drop in evidence["after"]["pickups"]] == [remainder["id"]]
        moves = [row for row in rows if row["status"] == "intent" and row["metadata"].get("native_wood_drop")]
        assert [row["metadata"]["native_wood_drop"] for row in moves] == [drop["id"], remainder["id"]]
        assert rows.index(moves[0]) < rows.index(observed) < rows.index(moves[1])
        crafted, = (row for row in rows if row["status"] == "intent" and row["evidence"]["tool"] == "farm_craft")
        assert (wood_count(moves[1]["evidence"]["before"]), wood_count(crafted["evidence"]["before"])) == (39, 50)
    assert rows[-2]["status"] == "verified" and rows[-2]["operation_id"] == spring2_water["operation_id"]
    after_tiles = rows[-2]["evidence"]["after"]["tiles"]
    assert find_tile(after_tiles, watered_target)["watered"] is True
    assert find_tile(after_tiles, other_row)["watered"] is False
    plant_before = next(row["evidence"]["before"] for row in rows
                        if row["status"] == "intent" and row["evidence"]["tool"] == "farm_plant")
    assert sum(tile["has_hoe_dirt"] and tile["crop"] is None for tile in plant_before["tiles"]) == 15
    assert all(row["mode"] == "synthetic" and row["evidence"]["ref"] for row in rows)
    assert any((row["evidence"].get("wood_accounting") or {}).get("unaccounted_wood") == 0 for row in rows)
    summary = summarize_progress(plan, rows, run_id="m1", save_id="save", farmer_id="farmer", game_date=day2)
    assert summary["achieved"] == 4
    assert summary["evidence_mode"] == "synthetic"
    assert summary["live_acceptance"] == "not_evaluated"
    goals = {goal["id"]: goal for goal in summary["goals"]}
    assert goals["next_day"]["evidence"]["game_date"] == day2
    assert goals["next_day"]["evidence"]["evidence"]["metrics"]["spring_2_parsnip_tiles_watered"] == 1
    assert goals["unknown"]["status"] == goals["wrong_type"]["status"] == "unsupported"
    assert not any("spring_2_reached" in row["evidence"].get("metrics", {}) for row in rows
                   if row["evidence"].get("tool") == "farm_sleep")
    first_day = summarize_progress(plan, rows, run_id="m1", save_id="save", farmer_id="farmer", game_date=day1)
    assert first_day["achieved"] == 3
    next_day = next(goal for goal in first_day["goals"] if goal["id"] == "next_day")
    assert next_day["status"] == "pending" and next_day["evidence"] is None
    assert first_day["evidence_mode"] == "synthetic"
    assert await loop.run(plan) == {"status": "completed", "game_date": day2}
    assert len(world.writes) == len(tools)
    assert loop.records() == rows


@pytest.mark.anyio
@pytest.mark.parametrize("changed_identity", ["save_key", "farmer_id"])
async def test_control_and_save_mismatch_pause_before_another_write(tmp_path, changed_identity):
    world = World()

    async def decide(state, goals, records, read):
        return PlannedAction("care", "farm_till", {"target": TILE})

    def takeover(tool, args):
        world.state["control_epoch"] += 1

    world.apply = takeover
    loop = SeasonLoop(world.call, tmp_path / "run.sqlite", run_id="run", decide=decide)
    assert (await loop.run(GOALS))["reason"] == "control_changed"
    assert (await loop.run(GOALS))["reason"] == "control_changed"
    identity = world.state if changed_identity == "save_key" else world.state["player"]
    identity[changed_identity] = "other"
    assert (await loop.run(GOALS, resume_control=True))["reason"] == "save_mismatch"
    assert len(world.writes) == 1


@pytest.mark.anyio
async def test_resume_control_does_not_authorize_a_later_takeover(tmp_path):
    world = World()
    bed = {"map_id": "FarmHouse", "x": 1, "y": 2}
    world.state["map_id"] = "FarmHouse"
    world.state["player"].update(bed)
    observes = 0
    reconnecting = False

    async def decide(state, goals, records, read):
        return PlannedAction("sleep", "farm_sleep", {"target": bed, "day": 0})

    def disconnect(tool, args):
        world.state["control_epoch"] = 1
        raise ConnectionError("lost while the game was saving")

    async def call(tool, args):
        nonlocal observes
        if tool == "observe" and reconnecting:
            observes += 1
            if observes == 2:
                world.state["control_epoch"] = 2
        return await world.call(tool, args)

    world.apply = disconnect
    path = tmp_path / "run.sqlite"
    loop = SeasonLoop(call, path, run_id="run", decide=decide, observe_interval=0)
    assert (await loop.run(GOALS))["reason"] == "disconnected"
    reconnecting = True
    resumed = SeasonLoop(call, path, run_id="run", decide=decide, observe_interval=0)
    assert (await resumed.run(GOALS, resume_control=True))["reason"] == "control_changed"
    assert len(world.writes) == 1


@pytest.mark.anyio
async def test_no_progress_stops_same_action(tmp_path):
    world = World()

    async def decide(state, goals, records, read):
        return PlannedAction("care", "farm_till", {"target": TILE})

    loop = SeasonLoop(world.call, tmp_path / "run.sqlite", run_id="run", decide=decide)
    assert (await loop.run(GOALS))["reason"] == "no_progress"
    assert (await loop.run(GOALS))["reason"] == "no_progress"
    assert len(world.writes) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("restart", [False, True])
async def test_native_wood_move_waits_for_backpack_evidence(tmp_path, restart):
    world = World()
    target = TILE if not restart else {**TILE, "x": 1}
    world.state["tiles"][0].update(target)
    drop_id = "40e2a622-7d15-4a66-8ebc-18b3bd6449b1"
    wood = {"slot": 0, "item_id": "(O)388", "quantity": 48}
    world.state["inventory"]["items"] = [wood]
    world.state["pickups"] = [{"id": drop_id, "item_id": wood["item_id"], "quantity": 2, "target": target}]
    arrival_seq = None
    pickup_seq = None
    observed_wood = {}

    def arrive(tool, args):
        nonlocal arrival_seq, pickup_seq
        world.state["player"].update(target)
        arrival_seq = world.state["seq"] + 1
        if not restart:
            pickup_seq = arrival_seq + 2

    async def call(tool, args):
        if tool == "observe" and world.state["seq"] + 1 == pickup_seq:
            wood["quantity"] += 2
            world.state["pickups"] = []
        result = await world.call(tool, args)
        if tool == "observe":
            frame = result["observation"]
            observed_wood[frame["seq"]] = frame["inventory"]["items"][0]["quantity"]
        return result

    async def decide(state, goals, records, read):
        if any(row["status"] == "verified" for row in records):
            return None
        return PlannedAction("wood", "move_to", {"target": target}, metadata={"native_wood_drop": drop_id})

    world.apply = arrive
    path = tmp_path / "run.sqlite"
    loop = SeasonLoop(call, path, run_id="run", decide=decide, observe_interval=0)
    result = await loop.run(GOALS)
    if restart:
        assert (result["status"], result["reason"]) == ("paused", "effect_unverified")
        assert [row["status"] for row in loop.records()] == ["started", "intent", "receipt", "paused"]
        assert world.state["seq"] == arrival_seq + 24
        pickup_seq = world.state["seq"] + 2
        loop = SeasonLoop(call, path, run_id="run", decide=decide, observe_interval=0)
        result = await loop.run(GOALS)

    assert result["status"] == "completed"
    (tool, args), = world.writes
    assert tool == "move_to"
    assert {"native_wood_drop", "pickup"}.isdisjoint(args)
    intent, = (row for row in loop.records() if row["status"] == "intent")
    verified, = (row for row in loop.records() if row["status"] == "verified")
    assert verified["operation_id"] == intent["operation_id"] == args["operation_id"]
    assert verified["metadata"]["native_wood_drop"] == drop_id
    assert verified["evidence"]["tool"] == tool
    assert verified["evidence"]["verified_by"] == "observation"
    before, after = intent["evidence"]["before"], verified["evidence"]["after"]
    assert before["inventory"]["items"][0]["quantity"] == observed_wood[arrival_seq] == 48
    assert after["seq"] == pickup_seq > arrival_seq
    assert after["inventory"]["items"][0]["quantity"] == 50


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["collected", "vanished", "replaced", "moved"])
async def test_replans_when_wood_drop_changes_before_dispatch(tmp_path, change):
    world = World()
    wood = {"slot": 0, "item_id": "(O)388", "quantity": 38}
    drop = {"id": "previous", "item_id": wood["item_id"], "target": TILE, "quality": 0, "quantity": 1}
    world.state["inventory"]["items"] = [wood]
    world.state["pickups"] = [drop]
    world.state["seq"] = 633
    refreshed = None

    async def call(tool, args):
        if tool == "observe" and world.state["seq"] == 634:
            world.state["pickups"] = []
            if change == "collected":
                wood["quantity"] = 39
            if change == "replaced":
                world.state["pickups"] = [{**drop, "id": "replacement"}]
            if change == "moved":
                world.state["pickups"] = [{**drop, "target": {**TILE, "x": 3}}]
        return await world.call(tool, args)

    async def decide(state, goals, records, read):
        nonlocal refreshed
        if state["seq"] != 634:
            refreshed = state
            return None
        if change == "moved":
            return PlannedAction("wood", "move_to", {"target": TILE}, metadata={"native_wood_drop": drop["id"]})
        return PlannedAction("wood", "move_to", {"target": TILE, "pickup": {
            "keep": [wood["item_id"]], "carry": [{"item_id": wood["item_id"], "quality": 0, "quantity": 1}],
        }}, metadata={"wood_drop_id": drop["id"]})

    loop = SeasonLoop(call, tmp_path / "run.sqlite", run_id="run", decide=decide, observe_interval=0)
    assert (await loop.run(GOALS))["status"] == "completed"
    assert world.writes == []
    assert refreshed["seq"] == 635
    records = loop.records()
    expected = ["wood_pickup_observed"] if change == "collected" else []
    assert [row["status"] for row in records] == ["started", *expected, "completed"]
    if change == "collected":
        observed = records[1]
        assert observed["operation_id"] is None
        evidence = observed["evidence"]
        assert evidence["drop_id"] == drop["id"]
        assert evidence["origin"] is evidence["source_operation_id"] is None
        assert evidence["before"] == records[0]["evidence"]["after"]
        assert evidence["after"] == refreshed


@pytest.mark.anyio
@pytest.mark.parametrize(("obstacle", "case", "verified"), [
    ("tree", "no_events", False), ("twig", "complete", True), ("tree", "partial", True),
    ("tree", "gap", False), ("tree", "wrong_farmer", False), ("tree", "wrong_amount", False),
    ("tree", "wrong_source", False), ("tree", "duplicated_id", False),
    ("tree", "retained_after_eviction", True), ("tree", "sparse_old", False),
    ("tree", "sparse_new", False), ("tree", "changed_overlap", False),
])
async def test_natural_wood_requires_native_receipt_and_conserved_delta(tmp_path, obstacle, case, verified):
    world = World()
    world.state["tiles"][0]["obstacle"] = obstacle
    world.state["pickups"] = []
    drop = {"id": "from-clearance", "item_id": "(O)388", "target": TILE, "quality": 0, "quantity": 1}
    origin = "tree" if obstacle == "tree" else "branch"
    native = {"events": [], "dropped_through": 0}
    if case != "no_events":
        world.state["wood_pickups"] = native
    if case == "partial":
        drop["quantity"] = 2
    retained_history = case in {"retained_after_eviction", "sparse_old", "sparse_new", "changed_overlap"}

    def clear(tool, args):
        world.state["tiles"][0]["obstacle"] = None
        if case != "no_events":
            drop.update(origin=origin, source_operation_id=args["operation_id"], source_target=TILE)
        world.state["pickups"] = [drop]
        if retained_history:
            earlier = {"drop_id": "earlier", "farmer_id": "farmer", "item_id": "(O)388", "quantity": 1, "quality": 0,
                       "origin": origin, "source_operation_id": args["operation_id"], "source_target": TILE}
            ids = [2] if case in {"retained_after_eviction", "sparse_old"} else [1, 2]
            native["events"] = [{**earlier, "event_id": i} for i in ids]
            if case == "retained_after_eviction":
                native["dropped_through"] = 1

    world.apply = clear

    async def call(tool, args):
        if tool == "observe" and (world.state["seq"] == 3 or case == "partial" and world.state["seq"] == 4):
            first = world.state["seq"] == 3
            world.state["pickups"] = [{**drop, "quantity": 1}] if case == "partial" and first else []
            world.state["inventory"]["items"] = [{"item_id": "(O)388", "quantity": 1 if first else 2}]
            event = {"event_id": 1 if first else 2, "drop_id": drop["id"], "farmer_id": "farmer",
                     "item_id": "(O)388", "quantity": 1, "quality": 0,
                     "origin": origin, "source_operation_id": world.writes[0][1]["operation_id"],
                     "source_target": TILE}
            if case == "gap":
                native["dropped_through"] = 1
                event["event_id"] = 2
            if case == "wrong_farmer":
                event["farmer_id"] = "another-farmer"
            if case == "wrong_amount":
                event["quantity"] = 2
            if case == "wrong_source":
                event["source_operation_id"] = "unrelated-clearance"
            if retained_history:
                event["event_id"] = 3
            if case == "sparse_new":
                native["events"].pop(0)
            if case == "changed_overlap":
                native["events"][-1]["quantity"] = 2
            native["events"].append(event)
            if case == "duplicated_id":
                native["events"].append(event.copy())
        result = await world.call(tool, args)
        if tool == "farm_clear":
            result.update(session_id=args["session_id"], control_epoch=args["control_epoch"])
            result["after"] = {"cleared": True, "new_debris": 1}
        return result

    async def decide(state, goals, records, read):
        if state["seq"] == 1:
            return PlannedAction("wood", "farm_clear", {"target": TILE, "obstacle": obstacle})
        if state["seq"] == 3 or case == "partial" and state["seq"] == 4:
            return PlannedAction("wood", "move_to", {"target": TILE}, metadata={"wood_drop_id": drop["id"]})
        return None

    loop = SeasonLoop(call, tmp_path / "run.sqlite", run_id="run", decide=decide, observe_interval=0)
    assert (await loop.run(GOALS))["status"] == "completed"
    [(tool, args)] = world.writes
    assert tool == "farm_clear"
    observed = [row for row in loop.records() if row["status"] == "wood_pickup_observed"]
    assert len(observed) == (2 if case == "partial" else 1)
    for event_id, row in enumerate(observed, 1):
        assert row["operation_id"] is None
        evidence = row["evidence"]
        assert evidence["drop_id"] == drop["id"]
        assert evidence["origin"] == (origin if verified else None)
        assert evidence["source_operation_id"] == (args["operation_id"] if verified else None)
        assert evidence["before"]["seq"] == event_id + 2 and evidence["after"]["seq"] == event_id + 3
        if verified:
            assert evidence["source_target"] == TILE
            assert evidence["event_ids"] == [3 if retained_history else event_id]
        else:
            assert "event_ids" not in evidence
