"""Forest spring onions use the existing native crop harvest and observed routes."""

import asyncio
import json
from copy import deepcopy

import pytest

from stardew_agent.contracts import TileRef
from stardew_agent.season_closeout_evidence import derive_spring_closeout_inputs
from stardew_agent.season_loop import SeasonLoop

from test_mcp_server import anyio_backend, connect
from test_season_closeout import item, sample

ONION = "(O)399"
DATE = "Spring 1, Year 1"
FARM = TileRef("Farm", 40, 62)
FOREST = TileRef("Forest", 80, 70)
TARGET = TileRef("Forest", 81, 70)
SECOND = TileRef("Forest", 82, 70)
ACTION = "spring1:onions"
PLAN = {"source_text": "春一采一颗大葱后返场", "goals": [], "start_date": None, "end_date": None,
        "constraints": [], "unrecognized": ["独立授权的大葱采集"]}


def source(target=TARGET, **crop):
    return {**target.to_dict(), "same_frame": True, "in_bounds": True,
            "crop": {"dead": False, "fully_grown": True, **crop}}


@pytest.mark.anyio
async def test_mcp_preserves_forage_crop_id_and_native_hand_pick_receipt(tmp_path):
    requests = []

    async def bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request["op"])
            if request["op"] == "observe":
                reply = {
                    "schema": 1, "action_protocol": 1, "ok": True, "seq": 1,
                    "save_key": "isolated-save", "session_id": "fixture", "control_epoch": 0,
                    "game_date": {"year": 1, "season": "spring", "day": 1},
                    "player": {**FOREST.to_dict(), "farmer_id": "farmer", "energy": 100},
                    "tiles": [source(forage=True, forage_crop_id="1"), {**FOREST.to_dict(), "crop": None}],
                    "inventory_capacity": 12, "inventory": [],
                    "extra_actions": ["farm_harvest"],
                }
            else:
                assert request["op"] == "farm_harvest" and request["target"] == TARGET.to_dict()
                reply = {
                    "schema": 1, "status": "succeeded", "reason": "completed",
                    **{key: request[key] for key in ("operation_id", "session_id", "control_epoch")},
                    "before": {"item_id": ONION, "quantity": 0, "mature": True},
                    "after": {"item_id": ONION, "quantity": 1, "mature": False, "new_debris": 0},
                }
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]), "STARDEW_GAME_DIR": str(tmp_path)}
        async with connect("--bridge", "agentcontrol", env=env) as client:
            replies = await client.call_tool("observe")
            assert not replies.isError
            tiles = replies.structuredContent["observation"]["tiles"]
            by_x = {tile["x"]: tile for tile in tiles}
            assert by_x[TARGET.x]["crop"]["forage_crop_id"] == "1"
            assert by_x[FOREST.x]["crop"] is None
            receipt = await client.call_tool("farm_harvest", {
                "target": TARGET.to_dict(), "operation_id": "pick", "session_id": "fixture", "control_epoch": 0,
            })
            assert not receipt.isError, receipt.structuredContent
            assert receipt.structuredContent["after"] == {
                "item_id": ONION, "quantity": 1, "mature": False, "new_debris": 0,
            }
    assert requests[0] == "observe" and requests.count("farm_harvest") == 1


class Grove:
    def __init__(self, case):
        self.case = case
        self.state = sample(DATE, items=[item(ONION, 4)])
        self.state["game_time"] = 900
        self.state["player"]["energy"] = 50
        self.tiles = [source(forage_crop_id="2" if case == "ginger" else "1")]
        if case == "two":
            self.tiles.append(source(SECOND, forage_crop_id="1"))
        self.picked = 0
        self.busy_samples = 0
        self.writes = []
        self.arrive(FARM)

    def arrive(self, point):
        destination = FARM if point == FOREST else FOREST
        self.state["player"].update(point.to_dict())
        self.state.update(map_id=point.map_id, tiles=[], exits=[
            {"target": point.to_dict(), "destination": destination.to_dict(), "available": True},
        ])

    async def call(self, tool, args):
        if tool == "observe":
            self.state["seq"] += 1
            state = deepcopy(self.state)
            state["social"] = {"event_state": {"active": False, "controllable": self.busy_samples == 0}}
            self.busy_samples = max(0, self.busy_samples - 1)
            if self.state["map_id"] == "Forest" and args.get("targets"):
                state["tiles"] = [deepcopy(tile) for tile in self.tiles
                                  if {key: tile[key] for key in ("map_id", "x", "y")} in args["targets"]]
                if self.case == "late_search":
                    self.state["game_time"] = state["game_time"] = 2030
            return {"ok": True, "observation": state}
        self.writes.append((tool, args))
        receipt = {"status": "succeeded", "reason": "completed",
                   **{key: args[key] for key in ("operation_id", "session_id", "control_epoch")}}
        if tool == "travel_to":
            destination = TileRef(**args["target"])
            assert destination in (FARM, FOREST)
            self.arrive(destination)
            if destination == FOREST and self.case == "stamina":
                self.state["player"]["energy"] = 4
            return receipt
        assert tool == "farm_harvest"
        assert self.busy_samples == 0
        tile = next(tile for tile in self.tiles if all(tile[k] == v for k, v in args["target"].items()))
        assert tile["crop"]["forage_crop_id"] == "1"
        before = sum(row["quantity"] for row in self.state["inventory"]["items"] if row["item_id"] == ONION)
        tile["crop"] = None
        self.picked += 1
        if self.case != "debris":
            self.state["inventory"]["items"].append(item(ONION, 1, self.picked, quality=2))
        else:
            self.state["player"]["x"] += 1
        if self.case == "lost":
            raise ConnectionError("harvest changed the bag before the receipt arrived")
        self.busy_samples = 3
        return {**receipt, "before": {"item_id": ONION, "quantity": before, "mature": True},
                "after": {"item_id": ONION, "quantity": before + 1, "mature": False,
                          "new_debris": int(self.case == "debris")}}


