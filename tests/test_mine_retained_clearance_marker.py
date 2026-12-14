"""Verify a retained interruption marker before reusing a new floor's read-only wait."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_mine_descent import _retained_clearance_marker
from stardew_agent.season_mine_descent_evidence import settled_engagement_interruption
from test_mcp_server import anyio_backend
from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, tile


@pytest.mark.anyio
@pytest.mark.parametrize("fault", [
    None, "ladder", "wrong_epoch", "wrong_marker", "takeover", "pending", "invalid_receipt", "missing_transition",
    "swapped_visit", "marker_gap", "wrong_session",
])
async def test_retained_marker_needs_a_verified_same_session_descent(tmp_path, fault):
    world = DescentWorld()
    world.reenter(82)
    frame = world.state
    frame.update(seq=2, control_epoch=2)
    frame["mine_survival"].update(clearance_supported=True, min_health=35, recovered_epoch=2,
                                  interrupted_operation_id=None, reason=None)
    limits = replace(LIMITS, start_floor=82, finish_floor=84)
    terms = {"limits": limits.document()}
    loop = host(world, tmp_path / "retained.sqlite", limits)
    rows = []
    if fault == "ladder":
        world.ladder()
    before = deepcopy(frame)
    begun = deepcopy(frame)
    begun["seq"] = 1
    loop._append(rows, begun, "started", goals=SeasonPlan.model_validate(GOALS).model_dump(mode="json"), after=begun)
    ladder_start = fault == "ladder"
    tool = "mine_transition" if ladder_start else "mine_node"
    node = frame["mining"]["transitions" if ladder_start else "nodes"][0]
    marker = "retained-node-operation"
    args = {"operation_id": marker, "session_id": frame["session_id"], "control_epoch": 2,
            "visit_id": "visit-82", "target": node["target"], "target_id": node["id"], "max_hits": 1}
    if ladder_start:
        del args["max_hits"]
        args["destination_level"] = 83
    node_intent = loop._append(rows, frame, "intent", intent={"goal_id": None, "operation_id": marker,
                              "metadata": {"mine_descent": terms}}, before=before, tool=tool, arguments=args)
    bound = {"floor": 82, "visit_id": "visit-82", "target_id": node["id"], "hits": 0, "node_present": True,
             "position": tile(82, 0, 0), "picked_up": [], "inventory_gains": [], "pickup_batches": [], "ground": []}
    proof = {**{key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")},
             "status": "unknown", "reason": "mine_survival_interrupted",
             "before": bound, "after": {**bound, "node_strike": "not_invoked"}}
    if ladder_start:
        proof["after"] = {**bound, "ladder_transition": "not_invoked", "destination_level": 83}
    if fault == "invalid_receipt":
        del proof["after"]["node_strike"]
    loop._append(rows, frame, "receipt", intent=node_intent, receipt=proof)
    frame.update(seq=3, control_epoch=3)
    watch = frame["mine_survival"]
    watch.update(state="defending", reason="approaching_threat", interrupted_operation_id=marker)
    loop._append(rows, frame, "paused", intent=node_intent, reason="mine_survival_interrupted", observed=frame)
    frame.update(seq=4, control_epoch=4)
    watch.update(state="watching", reason=None, recovered_epoch=4)
    loop._append(rows, frame, "deferred", intent=node_intent, tool=tool, after=frame,
                 reason="mine_descent_cancelled_no_transition" if ladder_start else "mine_descent_cancelled_no_hit")

    world.ladder()
    frame["seq"] = 5
    ladder = frame["mining"]["transitions"][0]
    hop = {"operation_id": "old-ladder", "session_id": frame["session_id"], "control_epoch": 4,
           "visit_id": "visit-82", "target": ladder["target"], "target_id": ladder["id"], "destination_level": 83}
    if fault != "missing_transition":
        if fault == "marker_gap":
            watch["interrupted_operation_id"] = None
        descent = loop._append(rows, frame, "intent", intent={"goal_id": None, "operation_id": "old-ladder",
                               "metadata": {"mine_descent": terms}}, before=frame, tool="mine_transition", arguments=hop)
        proof = {**{key: hop[key] for key in ("operation_id", "session_id", "control_epoch", "target")},
                 "status": "succeeded", "reason": "mine_arrived", "after": {"floor": 83, "visit_id": "visit-83"}}
        if fault != "pending":
            loop._append(rows, frame, "receipt", intent=descent, receipt=proof)
        watch["interrupted_operation_id"] = marker
    world.reenter(83)
    frame["seq"] = 6
    mine = frame["mining"]
    remote = {"id": "remote", "kind": "ladder_down", "target": tile(83, 48, 0), "destination_level": 84}
    mine.update(ladder_routes=[], transitions=[remote])
    if fault not in {"missing_transition", "pending"}:
        loop._append(rows, frame, "observed", intent=descent, after=frame, tool="mine_transition")

    saved = deepcopy(frame)
    if fault in (None, "ladder"):
        assert _retained_clearance_marker(saved, rows, terms) == marker
        assert settled_engagement_interruption(saved, rows) == marker
        later = [*rows, {**descent, "operation_id": "new-clearance", "evidence": {"before": saved}}]
        assert settled_engagement_interruption(saved, later) == marker
    if fault in {"pending", "marker_gap", "missing_transition"}:
        assert settled_engagement_interruption(saved, rows) is None
    native = world.call
    reads = 0
    path = [tile(83, x, 0) for x in range(1, 48)]

    async def call(tool, args):
        nonlocal reads
        if tool == "observe" and frame["mining"]["floor"] == 83:
            reads += 1
            if reads >= 2:
                if fault == "wrong_epoch":
                    frame["control_epoch"] = 5
                if fault == "wrong_marker":
                    watch["interrupted_operation_id"] = "unverified-operation"
                if fault == "takeover":
                    watch.update(enabled=False, state="disabled", reason="player_takeover")
                if fault == "swapped_visit":
                    mine["visit_id"] = "replacement-visit"
                if fault == "wrong_session":
                    frame["session_id"] = "another-session"
                mine["ladder_routes"] = [{"visit_id": mine["visit_id"], "control_epoch": frame["control_epoch"],
                                          "start": tile(83, 0, 0), "target_id": remote["id"], "target": remote["target"],
                                          "destination_level": 84, "status": "clear", "path": path, "blocker_ids": []}]
        return await native(tool, args)

    world.call = call
    loop = host(world, loop.path, limits)
    result = await loop.run(GOALS)
    assert loop.records()[:len(rows)] == rows
    if fault in (None, "ladder"):
        assert result["status"] == "completed"
        assert [tool for _, tool, _ in world.writes] == ["mine_transition"]
        new = world.writes[0][2]
        assert new["operation_id"] not in {marker, "old-ladder"}
        assert new["ladder_route"]["path"] == path
    else:
        assert result["status"] == "paused" and not world.writes
        assert not any(row["status"] == "intent" for row in loop.records()[len(rows):])
