"""Exercise multiple native-style catches and the homeward legs in SeasonLoop."""

from copy import deepcopy

import pytest

from stardew_agent import season_fishing
from stardew_agent.contracts import InventoryItem, TileRef
from stardew_agent.season_loop import COMPLETED_ACTION_STATUSES, SeasonLoop

from test_season_fishing import FISH, STAND, WATER, exit_to, full_power_observation


BACKWOODS = TileRef("Backwoods", 12, 4)
FARM = TileRef("Farm", 20, 3)
PLAN = {"source_text": "山湖钓鱼后返场", "goals": [], "start_date": None, "end_date": None,
        "constraints": [], "unrecognized": ["山湖钓鱼后返场"]}


@pytest.fixture
def anyio_backend():
    return "asyncio"


class OutingLake:
    def __init__(self):
        self.state = full_power_observation()
        self.state["exits"] = [exit_to("Mountain", BACKWOODS)]
        self.actions = []
        self.catch_time = 1050
        self.lose_receipt = False
        self.receipt_only = False
        self.arrival_time = None

    async def call(self, tool, args):
        if tool == "observe":
            self.state["seq"] += 1
            return {"ok": True, "observation": deepcopy(self.state)}
        self.actions.append((tool, args))
        if tool == "fish_once":
            assert self.state["map_id"] == "Mountain"
            assert args["target"] == WATER.to_dict() and args["cast_power"] == 100
            self.state["player"]["energy"] -= 8
            self.state["game_time"] = self.catch_time
            items = self.state["inventory"]["items"]
            if not self.receipt_only:
                if len(items) == 1:
                    items.append(InventoryItem(FISH, "Largemouth Bass", 1, 0, 1).to_dict())
                else:
                    items[1]["quantity"] += 1
            if self.lose_receipt:
                raise ConnectionError("catch entered the bag before the receipt was lost")
            return {"status": "succeeded", "reason": "fish_caught",
                    **{key: args[key] for key in ("operation_id", "session_id", "control_epoch")},
                    "after": {"catch_kind": "fish", "items": [{"item_id": FISH, "quality": 1, "quantity": 1}],
                              "landed": {"x": WATER.x, "y": WATER.y}, "pending_items": None}}

        assert tool == "travel_to"
        target = TileRef(**args["target"])
        assert any(row["available"] and row["destination"] == args["target"] for row in self.state["exits"])
        exits = {
            "Farm": [exit_to("Farm", BACKWOODS)],
            "Backwoods": [exit_to("Backwoods", STAND), exit_to("Backwoods", FARM)],
            "Mountain": [exit_to("Mountain", BACKWOODS)],
        }
        self.state.update(map_id=target.map_id, exits=exits[target.map_id],
                          tiles=full_power_observation()["tiles"] if target == STAND else [])
        self.state["player"].update(target.to_dict())
        if target == FARM and self.arrival_time is not None:
            self.state["game_time"] = self.arrival_time
        return {"status": "succeeded", "operation_id": args["operation_id"]}


def outing(lake, path, *, interrupt=None, target=2):
    async def policy(state, plan, records, read):
        if interrupt is not None and interrupt(state, records):
            raise ConnectionError("host stopped between verified actions")
        return await season_fishing.decide_mountain_fishing_outing(
            state, records, read, operation_id="lake-outing", target_catches=target,
            return_by=2400, return_reserve_minutes=240,
        )
    return SeasonLoop(lake.call, path, run_id="spring-outing", decide=policy)


def tools_used(lake):
    return [tool for tool, _ in lake.actions]


@pytest.mark.anyio
@pytest.mark.parametrize("stop_at", [None, "catch", "return"])
async def test_two_catches_and_return_across_restart(tmp_path, stop_at):
    lake = OutingLake()
    path = tmp_path / "outing.sqlite"

    def interrupt(state, records):
        if stop_at == "return":
            return state["map_id"] == "Backwoods"
        return (stop_at == "catch" and any(row["status"] in COMPLETED_ACTION_STATUSES
                and row.get("metadata", {}).get("mountain_cast") for row in records))

    loop = outing(lake, path, interrupt=interrupt)
    first = await loop.run(PLAN)
    if stop_at:
        assert first["status"] == "paused" and first["reason"] == "disconnected"
        assert tools_used(lake) == (["fish_once"] if stop_at == "catch"
                                    else ["fish_once", "fish_once", "travel_to"])
    resumed = await outing(lake, path).run(PLAN)
    assert resumed["status"] == "completed"
    assert tools_used(lake) == ["fish_once", "fish_once", "travel_to", "travel_to"]
    assert lake.state["map_id"] == "Farm" and lake.state["wallet"] == 500
    assert lake.state["inventory"]["items"][1]["quantity"] == 2
    assert len({args["operation_id"] for tool, args in lake.actions if tool == "fish_once"}) == 2


