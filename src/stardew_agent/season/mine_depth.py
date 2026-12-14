"""A foreground, single-day depth run. Travel outside the mine belongs to the caller."""

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ..host_economy import _context, _mapping, _newer, _number, _rows
from ..mine_shell_pickaxe import ShellPickaxeLimits, shell_pickaxe_hits
from ..season_fishing import _clock_minutes
from ..season_loop import Data, SeasonPaused
from ..season_mine_descent import MineDescentLimits
from ..season_mine_session import MineSession, check_mine_occupancy
from ..season_mine_materials import _site
from ..season_mine_outing import _lobby_visit
from ..season_mine_supervisor import supervise_mine_descent
from .contracts import SeasonPlan

_CHEESE = [{"item_id": "(O)424", "reserve": 0}]
_SHELL = ShellPickaxeLimits(10, 1)


def depth_limits(start: int, finish: int, finish_by: int, renewals: int) -> MineDescentLimits:
    if (not 5 <= start < finish <= 120 or start % 5 or finish % 5
            or _clock_minutes(finish_by) is None or not 0 <= renewals <= 12):
        raise ValueError("起止层须为递增的电梯层，时刻为有效游戏时间，续租次数为 0 至 12")
    return MineDescentLimits(start, finish, finish_by, 512, 1024, 30, 1, objective="depth", shell_pickaxe=_SHELL)


def _ready(frame: Data, finish_by: int) -> None:
    check_mine_occupancy(frame)
    if _mapping(frame.get("mine_survival")).get("execution_supported") is not True:
        raise SeasonPaused("mine_execution_bridge_required")
    clock = _clock_minutes(frame.get("game_time"))
    items = _rows(_mapping(frame.get("inventory")).get("items"))
    event = _mapping(_mapping(frame.get("social")).get("event_state"))
    if (not all(_context(frame)[:-1]) or _number(frame.get("control_epoch")) is None
            or _number(frame.get("seq")) is None or clock is None or clock >= _clock_minutes(finish_by)
            or (_number(_mapping(frame.get("player")).get("health")) or 0) <= 30
            or _mapping(frame.get("mine_survival")).get("enabled") is not False
            or frame.get("menu") or frame.get("menu_state")
            or event.get("active") is not False or event.get("controllable") is not True):
        raise SeasonPaused("mine_depth_entry_not_ready")
    if not items or not any(row.get("item_id", "").endswith("Pickaxe") for row in items):
        raise SeasonPaused("mine_depth_pickaxe_required")
    cheese = [row for row in items if row.get("item_id") == "(O)424"]
    if (any(not _number(row.get("quantity")) or _number(row.get("quality")) != 0 for row in cheese)
            or sum(row["quantity"] for row in cheese) > 10):
        raise SeasonPaused("mine_depth_cheese_limit")


async def prepare_descent(call, log: Path, start: int, finish_by: int) -> Data:
    """Use the unlocked lift if needed. Never replay either entry operation on failure."""
    if log.exists():
        raise FileExistsError(log)

    async def observe():
        reply = await call("observe", {})
        result = _mapping(reply.structuredContent)
        if (reply.isError or result.get("ok") is not True or result.get("backend") != "live"
                or not _mapping(result.get("capabilities")).get("bridge_build")):
            raise SeasonPaused("live_source_unverified")
        return _mapping(result.get("observation"))

    async def action(frame, tool, expected, **options):
        args = dict(options, session_id=frame["session_id"], control_epoch=frame["control_epoch"],
                    operation_id=uuid4().hex)
        record({"tool": tool, "arguments": args, "before": frame})
        reply = await call(tool, args)
        receipt = _mapping(reply.structuredContent)
        record({"receipt": receipt})
        if (reply.isError or receipt.get("backend") != "live" or _number(receipt.get("schema")) != 1
                or (receipt.get("status"), receipt.get("reason")) != ("succeeded", expected)
                or any(receipt.get(k) != args[k] for k in ("operation_id", "session_id", "control_epoch"))):
            raise SeasonPaused("mine_depth_entry_unverified")
        return receipt

    frame = await observe()
    _ready(frame, finish_by)
    visit = _lobby_visit(frame)
    if visit:
        mine = frame["mining"]
        lifts = [row for row in _rows(mine.get("transitions")) or () if row.get("kind") == "elevator"]
        if len(lifts) != 1 or start not in mine.get("elevator_floors", []):
            raise SeasonPaused("mine_depth_floor_locked")
        check_mine_occupancy(frame, start)
        lift, = lifts
    elif _site(frame)[0] != start:
        raise SeasonPaused("mine_depth_wrong_floor")

    with log.open("x", encoding="utf-8") as stream:
        def record(data):
            stream.write(json.dumps(data, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

        if visit:
            receipt = await action(frame, "mine_transition", "mine_arrived", visit_id=visit,
                                   target=lift["target"], target_id=lift["id"], destination_level=start)
            before, arrived = (_mapping(receipt.get(k)) for k in ("before", "after"))
            await asyncio.sleep(0.35)
            landed = await observe()
            if (not _newer(frame, landed) or receipt.get("target") != lift["target"]
                    or (before.get("floor"), before.get("visit_id"), before.get("target_id")) != (0, visit, lift["id"])
                    or arrived.get("floor") != start or _site(landed) != (start, arrived.get("visit_id"))):
                raise SeasonPaused("mine_depth_elevator_unverified")
            frame = landed
            _ready(frame, finish_by)
        shell = {"max_hits": _SHELL.max_hits, "stamina_reserve": _SHELL.stamina_reserve}
        receipt = await action(frame, "mine_survival", "mine_survival_enabled", mode="enable", lease_seconds=120,
                               min_health=30, food_allowlist=_CHEESE, food_stamina_threshold=10, shell_pickaxe=shell)
        ready = await observe()
        check_mine_occupancy(ready)
        watch = _mapping(ready.get("mine_survival"))
        food = _mapping(watch.get("food"))
        if (not _newer(frame, ready) or _site(frame) != _site(ready) or watch.get("enabled") is not True
                or watch.get("min_health") != 30 or (_number(watch.get("remaining_ms")) or 0) < 26_000
                or food.get("food_allowlist") != _CHEESE or food.get("food_stamina_threshold") != 10
                or watch.get("shell_pickaxe") != _mapping(receipt.get("after")).get("shell_pickaxe")
                or shell_pickaxe_hits(ready, shell)):
            raise SeasonPaused("mine_depth_authorization_unverified")
        record({"ready": ready})
        return ready


async def run_depth(server: StdioServerParameters, journal: Path, run_id: str, limits: MineDescentLimits,
                    renewals: int) -> Data:
    source = f"矿井冲层 {limits.start_floor}→{limits.finish_floor}，仅限当日，领取沿途奖励，最多续租 {renewals} 次。"
    plan = SeasonPlan(source_text=source, goals=[], start_date=None, end_date=None, constraints=[], unrecognized=[source])
    if not journal.exists():
        async with stdio_client(server) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                try:
                    frame = await prepare_descent(client.call_tool, journal.with_name(journal.name + ".entry.jsonl"),
                                                  limits.start_floor, limits.finish_by)
                    session = MineSession(client.call_tool, journal, run_id=run_id, mode="live")
                    session.start(frame, plan, limits, renewals)
                except FileExistsError:
                    return {"status": "paused", "reason": "mine_depth_entry_pending"}
                except SeasonPaused as error:
                    return {"status": "paused", "reason": str(error)}
    return await supervise_mine_descent(server, journal, plan, limits, run_id=run_id, observe_interval=0.25)
