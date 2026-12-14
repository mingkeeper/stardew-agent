"""Isolated host/bridge transcript tests. No SMAPI process, configured port or save is used."""

import asyncio
from copy import deepcopy

import pytest
from jsonschema import validate
from pydantic import ValidationError

from stardew_agent.farm_host import FarmShift, new_shift
from stardew_agent.farm_policy import FarmPlan, Schedule
from stardew_agent.mcp_server import FARM_WORK_TOOL


def at(x=69, y=20, map_id="Farm"):
    return dict(x=x, y=y, map_id=map_id)


def stack(item, n, slot=0, category="produce", quality=0, reserved=False):
    return dict(item_id=item, quantity=n, quality=quality, slot=slot, category=category, stack_id=f"{item}-{slot}",
                reserved=reserved, shippable=True)


def chest(x=69, category="produce", items=None, free=1, locked=False, merge=None):
    return dict(chest_id=f"box-{x}", target=at(x), category=category, free=free, items=items or [],
                locked=locked, merge=merge or {})


def bed(x=4, y=19, map_id="Farm", **overrides):
    row = dict(target=at(x, y, map_id), plot="4,19", blocked=False, dead=False, tilled=False, crop=False,
               seed_id=None, wet=False, sprinkler=False, mature=False, obstacle=None, needs_water=False, fertilizer=None)
    return {**row, **overrides}


def building(kind, x=32, y=38, inside=None, **extra):
    return {**dict(kind=kind, type=kind, building_id=f"{x},{y}", target=at(x, y), ready=True, animal_door=None,
                   entry=at(3, 5, inside) if inside else None, door_open=False, output_id=None), **extra}


def world(map_id="Farm", **changes):
    return {**dict(position=at(64, 18, map_id), season="spring", day_of_month=2, rain=False, energy=250,
                   time=610, inventory=[], capacity=12, keep=[], busy=False, chest_recipe=True, buildings=[],
                   water=20, refill=[at(70, 28)], can_graze=True, animals=[], ground=[], slime_water=[],
                   slime_balls=[], residents=0, troughs=[], hopper=None, machines=[], outputs=[], fields=[],
                   depot=dict(chests=[], candidates={}) if map_id == "Farm" else None, shipped=[], interior=None), **changes}


def frame(data, seq=1, epoch=2, session="session", day=10):
    return dict(ok=True, map_id=data["position"]["map_id"], session_id=session, control_epoch=epoch,
                day=day, seq=seq, data=deepcopy(data))


def schedule(data, modules=None, **policy):
    plan = FarmPlan(modules=modules or ["storage"], **policy)
    return Schedule(plan, frame(data), new_shift(plan), {"(O)472": dict(days_to_maturity=4, seasons=["spring"])})


def test_global_merge_then_empty_with_unique_quality_and_private_markers():
    wood = stack("(O)388", 25, 3, "materials")
    data = world(inventory=[wood, stack("(O)72", 1, 4, "minerals", reserved=True),
                            stack("(O)24", 5, 5), stack("(O)18", 5, 6)])
    data["depot"]["chests"] = [chest(69, "materials"), chest(70, "materials", free=0, merge={"3": 8}),
                                chest(71, "materials", free=0, merge={"3": 2}), chest(72)]
    data["keep"] = ["(O)24"]
    order = schedule(data, store=["(O)388", "(O)72", "(O)24"])
    choices = list(order.deposits())
    assert [(c.target["x"], c.work["quantity"], c.work["merge_only"]) for c in choices] == [
        (70, 8, True), (71, 2, True), (69, 25, False)]
    assert not order.missing
    data["depot"]["chests"] = [chest(70, "materials", locked=True)]
    data["depot"]["candidates"] = {"materials": [at(71)]}
    order = schedule(data, store=["(O)388"], craft_chests=1)
    assert list(order.deposits()) == [] and order.missing == {"container_locked/materials"}


def test_expansion_requires_a_need_compatible_capacity_and_authorized_stock():
    data = world(inventory=[stack("(O)388", 60, 0, "materials"), stack("(O)24", 2, 1)])
    data["depot"]["candidates"]["produce"] = [at(75), at(76)]
    assert not list(schedule(data, craft_chests=1).deposits())
    assert not list(schedule(data, store=["(O)24"]).deposits())
    assert not list(schedule(data, store=["(O)24"], keep=["(O)388"], craft_chests=1).deposits())
    data["depot"]["chests"] = [chest(free=0)]
    choices = list(schedule(data, store=["(O)24"], craft_chests=1).deposits())
    assert all(c.task == "depot_expand" and c.work["wood_floor"] == 0 for c in choices)
    assert [c.target["x"] for c in choices] == [75, 76]
    data["depot"]["chests"] = [chest(free=1)]
    assert [c.task for c in schedule(data, store=["(O)24"], craft_chests=1).deposits()] == ["depot_deposit"]
    data["depot"].update(chests=[], candidates={})
    order = schedule(data, store=["(O)24"], craft_chests=1)
    assert not list(order.deposits()) and order.missing == {"no_placement_tile/produce"}


