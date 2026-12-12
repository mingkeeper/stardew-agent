"""Exercise durable mining goals with real SeasonLoop and native-shaped MCP replies."""

from collections import Counter
from copy import deepcopy

import pytest

from stardew_agent.season_mine_materials import run_mine_materials

from test_mcp_server import anyio_backend
from test_season_first_mine import GOALS

pytestmark = pytest.mark.anyio

COPPER, COAL = "(O)378", "(O)382"
MAP = "UndergroundMine1"
VISIT = "mine-visit"
DROP = "a" * 32
OTHER = "b" * 32
NODE = "c" * 32
STONE = "d" * 32
PLAN = {**GOALS, "source_text": "从矿井实收铜矿石和煤", "goals": [{
    **GOALS["goals"][0], "id": "materials", "deadline": "Spring 5, Year 1", "success": [
        {"metric": "mined_copper", "operator": "gte", "value": 2},
        {"metric": "mined_coal", "operator": "gte", "value": 1},
    ],
}]}


def tile(x, y=6):
    return {"map_id": MAP, "x": x, "y": y}


def item(item_id, quantity):
    return {"item_id": item_id, "quality": 0, "quantity": quantity}


def drop(drop_id=DROP, item_id=COPPER, quantity=2):
    return {**item(item_id, quantity), "id": drop_id, "target": tile(9), "mine_level": 1, "chunk_count": quantity}


class Mine:
    def __init__(self):
        self.seq = 0
        self.stock = Counter({COPPER: 20, COAL: 30})
        self.nodes = [
            {"id": NODE, "item_id": "(O)751", "target": tile(9)},
            {"id": STONE, "item_id": "(O)668", "target": tile(10)},
        ]
        self.drops = []
        self.actions = []
        self.clock = 900
        self.date = "Spring 5, Year 1"
        self.energy = 50
        self.map = MAP
        self.visit = VISIT
        self.mode = "normal"
        self.lost_observation = False

    async def call(self, tool, args):
        if tool == "observe":
            self.seq += 1
            if self.lost_observation:
                self.lost_observation = False
                raise ConnectionError("client lost the post-action observation")
            if self.seq == 2:
                if self.mode == "late_preflight":
                    self.clock = 1200
                if self.mode == "tired_preflight":
                    self.energy = 10
                if self.mode == "changed_visit":
                    self.visit = "later-visit"
                if self.mode == "changed_source":
                    self.drops[0]["target"] = tile(11)
            return {"ok": True, "observation": deepcopy({
                "session_id": "mine-session", "control_epoch": 3, "seq": self.seq, "save_key": "fixture",
                "game_date": self.date, "game_time": self.clock, "map_id": self.map, "menu": None,
                "player": {**tile(8), "map_id": self.map, "farmer_id": "fixture-player", "energy": self.energy},
                "inventory": {"items": [{**item(name, count), "slot": i}
                                        for i, (name, count) in enumerate(self.stock.items())]},
                "mining": {"floor": 1, "visit_id": self.visit, "nodes": self.nodes},
                "pickups": self.drops, "social": {"progression": {"mine_intro_seen": True},
                                                 "event_state": {"active": False, "controllable": True}},
                "tiles": [{**target, "same_frame": True} for target in args.get("targets", [])],
            })}

        self.actions.append((tool, dict(args)))
        before = {"visit_id": VISIT, "floor": 1, "target_id": args["target_id"]}
        after = dict(before, picked_up=[], pickup_batches=[], inventory_gains=[])
        status = "succeeded"
        if tool == "mine_node":
            node = next(row for row in self.nodes if row["id"] == args["target_id"])
            assert node["target"] == args["target"] and args["visit_id"] == VISIT
            cost = {"(O)751": 2, "(O)BasicCoalNode0": 5}.get(node["item_id"], 1)
            hits = min(cost, args["max_hits"])
            self.energy -= 2 * hits
            after["hits"] = hits
            if self.mode == "partial_node":
                status, reason = "partial", "hit_limit"
                after["node_present"] = True
            else:
                reason = "node_broken"
                after["node_present"] = False
                if self.mode != "false_break":
                    self.nodes.remove(node)
                if node["id"] == NODE:
                    self.drops.append(drop())
                elif self.mode != "no_coal":
                    self.stock[COAL] += 1
                    after.update(picked_up=[item(COAL, 1)], inventory_gains=[item(COAL, 1)],
                                 pickup_batches=[{**item(COAL, 1), "drop_id": OTHER}])
        else:
            assert tool == "mine_pickup"
            resource = next(row for row in self.drops if row["id"] == args["target_id"])
            assert resource["target"] == args["target"] and args["visit_id"] == VISIT
            reason = "picked_up"
            collected = resource["quantity"]
            if self.mode == "partial_pickup":
                status, reason, collected = "partial", "pickup_partial", 1
                resource["quantity"] -= collected
                resource["chunk_count"] -= collected
            else:
                self.drops.remove(resource)
            material = resource["item_id"]
            self.stock[material] += collected + int(self.mode == "net_mismatch")
            after.update(picked_up=[item(material, collected)], inventory_gains=[item(material, collected)],
                         pickup_batches=[{**item(material, collected),
                                          "drop_id": OTHER if self.mode == "wrong_batch" else resource["id"]}],
                         drop_present=status == "partial")
            if self.mode == "missing_batches":
                after.pop("pickup_batches")
            if self.mode == "lost_receipt":
                raise ConnectionError("client lost the final mutation receipt")
            if self.mode == "lost_observe":
                self.lost_observation = True
        return {"operation_id": args["operation_id"], "session_id": args["session_id"],
                "control_epoch": args["control_epoch"], "target": args["target"],
                "status": status, "reason": reason, "before": before, "after": after}

    async def run(self, path, **settings):
        return await run_mine_materials(
            self.call, path, PLAN, run_id="mine-materials", goal_id="materials",
            **{"copper": 2, "coal": 1, "max_hits": 3, "finish_by": 1200, **settings},
        )