@pytest.mark.anyio
@pytest.mark.parametrize(("case", "status", "reason", "tools"), [
    ("found", "completed", None, ["travel_to", "farm_harvest", "travel_to"]),
    ("two", "completed", None, ["travel_to", "farm_harvest", "farm_harvest", "travel_to"]),
    ("ginger", "paused", "spring_onion_not_observed", ["travel_to", "travel_to"]),
    ("late_search", "paused", "spring_onion_time_reserved", ["travel_to", "travel_to"]),
    ("stamina", "paused", "spring_onion_stamina_low", ["travel_to", "travel_to"]),
    ("full", "paused", "spring_onion_backpack_full", []),
    ("lost", "paused", "effect_unverified", ["travel_to", "farm_harvest"]),
    ("debris", "paused", "spring_onion_harvest_unverified", ["travel_to", "farm_harvest"]),
])
async def test_authorized_outing_uses_actual_net_pick_and_returns(tmp_path, case, status, reason, tools):
    from stardew_agent.season_spring_onion import make_spring_onion_decider

    grove = Grove(case)
    if case == "full":
        grove.state["inventory"]["capacity"] = 1
    path = tmp_path / "onion.sqlite"

    def open_loop():
        return SeasonLoop(grove.call, path, run_id="onion-run", observe_interval=0, decide=make_spring_onion_decider(
            operation_id=ACTION, target_count=2 if case == "two" else 1,
            return_by=2400, return_reserve_minutes=240, stamina_reserve=10, survey_tiles=(TARGET, SECOND),
        ))

    loop = open_loop()
    result = await loop.run(PLAN)
    if case == "lost":
        assert result["reason"] == "disconnected"
        loop = open_loop()
        result = await loop.run(PLAN)
    assert result["status"] == status and result.get("reason") == reason
    assert [tool for tool, _ in grove.writes] == tools
    assert grove.state["wallet"] == 500 and grove.state["game_date"] == DATE
    if case not in {"lost", "debris"}:
        assert grove.state["map_id"] == "Farm"
    ledger = derive_spring_closeout_inputs(loop.records(), run_id="onion-run", save_id="isolated-save", farmer_id="farmer")
    assert ledger["retain_item_ids"] == ([ONION] if case in {"found", "two"} else [])
    assert len(ledger["retention_evidence"].get(ONION, [])) == {"found": 1, "two": 2}.get(case, 0)
    assert (await open_loop().run(PLAN))["status"] == status
    assert [tool for tool, _ in grove.writes] == tools