def test_organize_only_misfiled_unprotected_stacks_and_withdraw_exact_quality():
    data = world(inventory=[stack("(O)472", 8, 0, "supplies", quality=2)])
    data["depot"]["chests"] = [
        chest(69, "materials", items=[stack("(O)388", 80, 0, "materials"), stack("(O)24", 5, 1),
                                      stack("(O)72", 2, 2, "minerals", reserved=True)]),
        chest(71, "supplies", items=[stack("(O)472", 6, 0, "supplies")]),
    ]
    stranded = schedule(data, organize=True)
    assert not list(stranded.organize()) and stranded.missing == {"organize_no_destination/produce"}
    data["depot"]["chests"].append(chest(75))
    s = schedule(data, organize=True, carry=[{"item_id": "(O)472", "quantity": 3}])
    assert [a.work["item_id"] for a in s.organize()] == ["(O)24"]
    move, = s.withdrawals()
    assert move.work["quality"] == 0 and move.work["quantity"] == 3 and move.work["reserve_empty"] == 1


def test_sprinkler_coverage_alone_is_not_wet_rain_is_outdoors_only_and_seasons_guard_clearing():
    data = world(fields=[bed(crop=True, sprinkler=True, needs_water=True),
                         bed(5, crop=True, sprinkler=True, wet=True), bed(6, obstacle="tree")],
                 inventory=[stack("(O)472", 3, 0, "supplies")])
    opts = {"modules": ["crops"], "plots": {"*": {"seed_id": "(O)472", "clear": True}}}
    assert [a.task for a in schedule(data, **opts).field_actions()] == ["farm_water"]
    data.update(rain=True, day_of_month=26)
    s = schedule(data, **opts)
    assert not list(s.field_actions()) and s.missing == {"wrong_season/(O)472"}
    data.update(position=at(5, 12, "Greenhouse"), fields=[bed(4, 10, "Greenhouse")], rain=False)
    opts["plots"] = {"greenhouse": {"seed_id": "(O)472"}}
    assert [a.task for a in schedule(data, **opts).field_actions()] == ["farm_till"]


def test_planting_prefers_prepared_alternatives_only_within_the_same_order():
    data = world(position=at(4, 19), inventory=[stack("(O)472", 3), stack("(O)368", 3, 1)],
                 fields=[bed(), bed(5, tilled=True), bed(6, tilled=True, fertilizer="368"),
                         bed(7, tilled=True, blocked=True), bed(8, obstacle="tree"),
                         bed(10, plot="10,19", crop=True, needs_water=True),
                         bed(11, plot="10,19", crop=True, mature=True), bed(12, plot="10,19", tilled=True)])
    plan = {"*": {"seed_id": "(O)472", "fertilizer_id": "(O)368", "clear": True},
            "10,19": {"seed_id": "(O)472", "limit": 1}}
    jobs = schedule(data, ["crops"], plots=plan)
    assert [(a.task, a.target["x"]) for a in jobs.field_actions()] == [
        ("farm_harvest", 11), ("farm_plant", 6), ("farm_fertilize", 5), ("farm_till", 4),
        ("farm_water", 10), ("farm_plant", 12)]
    data["fields"][2]["blocked"] = True
    choices = schedule(data, ["crops"], plots=plan).field_actions()
    assert next(a for a in choices if a.task != "farm_harvest").target == at(5, 19)
    data["inventory"][0]["reserved"] = True
    assert [a.task for a in schedule(data, ["crops"], plots=plan).field_actions()] == ["farm_harvest", "farm_water"]


def test_no_unrequested_machine_inputs_or_over_budget_mill_or_ship():
    mill = building("mill", 25, 57, mill_input=at(26, 58))
    data = world(buildings=[mill, building("shipping", type="Shipping Bin")],
                 inventory=[stack("(O)262", 8), stack("(O)398", 5, 1)],
                 machines=[dict(target=at(63), machine_id="(BC)Dehydrator", state="idle"),
                           dict(target=at(64), machine_id="(BC)12", state="processing")])
    p = schedule(data, modules=["production"], inputs={"(BC)Dehydrator": {"item_id": "(O)398", "quantity": 4}},
                 mill=[{"item_id": "(O)262", "quantity": 7}])
    assert not list(p.production()) and not list(p.shipping())
    assert "mill_whole_stack_required/(O)262" in p.missing
    p = schedule(data, modules=["production"], inputs={"(BC)Dehydrator": {"item_id": "(O)398", "quantity": 5}},
                 mill=[{"item_id": "(O)262", "quantity": 8}], ship=[{"item_id": "(O)262", "quantity": 2}])
    assert [(a.task, a.work["quantity"]) for a in p.production()] == [("machine_load", 5), ("mill_load", 8)]
    shipment, = p.shipping()
    assert shipment.work["expected_shipped"] == 0 and shipment.work["quantity"] == 2


