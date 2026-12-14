"""Small MCP host for one bounded farm shift. No game, save or host-side mod is required for offline tests."""

import argparse
import asyncio
import json
import os
import secrets
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import stdio_client

from .farm_policy import Action, FarmPlan, Schedule, amounts, key


def new_shift(plan: FarmPlan):
    return {"run_id": secrets.token_hex(12), "plan": plan.model_dump(), "identity": None, "seq": -1, "steps": 0,
            "spent": {}, "earned": {}, "rooms": {}, "failures": {}, "completed": {}, "pending": None, "drops": []}


def _verified(action: Action, receipt: dict, world: dict, delta: Counter) -> bool:
    task, work = action.task, action.work
    after, before = receipt.get("after") or {}, receipt.get("before") or {}
    if task == "travel_to":
        return world["position"] == action.target
    if task in {"depot_deposit", "depot_withdraw", "output_collect"}:
        quantity = after.get("quantity", 0)
        return (0 < quantity <= work["quantity"] and before.get("source", -1) - after.get("source", -1) == quantity
                and after.get("destination", -1) - before.get("destination", -1) == quantity
                and delta[key(work)] == (-quantity if task == "depot_deposit" else quantity))
    if task == "depot_expand":
        return any(box["target"] == action.target and box["chest_id"] == after.get("chest_id")
                   and box["category"] == after.get("category") for box in world["depot"]["chests"])
    if task in {"farm_water", "farm_till", "farm_fertilize", "farm_plant", "farm_harvest", "farm_clear"}:
        row = next((r for r in world["fields"] if r["target"] == action.target), None)
        if row is None:
            return False
        if task == "farm_plant":
            return (row["crop"] and str(row["seed_id"]).removeprefix("(O)") == work["seed_id"].removeprefix("(O)")
                    and before.get("seeds", -1) - after.get("seeds", -1) == 1)
        if task == "farm_fertilize":
            return (str(row["fertilizer"]).removeprefix("(O)") == work["item_id"].removeprefix("(O)")
                    and delta[key(work)] == -1)
        if task == "farm_harvest":
            return not row["mature"] and (after.get("quantity", 0) > before.get("quantity", 0) or after.get("new_debris", 0) > 0)
        return {"farm_till": row["tilled"], "farm_water": row["wet"], "farm_clear": row["obstacle"] is None}[task]
    if task == "machine_load":
        return (after.get("consumed") == work["quantity"] and after.get("state") in {"processing", "ready"}
                and delta[key(work)] == -work["quantity"])
    if task in {"machine_collect", "animal_collect", "ground_collect", "pond_collect"}:
        return (after.get("gained", 0) > 0 and bool(after.get("item_id"))
                and sum(n for k, n in delta.items() if k.startswith(after["item_id"] + ":")) == after["gained"])
    if task == "farm_ship":
        return (after.get("quantity") == work["quantity"] and after.get("shipped") == work["expected_shipped"] + work["quantity"]
                and delta[key(work)] == -work["quantity"])
    if task == "mill_load":
        return after.get("consumed") == after.get("added") == work["quantity"] and delta[key(work)] == -work["quantity"]
    if task == "hay_take":
        return (0 < after.get("gained", 0) <= work["quantity"]
                and after["gained"] == after.get("spent") == delta["(O)178:0"])
    if task == "animal_feed":
        return after.get("stocked") is True and delta[key(work)] == -1
    if task == "slime_collect":
        return after.get("removed") and after.get("new_debris", 0) > 0
    if task == "farm_fill":
        return world["water"] > 0
    marker = {"animal_pet": "petted", "animal_door": "door_open", "slime_water": "watered"}[task]
    return after.get(marker) is True


