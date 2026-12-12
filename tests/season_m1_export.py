"""Project SeasonLoop.records() and independent capture into the M1 acceptance format."""

import argparse
import json
from pathlib import Path

from season_m1_acceptance import PHASES, WOOD_MISSED, WOOD_PICKUP, parsnip, ref, require, snapshot_key, text, tiles, validate_record
from stardew_agent.season.contracts import SeasonPlan


TOOLS = {
    "claim": {"interact"}, "crop": {"farm_water"}, "wood": {"farm_clear", "move_to"},
    "craft": {"farm_craft"}, "place": {"chest_place"}, "deposit": {"chest_transfer"},
    "withdraw": {"chest_transfer"}, "sleep": {"farm_sleep"}, "resume": {"farm_water"},
}
CAPTURE_FACTS = {"start": "fresh_standard_save", "claim_retry": "host_restarted", "wood": "origin",
                 "resume": "trigger"}


def export_record(journal, capture):
    """Return a validated export without altering the plan, journal or observations."""
    require(isinstance(journal, list) and journal and journal[0]["status"] == "started",
            "缺少 SeasonLoop started 记录")
    started = journal[0]
    plan = SeasonPlan.model_validate(started["evidence"]["goals"])
    initial = started["evidence"]["after"]
    scope = tuple(started[key] for key in ("mode", "run_id", "save_id", "farmer_id"))
    mode, run_id, save_id, farmer_id = scope
    identity = (save_id, farmer_id, initial["session_id"])
    require(capture.get("run_id") == run_id, "独立采证的运行 ID 与宿主日志不一致")
    for key in ("ingress", "interventions", "checkpoints"):
        require(isinstance(capture.get(key), list), f"缺少独立采证 {key}")

    rows = {}
    intents = {}
    frames = {}

    def check_frame(frame):
        seq = snapshot_key(frame, identity, frame["game_date"])
        require(frames.setdefault(seq, frame) == frame, "同一采样编号包含不同的原始快照")

    for row in journal:
        evidence = row["evidence"]
        source = evidence.get("ref")
        require(text(source) and source not in rows, "宿主日志来源缺失或重复")
        require(tuple(row[key] for key in ("mode", "run_id", "save_id", "farmer_id")) == scope,
                "宿主日志包含不同运行、存档或农夫")
        for key in ("before", "after", "observed"):
            frame = evidence.get(key)
            if frame is not None:
                check_frame(frame)
        rows[source] = row
        if row["status"] == "intent":
            op = row["operation_id"]
            args = evidence["arguments"]
            require(text(op) and op not in intents and args["operation_id"] == op
                    and args["session_id"] == identity[2], "宿主操作编号或会话缺失、重复或冲突")
            intents[op] = row

    checkpoints = capture["checkpoints"]
    missing = [phase for phase in PHASES if not any(point.get("phase") == phase for point in checkpoints)]
    require(not missing, f"缺少独立检查点 {', '.join(missing)}")
    claims = [point for point in checkpoints if point["phase"] == "claim"]
    require(len(claims) == 1 and claims[0].get("result") in rows, "领取礼盒需要唯一且可定位的宿主结果")
    claim = rows[claims[0]["result"]]
    require(claim["operation_id"] in intents, "缺少原领取操作意图")

    def read_frame(pointer):
        if "capture_ref" in pointer:
            source = pointer["capture_ref"]
            require(text(source) and source in capture.get("observations", {}), f"缺少外部原始快照 {source}")
            frame = capture["observations"][source]
        else:
            row_ref, field = pointer["journal_ref"], pointer["field"]
            require(row_ref in rows and field in ("before", "after"), f"无法定位日志快照 {row_ref} {field}")
            source = f"{row_ref}/{field}"
            frame = rows[row_ref]["evidence"].get(field)
        require(isinstance(frame, dict) and frame, f"缺少原始快照 {source}")
        check_frame(frame)
        return frame, source

    records = []
    for point in checkpoints:
        phase = point["phase"]
        result = rows.get(point.get("result"))
        require(result is not None and text(point.get("ref")), f"{phase} 缺少宿主日志或独立采证来源")
        op, goal = result["operation_id"], result["goal_id"]
        details = result["evidence"]
        before_ref = None
        additions = {}
        fact = CAPTURE_FACTS.get(phase)
        natural = phase == "wood" and result["status"] == WOOD_PICKUP
        move_intent = intents.get(op) or {}
        metadata = move_intent.get("metadata") or {}
        native_move = (phase == "wood" and details.get("tool") == "move_to"
                       and ("native_wood_drop" in metadata or "wood_drop_id" in metadata))
        if fact is not None and not (natural or native_move):
            require(fact in point, f"{phase} 缺少独立采证 {fact}")
            additions[fact] = point[fact]
        if natural or native_move:
            source_intent, pickup = _wood_source(journal, intents, result, details)
            require(point.get("origin", pickup["origin"]) == pickup["origin"],
                    "木材入包来源与独立采证冲突")
            if natural:
                require(op is None and goal in (None, source_intent["goal_id"]), "自然入包观测的操作编号或目标无效")
                goal = source_intent["goal_id"]
                before_ref = {"journal_ref": details["ref"], "field": "before"}
                if "incidental_move_operation_id" in details:
                    additions["incidental_move"] = _incidental_move(journal, intents, details)
                else:
                    require(not any(
                        other["evidence"]["tool"] == "move_to"
                        and other["evidence"]["before"] == details["before"]
                        and any((other.get("metadata") or {}).get(key) for key in ("wood_drop_id", "native_wood_drop"))
                        for other in intents.values()
                    ), "移动窗口的附带实收缺少与未拾移动配对")
            else:
                move = move_intent["evidence"]
                selected_drop = metadata.get("wood_drop_id") or metadata.get("native_wood_drop")
                require(result["status"] in ("observed", "verified") and move["tool"] == "move_to"
                        and move_intent["goal_id"] == goal and text(selected_drop)
                        and details.get("drop_id") == selected_drop,
                        "拾木移动结果与原意图的选中 GUID 不一致")
                before_ref = {"journal_ref": move["ref"], "field": "before"}
                additions.update(tool="move_to", intent_ref=move["ref"])
            additions.update(pickup)
        elif phase == "start":
            require(result is started, "开局检查点必须引用 started")
            goal = claim["goal_id"]
        elif phase == "claim_retry":
            require(result["status"] == "resumed" and op in (None, claim["operation_id"]),
                    "领取复核需要关联原操作的 resumed 记录")
            op, goal = claim["operation_id"], claim["goal_id"]
            additions["target"] = intents[op]["evidence"]["arguments"]["target"]
            additions["intent_ref"] = intents[op]["evidence"]["ref"]
            before_ref = {"journal_ref": details["ref"], "field": "before"}
        else:
            require(phase in TOOLS and result["status"] in ("observed", "verified") and op in intents,
                    f"{phase} 缺少配对的宿主意图和观测结果")
            intent = intents[op]
            args = intent["evidence"]["arguments"]
            tool = intent["evidence"]["tool"]
            require(tool in TOOLS[phase] and details.get("tool") == tool and intent["goal_id"] == goal
                    and (phase not in ("deposit", "withdraw") or args.get("direction") == phase),
                    f"{phase} 与宿主操作不匹配")
            if phase == "claim":
                require(args.get("object_id", "").startswith("starter_gift:"), "领取意图未指向原生礼盒")
            additions.update({
                "tool": tool, "intent_ref": intent["evidence"]["ref"],
                **{key: args[key] for key in ("target", "item_id", "quality") if key in args},
            })
            if phase == "craft" and "craft_wood_pickup" in details:
                proof = details["craft_wood_pickup"]
                _, pickup = _wood_source(journal, intents, result, proof)
                receipt = _receipt(journal, op)
                source_receipt = _receipt(journal, pickup["source_operation_id"])
                require(args.get("recipe") == "Chest" and args.get("cooking") is False
                        and args.get("control_epoch") == intent["evidence"]["before"]["control_epoch"],
                        "制箱意图的配方或控制代次不符")
                require(proof.get("source_target") == pickup["target"], "制箱同窗实收缺少清障来源坐标")
                additions["craft_wood_pickup"] = {
                    **pickup, "quantity": proof["quantity"], "receipt": receipt["receipt"],
                    "receipt_ref": receipt["ref"],
                    "source": {**pickup["source"], "receipt": source_receipt["receipt"],
                               "receipt_ref": source_receipt["ref"]},
                }
            before_ref = {"journal_ref": intent["evidence"]["ref"], "field": "before"}
        require(("before" not in point or phase == "crop") and ("after" not in point or phase in ("start", "sleep")),
                f"{phase} 必须使用该操作原始前后态，特殊采样仅适用于开局、播种前或结算后")
        after, after_source = read_frame(point.get("after", {"journal_ref": details["ref"], "field": "after"}))
        require(after["game_date"] == result["game_date"], f"{phase} 后态日期与宿主结果不匹配")
        if phase == "start":
            require("before" not in point and after["seq"] <= initial["seq"], "开局检查点必须早于或等于宿主启动观测")
            before, before_source = None, None
        else:
            before, before_source = read_frame(point.get("before", before_ref))
            require(before["seq"] <= read_frame(before_ref)[0]["seq"]
                    and after["seq"] >= read_frame({"journal_ref": details["ref"], "field": "after"})[0]["seq"],
                    f"{phase} 快照未覆盖相应宿主操作")
        if phase == "resume":
            target = ref(additions["target"])
            old, new = tiles(before).get(target), tiles(after).get(target)
            require(old and new and parsnip(old) and parsnip(new)
                    and old["watered"] is False and new["watered"] is True,
                    "春2 浇水操作目标缺少干到湿的独立快照")
        records.append({
            "run_id": run_id, "save_id": save_id, "farmer_id": farmer_id, "game_date": after["game_date"],
            "goal_id": goal, "operation_id": op, "status": WOOD_PICKUP if natural else "observed",
            "evidence": {
                "phase": phase, "before": before, "after": after, "ref": point["ref"],
                "journal_ref": details["ref"], "before_ref": before_source, "after_ref": after_source,
                **additions,
            },
        })
    records.sort(key=lambda row: row["evidence"]["after"]["seq"])
    export = {
        "mode": mode, "source_text": plan.source_text, "goals": [goal.model_dump(mode="json") for goal in plan.goals],
        "ingress": capture["ingress"], "interventions": capture["interventions"], "records": records,
    }
    validate_record(export)
    accounted_moves = {row["evidence"]["incidental_move"]["operation_id"] for row in records
                       if "incidental_move" in row["evidence"]}
    require(accounted_moves == {row["operation_id"] for row in journal if row["status"] == WOOD_MISSED},
            "缺少与未拾移动配对的附带实收检查点")
    crop = next(row["evidence"] for row in records if row["evidence"]["phase"] == "crop")
    resume = next(row["evidence"] for row in records if row["evidence"]["phase"] == "resume")
    previous_crop = tiles(crop["after"]).get(ref(resume["target"]))
    require(previous_crop and parsnip(previous_crop), "春2 浇水操作目标不在春1 已种田地")
    return export


