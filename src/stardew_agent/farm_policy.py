"""Day-bound farm orders. Every decision is derived from a fresh AgentControl frame."""

from collections import Counter
from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


ItemId = Annotated[str, Field(pattern=r"^\([A-Za-z]+\)[A-Za-z0-9_]+$", max_length=128)]
Count = Annotated[int, Field(ge=1, le=999)]
Module = Literal["storage", "crops", "animals", "production"]
CHESTS = {"(BC)130", "(BC)232", "(BC)BigChest", "(BC)BigStoneChest"}
INTERIORS = {
    "crops": {"greenhouse"}, "animals": {"barn", "coop", "slime"},
    "production": {"brewery", "animal_products", "gems", "preserves", "barn", "coop", "slime"},
    "storage": set(),
}


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Stock(Order):
    item_id: ItemId
    quality: Literal[0, 1, 2, 4] = 0
    quantity: Count


class Planting(Order):
    seed_id: ItemId
    fertilizer_id: ItemId | None = None
    limit: Count = 999
    clear: bool = False
    cut_trees: bool = False


class FarmPlan(Order):
    modules: list[Module] = Field(min_length=1, max_length=4)
    plots: dict[str, Planting] = {}
    # One authorized input per machine type. Quantity is the total per run, across buildings.
    inputs: dict[ItemId, Stock] = {}
    mill: list[Stock] = []
    ship: list[Stock] = []
    carry: list[Stock] = []
    store: list[ItemId] = []
    keep: list[ItemId] = []
    organize: bool = False
    craft_chests: int = Field(default=0, ge=0, le=16)
    place_chests: int = Field(default=0, ge=0, le=16)
    graze: bool = False
    hay: int = Field(default=0, ge=0, le=999)
    silo_hay: int = Field(default=0, ge=0, le=999)
    reserve_slots: int = Field(default=1, ge=0, le=11)
    min_energy: int = Field(default=10, ge=0)
    stop_at: int = Field(default=2300, ge=610, le=2550)
    max_actions: int = Field(default=120, ge=1, le=3600)

    @model_validator(mode="after")
    def check(self) -> Self:
        if len(set(self.modules)) != len(self.modules) or self.stop_at % 100 >= 60 or self.stop_at % 10:
            raise ValueError("模块不得重复，停止时间须为游戏内十分钟刻度")
        for group in (self.carry, self.mill, self.ship):
            if len({(row.item_id, row.quality) for row in group}) != len(group):
                raise ValueError("请合并同类同品质的额度")
        if any(row.item_id not in {"(O)262", "(O)271", "(O)284"} for row in self.mill):
            raise ValueError("磨坊只接收小麦、未碾米和甜菜")
        if self.silo_hay > self.hay:
            raise ValueError("从粮仓取用的额度不能超过喂养额度")
        if set(self.keep) & set(self.store):
            raise ValueError("常驻物品不能同时列为归仓物品")
        return self


def key(item: dict) -> str:
    return f"{item['item_id']}:{item['quality']}"


def amounts(items: list[dict]) -> Counter:
    counts = Counter()
    for item in items:
        counts[key(item)] += item["quantity"]
    return counts


def source(item: dict) -> dict:
    return {"source_slot": item["slot"], "stack_id": item["stack_id"], "stack": item["quantity"],
            "item_id": item["item_id"], "quality": item["quality"]}


@dataclass(frozen=True)
class Action:
    target: dict
    work: dict
    budget: str = ""

    @property
    def task(self):
        return self.work["task"]

    @property
    def token(self):
        p = self.target
        if "animal_id" in self.work:
            return f"{self.task}/{self.work['animal_id']}"
        entity = self.work.get("chest_id") or self.work.get("building_id") or ""
        material = self.work.get("item_id") or self.work.get("seed_id") or ""
        return f"{self.task}/{p['map_id']}/{p['x']},{p['y']}/{entity}/{material}"

    @property
    def objective(self):
        if self.task in {"depot_deposit", "depot_expand"}:
            return f"store/{key(self.work)}"
        if self.task == "depot_withdraw":
            return f"{self.task}/{key(self.work)}"
        if self.task in {"travel_to", "farm_fill"}:
            return f"{self.task}/{self.target['map_id']}"
        if self.task in {"pond_collect", "farm_ship"}:
            return f"{self.task}/{self.work['building_id']}/{key(self.work)}"
        return self.token


