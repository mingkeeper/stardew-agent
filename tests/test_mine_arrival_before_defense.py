"""Settle a native ladder arrival independently of idle combat on its new visit."""

from copy import deepcopy
from dataclasses import replace

import pytest

from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, terrain, tile


@pytest.mark.anyio
@pytest.mark.parametrize("case", [
    "consecutive", "wrong_native_visit", "wrong_source", "wrong_target", "wrong_level", "wrong_session",
    "takeover_on_arrival", "takeover_in_combat", "missing_marker", "skipped_waves", "missing_receipt",
])
async def test_bound_arrival_is_counted_once_before_destination_combat(tmp_path, case):
    world = DescentWorld()
    state = world.state
    state["mining"].update(nodes=[], rewards=[])
    state["pickups"] = []
    watch = state["mine_survival"]
    watch.update(clearance_supported=True, min_health=35, interrupted_operation_id=None,
                 recovered_epoch=None, reason=None)
    native_call = world.call
    stage = -1
    arrival = None

    async def call(tool, args):
        nonlocal stage, arrival
        if tool == "observe" and stage >= 0:
            if stage == 1:
                if case == "takeover_in_combat":
                    state["control_epoch"] = 2
                    watch.update(enabled=False, state="disabled", reason="player_takeover", remaining_ms=0)
                else:
                    state["control_epoch"] = 5 if case == "skipped_waves" else 3
                    watch.update(recovered_epoch=None if case == "missing_marker" else state["control_epoch"] - 1,
                                 remaining_ms=58_000)
                    state["mining"]["monsters"][0]["health"] = 110
            elif stage == 2:
                state["control_epoch"] = 5
                watch.update(recovered_epoch=4, remaining_ms=57_000)
                state["mining"]["monsters"][0]["health"] = 50
            elif stage == 3:
                state["control_epoch"] = 6
                watch.update(state="watching", recovered_epoch=6, remaining_ms=56_000, reason=None)
                state["mining"]["monsters"] = []
            stage += 1
        pending_arrival = tool == "mine_transition" and arrival is None
        receipt = await native_call(tool, args)
        if pending_arrival:
            arrival = args["operation_id"]
            receipt["before"]["position"] = tile(80, 0, 0)
            receipt["after"].update(position=tile(81, 0, 0), target_id=args["target_id"])
            if case == "wrong_native_visit":
                receipt["after"]["visit_id"] = "foreign-visit"
            elif case == "wrong_source":
                receipt["before"]["visit_id"] = "foreign-origin"
            elif case == "wrong_target":
                receipt["after"]["target_id"] = "foreign-ladder"
            elif case == "wrong_level":
                receipt["after"]["floor"] = 82
            elif case == "wrong_session":
                state["session_id"] = "replacement-session"
            state["player"].update(tile(81, 1, 0))
            state["control_epoch"] = 1
            watch.update(state="defending", reason="approaching_threat", remaining_ms=59_000)
            if case == "takeover_on_arrival":
                watch.update(enabled=False, state="disabled", reason="player_takeover", remaining_ms=0)
            state["mining"]["transitions"] = []
            state["mining"]["monsters"] = [{"id": "monster", "health": 160, "target": tile(81, 5, 0)}]
            world.node("gold", "(O)764", 1, 3)
            state["tiles"].append(terrain(81, 1, 1, "n"))
            stage = 0
            if case == "missing_receipt":
                raise ConnectionError("arrival receipt never reached the host")
        return receipt

    world.call = call
    limits = replace(LIMITS, finish_floor=81)
    loop = host(world, tmp_path / "mine.sqlite", limits)
    result = await loop.run(GOALS)
    records = loop.records()
    original = [row for row in records if row["operation_id"] == arrival]
    resolved = [row["evidence"] for row in original if row["status"] == "observed"]
    assert [row["status"] for row in original].count("intent") == 1
    assert not any(row["status"] == "deferred" for row in original)
    assert len(resolved) == int(case in {"consecutive", "takeover_in_combat", "missing_marker", "skipped_waves"})
    if case == "consecutive":
        assert result["status"] == "completed"
        assert [tool for _, tool, _ in world.writes] == ["mine_transition", "mine_node"]
        assert world.writes[-1][2]["control_epoch"] == 6 and world.writes[-1][2]["operation_id"] != arrival
        assert resolved[0]["verified_by"] == "mine_arrival_before_defense"
        assert resolved[0]["after"]["player"]["x"] == 1
        waves = [row["evidence"]["observed"]["control_epoch"] for row in records
                 if row["evidence"].get("reason") == "mine_descent_combat_wave_sample"]
        assert waves == [3, 5]
        assert (await loop.run(GOALS))["status"] == "completed" and len(world.writes) == 2
    else:
        assert result["status"] == "paused" and [tool for _, tool, _ in world.writes] == ["mine_transition"]
        if case in {"takeover_in_combat", "missing_marker", "skipped_waves"}:
            assert result["reason"] == "mine_descent_local_clearance_unverified"
            assert result["operation_id"] is None
        else:
            assert result["operation_id"] == arrival
