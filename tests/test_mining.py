import asyncio

from stardew_agent.backends.agentcontrol import _build_observation
from stardew_agent.mcp_server import MINING_TOOLS
from stardew_agent.skills.farming import run_action


def test_mining_snapshot_retains_floor_visit_and_health():
    payload = {
        "player": {"farmer_id": "miner", "map_id": "UndergroundMine10", "x": 8, "y": 7,
                   "health": 42, "max_health": 100},
        "mining": {"floor": 10, "visit_id": "first-visit", "nodes": [{"id": "ore-1"}],
                   "monsters": [{"id": "slime-1"}], "transitions": []},
        "session_id": "load", "seq": 11,
    }
    assert _build_observation(payload).to_dict()["mining"] == payload["mining"]
    assert _build_observation(payload).to_dict()["player"]["health"] == 42
    payload.pop("mining")
    assert "mining" not in _build_observation(payload).to_dict()


def test_all_mining_tools_bind_actions_to_an_observed_visit():
    tools = {tool.name: tool.inputSchema for tool in MINING_TOOLS}
    assert set(tools) == {"mine_node", "mine_pickup", "mine_engage", "mine_transition"}
    for tool in tools.values():
        assert {"target", "visit_id", "target_id", "control_epoch", "operation_id"} <= set(tool["required"])
    assert tools["mine_engage"]["properties"]["timeout_seconds"]["maximum"] == 25


def test_mine_retry_keeps_visit_target_and_explicit_hit_limit():
    class Bridge:
        def __init__(self):
            self.requests = []

        def action(self, request, *, poll=False):
            self.requests.append((request, poll))
            return {"status": "failed", "reason": "stale_mine_visit"} if poll else {"status": "running"}

    bridge = Bridge()
    result = asyncio.run(run_action(bridge, "mine_node", {
        "session_id": "save", "control_epoch": 2, "operation_id": "hit", "visit_id": "old-floor",
        "target_id": "stone", "max_hits": 3, "target": {"map_id": "UndergroundMine10", "x": 8, "y": 7},
    }))
    assert result["reason"] == "stale_mine_visit"
    (submitted, first_poll), (retried, second_poll) = bridge.requests
    assert submitted == retried and (first_poll, second_poll) == (False, True)
    assert submitted.to_dict()["action_args"] == {"visit_id": "old-floor", "target_id": "stone", "max_hits": 3}
