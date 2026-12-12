from copy import deepcopy

import pytest

from stardew_agent.season_loop import PlannedAction, SeasonLoop


GOALS = {"source_text": "春一照料农场，春二继续", "goals": [], "start_date": None, "end_date": None,
         "constraints": [], "unrecognized": ["照料农场"]}
TILE = {"map_id": "Farm", "x": 2, "y": 2}


class World:
    def __init__(self):
        self.writes = []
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
        self.writes.append((tool, args))
        self.apply(tool, args)
        return {"status": "succeeded", "operation_id": args["operation_id"]}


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
    applied = next(row for row in resumed.records() if row["status"] == "verified")
    assert applied["operation_id"] == world.writes[0][1]["operation_id"]
    assert applied["metadata"] == metadata
    assert applied["evidence"]["after"]["wallet"] == 460


@pytest.mark.anyio
async def test_unknown_purchase_with_only_debit_stays_paused(tmp_path):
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
    loop = SeasonLoop(world.call, tmp_path / "run.sqlite", run_id="run", decide=decide)
    assert (await loop.run(GOALS))["reason"] == "disconnected"
    assert (await loop.run(GOALS))["reason"] == "effect_unverified"
    assert world.state["wallet"] == 460
    assert len(world.writes) == 1

@pytest.mark.anyio
async def test_m1_observes_two_days_and_reconciles_starter_gift(tmp_path):
    from mcp.types import CallToolResult

    from stardew_agent.season.contracts import SeasonPlan
    from stardew_agent.season.progress import summarize_progress

    day1, day2 = "Spring 1, Year 1", "Spring 2, Year 1"
    plan = SeasonPlan.model_validate({
        "source_text": "领取礼盒，种好并浇湿15格，制箱放置并存取，睡觉后春2浇一格。",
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
    bed = {"map_id": "FarmHouse", "x": 8, "y": 4}
    gift = {"map_id": "FarmHouse", "x": 7, "y": 4}
    gift_id = "starter_gift:7:4"
    farm_entry = {"map_id": "Farm", "x": 1, "y": 2}
    farm_tiles = [
        {**TILE, "x": i, "same_frame": True, "in_bounds": True, "walkable": True,
         "tillable": True, "has_hoe_dirt": False, "crop": None, "watered": None}
        for i in range(2, 18)
    ]
    tree = {**farm_tiles[0], "x": 18, "walkable": False, "tillable": False, "obstacle": "tree"}
    farm_tiles.append(tree)
    house_tile = {**bed, "same_frame": True}
    chest_target = None
    claimed = False

    def enter(position):
        state.update(map_id=position["map_id"], tiles=farm_tiles if position["map_id"] == "Farm" else [
            house_tile, {**gift, "same_frame": True},
        ])
        state["player"].update(position)
        state["exits"] = [{"available": True, "destination": bed if position["map_id"] == "Farm" else farm_entry}]
        if position["map_id"] == "Farm":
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

    enter(bed)

    async def call(tool, args):
        nonlocal claimed, chest_target
        if tool == "observe":
            return CallToolResult(content=[], structuredContent=await world.call(tool, args))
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
            state.update(menu="DialogueBox", menu_state={
                "id": "intro", "kind": "dialogue", "options": [{"id": "continue", "available": True}],
            })
            raise ConnectionError("lost after gift")
        if tool == "travel_to":
            enter(target)
        elif tool in {"menu_choose", "menu_close", "farm_settle"}:
            state.update(menu=None, menu_state=None)
        elif tool in {"farm_till", "farm_plant", "farm_water"}:
            tile = next(tile for tile in farm_tiles if tile["x"] == target["x"])
            if tool == "farm_till":
                tile.update(has_hoe_dirt=True, watered=False)
            elif tool == "farm_plant":
                tile["crop"] = {"crop_id": "472", "dead": False}
                seeds = next(item["quantity"] for item in state["inventory"]["items"] if item["item_id"] == "(O)472")
                inventory("(O)472", seeds - 1)
            else:
                tile["watered"] = True
        elif tool == "farm_clear":
            assert args["obstacle"] == "tree"
            tree.update(obstacle=None, walkable=True)
            inventory("(O)388", 52)
        elif tool == "farm_craft":
            inventory("(O)388", 2)
            inventory("(BC)130", 1, slot=1)
            return {"status": "succeeded", "operation_id": args["operation_id"], "session_id": state["session_id"],
                    "after": {"recipe": "Chest", "cooking": False, "item_id": "(BC)130",
                              "gained": 1, "consumed": {"388": 50}}}
        elif tool == "chest_place":
            inventory("(BC)130", 0)
            chest_target = target
            enter(state["player"])
        elif tool == "interact":
            state.update(menu="ItemGrabMenu", menu_state={"id": "box", "kind": "container", "closable": True,
                         "container": {"target": target, "items": []}})
        elif tool == "chest_transfer":
            box = state["menu_state"]["container"]["items"]
            if args["direction"] == "deposit":
                inventory("(O)388", 1)
                box.append({"item_id": "(O)388", "name": "木材", "quantity": 1, "slot": 0, "quality": 0})
            else:
                inventory("(O)388", 2)
                box.clear()
        elif tool == "farm_sleep":
            for tile in farm_tiles:
                if tile["crop"]:
                    tile["watered"] = False
            farm_tiles[0]["watered"] = True
            state.update(game_date=day2, menu="ShippingMenu", menu_state={"id": "shipping"})
        else:
            pytest.fail(f"unexpected MCP tool {tool}")
        return {"status": "succeeded", "operation_id": args["operation_id"]}

    path = tmp_path / "m1.sqlite"
    assert (await SeasonLoop(call, path, run_id="m1", observe_interval=0).run(plan))["reason"] == "disconnected"
    loop = SeasonLoop(call, path, run_id="m1", observe_interval=0)
    assert await loop.run(plan) == {"status": "completed", "game_date": day2}
    tools = [tool for tool, _ in world.writes]
    assert sum(args.get("object_id") == gift_id for _, args in world.writes) == 1
    assert tools.count("farm_till") == tools.count("farm_plant") == 15
    assert tools.count("farm_water") == 16
    assert tools.count("farm_sleep") == tools.count("farm_settle") == 1
    assert tools[-3:] == ["farm_settle", "travel_to", "farm_water"]
    rows = loop.records()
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