class StandardForest(Grove):
    """Spring 1 entry from the vanilla warp, with synthetic terrain and crop RNG."""

    entry = TileRef("Forest", 68, 0)
    home = TileRef("Farm", 41, 64)

    def __init__(self, case, onion):
        super().__init__(case)
        self.tiles = [source(onion, forage_crop_id="1")] if onion else []
        self.arrive(self.home)
        self.last_frame = {}
        self.changed = False
        self.probed_onion = False
        self.lost_move = False

    def arrive(self, point):
        self.state["player"].update(point.to_dict())
        exit_tile = TileRef("Forest", 68, -1) if point.map_id == "Forest" else TileRef("Farm", 41, 65)
        destination = self.home if point.map_id == "Forest" else self.entry
        self.state.update(map_id=point.map_id, tiles=[], exits=[
            {"target": exit_tile.to_dict(), "destination": destination.to_dict(), "available": True},
        ])

    async def call(self, tool, args):
        if tool == "observe":
            reply = await super().call(tool, args)
            state = reply["observation"]
            if state["map_id"] == "Forest":
                x, y = self.state["player"]["x"], self.state["player"]["y"]
                targets = args.get("targets", [])
                assert len(targets) <= 16
                points = {(px, py) for px in range(x - 3, x + 4) for py in range(max(0, y - 3), y + 4)}
                self.probed_onion |= any(
                    (tile["x"], tile["y"]) not in points and tile["crop"] is not None
                    and TileRef("Forest", tile["x"], tile["y"]).to_dict() in targets
                    for tile in self.tiles
                )
                points.update((p["x"], p["y"]) for p in targets)
                if self.case == "stale" and not targets and any(
                    tile["crop"] is not None and abs(tile["x"] - x) + abs(tile["y"] - y) == 1
                    for tile in self.tiles
                ):
                    if self.changed:
                        self.tiles[0]["crop"]["forage_crop_id"] = "2"
                    self.changed = True
                if self.case == "late_auto" and targets:
                    self.state["game_time"] = state["game_time"] = 2030
                state["tiles"] = [
                    {"map_id": "Forest", "x": px, "y": py, "same_frame": True,
                     "in_bounds": 0 <= px < 121 and 0 <= py < 120,
                     "walkable": forest_passable(px, py),
                     "crop": next((deepcopy(row["crop"]) for row in self.tiles if (row["x"], row["y"]) == (px, py)), None)}
                    for px, py in sorted(points)
                ]
                self.last_frame = state
            return reply
        if tool in {"travel_to", "move_to"}:
            self.writes.append((tool, args))
            destination = TileRef(**args["target"])
            if tool == "travel_to":
                assert destination in (self.home, self.entry)
            else:
                assert reachable(self.last_frame, destination)
            self.arrive(destination)
            if tool == "move_to" and self.case == "move_lost" and not self.lost_move:
                self.lost_move = True
                raise ConnectionError("move succeeded before the receipt arrived")
            return {"status": "succeeded", "reason": "completed",
                    **{key: args[key] for key in ("operation_id", "session_id", "control_epoch")}}
        x, y = self.state["player"]["x"], self.state["player"]["y"]
        assert abs(args["target"]["x"] - x) + abs(args["target"]["y"] - y) == 1
        return await super().call(tool, args)


def forest_passable(x, y):
    return 65 <= x <= 83 and 0 <= y <= 118 and not (y == 30 and x < 73)


def reachable(frame, destination):
    """The native-path substitute checks the fixture's map, not just the destination."""
    x, y = frame["player"]["x"], frame["player"]["y"]
    pending = [(x, y)]
    visited = {(x, y)}
    while pending:
        px, py = pending.pop()
        if (px, py) == (destination.x, destination.y):
            return True
        for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
            nx, ny = px + dx, py + dy
            if (nx, ny) not in visited and forest_passable(nx, ny):
                visited.add((nx, ny))
                pending.append((nx, ny))
    return False


@pytest.mark.anyio
@pytest.mark.parametrize(("case", "onion", "status", "reason"), [
    ("auto", TileRef("Forest", 73, 70), "completed", None),
    ("auto", TileRef("Forest", 71, 77), "completed", None),
    ("remote", TileRef("Forest", 72, 70), "completed", None),
    ("move_lost", TileRef("Forest", 73, 70), "completed", None),
    ("empty", None, "paused", "spring_onion_search_exhausted"),
    ("late_auto", TileRef("Forest", 73, 70), "paused", "spring_onion_time_reserved"),
    ("stale", TileRef("Forest", 73, 70), "paused", "spring_onion_search_source_changed"),
    ("lost", TileRef("Forest", 73, 70), "paused", "effect_unverified"),
])
async def test_standard_forest_without_preknown_targets(tmp_path, case, onion, status, reason):
    from stardew_agent.season_spring_onion import make_spring_onion_decider

    grove = StandardForest(case, onion)
    path = tmp_path / "onion-search.sqlite"

    def resume():
        return SeasonLoop(grove.call, path, run_id="search", observe_interval=0, decide=make_spring_onion_decider(
            operation_id="spring1:survey", target_count=1, return_by=2400,
            return_reserve_minutes=240, stamina_reserve=10,
        ))

    loop = resume()
    result = await loop.run(PLAN)
    if case in {"lost", "move_lost"}:
        assert result["reason"] == "disconnected"
        loop = resume()
        result = await loop.run(PLAN)
    assert result["status"] == status and result.get("reason") == reason
    moves = [args["target"] for tool, args in grove.writes if tool == "move_to"]
    assert len(moves) <= 24 and len({(p["x"], p["y"]) for p in moves}) == len(moves)
    if case in {"auto", "lost", "remote", "move_lost"}:
        assert moves and grove.picked == 1
        intent = next(row for row in loop.records() if row["status"] == "intent" and row["evidence"]["tool"] == "farm_harvest")
        assert any(row["same_frame"] and row["crop"]["forage_crop_id"] == "1"
                   for row in intent["evidence"]["before"]["tiles"] if row["x"] == onion.x and row["y"] == onion.y)
    else:
        assert grove.picked == 0
    if case == "remote":
        assert grove.probed_onion, moves
    if case not in {"stale", "lost"}:
        assert grove.state["map_id"] == "Farm"
        writes = list(grove.writes)
        assert (await resume().run(PLAN))["status"] == status
        assert grove.writes == writes