def _wood_source(journal, intents, result, details):
    op = details.get("source_operation_id")
    intent = intents.get(op)
    outcomes = [row for row in journal if row["operation_id"] == op
                and row["status"] in ("observed", "verified") and row["evidence"].get("tool") == "farm_clear"]
    require(intent and len(outcomes) == 1 and intent["evidence"]["tool"] == "farm_clear",
            "自然入包缺少可定位的原清障来源")
    source, outcome = intent["evidence"], outcomes[0]["evidence"]
    args = source["arguments"]
    require(intent["game_date"] == outcomes[0]["game_date"] == result["game_date"]
            and args.get("control_epoch") == source["before"].get("control_epoch"),
            "自然入包与原清障操作的日期或控制代次不符")
    require(details.get("origin") and details.get("source_target", args["target"]) == args["target"],
            "木材入包来源坐标与原清障意图不一致")
    return intent, {
        "target": args["target"], "origin": details["origin"], "drop_id": details.get("drop_id"),
        "source_operation_id": op, "event_ids": details.get("event_ids"),
        "source": {"operation_id": op, "tool": source["tool"], "obstacle": args["obstacle"],
                   "target": args["target"], "intent_ref": source["ref"], "ref": outcome["ref"],
                   "before": source["before"], "after": outcome["after"]},
    }