def _record(progress: dict, action: Action, after: dict, inventory: list[dict]):
    spent = Counter(progress["spent"])
    task = action.task
    if task == "depot_expand":
        if after.get("craft"):
            spent["crafted"] += 1
        elif spent["retained"]:
            spent["retained"] -= 1
        else:
            spent["placed"] += 1
    elif action.budget:
        if task == "hay_take":
            spent[action.budget] += after["gained"]
        elif action.budget == "organize":
            spent[action.budget] += after["quantity"]
        else:
            spent[action.budget] += action.work.get("quantity", 1)
    product = None
    if task in {"farm_harvest", "machine_collect", "animal_collect", "ground_collect", "pond_collect"}:
        product = after.get("item_id")
    elif task == "output_collect" or action.budget == "organize":
        product = action.work["item_id"]
    elif task == "slime_collect":
        product = "(O)766"
    earned = Counter()
    available = max(0, sum(item["quantity"] for item in inventory if item["item_id"] == product)
                    - sum(n for k, n in progress["pending"]["counts"].items() if k.startswith(f"{product}:")))
    for item in inventory:
        token = item["stack_id"]
        change = item["quantity"] - progress["pending"]["stacks"].get(token, 0)
        gain = min(available, max(0, change)) if item["item_id"] == product else 0
        available -= gain
        earned[token] = progress["earned"].get(token, 0) + min(change, 0) + gain
    progress["spent"] = dict(+spent)
    progress["earned"] = dict(+earned)
    progress["completed"][task] = progress["completed"].get(task, 0) + 1


