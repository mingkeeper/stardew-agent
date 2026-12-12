"""山湖单竿决策的 MCP 观测与执行回归。"""

from copy import deepcopy

import pytest

from stardew_agent.contracts import InventoryItem, TileRef
from stardew_agent.season_fishing import decide_mountain_fishing, decide_mountain_fishing_with_search
from stardew_agent.season_loop import SeasonLoop, SeasonPaused


ROD = "(T)BambooPole"
FISH = "(O)136"
STAND = TileRef("Mountain", 42, 15)
WATER = TileRef("Mountain", 42, 18)
TOWN = TileRef("Town", 52, 99)
MOUNTAIN = TileRef("Mountain", 31, 34)
PLAN = {"source_text": "持竹竿到山湖钓一竿", "goals": [], "start_date": None, "end_date": None,
        "constraints": [], "unrecognized": ["持竹竿到山湖钓一竿"]}


@pytest.fixture
def anyio_backend():
    return "asyncio"


def exit_to(origin, destination, *, available=True):
    return {"target": {"map_id": origin, "x": 2, "y": 3}, "destination": destination.to_dict(), "available": available}


def snapshot(map_id="Mountain"):
    return {"save_key": "save", "session_id": "session", "control_epoch": 0, "seq": 0,
            "game_date": "Spring 2, Year 1", "game_time": 1030, "map_id": map_id, "wallet": 500,
            "player": {"farmer_id": "farmer", **STAND.to_dict(), "energy": 40},
            "inventory": {"capacity": 12, "items": [InventoryItem(ROD, "Bamboo Pole", 1, 4, 0).to_dict()]},
            "exits": [], "menu": None, "tiles": [
                {**STAND.to_dict(), "same_frame": True, "in_bounds": True, "walkable": True, "fishable": False},
                {**WATER.to_dict(), "same_frame": True, "in_bounds": True, "walkable": False, "fishable": True},
            ]}


def decide(state, records=()):
    return decide_mountain_fishing(state, records, operation_id="spring2:cast1", stand=STAND, target=WATER, cast_power=100)


class Lake:
    def __init__(self, *, outcome="fish_caught"):
        self.state = snapshot("Beach")
        self.state["player"].update(map_id="Beach", x=10, y=10)
        self.state.update(exits=[exit_to("Beach", TOWN)], tiles=[])
        self.actions = []
        self.outcome = outcome

    async def call(self, tool, args):
        if tool == "observe":
            self.state["seq"] += 1
            return {"ok": True, "observation": deepcopy(self.state)}
        self.actions.append((tool, args))
        if tool == "travel_to":
            target = args["target"]
            assert target == (TOWN if self.state["map_id"] == "Beach" else MOUNTAIN).to_dict()
            self.state["map_id"] = target["map_id"]
            self.state["player"].update(target)
            self.state["exits"] = [exit_to("Town", MOUNTAIN)] if target == TOWN.to_dict() else []
            self.state["tiles"] = snapshot()["tiles"] if target == MOUNTAIN.to_dict() else []
        elif tool == "move_to":
            assert args["target"] == STAND.to_dict()
            self.state["player"].update(args["target"])
        elif tool == "fish_once":
            assert (args["stand_x"], args["stand_y"]) == (STAND.x, STAND.y)
            assert args["target"] == WATER.to_dict()
            assert (args["rod_id"], args["rod_slot"], args["cast_power"]) == (ROD, 4, 100)
            assert "pickup" not in args
            self.state["player"]["energy"] -= 8
            fish = {"item_id": FISH, "quality": 1, "quantity": 1}
            if self.outcome in {"fish_caught", "receipt_lost"}:
                self.state["inventory"]["items"].append(InventoryItem(FISH, "Largemouth Bass", 1, 0, 1).to_dict())
            if self.outcome == "receipt_lost":
                raise ConnectionError("lost fish receipt after the native catch")
            reason = "fish_caught" if self.outcome == "receipt_only" else self.outcome
            return {"status": "succeeded", "reason": reason,
                    **{key: args[key] for key in ("operation_id", "session_id", "control_epoch")},
                    "after": {"catch_kind": "fish", "items": [fish], "landed": {"x": WATER.x, "y": WATER.y},
                              "pending_items": None}}
        else:
            pytest.fail(f"unexpected action: {tool}")
        return {"status": "succeeded", "operation_id": args["operation_id"]}


def loop(lake, path):
    async def policy(state, plan, records, read):
        return decide(state, records)
    return SeasonLoop(lake.call, path, run_id="spring", decide=policy)


@pytest.mark.anyio
@pytest.mark.parametrize(("outcome", "expected"), [("fish_caught", "completed"), ("items_pending", "paused"),
                                                 ("receipt_only", "paused"), ("receipt_lost", "paused")])
async def test_mountain_route_and_verified_one_cast_without_replaying(tmp_path, outcome, expected):
    lake = Lake(outcome=outcome)
    path = tmp_path / "run.sqlite"
    first = await loop(lake, path).run(PLAN)

    assert first["status"] == expected
    assert [tool for tool, _ in lake.actions] == ["travel_to", "travel_to", "move_to", "fish_once"]
    assert lake.state["wallet"] == 500
    resumed = await loop(lake, path).run(PLAN)
    assert resumed["status"] == expected
    if outcome == "receipt_lost":
        assert resumed["reason"] == "effect_unverified"
    elif expected == "paused":
        assert resumed["reason"] == "fishing_catch_unverified"
    assert len(lake.actions) == 4


