import asyncio

import pytest
from jsonschema import ValidationError, validate

from stardew_agent.backends.agentcontrol import _build_observation
from stardew_agent.contracts import BackendError, DoctorStatus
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
    assert "pickaxe" not in _build_observation(payload).to_dict()["mining"]
    assert _build_observation(payload).to_dict()["player"]["health"] == 42
    assert "mine_survival" not in _build_observation(payload).to_dict()
    payload.pop("mining")
    assert "mining" not in _build_observation(payload).to_dict()


@pytest.mark.parametrize("pickaxe", [
    None,
    {"slot": 2, "item_id": "(T)Pickaxe", "upgrade_level": 0, "hit_damage": 1, "stamina_per_hit_upper_bound": 2},
    {"slot": 1, "item_id": "(T)Pickaxe", "upgrade_level": 0, "hit_damage": None, "stamina_per_hit_upper_bound": None},
])
def test_mining_snapshot_preserves_optional_clearance_evidence(pickaxe):
    mining = {"floor": 1, "visit_id": "fresh-visit", "pickaxe": pickaxe, "nodes": [{
        "id": "stone", "item_id": "(O)751", "remaining_durability": 0,
        "target": {"map_id": "UndergroundMine1", "x": 8, "y": 6},
    }]}
    payload = {"player": {"farmer_id": "miner", "map_id": "UndergroundMine1", "x": 7, "y": 6},
               "mining": mining, "session_id": "load", "seq": 12}
    assert _build_observation(payload).to_dict()["mining"] == mining


def test_all_mining_tools_bind_actions_to_an_observed_visit():
    tools = {tool.name: tool.inputSchema for tool in MINING_TOOLS}
    assert set(tools) == {"mine_node", "mine_pickup", "mine_engage", "mine_transition", "mine_scythe", "mine_reward"}
    for tool in tools.values():
        assert {"target", "visit_id", "target_id", "control_epoch", "operation_id"} <= set(tool["required"])
    assert tools["mine_engage"]["properties"]["timeout_seconds"]["maximum"] == 25
    assert {"tool_slot", "tool_item_id"} <= set(tools["mine_scythe"]["required"])


@pytest.mark.parametrize("status,reason", [
    ("succeeded", "weed_cleared"), ("partial", "weed_damaged"),
    ("unknown", "mine_survival_interrupted"), ("failed", "stale_mine_visit"),
])
def test_mine_scythe_keeps_original_visit_tool_and_receipt(status, reason):
    class Bridge:
        def __init__(self):
            self.requests = []

        def action(self, request, *, poll=False):
            self.requests.append((request, poll))
            return {"status": status, "reason": reason} if poll else {"status": "running"}

    arguments = {
        "session_id": "save", "control_epoch": 2, "operation_id": "swing-once", "visit_id": "floor-81",
        "target_id": "purple-weed", "tool_slot": 4.0, "tool_item_id": "(W)47",
        "target": {"map_id": "UndergroundMine81", "x": 14, "y": 6},
    }
    schema = next(tool.inputSchema for tool in MINING_TOOLS if tool.name == "mine_scythe")
    validate(arguments, schema)
    with pytest.raises(ValidationError):
        validate({key: value for key, value in arguments.items() if key != "target_id"}, schema)
    bridge = Bridge()
    assert asyncio.run(run_action(bridge, "mine_scythe", arguments)) == {"status": status, "reason": reason}
    (submitted, first_poll), (retried, second_poll) = bridge.requests
    assert submitted == retried and (first_poll, second_poll) == (False, True)
    assert submitted.to_dict()["action_args"] == {
        "visit_id": "floor-81", "target_id": "purple-weed", "tool_slot": 4, "tool_item_id": "(W)47",
    }
    assert type(submitted.to_dict()["action_args"]["tool_slot"]) is int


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


@pytest.mark.parametrize("kind,item,quantity", [("chest", "(B)506", 1), ("coal_bag", "(O)382", 6)])
def test_mine_reward_preserves_snapshot_and_reuses_operation_after_lost_reply(kind, item, quantity):
    target = {"map_id": "UndergroundMine10", "x": 8, "y": 7}
    approach = {**target, "x": 7}
    candidate = {"id": f"{kind}:8:7", "kind": kind, "target": target, "approach": approach, "state": "available"}
    mining = {"floor": 10, "visit_id": "visit", "rewards": [candidate]}
    payload = {"player": {**approach, "farmer_id": "miner"}, "mining": mining, "session_id": "save", "seq": 12}
    assert _build_observation(payload).to_dict()["mining"] == mining
    args = {"session_id": "save", "control_epoch": 2, "operation_id": "claim", "visit_id": "visit",
            "target_id": candidate["id"], "target": target}
    validate(args, next(tool.inputSchema for tool in MINING_TOOLS if tool.name == "mine_reward"))
    after = {"reward_state": "consumed", "picked_up": [{"item_id": item, "quality": 0, "quantity": quantity}]}

    class Bridge:
        submitted = None
        native_clicks = 0

        def action(self, request, *, poll=False):
            if self.submitted is None:
                assert not poll
                self.submitted = request
                self.native_clicks += 1
                raise BackendError(DoctorStatus.BRIDGE_ERROR, "disconnected", "lost submission response")
            assert request == self.submitted
            assert request.to_dict()["action_args"] == {"visit_id": "visit", "target_id": candidate["id"]}
            return {"status": "succeeded", "operation_id": "claim", "target": target, "after": after}

    bridge = Bridge()
    assert asyncio.run(run_action(bridge, "mine_reward", args))["after"] == after
    assert bridge.native_clicks == 1


@pytest.mark.parametrize("destination, valid", [(0, True), (0.0, True), (0.5, False), (False, False)])
def test_mine_exit_sends_an_integer_destination_to_agentcontrol(destination, valid):
    class Bridge:
        def action(self, request, *, poll=False):
            level = request.to_dict()["action_args"]["destination_level"]
            # AgentControl's ReadInt requires a JSON integer token.
            if type(level) is not int:
                return {"status": "failed", "reason": "invalid_destination_level"}
            assert level == 0
            return {"status": "succeeded", "reason": "mine_arrived", "after": {"floor": level}}

    arguments = {
        "session_id": "save", "control_epoch": 2, "operation_id": "exit-mine", "visit_id": "floor-2",
        "target_id": "exit-ladder", "destination_level": destination,
        "target": {"map_id": "UndergroundMine2", "x": 10, "y": 6},
    }
    schema = next(tool.inputSchema for tool in MINING_TOOLS if tool.name == "mine_transition")
    if valid:
        validate(arguments, schema)
    else:
        with pytest.raises(ValidationError):
            validate(arguments, schema)
    result = asyncio.run(run_action(Bridge(), "mine_transition", arguments))
    if valid:
        assert result["reason"] == "mine_arrived"
        assert result["after"]["floor"] == 0
    else:
        assert result["reason"] == "invalid_destination_level"
    assert arguments["destination_level"] is destination