async def test_mine_nodes_and_pickups_prove_separate_counts_without_replaying(tmp_path):
    mine, path = Mine(), tmp_path / "normal.sqlite"
    result = await mine.run(path)
    assert result["status"] == "completed", result
    assert result["collected"] == {COPPER: 2, COAL: 1} and result["missing"] == {COPPER: 0, COAL: 0}
    assert result["hits_confirmed"] == 3 and mine.stock == {COPPER: 22, COAL: 31}
    assert [(tool, args["target_id"]) for tool, args in mine.actions] == [
        ("mine_node", NODE), ("mine_pickup", DROP), ("mine_node", STONE),
    ]
    assert await mine.run(path) == result
    assert len(mine.actions) == 3
    mine.stock[COAL] -= 1
    assert (await mine.run(path))["reason"] == "mine_materials_completion_unverified"
    assert len(mine.actions) == 3


async def test_mine_uses_the_work_allowance_for_an_observed_coal_node(tmp_path):
    mine = Mine()
    mine.nodes.insert(0, {"id": OTHER, "item_id": "(O)BasicCoalNode0", "target": tile(12)})
    result = await mine.run(tmp_path / "coal-node.sqlite", copper=0, max_hits=5)
    assert result["status"] == "completed" and result["hits_confirmed"] == 5
    assert result["collected"] == {COPPER: 0, COAL: 1}
    [(tool, args)] = mine.actions
    assert (tool, args["target_id"], args["max_hits"]) == ("mine_node", OTHER, 5)