@pytest.mark.parametrize(("obstacle", "reason"), [
    ("no_rod", "fishing_rod_missing"), ("full", "fishing_inventory_full"),
    ("low_energy", "fishing_energy_low"), ("unknown_energy", "fishing_energy_unknown"),
    ("unfishable", "fishing_spot_unverified"), ("old_tile", "fishing_spot_unverified"),
    ("unwalkable", "fishing_spot_unverified"),
])
def test_fishing_refuses_to_write_with_missing_preconditions(obstacle, reason):
    state = snapshot()
    if obstacle == "no_rod":
        state["inventory"]["items"] = []
    elif obstacle == "full":
        state["inventory"]["items"].extend(
            InventoryItem("(O)390", "Stone", 1, slot, 0).to_dict() for slot in range(12) if slot != 4)
    elif obstacle == "low_energy":
        state["player"]["energy"] = 7.9
    elif obstacle == "unknown_energy":
        state["player"]["energy"] = None
    elif obstacle == "unfishable":
        state["tiles"][1]["fishable"] = False
    elif obstacle == "old_tile":
        state["tiles"][1]["same_frame"] = False
    else:
        state["tiles"][0]["walkable"] = False

    with pytest.raises(SeasonPaused, match=reason):
        decide(state)


def test_closed_mountain_exit_does_not_generate_travel():
    state = snapshot("Town")
    state["exits"] = [exit_to("Town", MOUNTAIN, available=False)]
    with pytest.raises(SeasonPaused, match="fishing_route_unavailable"):
        decide(state)


def full_power_observation(*, x=42, y=15, offset_x=32):
    state = snapshot()
    state["player"].update(x=x, y=y)
    state["inventory"]["items"][0]["fishing_rod"] = {"full_cast": {
        "game_version": "1.6.15", "standing_x": x * 64 + offset_x, "standing_y": y * 64 + 32,
        "horizontal_pixels": 248, "vertical_pixels": 192,
    }}
    return state


@pytest.mark.parametrize(("offset_x", "landing_x"), [(7, 45), (8, 46)])
def test_automatic_cast_uses_native_standing_pixel_at_horizontal_boundary(offset_x, landing_x):
    state = full_power_observation(offset_x=offset_x)
    water = {"map_id": "Mountain", "x": landing_x, "y": 15}
    state["tiles"][1].update(water)

    action = decide_mountain_fishing(state, [], operation_id="first")

    assert action.tool == "fish_once"
    assert action.arguments["target"] == water
    assert action.arguments["cast_power"] == 100


def test_automatic_cast_rechecks_reachable_shore_after_walking():
    state = full_power_observation(x=40)
    for x in (40, 41):
        state["tiles"].append({"map_id": "Mountain", "x": x, "y": 15, "walkable": True,
                               "same_frame": True, "in_bounds": True})

    action = decide_mountain_fishing(state, [], operation_id="first")

    assert action.tool == "move_to" and action.arguments["target"] == STAND.to_dict()
    cast = decide_mountain_fishing(full_power_observation(), [], operation_id="first")
    assert cast.tool == "fish_once" and cast.arguments["target"] == WATER.to_dict()

    state["tiles"][-1]["walkable"] = False
    with pytest.raises(SeasonPaused, match="fishing_spot_unverified"):
        decide_mountain_fishing(state, [], operation_id="first")


@pytest.mark.parametrize("profile", [None, {"game_version": "1.6.16"}, {"standing_y": 3}])
def test_automatic_cast_requires_matching_native_observation(profile):
    state = full_power_observation()
    info = state["inventory"]["items"][0]["fishing_rod"]
    if profile is None:
        info["full_cast"] = None
    else:
        info["full_cast"].update(profile)

    with pytest.raises(SeasonPaused, match="fishing_cast_basis_unknown"):
        decide_mountain_fishing(state, [], operation_id="first")


@pytest.mark.anyio
async def test_automatic_cast_recovery_uses_original_intent_without_reselecting(tmp_path):
    lake = Lake()
    lake.state = full_power_observation()
    path = tmp_path / "native.sqlite"

    async def policy(state, plan, records, read):
        return await decide_mountain_fishing_with_search(state, records, read, operation_id="automatic")

    loop_instance = SeasonLoop(lake.call, path, run_id="spring", decide=policy)
    first = await loop_instance.run(PLAN)
    assert first["status"] == "completed"
    assert [tool for tool, _ in lake.actions] == ["fish_once"]
    lake.state["inventory"]["items"][0].pop("fishing_rod")
    assert await decide_mountain_fishing_with_search(
        lake.state, loop_instance.records(), lake.call, operation_id="automatic",
    ) is None
    resumed = await SeasonLoop(lake.call, path, run_id="spring", decide=policy).run(PLAN)
    assert resumed["status"] == "completed" and len(lake.actions) == 1