class FarmShift:
    def __init__(self, plan: FarmPlan, call, progress=None, save=None):
        self.plan = plan
        self.call = call
        self.progress = progress if progress is not None else new_shift(plan)
        self.save = save or (lambda _: None)
        self.crops = {}

    def result(self, status, reason, remaining=()):
        p = self.progress
        self.save(p)
        return {"status": status, "reason": reason, "steps": p["steps"], "completed": p["completed"],
                "spent": p["spent"], "remaining": sorted(remaining), "failures": p["failures"],
                "pending": (p["pending"] or {}).get("operation_id"), "last": p.get("last"), "dropped": p["drops"]}

    async def read(self):
        for _ in range(3):
            try:
                frame = await self.call("farm_details", {"section": "operations"})
            except (TimeoutError, OSError):
                continue
            if frame.get("ok") is True and (frame.get("seq", -1) > self.progress["seq"]
                    or frame.get("session_id") != (self.progress["identity"] or {}).get("session_id")):
                return frame
            if frame.get("reason") in {"layout_mismatch", "farm_host_unavailable", "save_not_loaded",
                                       "invalid_request", "unsupported_op", "protocol_mismatch"}:
                return frame
        return {"ok": False, "reason": "observation_unavailable"}

    def submit(self, schedule, action):
        p = self.progress
        p["steps"] += 1
        operation = f"farm-{p['run_id']}-{p['steps']}"
        visit = schedule.departure() if action.task == "travel_to" and action.target["map_id"] == "Farm" else None
        p["pending"] = {"operation_id": operation, "action": asdict(action), "counts": dict(schedule.counts),
                        "stacks": {item["stack_id"]: item["quantity"] for item in schedule.bag}, "visit": visit}
        # Persist BEFORE the only write. Restart always polls, including a crash immediately before dispatch.
        self.save(p)

    async def dispatch(self, resume):
        pending = self.progress["pending"]
        action = Action(**pending["action"])
        args = {**self.progress["identity"], "target": action.target, "operation_id": pending["operation_id"]}
        if action.task == "travel_to":
            args.pop("day")
            return await self.call("travel_to", {**args, "receipt_only": resume})
        return await self.call("farm_work", {**args, "work": action.work, "receipt_only": resume})

    def settle(self, frame):
        p = self.progress
        pending = p["pending"]
        action = Action(**pending["action"])
        receipt = pending["receipt"]
        status, reason = receipt.get("status"), receipt.get("reason")
        after = receipt.get("after") or {}
        if (receipt.get("operation_id") != pending["operation_id"] or receipt.get("target") != action.target
                or any(receipt.get(k) != p["identity"][k] for k in ("session_id", "control_epoch"))):
            return self.result("unknown", "receipt_mismatch")
        if status == "succeeded":
            delta = amounts(frame["data"]["inventory"])
            delta.subtract(pending["counts"])
            if not _verified(action, receipt, frame["data"], delta):
                return self.result("unknown", "postcondition_unverified")
            if action.task in {"farm_harvest", "slime_collect"} and after.get("new_debris", 0):
                product = "(O)766" if action.task == "slime_collect" else after["item_id"]
                if sum(n for k, n in delta.items() if k.startswith(product + ":")) <= 0:
                    p["drops"].append({"target": action.target, "item_id": product, "operation_id": pending["operation_id"]})
            _record(p, action, after, frame["data"]["inventory"])
            if pending["visit"]:
                room = pending["visit"]
                p["rooms"][room["id"]] = room
            p["failures"] = {token: f for token, f in p["failures"].items() if f["objective"] != action.objective}
        elif status == "partial" and action.task == "farm_clear" and reason == "obstacle_remains":
            self.failed(action, reason, 18)
        elif status == "failed":
            if reason in {"control_busy", "stale_control", "stale_session", "stale_day", "player_busy",
                          "receipt_limit", "layout_mismatch", "farm_host_unavailable", "operation_conflict"}:
                p["pending"] = None
                return self.result("paused", reason)
            if action.task == "depot_expand" and after.get("craft"):
                # The craft succeeded, but the tile changed. Keep this product and don't craft again.
                spent = Counter(p["spent"])
                spent.update({"crafted": 1, "retained": 1})
                p["spent"] = dict(spent)
                p["retained_slot"] = after["retained_slot"]
            self.failed(action, reason, 2 if reason in {"slot_changed", "container_locked", "farm_target_busy",
                        "animal_moved", "output_changed", "farm_target_changed", "capacity_changed", "existing_capacity"} else 1)
        else:
            return self.result("unknown", reason or "effect_unverified")
        p["last"] = {"operation_id": pending["operation_id"], "task": action.task, "target": action.target,
                     "status": status, "reason": reason, "before": receipt.get("before"), "after": after, "seq": frame["seq"]}
        p["pending"] = None
        self.save(p)
        return None

    def failed(self, action, reason, limit):
        failures = self.progress["failures"]
        n = failures.get(action.token, {}).get("count", 0) + 1
        failures[action.token] = {"objective": action.objective, "reason": reason, "count": n, "exhausted": n >= limit}

    async def run(self, *, preview=False):
        p = self.progress
        if p["plan"] != self.plan.model_dump():
            return self.result("paused", "plan_changed")
        start = p["steps"]
        while True:
            frame = await self.read()
            if frame.get("ok") is not True:
                return self.result("paused", frame["reason"])
            identity = {k: frame[k] for k in ("session_id", "control_epoch", "day")}
            if p["identity"] is None:
                p["identity"] = identity
            for field, reason in (("session_id", "stale_session"), ("control_epoch", "stale_control"), ("day", "stale_day")):
                if p["identity"][field] != identity[field]:
                    return self.result("paused", reason)
            p["seq"] = frame["seq"]
            world = frame["data"]
            if p["pending"]:
                pending = p["pending"]
                if "receipt" not in pending:
                    if preview:
                        return self.result("paused", "pending_receipt")
                    try:
                        receipt = await self.dispatch(True)
                    except (TimeoutError, OSError):
                        return self.result("unknown", "transport_error")
                    if receipt.get("status") not in {"succeeded", "failed", "partial"}:
                        return self.result("unknown", receipt.get("reason", "effect_unverified"))
                    pending["receipt"] = receipt
                    self.save(p)
                    continue
                # Scythe and slime-ball products first enter the world. Give native magnetism a bounded
                # chance to deliver them, then distinguish a confirmed drop from an inventory gain.
                receipt = pending["receipt"]
                if (pending["action"]["work"]["task"] in {"farm_harvest", "slime_collect"}
                        and (receipt.get("after") or {}).get("new_debris", 0) and pending.get("drop_reads", 0) < 2):
                    pending["drop_reads"] = pending.get("drop_reads", 0) + 1
                    await asyncio.sleep(0.25)
                    continue
                if result := self.settle(frame):
                    return result
            if world["busy"] or world["time"] >= self.plan.stop_at or world["energy"] <= self.plan.min_energy:
                return self.result("paused", "player_busy" if world["busy"] else "shift_limit")
            if frame["map_id"] == "Farm":
                unknown = self.plan.plots.keys() - {"*", "greenhouse"} - {row["plot"] for row in world["fields"]}
                if unknown:
                    return self.result("paused", "unknown_plot", unknown)
            for order in self.plan.plots.values():
                if order.seed_id not in self.crops:
                    info = await self.call("crop_info", {"seed_id": order.seed_id})
                    if info.get("ok") is not True:
                        return self.result("paused", "unknown_seed")
                    self.crops[order.seed_id] = info
            schedule = Schedule(self.plan, frame, p, self.crops)
            action = next((a for a in schedule.candidates() if not p["failures"].get(a.token, {}).get("exhausted")), None)
            if preview:
                return {"status": "preview", "identity": identity, "map_id": frame["map_id"],
                        "next": asdict(action) if action else None, "remaining": sorted(schedule.missing)}
            if action is None:
                if any(reason.startswith("container_locked/") for reason in schedule.missing) and p.get("lock_reads", 0) < 2:
                    p["lock_reads"] = p.get("lock_reads", 0) + 1
                    await asyncio.sleep(0.2)
                    continue
                unresolved = schedule.missing or p["failures"] or p["drops"]
                return self.result("partial" if unresolved else "succeeded", "remaining" if unresolved else "completed", schedule.missing)
            if p["steps"] - start >= self.plan.max_actions:
                return self.result("paused", "action_limit", [action.token])
            self.submit(schedule, action)
            try:
                receipt = await self.dispatch(False)
            except (TimeoutError, OSError):
                return self.result("unknown", "transport_error")
            if receipt.get("status") not in {"succeeded", "failed", "partial"}:
                return self.result("unknown", receipt.get("reason", "effect_unverified"))
            p["pending"]["receipt"] = receipt
            self.save(p)