def test_explicit_permissions_and_no_implicit_silo_or_grazing():
    with pytest.raises(ValidationError):
        FarmPlan(modules=["animals"], hay=4, silo_hay=5)
    with pytest.raises(ValidationError):
        FarmPlan(modules=["storage"], store=["(O)388"], keep=["(O)388"])
    coop = building("coop", animal_door=at(35, 40))
    data = world(buildings=[coop], animals=[dict(animal_id="1", target=at(), petted=False,
                                               produce="184", harvest_type="HarvestWithTool")])
    assert [a.task for a in schedule(data, ["animals"]).animals()] == ["animal_pet", "animal_collect"]
    data["can_graze"] = False
    assert all(a.task != "animal_door" for a in schedule(data, ["animals"], graze=True).animals())
    data.update(can_graze=True, residents=2, hopper=at(5, 4), troughs=[dict(target=at(5, 5), stocked=False)])
    assert [a.task for a in schedule(data, ["animals"], graze=True, hay=2, silo_hay=2).animals()] == [
        "animal_door", "animal_pet", "animal_collect", "hay_take"]


class Bridge:
    """Respond from frames owned by this test. Validate every emitted action against tools/list."""

    def __init__(self, farm, handle):
        self.data, self.handle = farm, handle
        self.seq, self.epoch, self.day, self.session = 0, 2, 10, "session"
        self.requests, self.receipts = [], {}

    async def __call__(self, tool, args):
        if tool == "farm_details":
            self.seq += 1
            return frame(self.data, self.seq, self.epoch, self.session, self.day)
        if tool == "crop_info":
            return {"ok": True, "seasons": ["spring"], "days_to_maturity": 4, **args}
        assert tool in {"farm_work", "travel_to"}
        self.requests.append(deepcopy(args))
        if tool == "farm_work":
            validate(args, FARM_WORK_TOOL.inputSchema)
        if args.get("receipt_only"):
            return self.receipts.get(args["operation_id"], {"status": "unknown", "reason": "operation_missing"})
        assert args["operation_id"] not in self.receipts
        result = self.handle(self, args.get("work", {"task": tool}), args["target"])
        reply = {**{k: args[k] for k in ("session_id", "control_epoch", "operation_id", "target")},
                 "status": "succeeded", "reason": "completed", **result}
        self.receipts[args["operation_id"]] = reply
        return reply

    @property
    def tasks(self):
        return [args.get("work", {"task": "travel_to"})["task"] for args in self.requests]


def run(bridge, plan, progress=None, **kwargs):
    return asyncio.run(FarmShift(plan, bridge, progress).run(**kwargs))


@pytest.mark.parametrize("start_y,limit,stock", [(24, 1, 6), (23, 1, 6), (23, 3, 6), (23, 3, 1)])
def test_planting_finishes_each_tile_after_moving_and_losing_till_reply(start_y, limit, stock):
    seeds = stack("(O)472", stock, 0, "supplies")
    rows = [bed(12, y, plot="10,19") for y in range(19, 24)]
    data = world(fields=rows, position=at(12, start_y), inventory=[seeds], energy=270, water=30)

    def handle(bridge, work, target):
        row = next(r for r in rows if r["target"] == target)
        if work["task"] == "farm_till":
            if data["position"] == target:
                data["position"] = at(12, target["y"] - 1)
            data["energy"] -= 2
            row["tilled"] = True
        elif work["task"] == "farm_plant":
            row.update(crop=True, needs_water=True, seed_id="472")
            seeds["quantity"] -= 1
            if not seeds["quantity"]:
                data["inventory"].remove(seeds)
            return {"before": {"seeds": seeds["quantity"] + 1}, "after": {"seeds": seeds["quantity"]}}
        else:
            assert work["task"] == "farm_water"
            row["wet"] = True
            data["water"] -= 1
            data["energy"] -= 2
        return {}

    bridge = Bridge(data, handle)

    async def lose_reply(tool, args):
        result = await bridge(tool, args)
        if tool == "farm_work":
            raise TimeoutError
        return result

    plan = FarmPlan(modules=["crops"], plots={"10,19": {"seed_id": "(O)472", "limit": limit}})
    progress = new_shift(plan)
    assert run(lose_reply, plan, progress)["reason"] == "transport_error"
    result = run(bridge, plan, progress)
    assert bridge.requests[1] == {**bridge.requests[0], "receipt_only": True}
    n = min(limit, stock)
    assert result["completed"] == {"farm_till": n, "farm_plant": n, "farm_water": n}
    assert result["remaining"] == (["seed_missing/(O)472"] if stock < limit else [])
    assert (data["energy"], data["water"], seeds["quantity"]) == (270 - 4 * n, 30 - n, stock - n)
    assert all(r["tilled"] == r["crop"] == r["wet"] for r in rows)
    assert rows[-1]["wet"]


