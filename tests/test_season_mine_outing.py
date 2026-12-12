"""Test the mine outing on a real SeasonLoop journal and a synthetic mine."""

from pathlib import Path

import pytest

from stardew_agent.season.mine_host import make_first_mine_decider
from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import SeasonLoop
from stardew_agent.season_mine_materials import run_mine_materials
from stardew_agent.season_mine_outing import make_mine_outing_policy, run_mine_outing

from test_mcp_server import anyio_backend
from test_season_first_mine import GOALS
from test_season_mine_materials import COAL, COPPER, MAP, PLAN, VISIT, Mine, item, tile

pytestmark = pytest.mark.anyio

PLAN = {**PLAN, "goals": [GOALS["goals"][0], PLAN["goals"][0]]}
LOBBY = "Mine"
LOBBY_VISIT = "lobby-visit"
RETURN_VISIT = "new-lobby-visit"
ENTRANCE = {"id": "entrance:fixture", "kind": "entrance", "destination_level": 1,
            "target": {"map_id": LOBBY, "x": 18, "y": 14}}
EXIT = {"id": "exit:fixture", "kind": "exit", "destination_level": 0, "target": tile(8)}


class Outing(Mine):
    def __init__(self):
        super().__init__()
        self.map, self.visit = LOBBY, LOBBY_VISIT
        self.failed_transition = None
        self.enter_at = None
        self.enter_energy = None
        self.exit_at = None

    async def call(self, tool, args):
        if tool == "observe":
            result = await super().call(tool, args)
            state = result["observation"]
            state["inventory"]["items"].append({**item("(W)0", 1), "slot": 5})
            level = int(self.map == MAP)
            state["mining"].update(floor=level, transitions=[EXIT if level else ENTRANCE])
            return result
        if tool != "mine_transition":
            return await super().call(tool, args)

        self.actions.append((tool, dict(args)))
        descending = args["destination_level"] == 1
        source = ENTRANCE if descending else EXIT
        assert args["target_id"] == source["id"] and args["target"] == source["target"]
        assert args["visit_id"] == self.visit
        assert (self.map, self.visit) == ((LOBBY, LOBBY_VISIT) if descending else (MAP, VISIT))
        if self.failed_transition != "wrong_floor" or descending:
            self.map, self.visit = (MAP, VISIT) if descending else (LOBBY, RETURN_VISIT)
        if descending:
            if self.enter_at is not None:
                self.clock = self.enter_at
            if self.enter_energy is not None:
                self.energy = self.enter_energy
        elif self.exit_at is not None:
            self.clock = self.exit_at
        if self.failed_transition == "lost_receipt" and not descending:
            raise ConnectionError("lost the return receipt")
        if self.failed_transition == "lost_observe" and not descending:
            self.lost_observation = True
        if self.failed_transition == "lost_entry_receipt" and descending:
            raise ConnectionError("lost the entry receipt")
        if self.failed_transition == "lost_entry_observe" and descending:
            self.lost_observation = True
        return {"operation_id": args["operation_id"], "session_id": args["session_id"],
                "control_epoch": args["control_epoch"], "target": args["target"],
                "status": "succeeded", "reason": "mine_arrived",
                "after": {"floor": args["destination_level"],
                          "visit_id": VISIT if descending else RETURN_VISIT}}

    async def outing(self, path, **limits):
        return await run_mine_outing(
            self.call, path, PLAN, run_id="outing", entry_goal_id="mine", materials_goal_id="materials",
            **{"copper": 2, "coal": 1, "max_hits": 3, "return_by": 1300, **limits},
        )


async def empty_policy(*_):
    return None


async def test_sealed_entry_run_cannot_be_reopened_as_collection(tmp_path: Path):
    mine = Outing()
    path = tmp_path / "entry.sqlite"
    entry = SeasonLoop(mine.call, path, run_id="outing",
                       decide=make_first_mine_decider(empty_policy, None, harvest=False))
    result = await entry.run(PLAN)
    assert result["status"] == "completed" and mine.map == MAP
    result = await run_mine_materials(mine.call, path, PLAN, run_id="outing", goal_id="materials",
                                      copper=2, coal=1, max_hits=3, finish_by=1200)
    assert result["status"] == "paused" and result["reason"] == "mine_materials_completion_unverified"
    assert (await mine.outing(path))["reason"] == "mine_outing_return_unverified"
    assert [tool for tool, _ in mine.actions] == ["mine_transition"]


def steps(mine):
    return [args.get("destination_level", tool) for tool, args in mine.actions]


async def test_entry_collection_and_return_share_the_same_journal(tmp_path):
    mine, path = Outing(), tmp_path / "complete.sqlite"
    plan = SeasonPlan.model_validate(PLAN)
    decide, call_tool, report = make_mine_outing_policy(
        mine.call, plan, run_id="outing", entry_goal_id="mine", materials_goal_id="materials",
        copper=2, coal=1, max_hits=3, return_by=1300,
    )
    loop = SeasonLoop(call_tool, path, run_id="outing", decide=decide)
    result = report(await loop.run(plan), loop.records())
    assert result["status"] == "completed" and result["returned_to_lobby"], result
    assert result["collected"] == {COPPER: 2, COAL: 1} and result["hits_confirmed"] == 3
    assert steps(mine) == [1, "mine_node", "mine_pickup", "mine_node", 0]
    assert len([row for row in loop.records() if row["status"] == "started"]) == 1
    assert await mine.outing(path) == result and len(mine.actions) == 5