@pytest.mark.anyio
@pytest.mark.parametrize(("obstacle", "reason", "casts"), [
    ("full", "fishing_inventory_full", 0),
    ("low_energy", "fishing_energy_low", 0),
    ("late", "fishing_return_time_reserved", 0),
    ("late_after_catch", "fishing_return_time_reserved", 1),
])
async def test_incomplete_outing_returns_without_retrying(tmp_path, obstacle, reason, casts):
    lake = OutingLake()
    if obstacle == "full":
        lake.state["inventory"]["capacity"] = 5
        lake.state["inventory"]["items"].extend(
            InventoryItem("(O)390", "Stone", 1, slot, 0).to_dict() for slot in range(4))
    elif obstacle == "low_energy":
        lake.state["player"]["energy"] = 7
    elif obstacle == "late":
        lake.state["game_time"] = 1800
    else:
        lake.catch_time = 1800

    path = tmp_path / "shortfall.sqlite"
    for _ in range(2):
        result = await outing(lake, path).run(PLAN)
        assert result["status"] == "paused" and result["reason"] == reason
        assert lake.state["map_id"] == "Farm"
    assert tools_used(lake) == ["fish_once"] * casts + ["travel_to", "travel_to"]
    assert lake.state["wallet"] == 500


@pytest.mark.anyio
@pytest.mark.parametrize("missing", ["receipt", "inventory_delta"])
async def test_unverified_catch_does_not_recast(tmp_path, missing):
    lake = OutingLake()
    lake.lose_receipt = missing == "receipt"
    lake.receipt_only = missing == "inventory_delta"
    path = tmp_path / "lost.sqlite"
    first = await outing(lake, path).run(PLAN)
    result = await outing(lake, path).run(PLAN)
    assert first["status"] == result["status"] == "paused"
    if lake.lose_receipt:
        assert first["reason"] == "disconnected" and result["reason"] == "effect_unverified"
        assert lake.state["inventory"]["items"][1]["quantity"] == 1
    else:
        assert first["reason"] == result["reason"] == "fishing_catch_unverified"
    assert tools_used(lake) == ["fish_once"]


@pytest.mark.anyio
async def test_return_uses_available_observed_exits(tmp_path):
    lake = OutingLake()
    lake.state["exits"][0]["available"] = False
    lake.state["player"]["energy"] = 4
    result = await outing(lake, tmp_path / "closed.sqlite").run(PLAN)
    assert result["status"] == "paused" and result["reason"] == "fishing_return_route_unavailable"
    assert not lake.actions


@pytest.mark.anyio
async def test_catch_target_with_late_arrival_stays_incomplete(tmp_path):
    lake = OutingLake()
    lake.arrival_time = 2410
    result = await outing(lake, tmp_path / "late.sqlite", target=1).run(PLAN)
    assert result["status"] == "paused" and result["reason"] == "fishing_return_late"
    assert tools_used(lake) == ["fish_once", "travel_to", "travel_to"]


@pytest.mark.anyio
@pytest.mark.parametrize("read_time", [1800, 2000])
async def test_targeted_search_rechecks_time_before_issuing_cast(read_time):
    lake = OutingLake()
    lake.state["tiles"].pop()
    time_checks = []

    async def read(tool, args):
        assert tool == "observe" and WATER.to_dict() in args["targets"]
        time_checks.append(args)
        fresh = full_power_observation()
        fresh.update(game_time=read_time, seq=1, exits=lake.state["exits"])
        return {"observation": fresh}

    action = await season_fishing.decide_mountain_fishing_outing(
        lake.state, [], read, operation_id="outing", target_catches=2,
        return_by=2400, return_reserve_minutes=240,
    )
    assert len(time_checks) == 1
    assert action.tool == "travel_to" and action.arguments["target"] == BACKWOODS.to_dict()


@pytest.mark.anyio
@pytest.mark.parametrize("start", [1030, 1630])
async def test_outbound_travel_reserves_a_cast_and_the_return(tmp_path, start):
    lake = OutingLake()
    lake.state.update(map_id="Farm", game_time=start, exits=[exit_to("Farm", BACKWOODS)], tiles=[])
    lake.state["player"].update(FARM.to_dict())
    result = await outing(lake, tmp_path / "farm.sqlite", target=1).run(PLAN)
    if start == 1030:
        assert result["status"] == "completed"
        assert tools_used(lake) == ["travel_to", "travel_to", "fish_once", "travel_to", "travel_to"]
    else:
        assert result["status"] == "paused" and result["reason"] == "fishing_return_time_reserved"
        assert not lake.actions
    assert lake.state["map_id"] == "Farm"


@pytest.mark.anyio
async def test_early_return_stays_homeward_after_restarting_midway(tmp_path):
    lake = OutingLake()
    lake.state["player"]["energy"] = 7
    path = tmp_path / "early-return.sqlite"
    first = await outing(lake, path, interrupt=lambda state, records: state["map_id"] == "Backwoods").run(PLAN)
    assert first["reason"] == "disconnected" and tools_used(lake) == ["travel_to"]

    lake.state["player"]["energy"] = 40
    resumed = await outing(lake, path).run(PLAN)
    assert resumed["status"] == "paused" and resumed["reason"] == "fishing_energy_low"
    assert lake.state["map_id"] == "Farm" and tools_used(lake) == ["travel_to", "travel_to"]