def test_unreachable_prepared_tile_falls_back_without_spending_the_seed_twice():
    seeds = stack("(O)472", 2)
    fallback = bed(4)
    data = world(fields=[fallback, bed(5, tilled=True)], position=at(4, 19), inventory=[seeds])

    def handle(bridge, work, target):
        if target == at(5, 19):
            return {"status": "failed", "reason": "unreachable"}
        if work["task"] == "farm_till":
            fallback["tilled"] = True
            return {}
        fallback.update(crop=True, seed_id="472")
        seeds["quantity"] -= 1
        return {"before": {"seeds": 2}, "after": {"seeds": 1}}

    bridge = Bridge(data, handle)
    result = run(bridge, FarmPlan(modules=["crops"], plots={"*": {"seed_id": "(O)472", "limit": 1}}))
    assert [(a["work"]["task"], a["target"]["x"]) for a in bridge.requests] == [
        ("farm_plant", 5), ("farm_till", 4), ("farm_plant", 4)]
    assert result["spent"] == {"plant/*": 1} and seeds["quantity"] == 1


def test_clear_fertilize_plant_refill_and_water_with_action_limit_and_restart():
    seeds, fertilizer = stack("(O)472", 2, 0, "supplies"), stack("(O)368", 1, 1, "supplies")
    row = bed(obstacle="weed")
    data = world(inventory=[seeds, fertilizer], fields=[row, bed(5, obstacle="weed")], water=0, position=at(4, 19))

    def handle(bridge, work, target):
        match work["task"]:
            case "farm_clear":
                assert target == row["target"]
                row["obstacle"] = None
                data["position"] = at(5, 19)
            case "farm_till":
                row["tilled"] = True
            case "farm_fertilize":
                data["inventory"].remove(fertilizer)
                row["fertilizer"] = "368"
            case "farm_plant":
                row.update(crop=True, needs_water=True, seed_id="472")
                seeds["quantity"] -= 1
                return {"before": {"seeds": 2}, "after": {"seeds": 1}}
            case "farm_fill":
                assert target == at(70, 28)
                data["water"] = 40
            case "farm_water":
                row.update(wet=True, needs_water=False)
                data["water"] -= 1
        return {}

    bridge = Bridge(data, handle)
    plan = FarmPlan(modules=["crops"], max_actions=3, plots={"4,19": {
        "seed_id": "(O)472", "fertilizer_id": "(O)368", "clear": True, "limit": 1}})
    progress = new_shift(plan)
    assert run(bridge, plan, progress, preview=True)["next"]["work"]["task"] == "farm_clear" and not bridge.requests
    assert run(bridge, plan, progress)["reason"] == "action_limit"
    assert run(bridge, plan, progress)["status"] == "succeeded"
    assert bridge.tasks == ["farm_clear", "farm_till", "farm_fertilize", "farm_plant", "farm_fill", "farm_water"]
    assert row["wet"] and data["water"] == 39 and seeds["quantity"] == 1


def test_machine_full_bag_returns_to_depot_merges_only_new_gain_then_resumes_inside():
    shed = building("brewery", 15, 8, "Shed_A")
    fruit = stack("(O)400", 5, 0)
    wine = stack("(O)348", 2, 1, "food")
    machine = dict(target=at(4, 4, "Shed_A"), machine_id="(BC)12", state="ready", output_id="(O)348")
    other = dict(target=at(5, 4, "Shed_A"), machine_id="(BC)12", state="processing", output_id=None)
    data = world(buildings=[shed], inventory=[fruit], capacity=3)
    data["depot"]["chests"] = [chest(69, "food", free=1)]
    inside = world("Shed_A", buildings=[shed], capacity=3, inventory=data["inventory"],
                   interior="brewery", machines=[machine, other])

    def handle(bridge, work, target):
        match work["task"]:
            case "travel_to":
                bridge.data = inside if target["map_id"] == "Shed_A" else data
                bridge.data["position"] = target
            case "machine_collect":
                assert target == machine["target"]
                data["inventory"].append(wine)
                machine.update(state="idle", output_id=None)
                return {"after": {"gained": 2, "item_id": "(O)348"}}
            case "depot_deposit":
                assert work["quantity"] == 2 and work["item_id"] == "(O)348"
                data["inventory"].remove(wine)
                return {"before": {"source": 2, "destination": 0},
                        "after": {"source": 0, "destination": 2, "quantity": 2}}
            case "machine_load":
                assert work["item_id"] == "(O)400" and work["quantity"] == 1
                fruit["quantity"] -= 1
                machine["state"] = "processing"
                return {"after": {"consumed": 1, "state": "processing"}}
        return {}

    bridge = Bridge(data, handle)
    plan = FarmPlan(modules=["storage", "production"], inputs={"(BC)12": {"item_id": "(O)400", "quantity": 1}})
    result = run(bridge, plan)
    assert result["status"] == "succeeded" and result["spent"] == {"input/(BC)12": 1}
    assert bridge.tasks == ["travel_to", "machine_collect", "travel_to", "depot_deposit",
                            "travel_to", "machine_load", "travel_to"]
    assert fruit["quantity"] == 4