@pytest.mark.parametrize(("condition", "reason", "expected"), [
    ("no_coal", "mine_materials_hit_budget", [1, "mine_node", 0]),
    ("late", "mine_materials_time_limit", [1, 0]),
    ("low_energy", "mine_materials_energy_limit", [1, 0]),
])
async def test_known_shortfall_returns_to_lobby_without_more_mining(tmp_path, condition, reason, expected):
    mine, path = Outing(), tmp_path / "retreat.sqlite"
    if condition == "no_coal":
        mine.mode = "no_coal"
    elif condition == "late":
        mine.enter_at = 1230
    else:
        mine.enter_energy = 9
    result = await mine.outing(path, copper=0, max_hits=1)
    assert result["status"] == "paused" and result["reason"] == reason and result["returned_to_lobby"], result
    assert result["missing"] == {COPPER: 0, COAL: 1}
    assert steps(mine) == expected
    assert await mine.outing(path, copper=0, max_hits=1) == result and steps(mine) == expected


@pytest.mark.parametrize(("mode", "reason"), [
    ("late_preflight", "mine_materials_time_limit"),
    ("tired_preflight", "mine_materials_energy_limit"),
])
async def test_entry_preflight_checks_latest_work_window_and_energy(tmp_path, mode, reason):
    mine = Outing()
    mine.mode = mode
    result = await mine.outing(tmp_path / "preflight.sqlite", return_by=1230, stamina_reserve=11)
    assert result["reason"] == reason and not result["returned_to_lobby"], result
    assert steps(mine) == []


@pytest.mark.parametrize("receipt_lost", [True, False])
async def test_entry_restart_waits_for_proof_before_starting_collection(tmp_path, receipt_lost):
    mine, path = Outing(), tmp_path / "entry-restart.sqlite"
    mine.failed_transition = "lost_entry_receipt" if receipt_lost else "lost_entry_observe"
    assert (await mine.outing(path))["reason"] == "disconnected"
    assert mine.map == MAP and steps(mine) == [1]
    result = await mine.outing(path)
    assert result["status"] == ("paused" if receipt_lost else "completed")
    assert steps(mine) == ([1] if receipt_lost else [1, "mine_node", "mine_pickup", "mine_node", 0])


@pytest.mark.parametrize("receipt_lost", [True, False])
async def test_return_restart_uses_saved_receipt_without_replaying_exit(tmp_path, receipt_lost):
    mine, path = Outing(), tmp_path / "return.sqlite"
    mine.failed_transition = "lost_receipt" if receipt_lost else "lost_observe"
    paused = await mine.outing(path)
    assert paused["reason"] == "disconnected" and not paused["returned_to_lobby"] and mine.map == LOBBY
    resumed = await mine.outing(path)
    assert resumed["returned_to_lobby"] is not receipt_lost and resumed["collected"] == {COPPER: 2, COAL: 1}
    assert resumed["status"] == ("paused" if receipt_lost else "completed")
    assert steps(mine) == [1, "mine_node", "mine_pickup", "mine_node", 0]


@pytest.mark.parametrize("mode", ["lost_receipt", "partial_pickup", "wrong_batch"])
async def test_unresolved_collection_pauses_before_exit_and_never_spends_again(tmp_path, mode):
    mine, path = Outing(), tmp_path / "uncertain.sqlite"
    mine.mode = mode
    assert not (await mine.outing(path))["returned_to_lobby"]
    resumed = await mine.outing(path)
    assert resumed["status"] == "paused" and not resumed["returned_to_lobby"]
    assert resumed["collected"][COPPER] == int(mode == "partial_pickup")
    assert steps(mine) == [1, "mine_node", "mine_pickup"]


async def test_reported_exit_without_lobby_frame_cannot_complete_or_reenter(tmp_path):
    mine, path = Outing(), tmp_path / "wrong-exit.sqlite"
    mine.failed_transition = "wrong_floor"
    result = await mine.outing(path)
    assert result["status"] == "paused" and not result["returned_to_lobby"]
    assert (await mine.outing(path))["status"] == "paused"
    assert steps(mine) == [1, "mine_node", "mine_pickup", "mine_node", 0]


async def test_late_exit_reports_lobby_arrival_without_claiming_on_time(tmp_path):
    mine, path = Outing(), tmp_path / "late-exit.sqlite"
    mine.exit_at = 1310
    result = await mine.outing(path)
    assert result["status"] == "paused" and result["reason"] == "mine_outing_return_late"
    assert result["returned_to_lobby"] and result["missing"] == {COPPER: 0, COAL: 0}
    assert await mine.outing(path) == result
    assert steps(mine) == [1, "mine_node", "mine_pickup", "mine_node", 0]
