"""Walk one observed tile toward a distant wave on a floor with no rock or ladder."""
from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_mine_descent import _retained_clearance_marker
from stardew_agent.season_mine_descent_evidence import settled_engagement_interruption
from test_season_mine_descent import GOALS, LIMITS, TOOLS, DescentWorld, host, terrain, tile


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["clear", "arrived", "takeover", "wrong_step", "wrong_visit", "blocked",
                                  "unknown", "moving", "budget", "disabled", "no_tool"])
async def test_entry_step_yields_to_local_combat_then_uses_new_ladder(tmp_path, case):
    world = DescentWorld()
    world.reenter(82)
    state, native = world.state, world.call
    mine, watch = state["mining"], state["mine_survival"]
    watch.update(enabled=True, min_health=35, recovered_epoch=None, interrupted_operation_id=None,
                 clearance_supported=case != "disabled", reason=None)
    state["tiles"] = [terrain(82, x, 0, ".") for x in range(10)]
    if case in {"blocked", "unknown"}:
        state["tiles"][1]["route_passable"] = False if case == "blocked" else None
    mine["nodes"] = []
    mine["monsters"] = [{"id": "distant", "health": 205, "target": tile(82, 8, 0)}]
    count = 0
    active = False

    async def call(tool, args):
        nonlocal count, active
        if tool == "observe":
            if active:
                active = False
            elif watch["state"] == "defending":
                watch.update(state="watching", recovered_epoch=2, reason=None)
                state["control_epoch"] = 2
                mine["monsters"] = []
                world.ladder()
        if tool != "move_to":
            return await native(tool, args)
        count += 1
        assert count <= 2
        assert args["target"] == tile(82, count, 0)
        world.writes.append((82, tool, deepcopy(args)))
        state["player"].update(args["target"])
        receipt = {**{k: args[k] for k in ("operation_id", "control_epoch", "session_id", "target")},
                   "status": "succeeded", "reason": "arrived", "position": args["target"]}
        if count == 1:
            if case == "moving":
                mine["monsters"][0]["target"] = tile(82, 0, 7)
            return receipt
        if case == "arrived":
            mine["monsters"] = []
            world.ladder()
            return receipt
        active = True
        state["control_epoch"] = 1
        watch.update(state="defending", reason="approaching_threat", interrupted_operation_id=args["operation_id"])
        if case == "takeover":
            watch.update(enabled=False, state="disabled")
        if case == "wrong_visit":
            mine["visit_id"] = "new"
        if case == "wrong_step":
            receipt["position"] = tile(82, 8, 0)
        return {**receipt, "status": "unknown", "reason": "mine_survival_interrupted"}

    world.call = call
    path = tmp_path / "sweep.sqlite"
    tools = TOOLS if case == "no_tool" else TOOLS | {"move_to"}
    limits = replace(LIMITS, start_floor=82, finish_floor=83, max_actions=1 if case == "budget" else 10)
    loop = host(world, path, limits, tools=tools)
    result = await loop.run(GOALS)
    if case in {"clear", "arrived"}:
        assert result["status"] == "completed", result
        assert [tool for _, tool, _ in world.writes] == ["move_to", "move_to", "mine_transition"]
        assert (await host(world, path, limits, tools=tools).run(GOALS))["status"] == "completed"
        assert len(world.writes) == 3
        if case == "clear":
            rows = loop.records()
            idx = next(i for i, r in enumerate(rows) if r["status"] == "intent" and r["evidence"]["tool"] == "mine_transition")
            calm = rows[idx - 1]["evidence"]["after"]
            original = world.writes[1][2]["operation_id"]
            assert settled_engagement_interruption(calm, rows[:idx]) == original
            assert _retained_clearance_marker(state, rows, {"limits": limits.document()}) == original
            assert settled_engagement_interruption(calm, rows[:idx-1]) is None
            bad = deepcopy(calm)
            bad["control_epoch"] += 1
            assert settled_engagement_interruption(bad, rows[:idx]) is None
    else:
        assert result["status"] == "paused", result
        assert count == (2 if case in {"takeover", "wrong_step", "wrong_visit"} else 1 if case in {"moving", "budget"} else 0)