def _receipt(journal, op):
    receipts = [row["evidence"] for row in journal if row["operation_id"] == op and row["status"] == "receipt"]
    require(len(receipts) == 1, "制箱同窗实收需要唯一的原始回执")
    return receipts[0]


def _incidental_move(journal, intents, details):
    op = details["incidental_move_operation_id"]
    require(text(op) and op in intents, "附带实收缺少原移动意图")
    intent = intents[op]
    rows = [row for row in journal if row["operation_id"] == op]
    misses = [row for row in rows if row["status"] == WOOD_MISSED]
    receipts = [row for row in rows if row["status"] == "receipt"]
    require(len(misses) == len(receipts) == 1 and not any(
        row["status"] in ("observed", "verified") for row in rows
    ), "附带实收需要唯一的未拾终态和原移动回执")
    missed, received = misses[0]["evidence"], receipts[0]["evidence"]
    move = intent["evidence"]
    metadata = intent.get("metadata") or {}
    selected = metadata.get("wood_drop_id") or metadata.get("native_wood_drop")
    require(move["tool"] == missed.get("tool") == "move_to"
            and text(selected) and selected == missed.get("drop_id")
            and misses[0]["goal_id"] == intent["goal_id"]
            and move["before"] == missed.get("before") == details["before"]
            and missed.get("after") == details["after"]
            and missed.get("receipt") == received["receipt"]
            and move["arguments"]["control_epoch"] == details["before"]["control_epoch"],
            "附带实收、未拾移动与原意图或回执不一致")
    return {
        "operation_id": op, "drop_id": selected, "target": move["arguments"]["target"],
        "next_target": missed["next_target"], "receipt": received["receipt"],
        "ref": missed["ref"], "intent_ref": move["ref"], "receipt_ref": received["ref"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("capture", type=Path)
    args = parser.parse_args()
    try:
        export = export_record(json.loads(args.journal.read_text(encoding="utf-8")),
                               json.loads(args.capture.read_text(encoding="utf-8")))
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as error:
        parser.exit(1, f"M1 导出失败: {error}\n")
    print(json.dumps(export, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