@pytest.mark.parametrize(("world_mode", "reason", "collected", "hits"), [
    ("partial_pickup", "mine_materials_partial_pickup", 1, 0),
    ("wrong_batch", "mine_materials_source_changed", 0, 0),
    ("net_mismatch", "mine_materials_gain_unverified", 0, 0),
    ("missing_batches", "mine_materials_gain_unverified", 0, 0),
    ("partial_node", "mine_materials_partial_node", 0, 1),
    ("false_break", "mine_materials_node_unverified", 0, 0),
])
async def test_partial_counts_only_actual_pickups_and_uncertain_replies_stop(tmp_path, world_mode, reason, collected, hits):
    mine, path = Mine(), tmp_path / "paused.sqlite"
    mine.mode = world_mode
    if world_mode not in {"partial_node", "false_break"}:
        mine.drops.append(drop(quantity=3))
    result = await mine.run(path, max_hits=1)
    assert result["status"] == "paused" and result["reason"] == reason, result
    assert result["collected"] == {COPPER: collected, COAL: 0}
    assert result["missing"] == {COPPER: 2 - collected, COAL: 1}
    assert result["hits_confirmed"] == hits
    assert len(mine.actions) == 1
    resumed = await mine.run(path, max_hits=1)
    assert resumed["status"] == "paused" and resumed["collected"] == result["collected"]
    assert len(mine.actions) == 1


async def test_mine_partial_cannot_be_recounted_from_a_different_visit(tmp_path):
    mine, path = Mine(), tmp_path / "part-visit.sqlite"
    mine.drops.append(drop())
    mine.mode = "partial_pickup"
    assert (await mine.run(path))["collected"][COPPER] == 1
    mine.visit = "not-the-original-visit"
    resumed = await mine.run(path)
    assert resumed["reason"] == "mine_materials_receipt_mismatch" and resumed["collected"][COPPER] == 0
    assert len(mine.actions) == 1


@pytest.mark.parametrize("reply_lost", [True, False])
async def test_mine_disconnect_only_restores_a_persisted_raw_receipt(tmp_path, reply_lost):
    mine, path = Mine(), tmp_path / "disconnect.sqlite"
    mine.drops.append(drop())
    mine.mode = "lost_receipt" if reply_lost else "lost_observe"
    first = await mine.run(path, coal=0, max_hits=0)
    assert first["reason"] == "disconnected" and mine.stock[COPPER] == 22
    assert first["collected"] == {COPPER: 0, COAL: 0}
    resumed = await mine.run(path, coal=0, max_hits=0)
    if reply_lost:
        assert resumed["status"] == "paused" and resumed["reason"] == "mine_materials_receipt_missing"
        assert resumed["collected"] == {COPPER: 0, COAL: 0}
    else:
        assert resumed["status"] == "completed" and resumed["collected"] == {COPPER: 2, COAL: 0}
    assert len(mine.actions) == 1


@pytest.mark.parametrize(("mode", "reason"), [
    ("late_preflight", "mine_materials_time_limit"),
    ("tired_preflight", "mine_materials_energy_limit"),
    ("changed_visit", "mine_materials_context_changed"),
    ("changed_source", "mine_materials_source_changed"),
])
async def test_mine_preflight_fences_late_or_stale_targets(tmp_path, mode, reason):
    mine = Mine()
    mine.mode = mode
    if mode == "changed_source":
        mine.drops.append(drop())
    result = await mine.run(tmp_path / "preflight.sqlite")
    assert result["status"] == "paused" and result["reason"] == reason, result
    assert result["missing"] == {COPPER: 2, COAL: 1} and mine.actions == []


@pytest.mark.parametrize(("condition", "reason", "expected_hits"), [
    ("budget", "mine_materials_hit_budget", 1),
    ("energy", "mine_materials_energy_limit", 0),
    ("time", "mine_materials_time_limit", 0),
    ("deadline", "mine_materials_deadline_passed", 0),
    ("lobby", "mine_materials_floor_unknown", 0),
])
async def test_mine_reports_shortfall_without_old_stock(tmp_path, condition, reason, expected_hits):
    mine = Mine()
    mine.mode = "no_coal"
    if condition == "energy":
        mine.energy = 10
    elif condition == "time":
        mine.clock = 1200
    elif condition == "deadline":
        mine.date = "Spring 6, Year 1"
    elif condition == "lobby":
        mine.map = "Mine"
    result = await mine.run(tmp_path / "limits.sqlite", copper=0, max_hits=1)
    assert result["status"] == "paused" and result["reason"] == reason, result
    assert result["collected"] == {COPPER: 0, COAL: 0} and result["missing"] == {COPPER: 0, COAL: 1}
    assert result["hits_confirmed"] == expected_hits == len(mine.actions)