def test_same_id_and_quality_preserves_the_original_wine_stack():
    original, fresh = stack("(O)348", 5, 0, "food"), stack("(O)348", 1, 1, "food")
    keg = dict(target=at(62), machine_id="(BC)12", state="ready", output_id="(O)348")
    data = world(inventory=[original], machines=[keg])
    data["depot"]["chests"].append(chest(71, category="food"))

    def handle(bridge, work, target):
        if work["task"] == "machine_collect":
            data["inventory"].append(fresh)
            keg.update(state="idle", output_id=None)
            return {"after": {"item_id": "(O)348", "gained": 1}}
        assert work["task"] == "depot_deposit" and work["stack_id"] == fresh["stack_id"] and work["source_slot"] == 1
        data["inventory"].pop()
        return {"before": {"source": 6, "destination": 0}, "after": {"source": 5, "destination": 1, "quantity": 1}}

    bridge = Bridge(data, handle)
    assert run(bridge, FarmPlan(modules=["production"]))["status"] == "succeeded"
    assert data["inventory"] == [original] and bridge.tasks == ["machine_collect", "depot_deposit"]


def test_harvest_replants_without_depositing_the_original_inventory():
    veg = stack("(O)24", 9)
    seeds = stack("(O)472", 3, 1, "supplies")
    row = bed(tilled=True, crop=True, mature=True, wet=True)
    data = world(fields=[row], inventory=[veg, seeds])
    data["depot"]["chests"].append(chest())

    def handle(bridge, work, target):
        if work["task"] == "farm_harvest":
            veg["quantity"] += 1
            row.update(mature=False, crop=False)
            return {"before": {"quantity": 9}, "after": {"quantity": 10, "item_id": "(O)24"}}
        if work["task"] == "farm_plant":
            row.update(crop=True, seed_id="472")
            seeds["quantity"] -= 1
            return {"before": {"seeds": 3}, "after": {"seeds": 2}}
        assert work["task"] == "depot_deposit" and work["quantity"] == 1
        veg["quantity"] -= 1
        return {"before": {"source": 10, "destination": 0}, "after": {"source": 9, "destination": 1, "quantity": 1}}

    bridge = Bridge(data, handle)
    result = run(bridge, FarmPlan(modules=["crops"], plots={"*": {"seed_id": "(O)472"}}))
    assert result["status"] == "succeeded" and veg["quantity"] == 9
    assert bridge.tasks == ["farm_harvest", "farm_plant", "depot_deposit"]


@pytest.mark.parametrize("pickup", [True, False])
def test_deferred_scythe_drop_is_not_inventory_until_the_bag_changes(pickup):
    row = bed(tilled=True, crop=True, mature=True)
    data = world(fields=[row])
    data["depot"]["chests"].append(chest())

    def handle(bridge, work, target):
        if work["task"] == "farm_harvest":
            row.update(mature=False, crop=False)
            return {"before": {"quantity": 0}, "after": {"quantity": 0, "new_debris": 1, "item_id": "(O)262"}}
        assert pickup and work["task"] == "depot_deposit"
        data["inventory"].clear()
        return {"before": {"source": 1, "destination": 0}, "after": {"source": 0, "destination": 1, "quantity": 1}}

    bridge = Bridge(data, handle)

    async def delayed(tool, args):
        if pickup and tool == "farm_details" and bridge.seq == 2:
            data["inventory"].append(stack("(O)262", 1))
        return await bridge(tool, args)

    result = run(delayed, FarmPlan(modules=["crops"]))
    if pickup:
        assert result["status"] == "succeeded" and bridge.tasks == ["farm_harvest", "depot_deposit"]
    else:
        assert result["status"] == "partial" and result["dropped"][0]["item_id"] == "(O)262"
        assert bridge.tasks == ["farm_harvest"]


def test_lost_receipt_is_only_polled_and_manual_takeover_stops_further_writes():
    animal = dict(animal_id="1", target=at(), petted=False, harvest_type="DropOvernight", produce=None)
    data = world(animals=[animal])
    plan = FarmPlan(modules=["animals"])

    def handle(bridge, work, target):
        animal["petted"] = True
        return {"after": {"petted": True}}

    bridge = Bridge(data, handle)
    progress = new_shift(plan)

    async def disconnected(tool, args):
        result = await bridge(tool, args)
        if tool == "farm_work":
            raise TimeoutError
        return result

    assert run(disconnected, plan, progress)["status"] == "unknown"
    assert run(bridge, plan, progress)["status"] == "succeeded"
    assert [a["receipt_only"] for a in bridge.requests] == [False, True]
    assert bridge.requests[0]["operation_id"] == bridge.requests[1]["operation_id"]
    animal["petted"] = False
    bridge.epoch += 1
    assert run(bridge, plan, progress)["reason"] == "stale_control"
    assert len(bridge.requests) == 2


