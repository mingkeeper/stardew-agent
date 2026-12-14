"""A native discovery during descent must never need a generic menu click."""

import pytest

from test_season_mine_descent import DescentWorld, GOALS, host


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["during_planning", "during_preflight", "takeover", "unbound", "changed_visit", "stuck"])
async def test_artifact_hold_uses_only_reads_until_the_original_world_returns(tmp_path, case, monkeypatch):
    world = DescentWorld()
    native, state = world.call, world.state
    reads = 0
    first = 2 if case == "during_preflight" else 1

    async def instant(_):
        pass

    monkeypatch.setattr("asyncio.sleep", instant)

    async def call(tool, args):
        nonlocal reads
        if tool == "observe":
            reads += 1
            if reads == first:
                state["social"]["event_state"]["controllable"] = False
                if case != "unbound":
                    state["mine_survival"]["artifact_prompt"] = True
            if reads == first + 1:
                if case == "takeover":
                    state["control_epoch"] += 1
                    state["mine_survival"].update(enabled=False, reason="player_takeover")
                if case == "changed_visit":
                    state["mining"]["visit_id"] = "replacement"
            if reads == first + 3 and case not in {"stuck", "unbound"}:
                state["mine_survival"].pop("artifact_prompt", None)
                state["social"]["event_state"]["controllable"] = True
        else:
            assert case.startswith("during_") and reads >= first + 3
        return await native(tool, args)

    world.call = call
    result = await host(world, tmp_path / "mining.sqlite").run(GOALS)
    if case.startswith("during_"):
        assert result["status"] == "completed" and state["mining"]["floor"] == 85
    else:
        assert result["status"] == "paused" and not world.writes
        if case == "stuck":
            assert 2 <= reads <= 40