class Schedule:
    """Generate eligible alternatives in order. The caller executes at most one before observing again."""

    def __init__(self, plan: FarmPlan, frame: dict, progress: dict, crops: dict):
        self.plan = plan
        self.map = frame["map_id"]
        self.world = frame["data"]
        self.bag = self.world["inventory"]
        self.counts = amounts(self.bag)
        self.empty = self.world["capacity"] - len(self.bag)
        self.progress = progress
        self.spent = Counter(progress["spent"])
        self.earned = Counter(progress["earned"])
        self.crops = crops
        self.missing: set[str] = set()
        self.depot = self.world.get("depot")
        self.full = self.empty <= plan.reserve_slots
        self.modules = set(plan.modules)
        self.kept = set(plan.keep) | set(self.world["keep"])
        self.carry = {key(order.model_dump()): order.quantity for order in plan.carry}

    def distance(self, target):
        origin = self.world["position"]
        return abs(origin["x"] - target["x"]) + abs(origin["y"] - target["y"])

    def usable(self, item):
        return not item["reserved"] and item["item_id"] not in self.kept

    def stack(self, item_id, quality=0, minimum=1):
        return next((item for item in self.bag if item["item_id"] == item_id and item["quality"] == quality
                     and self.usable(item) and item["quantity"] >= minimum), None)

    def deposits(self):
        for item in sorted(self.bag, key=lambda row: row["item_id"] == "(O)388"):
            if not self.usable(item):
                continue
            ident = key(item)
            limit = self.counts[ident] - self.carry.get(ident, 0)
            if item["item_id"] not in self.plan.store:
                limit = min(limit, self.earned[item["stack_id"]])
            if item["item_id"] in CHESTS and (self.spent["placed"] < self.plan.place_chests or self.spent["retained"]):
                continue
            quantity = min(item["quantity"], limit)
            if quantity <= 0:
                continue
            category = item["category"]
            chests = [c for c in self.depot["chests"] if c["category"] == category]
            available = [c for c in chests if not c["locked"]]
            # Two global passes. An early box's empty slot never wins over a later compatible stack.
            capacity = False
            for merge in (True, False):
                for box in available:
                    room = box["merge"].get(str(item["slot"]), 0) if merge else box["free"] * 999
                    if room <= 0:
                        continue
                    capacity = True
                    yield Action(box["target"], {"task": "depot_deposit", "chest_id": box["chest_id"],
                                 **source(item), "quantity": min(quantity, room), "merge_only": merge})
            if capacity:
                continue
            if len(available) < len(chests):
                self.missing.add(f"container_locked/{category}")
                continue
            slots = self.depot["candidates"].get(category, [])
            if not slots:
                self.missing.add(f"no_placement_tile/{category}")
                continue
            held = next((s for s in self.bag if s["item_id"] in CHESTS and self.usable(s)
                         and (s != item or s["quantity"] > 1)
                         and (not self.spent["retained"] or (s["item_id"] == "(BC)130"
                              and s["slot"] == self.progress.get("retained_slot")))), None)
            if held and (self.spent["placed"] < self.plan.place_chests or self.spent["retained"] > 0):
                supply = {"chest_slot": held["slot"], "chest_item_id": held["item_id"], "chest_stack_id": held["stack_id"]}
            elif (self.spent["crafted"] < self.plan.craft_chests and self.world["chest_recipe"]
                  and "(O)388" not in self.kept and "(BC)130" not in self.kept and self.empty > 0
                  and self.counts["(O)388:0"] - 50 >= max(self.carry.get("(O)388:0", 0), int(item["item_id"] == "(O)388"))
                  and not self.counts["(BC)130:0"]):
                supply = {"wood_floor": self.carry.get("(O)388:0", 0)}
            else:
                self.missing.add(f"chest_resources_unavailable/{category}")
                continue
            for tile in slots:
                yield Action(tile, {"task": "depot_expand", **source(item), **supply})

    def withdrawals(self):
        for order in self.plan.carry:
            ident = key(order.model_dump())
            need = order.quantity - self.counts[ident]
            if need <= 0:
                continue
            for box in self.depot["chests"]:
                if box["locked"]:
                    self.missing.add("container_locked/stock")
                    continue
                for item in box["items"]:
                    if key(item) == ident and self.usable(item):
                        yield Action(box["target"], {"task": "depot_withdraw", "chest_id": box["chest_id"],
                                     **source(item), "quantity": min(need, item["quantity"]),
                                     "reserve_empty": self.plan.reserve_slots})
            self.missing.add(f"stock_missing/{ident}")

    def organize(self):
        if not self.plan.organize or self.full:
            return
        destinations = {c["category"] for c in self.depot["chests"] if c["free"] and not c["locked"]}
        for box in self.depot["chests"]:
            if box["locked"]:
                self.missing.add("container_locked/organize")
                continue
            for item in box["items"]:
                if self.usable(item) and item["category"] != box["category"]:
                    if item["category"] not in destinations and not (
                            self.depot["candidates"].get(item["category"]) and
                            (self.spent["crafted"] < self.plan.craft_chests or self.spent["placed"] < self.plan.place_chests)):
                        self.missing.add(f"organize_no_destination/{item['category']}")
                        continue
                    yield Action(box["target"], {"task": "depot_withdraw", "chest_id": box["chest_id"],
                                 **source(item), "quantity": item["quantity"], "reserve_empty": self.plan.reserve_slots},
                                 "organize")

    def planting_plot(self, row):
        if self.map == "Greenhouse":
            return "greenhouse"
        return row["plot"] if row["plot"] in self.plan.plots else "*"

    def field_rows(self):
        rows = sorted((r for r in self.world["fields"] if not r["blocked"] and not r["dead"]),
                      key=lambda r: (not r["mature"], self.distance(r["target"]), r["sprinkler"]))
        # Only reorder empty tiles belonging to the same budget. Keep harvest and watering in place.
        slots = {}
        for i, row in enumerate(rows):
            if not row["crop"] and not row["mature"]:
                slots.setdefault(self.planting_plot(row), []).append(i)

        # Cleared ground has no marker in the snapshot. The settled receipt survives a restart.
        last = self.progress.get("last") or {}
        preparing = last.get("task") in {"farm_clear", "farm_till", "farm_fertilize"}
        active = last["target"] if preparing and last["status"] in {"succeeded", "partial"} else None

        def priority(row):
            return (row["target"] != active, not row["tilled"], row["fertilizer"] in (None, "", "0"))

        for indices in slots.values():
            ordered = sorted((rows[i] for i in indices), key=priority)
            for i, row in zip(indices, ordered):
                rows[i] = row
        return rows

    def field_actions(self):
        if "crops" not in self.modules:
            return
        for row in self.field_rows():
            target = row["target"]
            if row["mature"]:
                if not self.full:
                    yield Action(target, {"task": "farm_harvest"})
                else:
                    self.missing.add("inventory_full")
                continue
            if row["crop"]:
                if row["needs_water"] and not row["wet"] and not self.world["rain"]:
                    if self.world["water"]:
                        yield Action(target, {"task": "farm_water"})
                    else:
                        yield from self.refill()
                continue
            plot = self.planting_plot(row)
            order = self.plan.plots.get(plot)
            budget = f"plant/{plot}"
            if not order or self.spent[budget] >= order.limit:
                continue
            data = self.crops[order.seed_id]
            if self.map != "Greenhouse":
                season = self.world["season"]
                next_season = ("summer", "fall", "winter", "spring")[("spring", "summer", "fall", "winter").index(season)]
                if (season not in data["seasons"] or self.world["day_of_month"] + data["days_to_maturity"] > 28
                        and next_season not in data["seasons"]):
                    self.missing.add(f"wrong_season/{order.seed_id}")
                    continue
            seed = self.stack(order.seed_id)
            if seed is None:
                self.missing.add(f"seed_missing/{order.seed_id}")
                continue
            fertilizer = order.fertilizer_id
            need_fertilizer = fertilizer and row["fertilizer"] in (None, "", "0")
            stack = self.stack(fertilizer) if need_fertilizer else None
            if need_fertilizer and not stack:
                self.missing.add(f"fertilizer_missing/{fertilizer}")
                continue
            if row["obstacle"]:
                if order.clear and (row["obstacle"] != "tree" or order.cut_trees) and not self.full:
                    yield Action(target, {"task": "farm_clear", "obstacle": row["obstacle"]})
            elif not row["tilled"]:
                yield Action(target, {"task": "farm_till"})
            elif stack:
                yield Action(target, {"task": "farm_fertilize", **source(stack)})
            else:
                selected = source(seed)
                selected["seed_id"] = selected.pop("item_id")
                yield Action(target, {"task": "farm_plant", **selected}, budget)

    def refill(self):
        if self.world["water"] is None:
            self.missing.add("watering_can_missing")
            return
        nearby = sorted(self.world["refill"], key=self.distance)
        # Bound blocked-bank retries while preserving candidates on both ponds.
        if self.map == "Farm":
            bank = [t for t in nearby if t["x"] >= 70][:3] + [t for t in nearby if t["x"] < 70][:3]
            nearby = sorted(bank, key=self.distance)
        for target in nearby[:6]:
            yield Action(target, {"task": "farm_fill"})
        self.missing.add("water_empty")

    def animals(self):
        if "animals" not in self.modules:
            return
        if self.plan.graze and self.world["can_graze"] and self.map == "Farm":
            for b in self.world["buildings"]:
                if b["ready"] and b["animal_door"] and not b["door_open"]:
                    yield Action(b["animal_door"], {"task": "animal_door", "building_id": b["building_id"]})
        for animal in sorted(self.world["animals"], key=lambda a: self.distance(a["target"])):
            if not animal["petted"]:
                yield Action(animal["target"], {"task": "animal_pet", "animal_id": animal["animal_id"]})
            if animal["produce"] and animal["harvest_type"] == "HarvestWithTool":
                if not self.full:
                    yield Action(animal["target"], {"task": "animal_collect", "animal_id": animal["animal_id"]})
                else:
                    self.missing.add("inventory_full")
        if self.world["residents"] > sum(t["stocked"] for t in self.world["troughs"]) and self.spent["hay"] < self.plan.hay:
            hay = self.stack("(O)178")
            remaining = min(self.plan.silo_hay - self.spent["silo"], self.plan.hay - self.spent["hay"])
            if hay:
                for trough in self.world["troughs"]:
                    if not trough["stocked"]:
                        yield Action(trough["target"], {"task": "animal_feed", **source(hay)}, "hay")
            elif self.world["hopper"] and remaining > 0 and not self.full:
                yield Action(self.world["hopper"], {"task": "hay_take", "quantity": remaining}, "silo")
            else:
                self.missing.add("hay_missing")
        if self.world["slime_water"] and not self.world["water"]:
            yield from self.refill()
        else:
            for target in self.world["slime_water"]:
                yield Action(target, {"task": "slime_water"})
        if self.full:
            if self.world["ground"] or self.world["slime_balls"]:
                self.missing.add("inventory_full")
            return
        for row in self.world["ground"]:
            yield Action(row["target"], {"task": "ground_collect", "item_id": row["item_id"], "quality": row["quality"]})
        for target in self.world["slime_balls"]:
            yield Action(target, {"task": "slime_collect"})
        if self.map == "Farm":
            for b in self.world["buildings"]:
                if b["kind"] == "fish_pond" and b["ready"] and b["output_id"]:
                    t = b["target"]
                    # Any edge can be used by the native fish pond. Try another if the bank is blocked.
                    for dx, dy in ((2, 4), (0, 2), (4, 2), (2, 0)):
                        yield Action({**t, "x": t["x"] + dx, "y": t["y"] + dy}, {"task": "pond_collect",
                                     "building_id": b["building_id"], "item_id": b["output_id"], "quality": b["quality"]})

    def outputs(self):
        kinds = {b["building_id"]: b["kind"] for b in self.world["buildings"]}
        for output in self.world["outputs"]:
            ident = output["building_id"]
            kind = kinds.get(ident, ident)
            if {"junimo": "crops", "mill": "production", "grabber": "animals"}.get(kind) not in self.modules:
                continue
            if output["locked"]:
                self.missing.add(f"container_locked/{kind}")
                continue
            for item in output["items"]:
                if not self.usable(item) or kind == "junimo" and item["category"] != "produce":
                    continue
                if self.full:
                    self.missing.add("inventory_full")
                else:
                    yield Action(output["target"], {"task": "output_collect", "building_id": ident,
                                 **source(item), "quantity": item["quantity"]})

    def production(self):
        if "production" not in self.modules:
            return
        for machine in sorted(self.world["machines"], key=lambda m: self.distance(m["target"])):
            machine_id = machine["machine_id"]
            if machine["state"] == "ready" and machine["output_id"]:
                if not self.full:
                    yield Action(machine["target"], {"task": "machine_collect", "machine_id": machine_id,
                                                     "output_id": machine["output_id"]})
                else:
                    self.missing.add("inventory_full")
            order = self.plan.inputs.get(machine_id)
            if machine["state"] != "idle" or not order:
                continue
            required = 100 if machine_id == "(BC)158" else 5 if (machine_id == "(BC)Dehydrator"
                       or machine_id == "(BC)12" and order.item_id == "(O)433") else 1
            budget = f"input/{machine_id}"
            if order.quantity - self.spent[budget] < required:
                continue
            stack = self.stack(order.item_id, order.quality, required)
            if not stack:
                self.missing.add(f"input_missing/{order.item_id}")
                continue
            yield Action(machine["target"], {"task": "machine_load", "machine_id": machine_id, **source(stack),
                                            "quantity": required}, budget)
        if self.map != "Farm":
            return
        if self.plan.mill and not any(b["ready"] and b["kind"] == "mill" for b in self.world["buildings"]):
            self.missing.add("mill_unavailable")
        for b in self.world["buildings"]:
            if not b["ready"] or b["kind"] != "mill":
                continue
            for order in self.plan.mill:
                budget = f"mill/{key(order.model_dump())}"
                limit = order.quantity - self.spent[budget]
                if limit <= 0:
                    continue
                item = next((s for s in self.bag if key(s) == key(order.model_dump()) and self.usable(s)
                             and s["quantity"] <= limit), None)
                if not item:
                    self.missing.add(f"mill_whole_stack_required/{order.item_id}")
                    continue
                yield Action(b["mill_input"], {"task": "mill_load", "building_id": b["building_id"],
                             **source(item), "quantity": item["quantity"]}, budget)

    def shipping(self):
        if self.map != "Farm":
            return
        totals = amounts(self.world["shipped"])
        bins = [b for b in self.world["buildings"] if b["ready"] and b["type"] == "Shipping Bin"]
        for order in self.plan.ship:
            ident = key(order.model_dump())
            budget = f"ship/{ident}"
            limit = order.quantity - self.spent[budget]
            if limit <= 0:
                continue
            stack = self.stack(order.item_id, order.quality)
            if not stack or not stack["shippable"]:
                self.missing.add(f"shipment_missing/{ident}")
                continue
            if not bins:
                self.missing.add("shipping_bin_unavailable")
            for b in bins:
                yield Action(b["target"], {"task": "farm_ship", "building_id": b["building_id"], **source(stack),
                             "quantity": min(limit, stack["quantity"]), "expected_shipped": totals[ident]}, budget)

    def departure(self):
        room = next((b for b in self.world["buildings"] if b["entry"] and b["entry"]["map_id"] == self.map), None)
        if not room or self.full:
            return None
        deficits = [ident for ident, n in self.carry.items() if self.counts[ident] < n
                    and any(issue.endswith("/" + ident.split(":")[0]) or issue == "hay_missing" and ident == "(O)178:0"
                            for issue in self.missing)]
        water = self.world["water"] == 0 and (bool(self.world["slime_water"]) or "water_empty" in self.missing)
        return {"id": room["building_id"], "issues": sorted(self.missing), "stock": deficits, "water": water}

    def candidates(self):
        farm = self.map == "Farm"
        if not farm and (not self.world["interior"] or self.full or self.world["slime_water"] and self.world["water"] == 0):
            yield from self.home()
            return
        if farm:
            yield from self.shipping()
            if self.full:
                yield from self.deposits()
            if all(name.startswith("depot_") for name in self.progress["completed"]):
                yield from self.withdrawals()
        yield from self.animals()
        yield from self.outputs()
        yield from self.production()
        yield from self.field_actions()
        if not farm:
            yield from self.home()
            return
        # Finish the current outdoor batch before topping up. Walking back after every seed wastes the day.
        yield from self.withdrawals()
        if not self.full:
            yield from self.deposits()
            yield from self.organize()
        interiors = set().union(*(INTERIORS[m] for m in self.modules))
        if "greenhouse" in self.plan.plots and not any(b["kind"] == "greenhouse" and b["ready"] and b["entry"]
                                                        for b in self.world["buildings"]):
            self.missing.add("greenhouse_unavailable")
        for b in self.world["buildings"]:
            if b["kind"] not in interiors or not b["ready"] or not b["entry"]:
                continue
            previous = self.progress["rooms"].get(b["building_id"])
            if previous:
                self.missing.update(f"{b['entry']['map_id']}/{reason}" for reason in previous["issues"])
                if not previous["water"] and not previous["stock"]:
                    continue
                if previous["stock"] and all(self.counts[k] < self.carry[k] for k in previous["stock"]):
                    continue
            if self.world["water"] == 0 and (b["kind"] == "slime" or previous and previous["water"]):
                yield from self.refill()
                continue
            if self.full:
                self.missing.add("inventory_full")
                continue
            yield Action(b["entry"], {"task": "travel_to"})

    def home(self):
        for b in self.world["buildings"]:
            if b.get("door") and b["entry"] and b["entry"]["map_id"] == self.map:
                door = b["door"]
                yield Action({**door, "y": door["y"] + 1}, {"task": "travel_to"})
        for x in (64, 60, 40):
            yield Action({"map_id": "Farm", "x": x, "y": 18}, {"task": "travel_to"})
