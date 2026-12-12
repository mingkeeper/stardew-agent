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
        tile["crop"] = None
        self.picked += 1
        if self.case != "debris":
            self.state["inventory"]["items"].append(item(ONION, 1, self.picked, quality=2))
        else:
            self.state["player"]["x"] += 1
        if self.case == "lost":
            raise ConnectionError("harvest changed the bag before the receipt arrived")
        self.busy_samples = 3
        return {**receipt, "before": {"item_id": ONION, "quantity": 3 + self.picked, "mature": True},
                "after": {"item_id": ONION, "quantity": 4 + self.picked, "mature": False,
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