def test_partial_and_unknown_outcomes_never_reissue_inventory_writes():
    data = world(inventory=[stack("(O)24", 5)])
    data["depot"]["chests"] = [chest(), chest(70)]
    plan = FarmPlan(modules=["storage"], store=["(O)24"])
    for outcome in ({"status": "unknown", "reason": "network_lost"}, {"after": {"quantity": 5}}):
        bridge = Bridge(data, lambda *args: outcome)
        progress = new_shift(plan)
        assert run(bridge, plan, progress)["status"] == "unknown"
        assert run(bridge, plan, progress)["status"] == "unknown"
        assert sum(not a["receipt_only"] for a in bridge.requests) == 1


def test_cross_map_response_loss_reconciles_the_original_trip():
    shed = building("brewery", 15, 8, "Shed_A")
    farm = world(buildings=[shed])

    def handle(bridge, work, target):
        assert work["task"] == "travel_to"
        bridge.data = world("Shed_A", buildings=[shed], interior="brewery") if target["map_id"] == "Shed_A" else farm
        bridge.data["position"] = target
        return {}

    bridge = Bridge(farm, handle)

    async def lost(tool, args):
        receipt = await bridge(tool, args)
        if tool == "travel_to":
            raise OSError
        return receipt

    plan = FarmPlan(modules=["production"])
    progress = new_shift(plan)
    assert run(lost, plan, progress)["status"] == "unknown"
    assert run(bridge, plan, progress)["status"] == "succeeded"
    first, poll, home = bridge.requests
    assert poll == {**first, "receipt_only": True} and home["target"]["map_id"] == "Farm"


def test_two_farmhands_contend_for_the_last_five_seeds_without_overdrawing():
    async def race():
        shared = chest(category="supplies", items=[stack("(O)472", 5, 0, "supplies")])
        plan = FarmPlan(modules=["storage"], carry=[{"item_id": "(O)472", "quantity": 5}])
        observed = asyncio.Barrier(2)

        def take(bridge, work, target):
            if not shared["items"]:
                return {"status": "failed", "reason": "slot_changed"}
            bridge.data["inventory"].append(shared["items"].pop())
            return {"before": {"source": 5, "destination": 0}, "after": {"quantity": 5, "source": 0, "destination": 5}}

        async def participant():
            bridge = Bridge(world(depot={"chests": [shared], "candidates": {}}), take)

            async def call(tool, args):
                result = await bridge(tool, args)
                if tool == "farm_details" and bridge.seq == 1:
                    await observed.wait()
                return result

            result = await FarmShift(plan, call).run()
            return result, bridge

        pair = await asyncio.gather(participant(), participant())
        assert sorted(result["status"] for result, _ in pair) == ["partial", "succeeded"]
        assert sum(item["quantity"] for _, b in pair for item in b.data["inventory"]) == 5
        assert not shared["items"] and all(b.tasks == ["depot_withdraw"] for _, b in pair)

    asyncio.run(race())


def test_lost_placement_retains_the_craft_and_uses_a_second_tile_without_recrafting():
    wood, product = stack("(O)388", 80, 0, "materials"), stack("(O)24", 4, 1)
    data = world(inventory=[wood, product])
    data["depot"]["candidates"]["produce"] = [at(75), at(76)]

    def handle(bridge, work, target):
        if work["task"] == "depot_deposit":
            data["inventory"].remove(product)
            return {"before": {"source": 4, "destination": 0}, "after": {"quantity": 4, "source": 0, "destination": 4}}
        assert work["task"] == "depot_expand"
        if target == at(75):
            assert "wood_floor" in work
            wood["quantity"] -= 50
            data["inventory"].append(stack("(BC)130", 1, 2, "equipment"))
            data["depot"]["candidates"]["produce"].pop(0)
            return {"status": "failed", "reason": "placement_blocked", "after": {
                "craft": {"item_id": "(BC)130", "gained": 1}, "retained_slot": 2}}
        assert target == at(76) and work["chest_slot"] == 2 and "wood_floor" not in work
        data["inventory"].pop()
        data["depot"]["chests"].append(chest(76))
        return {"after": {"category": "produce", "chest_id": "box-76"}}

    bridge = Bridge(data, handle)
    result = run(bridge, FarmPlan(modules=["storage"], store=["(O)24"], craft_chests=1))
    assert result["spent"] == {"crafted": 1}
    assert wood["quantity"] == 30 and bridge.tasks == ["depot_expand", "depot_expand", "depot_deposit"]
    assert result["status"] == "succeeded"


def test_unreachable_and_locked_containers_are_skipped_without_unnecessary_crafting():
    data = world(inventory=[stack("(O)24", 1)])
    data["depot"]["chests"] = [chest(69), chest(70), chest(71)]

    def handle(bridge, work, target):
        if target == at(69):
            return {"status": "failed", "reason": "unreachable"}
        if target == at(70):
            return {"status": "failed", "reason": "container_locked"}
        data["inventory"].clear()
        return {"before": {"source": 1, "destination": 0}, "after": {"quantity": 1, "source": 0, "destination": 1}}

    bridge = Bridge(data, handle)
    result = run(bridge, FarmPlan(modules=["storage"], store=["(O)24"], craft_chests=2))
    assert [a["target"]["x"] for a in bridge.requests] == [69, 70, 70, 71]
    assert result["status"] == "succeeded" and not data["inventory"]


