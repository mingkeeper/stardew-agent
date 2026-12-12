"""Check the shared route scorer against the real mining journal and action boundary."""

from collections import Counter
from copy import deepcopy

import pytest

from stardew_agent.season_loop import SeasonLoop

from test_mcp_server import anyio_backend
from test_season_mine_materials import COAL, COPPER, MAP, NODE, Mine, item, tile
from test_season_mine_outing import Outing, steps

pytestmark = pytest.mark.anyio
BLOCKER, SECOND = "e" * 32, "f" * 32
PICKAXE = {"slot": 5, "item_id": "(T)CopperPickaxe", "upgrade_level": 1,
           "hit_damage": 2, "stamina_per_hit_upper_bound": 2}


class Corridor(Mine):
    def __init__(self, row=6, second=False):
        super().__init__()
        self.row = row
        self.walls = {2, 3} if second else {2}
        self.nodes = [{"id": NODE, "item_id": "(O)751", "target": tile(5, row), "remaining_durability": 4},
                      {"id": BLOCKER, "item_id": "(O)668", "target": tile(2, row), "remaining_durability": 2}]
        if second:
            self.nodes.append({"id": SECOND, "item_id": "(O)670", "target": tile(3, row), "remaining_durability": 2})
        self.pickaxe = dict(PICKAXE)
        self.lost_clear = None
        self.harden_second = False
        self.unknown_corner = False

    async def call(self, tool, args):
        if tool == "observe":
            reply = await super().call(tool, args)
            state = reply["observation"]
            if state["map_id"] != MAP:
                return reply
            if self.seq == 2 and self.mode == "weaker_pickaxe":
                self.pickaxe["hit_damage"] = 1
            state["mining"]["pickaxe"] = deepcopy(self.pickaxe)
            state["player"].update(tile(0, self.row))
            state["tiles"] = []
            solid = {(node["target"]["x"], node["target"]["y"]) for node in self.nodes}
            for x in range(6):
                for y in range(self.row + 1):
                    point = (x, y)
                    if self.unknown_corner and x in self.walls and y == 0:
                        continue
                    opened = x in self.walls and y == self.row and point not in solid
                    passable = point not in solid and (x not in self.walls or y == 0 or opened)
                    row = {**tile(x, y), "same_frame": True, "in_bounds": True, "walkable": True}
                    if self.mode != "old_bridge":
                        row["route_passable"] = passable
                    state["tiles"].append(row)
            if self.pickaxe:
                state["inventory"]["items"].append({**item(self.pickaxe["item_id"], 1), "slot": self.pickaxe["slot"]})
            return {"ok": True, "observation": state}

        result = await super().call(tool, args)
        if tool == "mine_node" and args["target_id"] == BLOCKER:
            if self.mode == "only_blocker_changed":
                self.energy += 2 * result["after"]["hits"]
                self.stock[COAL] -= 1
                result["after"].update(picked_up=[], pickup_batches=[], inventory_gains=[])
            if self.harden_second:
                second = next(row for row in self.nodes if row["id"] == SECOND)
                second["remaining_durability"] = 40
            if self.lost_clear == "receipt":
                raise ConnectionError("lost the shortcut receipt")
            if self.lost_clear == "observe":
                self.lost_observation = True
        return result


def targets(world):
    return [args["target_id"] for _, args in world.actions]


async def test_outing_reserves_its_exit_window_before_considering_a_shortcut(tmp_path):
    class CorridorOuting(Corridor, Outing):
        pass

    mine = CorridorOuting()
    mine.clock = 1100
    result = await mine.outing(tmp_path / "exit-reserve.sqlite", coal=0, max_hits=4, return_by=1240)
    assert result["status"] == "completed" and result["returned_to_lobby"], result
    assert steps(mine) == [1, "mine_node", "mine_pickup", 0] and BLOCKER not in targets(mine)


