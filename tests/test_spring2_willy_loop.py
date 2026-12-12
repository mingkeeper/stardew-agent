"""Run Willy's isolated decision through the real durable loop and MCP stdio."""

import asyncio
import json
from contextlib import suppress
from uuid import uuid4

import pytest

from stardew_agent import season_willy
from stardew_agent.season_loop import SeasonLoop
from stardew_agent.season_willy import decide_willy_intro_with_wait

from test_mcp_server import anyio_backend, connect
from test_season_loop import GOALS
from test_spring2_willy import EVENT, ROD

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("restart_at", ["completed", "after_receipt", "before_receipt", "first_page_waiting"])
async def test_willy_loop_defers_entry_advances_pages_and_does_not_replay(tmp_path, restart_at, monkeypatch):
    monkeypatch.setattr(season_willy, "_PAGE_POLL_SECONDS", 0)
    town = {"map_id": "Town", "x": 54, "y": 109}
    landing = {"map_id": "Beach", "x": 38, "y": 0}
    dock = {"map_id": "Beach", "x": 42, "y": 36}
    exit_to_beach = {"target": {**town, "y": 110}, "destination": landing, "available": True}
    page = 0
    restarted = False
    calls = []
    submitted = []
    reward_poll = asyncio.Event()
    first_page_samples = 0
    wait_calls = []

    async def bridge(reader, writer):
        nonlocal page, first_page_samples
        try:
            request = json.loads(await reader.readline())
            command = request["op"]
            calls.append(command)
            position = town if page == 0 else dock if page == 3 else landing
            if command == "observe":
                first_page_samples += int(page == 1)
                if page == 3 and restart_at == "after_receipt" and not restarted:
                    reply = {"schema": 1, "ok": False, "error": "sample_timeout"}
                else:
                    active = page in (1, 2)
                    page_ready = active and (restart_at != "first_page_waiting" or page != 1 or first_page_samples >= 5)
                    dialogue = {"id": f"page:{page}", "kind": "dialogue"} if page_ready else None
                    reply = {
                        "schema": 1, "ok": True, "action_protocol": 1, "extra_actions": ["event_choose"],
                        "save_key": "willy-fixture", "session_id": "spring2", "control_epoch": 0,
                        "seq": len(calls), "game_date": {"year": 1, "season": "spring", "day": 2}, "game_time": 900,
                        "player": {**position, "farmer_id": "Fixture"},
                        "inventory_capacity": 12,
                        "inventory": [{"slot": 0, "item_id": ROD, "quantity": 1}] if page == 3 else [],
                        "exits": [exit_to_beach] if page == 0 else [],
                        "tiles": [{"map_id": position["map_id"], "x": x, "y": y, "in_bounds": True}
                                  for x, y in request.get("targets", [])],
                        "menu": "DialogueBox" if page_ready else None, "menu_state": dialogue,
                        "social": {"event_state": {
                            "event_id": EVENT if active else None, "active": active, "controllable": not active,
                            "page_id": dialogue["id"] if dialogue else None,
                            "options": [{"id": "continue", "available": True}] if page_ready else [],
                        }, "progression": {"willy_intro_mail_received": True, "willy_intro_seen": page == 3}},
                    }
            else:
                fields = {"schema": 1, "session_id": "spring2", "control_epoch": 0,
                          "operation_id": request["operation_id"]}
                if request["poll"]:
                    assert page == 3 and restart_at == "before_receipt" and not restarted
                    assert request == {**submitted[-1], "poll": True}
                    reward_poll.set()
                    reply = {**fields, "status": "running", "reason": "in_progress"}
                else:
                    submitted.append(request)
                    if command == "travel_to":
                        assert page == 0 and request["target"] == landing
                        page = 1
                        reply = {**fields, "status": "failed", "reason": "player_busy", "position": landing}
                    else:
                        assert command == "event_choose" and page in (1, 2)
                        assert request["action_args"] == {"page_id": f"page:{page}", "choice_id": "continue"}
                        page += 1
                        if page == 3 and restart_at == "before_receipt":
                            reply = {**fields, "status": "running", "reason": "in_progress"}
                        else:
                            reason = "event_finished" if page == 3 else "event_page_changed"
                            reply = {**fields, "status": "succeeded", "reason": reason}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def decide(state, plan, records, read):
        async def track_read(tool, args):
            wait_calls.append((tool, args))
            return await read(tool, args)

        return await decide_willy_intro_with_wait(state, track_read, goal_id="willy")

    path = tmp_path / "run.sqlite"
    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]),
               "STARDEW_MCP_CONTROL_OWNER": uuid4().hex}
        async with connect("--bridge", "agentcontrol", env=env) as first:
            loop = SeasonLoop(first.call_tool, path, run_id="willy", decide=decide, observe_interval=0)
            if restart_at == "before_receipt":
                pending = asyncio.create_task(loop.run(GOALS))
                try:
                    async with asyncio.timeout(8):
                        await reward_poll.wait()
                finally:
                    pending.cancel()
                    with suppress(asyncio.CancelledError):
                        await pending
                assert loop.records()[-1]["status"] == "intent"
            else:
                initial = await loop.run(GOALS)
                assert initial["status"] == ("paused" if restart_at == "after_receipt" else "completed")
                if restart_at == "after_receipt":
                    assert initial["reason"] == "sample_timeout"
                    assert loop.records()[-2]["status"] == "receipt"

        assert page == 3
        before_restart = len(calls)
        restarted = True
        async with connect("--bridge", "agentcontrol", env=env) as second:
            resumed = SeasonLoop(second.call_tool, path, run_id="willy", decide=decide, observe_interval=0)
            final = await resumed.run(GOALS)

    assert [request["op"] for request in submitted] == ["travel_to", "event_choose", "event_choose"]
    assert calls[before_restart:] and set(calls[before_restart:]) == {"observe"}
    assert wait_calls == ([("observe", {})] * 3 if restart_at == "first_page_waiting" else [])
    records = resumed.records()
    deferred, = [row for row in records if row["status"] == "deferred"]
    assert deferred["evidence"]["reason"] == "player_busy"
    assert deferred["evidence"]["after"]["social"]["event_state"]["event_id"] == EVENT
    if restart_at == "before_receipt":
        # The shared executor does not prove an unreceipted event_choose from inventory.
        assert (final["status"], final["reason"]) == ("paused", "effect_unverified")
        after = records[-1]["evidence"]["observed"]
    else:
        assert final == {"status": "completed", "game_date": "Spring 2, Year 1"}
        after = records[-1]["evidence"]["after"]
    assert after["social"]["event_state"]["controllable"]
    assert [(item["item_id"], item["quantity"]) for item in after["inventory"]["items"]] == [(ROD, 1)]