def test_door_animal_hay_and_product_visit_uses_actual_interior_then_returns():
    coop = building("coop", 32, 38, "Coop_A", animal_door=at(34, 40))
    animal = dict(animal_id="22", target=at(1, 3, "Coop_A"), petted=False, produce=None, harvest_type="DropOvernight")
    data = world(buildings=[coop])
    data["depot"]["chests"].append(chest(75))
    interior = world("Coop_A", buildings=[coop], interior="coop", inventory=data["inventory"], animals=[animal],
                     residents=1, troughs=[dict(target=at(2, 4, "Coop_A"), stocked=False)], hopper=at(3, 4, "Coop_A"),
                     ground=[dict(target=at(2, 3, "Coop_A"), item_id="(O)176", quality=0)])

    def handle(bridge, work, target):
        match work["task"]:
            case "travel_to":
                bridge.data = interior if target["map_id"] == "Coop_A" else data
                bridge.data["position"] = target
            case "animal_door":
                coop["door_open"] = True
                return {"after": {"door_open": True}}
            case "animal_pet":
                if target == at(1, 3, "Coop_A"):
                    animal["target"] = at(2, 3, "Coop_A")
                    return {"status": "failed", "reason": "animal_moved"}
                animal["petted"] = True
                return {"after": {"petted": True}}
            case "hay_take":
                data["inventory"].append(stack("(O)178", 1, 0, "supplies"))
                return {"after": {"gained": 1, "spent": 1}}
            case "animal_feed":
                data["inventory"].clear()
                interior["troughs"][0]["stocked"] = True
                return {"after": {"stocked": True}}
            case "ground_collect":
                interior["ground"].clear()
                data["inventory"].append(stack("(O)176", 1))
                return {"after": {"item_id": "(O)176", "gained": 1}}
            case "depot_deposit":
                data["inventory"].clear()
                return {"before": {"source": 1, "destination": 0}, "after": {"quantity": 1, "source": 0, "destination": 1}}
            case _:
                pytest.fail(work["task"])
        return {}

    bridge = Bridge(data, handle)
    plan = FarmPlan(modules=["animals"], hay=1, silo_hay=1, graze=True)
    result = run(bridge, plan)
    assert bridge.tasks == ["animal_door", "travel_to", "animal_pet", "animal_pet", "hay_take",
                            "animal_feed", "ground_collect", "travel_to", "depot_deposit"]
    assert result["status"] == "succeeded" and result["spent"] == {"silo": 1, "hay": 1}
    assert not data["inventory"] and animal["petted"] and interior["troughs"][0]["stocked"]


@pytest.mark.parametrize("stock", [0, 2])
def test_resupply_returns_to_the_same_actual_shed_or_reports_the_remaining_order(stock):
    shed = building("brewery", 15, 8, "Shed_A", door=at(18, 10))
    data = world(buildings=[shed], inventory=[stack("(O)400", 1)])
    box = chest(75, items=[stack("(O)400", stock)] if stock else [])
    data["depot"]["chests"].append(box)
    kegs = [dict(target=at(x, 4, "Shed_A"), machine_id="(BC)12", state="idle") for x in (3, 4)]
    inside = world("Shed_A", buildings=[shed], interior="brewery", machines=kegs, inventory=data["inventory"])

    def handle(bridge, work, target):
        if work["task"] == "travel_to":
            assert target in (at(18, 11), shed["entry"])
            bridge.data = inside if target["map_id"] == "Shed_A" else data
            bridge.data["position"] = target
            return {}
        if work["task"] == "machine_load":
            data["inventory"].pop()
            kegs[target["x"] - 3]["state"] = "processing"
            return {"after": {"consumed": 1, "state": "processing"}}
        assert work["task"] == "depot_withdraw" and work["quantity"] == 1
        count = box["items"][0]["quantity"]
        box["items"][0]["quantity"] -= 1
        if count == 1:
            box["items"].clear()
        data["inventory"].append(stack("(O)400", 1))
        return {"before": {"source": count, "destination": 0},
                "after": {"source": count - 1, "destination": 1, "quantity": 1}}

    bridge = Bridge(data, handle)
    plan = FarmPlan(modules=["production", "storage"], inputs={"(BC)12": {"item_id": "(O)400", "quantity": 2}},
                    carry=[{"item_id": "(O)400", "quantity": 1}])
    result = run(bridge, plan)
    if stock:
        assert result["status"] == "succeeded" and result["spent"] == {"input/(BC)12": 2}
        assert data["inventory"][0]["quantity"] == 1 and all(k["state"] == "processing" for k in kegs)
        assert bridge.tasks.count("travel_to") == 4
    else:
        assert result["status"] == "partial" and "Shed_A/input_missing/(O)400" in result["remaining"]
        assert bridge.tasks == ["travel_to", "machine_load", "travel_to"]


