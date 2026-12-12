"""Verify entry wait deadlines without real sleeps or transport cancellation."""

from types import SimpleNamespace

import pytest

from stardew_agent.season import spring13_host
from stardew_agent.season_loop import SeasonPaused


def frame(seq, minutes):
    hours, minute = divmod(minutes, 60)
    return {
        "seq": seq, "save_key": "save", "session_id": "session", "control_epoch": 1,
        "game_date": "Spring 13, Year 1", "game_time": hours * 100 + minute, "map_id": "Farm",
        "player": {"map_id": "Farm", "x": 64, "y": 15, "farmer_id": "farmer"},
        "social": {"event_state": {"active": False, "controllable": True}},
    }


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["frozen", "late_idle", "total", "late_total", "open"])
async def test_festival_wait_obeys_deadlines(monkeypatch, case):
    now = 0
    sent = []
    finished = []

    async def sleep(seconds):
        nonlocal now
        now += seconds

    async def read(tool, args):
        nonlocal now
        assert (tool, args) == ("observe", {})
        sent.append(now)
        minutes = 360
        if case in {"total", "late_total"}:
            minutes += min(int(now), 180)
        if case == "late_total" and now == 179:
            now = 181
            minutes = 540
        if case == "late_idle":
            now = 19
            minutes = 540
        if case == "open":
            minutes = 540
        finished.append(now)
        return {"ok": True, "observation": frame(len(sent) + 1, minutes)}

    monkeypatch.setattr(spring13_host, "asyncio", SimpleNamespace(
        get_running_loop=lambda: SimpleNamespace(time=lambda: now), sleep=sleep,
    ))
    waiting = spring13_host._wait_until_entry(frame(1, 360), read)
    if case == "open":
        assert await waiting == frame(2, 540)
        assert sent == finished == [1]
    else:
        with pytest.raises(SeasonPaused, match="festival_entry_not_open"):
            await waiting
        if case == "frozen":
            assert sent == finished == list(range(1, 18))
        elif case == "late_idle":
            assert sent == [1] and finished == [19]
        else:
            assert sent == list(range(1, 180))
            assert finished[-1] == (181 if case == "late_total" else 179)