async def run_cli(plan: FarmPlan, journal: Path | None):
    from .season.cli import _control_owner, _mcp_parameters

    fresh = not journal or not journal.exists()
    progress = new_shift(plan) if fresh else json.loads(journal.read_text(encoding="utf-8"))
    owner = None
    if journal:
        journal.parent.mkdir(parents=True, exist_ok=True)
        owner = _control_owner(journal, progress["run_id"], fresh=fresh)
        if owner is None:
            raise ValueError("无法核对作业日志的控制者")

    last_recorded = (progress.get("last") or {}).get("operation_id")

    def save(state):
        nonlocal last_recorded
        if journal:
            temp = journal.with_suffix(journal.suffix + ".tmp")
            with temp.open("w", encoding="utf-8") as file:
                json.dump(state, file, ensure_ascii=False)
                file.flush()
                os.fsync(file.fileno())
            temp.replace(journal)
            if (event := state.get("last")) and event["operation_id"] != last_recorded:
                with journal.with_name(journal.name + ".jsonl").open("a", encoding="utf-8") as log:
                    log.write(json.dumps({**state["identity"], **event}, ensure_ascii=False) + "\n")
                last_recorded = event["operation_id"]

    save(progress)
    async with stdio_client(_mcp_parameters("live", owner)) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            await client.initialize()

            async def call(name, arguments):
                response = await client.call_tool(name, arguments)
                return response.structuredContent or {"ok": False, "reason": "missing_mcp_result"}

            return await FarmShift(plan, call, progress, save).run(preview=journal is None)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="stardew-farm", description="按标准农场分区预览或执行一次有界农务")
    parser.add_argument("plan", type=Path)
    parser.add_argument("--execute", type=Path, metavar="JOURNAL", help="明确执行并记录进度，沿用同一日志时先核对未结回执")
    args = parser.parse_args(argv)
    plan = FarmPlan.model_validate_json(args.plan.read_bytes())
    result = asyncio.run(run_cli(plan, args.execute))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] in {"preview", "succeeded"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
