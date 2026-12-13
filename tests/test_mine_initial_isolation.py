"""First-watch isolation and native combat resume within the same mine run."""

from copy import deepcopy
from dataclasses import replace

import pytest

from test_season_mine_descent import GOALS, LIMITS, host, isolated_world


@pytest.mark.anyio
@pytest.mark.parametrize("objective", ["depth", "ore"])
@pytest.mark.parametrize("case", [
    "proved", "combat", "absent", "missing_marker", "nonzero_epoch",
    "silent_disappearance", "lost_preflight", "takeover",
])
async def test_first_watch_resumes_only_with_native_evidence(tmp_path, objective, case):
    world = isolated_world()
    state = world.state
    mining, watch = state["mining"], state["mine_survival"]
    mining["transitions"] = []
    epoch = 4 if case == "nonzero_epoch" else 0
    state["control_epoch"] = epoch
    watch["recovered_epoch"] = None
    if case == "missing_marker":
        del watch["recovered_epoch"]
    proof = {**deepcopy(mining["isolated_node_routes"][0]), "control_epoch": epoch}
    mining["isolated_node_routes"] = []
    native = world.call
    reads = 0

    async def call(tool, args):
        nonlocal reads
        if tool == "observe":
            reads += 1
            watch["remaining_ms"] -= 1
            if case in {"proved", "missing_marker", "nonzero_epoch", "lost_preflight", "takeover"} and reads >= 2:
                mining["isolated_node_routes"] = [proof] if any(node["id"] == "west" for node in mining["nodes"]) else []
            if case == "combat":
                if reads == 2:
                    state["control_epoch"] = 1
                    watch.update(state="defending", reason="approaching_threat")
                elif reads == 3:
                    mining["monsters"][0]["health"] = 30
                elif reads == 4:
                    state["control_epoch"] = 2
                    watch.update(state="watching", recovered_epoch=2, reason=None)
                    mining["monsters"].clear()
            if case == "silent_disappearance" and reads == 2:
                mining["monsters"].clear()
            if case == "lost_preflight" and reads >= 5:
                mining["isolated_node_routes"] = []
            if case == "takeover" and reads == 3:
                state["control_epoch"] = 1
                watch.update(enabled=False, state="disabled", reason="player_takeover", remaining_ms=0)
        return await native(tool, args)

    world.call = call
    loop = host(world, tmp_path / "mine.sqlite",
                replace(LIMITS, start_floor=81, finish_floor=82, max_actions=1, objective=objective))
    result = await loop.run(GOALS)
    records = loop.records()
    if case in {"proved", "combat"}:
        assert len(world.writes) == 1, result
        (_, tool, args), = world.writes
        assert tool == "mine_node"
        assert args.get("isolated_route") == (proof if case == "proved" else None)
        assert args["control_epoch"] == (0 if case == "proved" else 2)
        assert [row["status"] for row in records if row["operation_id"] == args["operation_id"]] == [
            "intent", "receipt", "observed",
        ]
        assert any(row["evidence"].get("verified_by") == "mine_survival" for row in records)
    else:
        assert not world.writes
        assert result["status"] == "paused"
        expected = {
            "lost_preflight": ("mine_descent_threat_route_unverified", 5),
            "takeover": ("mine_descent_local_clearance_unverified", 3),
        }
        assert (result["reason"], reads) == expected.get(case, ("mine_descent_local_clearance_timeout", 17))
