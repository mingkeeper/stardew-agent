"""The same foreground command starts at a real elevator and hands off to the depth loop."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from stardew_agent.season import cli
from test_season_mine_descent import DescentWorld, stack


@pytest.mark.anyio
@pytest.mark.parametrize("fault", ["ok", "not_unlocked", "changed_save", "changed_visit", "wrong_receipt",
                                 "too_much_food", "no_owner", "takeover", "expired", "busy", "old_bridge",
                                 "occupied_lift", "peer_unknown", "coop"])
async def test_depth_entry_authorizes_only_the_requested_floor_and_original_player(tmp_path, fault):
    from stardew_agent.season.mine_depth import prepare_descent

    world = DescentWorld()
    state = world.state
    state["inventory"]["items"].append(stack("(O)424", 11 if fault == "too_much_food" else 10, slot=5))
    elevator = {"map_id": "Mine", "x": 17, "y": 3}
    floor = deepcopy(state)
    state["map_id"] = state["player"]["map_id"] = "Mine"
    state["mining"] = {"floor": 0, "visit_id": "lobby", "elevator_floors": [0, 5] if fault == "not_unlocked" else [0, 80],
                       "transitions": [{"kind": "elevator", "id": "lift", "target": elevator}]}
    state["mine_survival"] = {"enabled": fault == "busy", "state": "disabled"}
    if fault != "old_bridge":
        state["mine_survival"]["execution_supported"] = True
    if fault in {"occupied_lift", "peer_unknown", "coop"}:
        state["mine_survival"]["coop"] = {
            "occupied_floors": [80] if fault == "occupied_lift" else [5, 75, 92],
            "block": "mine_coop_peer_unknown" if fault == "peer_unknown" else None,
        }
    writes = []

    async def call(tool, args):
        if tool == "observe":
            state["seq"] += 1
            data = {"ok": True, "backend": "live", "observation": deepcopy(state), "capabilities": {"bridge_build": "test"}}
        else:
            writes.append((tool, args))
            data = {k: args[k] for k in ("operation_id", "session_id", "control_epoch")}
            data.update(backend="live", schema=1, status="succeeded")
            if tool == "mine_transition":
                assert args["destination_level"] == 80 and args["target"] == elevator
                state.update({k: floor[k] for k in ("map_id", "player", "mining")})
                data.update(reason="mine_arrived", target=elevator, before={"floor": 0, "visit_id": "lobby", "target_id": "lift"},
                            after={"floor": 80, "visit_id": state["mining"]["visit_id"]})
                if fault == "changed_save":
                    state["save_key"] += "-other"
                if fault == "changed_visit":
                    state["mining"]["visit_id"] = "replacement"
                if fault == "wrong_receipt":
                    data["operation_id"] = "unrelated"
                if fault == "takeover":
                    state["control_epoch"] += 1
            else:
                assert tool == "mine_survival" and args["mode"] == "enable"
                assert args["food_allowlist"] == [{"item_id": "(O)424", "reserve": 0}]
                assert args["food_stamina_threshold"] == 10
                state["mine_survival"] = {
                    "enabled": True, "state": "watching", "remaining_ms": 120_000, "min_health": 30, "reason": None,
                    "food": {"food_allowlist": args["food_allowlist"], "food_stamina_threshold": 10},
                    "shell_pickaxe": {**args["shell_pickaxe"], "enabled": True, "hits_used": 0, "strikes": [],
                                      "authorization_id": "e" * 32},
                }
                data.update(reason="mine_survival_enabled", after=deepcopy(state["mine_survival"]))
                if fault == "expired":
                    state["mine_survival"]["remaining_ms"] = 0
                if fault == "no_owner":
                    state["mine_survival"]["shell_pickaxe"]["authorization_id"] = "f" * 32
        return SimpleNamespace(isError=False, structuredContent=data)

    from stardew_agent.season_loop import SeasonPaused
    log = tmp_path / "entry.jsonl"
    if fault in {"ok", "coop"}:
        ready = await prepare_descent(call, log, 80, 2330)
        assert ready["mining"]["floor"] == 80 and ready["mine_survival"]["enabled"]
        assert [tool for tool, _ in writes] == ["mine_transition", "mine_survival"]
        with pytest.raises(FileExistsError):
            await prepare_descent(call, log, 80, 2330)
        assert len(writes) == 2
    elif fault in {"occupied_lift", "peer_unknown"}:
        why = "mine_coop_destination_occupied" if fault == "occupied_lift" else "mine_coop_peer_unknown"
        with pytest.raises(SeasonPaused, match=why):
            await prepare_descent(call, log, 80, 2330)
        assert not writes and not log.exists()
    else:
        with pytest.raises(SeasonPaused):
            await prepare_descent(call, log, 80, 2330)
        assert len(writes) == (0 if fault in {"not_unlocked", "too_much_food", "busy", "old_bridge"} else
                               2 if fault in {"expired", "no_owner"} else 1)
        assert log.exists() == bool(writes)


def test_mine_depth_cli_rejects_wrong_interval_before_starting_mcp(tmp_path):
    journal = tmp_path / "task.sqlite"
    assert cli.main(["mine-depth", "--journal", str(journal), "--start-floor", "105", "--finish-floor", "90"]) == 2
    assert not list(tmp_path.iterdir())


def test_read_only_preflight_can_repeat_without_replacing_the_owner(tmp_path, monkeypatch):
    from stardew_agent.season import mine_depth

    journal = tmp_path / "task.sqlite"
    identities = []

    async def preflight(server, *args):
        identities.append(server.env["STARDEW_MCP_CONTROL_OWNER"])
        return {"status": "paused", "reason": "mine_depth_entry_not_ready"}

    monkeypatch.setattr(mine_depth, "run_depth", preflight)
    for _ in range(2):
        assert cli.main(["mine-depth", "--journal", str(journal), "--start-floor", "80"]) == 3
    assert identities[0] == identities[1] and not journal.exists()