def test_pond_edges_and_native_output_containers_are_distinct_from_storage():
    pond = building("fish_pond", 4, 44, output_id="(O)812", quality=0)
    mill = building("mill", 25, 57)
    hut = building("junimo", 11, 26)
    data = world(buildings=[pond, mill, hut], outputs=[
        {"building_id": hut["building_id"], "target": at(12, 27), "locked": False, "items": [
            stack("(O)Raisins", 2, category="food"), stack("(O)24", 2, 1)]},
        {"building_id": mill["building_id"], "target": at(28, 58), "locked": False, "items": [stack("(O)246", 4)]},
        {"building_id": "grabber", "target": at(4, 4, "Barn_X"), "locked": True, "items": None},
    ])
    jobs = schedule(data, ["crops", "animals", "production"])
    assert [a.target for a in jobs.animals()] == [at(6, 48), at(4, 46), at(8, 46), at(6, 44)]
    assert [a.work["item_id"] for a in jobs.outputs()] == ["(O)24", "(O)246"]
    assert jobs.missing == {"container_locked/grabber"}


def test_refill_tries_both_ponds_with_a_bound():
    data = world(water=0, refill=[at(70, y) for y in range(28, 33)] + [at(33, y) for y in range(51, 57)])
    choices = list(schedule(data, ["crops"]).refill())
    assert [a.target["x"] for a in choices] == [70, 70, 70, 33, 33, 33]


def test_unknown_plot_or_protected_full_backpack_cannot_issue_a_mutation():
    data = world(fields=[bed(mature=True, crop=True)], capacity=1,
                 inventory=[stack("(O)24", 6, reserved=True)])
    bridge = Bridge(data, lambda *_: pytest.fail("unexpected mutation"))
    assert run(bridge, FarmPlan(modules=["crops"], plots={"61,20": {"seed_id": "(O)472"}}))["reason"] == "unknown_plot"
    result = run(bridge, FarmPlan(modules=["crops"], store=["(O)24"]))
    assert result["remaining"] == ["inventory_full"] and not bridge.requests


@pytest.mark.parametrize("change,reason", [("session", "stale_session"), ("day", "stale_day")])
def test_never_continue_a_journal_across_days_or_sessions(change, reason):
    data = world()
    bridge = Bridge(data, lambda *_: pytest.fail("unexpected mutation"))
    plan = FarmPlan(modules=["storage"], store=["(O)24"])
    progress = new_shift(plan)
    assert run(bridge, plan, progress)["status"] == "succeeded"
    if change == "session":
        bridge.session, bridge.seq = "replacement", 0
    else:
        bridge.day += 1
    data["inventory"] = [stack("(O)24", 5)]
    data["depot"]["chests"] = [chest()]
    assert run(bridge, plan, progress)["reason"] == reason and not bridge.requests


def test_outdoor_batch_does_not_walk_to_storage_after_every_seed():
    data = world(inventory=[stack("(O)472", 3, 0, "supplies")], fields=[bed(tilled=True)])
    data["depot"]["chests"] = [chest(73, "supplies", items=[stack("(O)472", 20, 0, "supplies")])]
    plan = FarmPlan(modules=["crops", "storage"], plots={"4,19": {"seed_id": "(O)472"}},
                    carry=[{"item_id": "(O)472", "quantity": 4}])
    progress = new_shift(plan)
    crops = {"(O)472": {"seasons": ["spring"], "days_to_maturity": 4}}
    assert next(Schedule(plan, frame(data), progress, crops).candidates()).task == "depot_withdraw"
    progress["completed"]["farm_plant"] = 1
    assert next(Schedule(plan, frame(data), progress, crops).candidates()).task == "farm_plant"
    data["inventory"].clear()
    assert next(Schedule(plan, frame(data), progress, crops).candidates()).task == "depot_withdraw"


def test_organize_uses_actual_count_for_partial_transfer_and_only_redeposits_the_gain():
    misplaced = stack("(O)24", 7)
    source = chest(69, "materials", items=[misplaced])
    dest = chest(75)
    data = world(depot={"chests": [source, dest], "candidates": {}})

    def handle(bridge, work, target):
        if work["task"] == "depot_withdraw":
            assert target == source["target"] and work["quantity"] == 7
            misplaced["quantity"] = 4
            data["inventory"].append(stack("(O)24", 3, 1))
            return {"reason": "partial", "before": {"source": 7, "destination": 0},
                    "after": {"source": 4, "destination": 3, "quantity": 3}}
        assert work["task"] == "depot_deposit" and target == dest["target"] and work["quantity"] == 3
        dest["items"].append(data["inventory"].pop())
        return {"before": {"source": 3, "destination": 0}, "after": {"source": 0, "destination": 3, "quantity": 3}}

    bridge = Bridge(data, handle)
    plan = FarmPlan(modules=["storage"], max_actions=2, organize=True)
    result = run(bridge, plan)
    assert result["reason"] == "action_limit" and result["spent"] == {"organize": 3}
    assert not data["inventory"] and misplaced["quantity"] == 4 and dest["items"][0]["quantity"] == 3