async def test_long_shortcut_shares_verified_hits_ore_and_operation_identity(tmp_path):
    mine, path = Corridor(), tmp_path / "mine.sqlite"
    outcome = await mine.run(path, max_hits=4)
    assert outcome["status"] == "completed" and outcome["hits_confirmed"] == 3, outcome
    assert outcome["collected"] == {COPPER: 2, COAL: 1} and mine.stock == Counter({COPPER: 22, COAL: 31})
    assert targets(mine)[:2] == [BLOCKER, NODE] and len(mine.actions) == 3
    records = SeasonLoop(mine.call, path, run_id="mine-materials").records()
    intents = [row for row in records if row["status"] == "intent"]
    clear = intents[0]["metadata"]["mine_shortcut"]
    assert clear == {"destination_id": NODE, "around_steps": 16, "around_seconds": 4.0,
                     "shortcut_steps": 4, "shortcut_seconds": 2.7, "shortcut_hits": 1}
    assert intents[0]["evidence"]["arguments"]["max_hits"] == 1
    assert "mine_shortcut" not in intents[1]["metadata"]
    assert len({row["operation_id"] for row in intents}) == len(intents)
    assert await mine.run(path, max_hits=4) == outcome and len(mine.actions) == 3


@pytest.mark.parametrize("condition", ["short", "missing_tool", "unknown_damage", "unknown_route", "old_bridge",
                                        "energy", "hits", "return_reserve"])
async def test_mine_preserves_native_detour_without_verified_affordable_savings(tmp_path, condition):
    mine = Corridor(row=1 if condition == "short" else 6)
    settings = {"copper": 2, "coal": 0, "max_hits": 4}
    if condition == "missing_tool":
        mine.pickaxe = None
    elif condition == "unknown_damage":
        mine.pickaxe["hit_damage"] = None
    elif condition == "unknown_route":
        mine.unknown_corner = True
    elif condition == "old_bridge":
        mine.mode = "old_bridge"
    elif condition == "energy":
        mine.energy = 16
    elif condition == "hits":
        settings["max_hits"] = 3
    elif condition == "return_reserve":
        mine.clock = 1100
    outcome = await mine.run(tmp_path / "detour.sqlite", **settings)
    assert targets(mine)[0] == NODE and BLOCKER not in targets(mine), outcome


async def test_second_blocker_is_replanned_from_the_next_same_visit_frame(tmp_path):
    mine = Corridor(row=8, second=True)
    mine.harden_second = True
    result = await mine.run(tmp_path / "dynamic.sqlite", max_hits=6)
    assert result["status"] == "completed", result
    assert targets(mine)[:2] == [BLOCKER, NODE] and SECOND not in targets(mine)


@pytest.mark.parametrize(("mode", "reason"), [
    ("changed_visit", "mine_materials_context_changed"),
    ("weaker_pickaxe", "mine_shortcut_changed"),
])
async def test_shortcut_rechecks_floor_and_selected_tool_at_last_preflight(tmp_path, mode, reason):
    mine = Corridor()
    mine.mode = mode
    result = await mine.run(tmp_path / "preflight.sqlite", max_hits=4)
    assert result["status"] == "paused" and result["reason"] == reason and mine.actions == [], result


@pytest.mark.parametrize("part", ["receipt", "observe"])
async def test_shortcut_restart_never_replays_the_original_clear(tmp_path, part):
    mine, path = Corridor(), tmp_path / "restart.sqlite"
    mine.lost_clear = part
    result = await mine.run(path, max_hits=4)
    assert result["reason"] == "disconnected" and targets(mine) == [BLOCKER]
    result = await mine.run(path, max_hits=4)
    if part == "receipt":
        assert result["status"] == "paused" and result["reason"] == "mine_materials_receipt_missing"
        assert result["collected"][COAL] == 0 and targets(mine) == [BLOCKER]
    else:
        assert result["status"] == "completed" and result["collected"][COAL] == 1
        assert targets(mine).count(BLOCKER) == 1


async def test_efficiency_only_node_change_retains_hits_in_executor_pause(tmp_path):
    mine, path = Corridor(), tmp_path / "efficient.sqlite"
    mine.pickaxe["stamina_per_hit_upper_bound"] = 0
    mine.mode = "only_blocker_changed"
    result = await mine.run(path, max_hits=4)
    assert result["status"] == "paused" and result["reason"] == "no_progress", result
    assert result["hits_confirmed"] == 1 and result["collected"][COAL] == 0
    assert (await mine.run(path, max_hits=4))["hits_confirmed"] == 1 and targets(mine) == [BLOCKER]
