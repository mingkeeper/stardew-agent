"""Verify the M1 evidence export without starting Stardew Valley."""

import argparse
import json
from itertools import accumulate
from pathlib import Path

from stardew_agent.contracts import Inventory, InventoryItem, TileRef


DAY1 = "Spring 1, Year 1"
DAY2 = "Spring 2, Year 1"
SEED = "(O)472"
WOOD = "(O)388"
CHEST = "(BC)130"
WOOD_PICKUP = "wood_pickup_observed"
WOOD_MISSED = "wood_pickup_missed"
WOOD_ORIGINS = {"tree": "tree", "twig": "branch"}
STARTER_TOOLS = {"(T)Axe", "(T)Hoe", "(T)Pickaxe", "(T)WateringCan", "(W)47"}
PHASES = ("start", "claim", "claim_retry", "crop", "wood", "craft", "place", "deposit", "withdraw", "sleep", "resume")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def ref(raw):
    require(type(raw["x"]) is int and type(raw["y"]) is int, "需要整数格坐标")
    return TileRef(raw["map_id"], raw["x"], raw["y"])


def inventory(items):
    require(isinstance(items, list), "需要完整的物品栏读数")
    for item in items:
        require(text(item["item_id"]) and type(item["quantity"]) is int and item["quantity"] > 0,
                "物品 ID 或数量未知")
    return Inventory(tuple(InventoryItem(
        item["item_id"], item["name"], item["quantity"], quality=item.get("quality"),
    ) for item in items))


def quantity(snapshot, item_id, quality=None):
    return inventory(snapshot["inventory"]["items"]).quantity_of(item_id, quality=quality)


def container(snapshot, target):
    raw = (snapshot.get("menu_state") or {}).get("container")
    require(raw is not None and ref(raw["target"]) == target, "必须实读同一个新箱的容器物品栏")
    return inventory(raw["items"])


def interaction_at(snapshot, target, kind=None):
    return any(ref(row["target"]) == target and (kind is None or row["kind"] == kind)
               for row in snapshot["interactions"])


def tiles(snapshot):
    require(snapshot["map_id"] == "Farm", "田地快照必须来自农场")
    result = {}
    for tile in snapshot["tiles"]:
        target = ref(tile)
        require(target.map_id == "Farm" and tile["same_frame"] is True, "地块需要同帧农场快照")
        require(target not in result, "地块快照有重复坐标")
        result[target] = tile
    return result


def parsnip(tile):
    crop = tile["crop"] or {}
    return tile["has_hoe_dirt"] is True and crop.get("crop_id") in (SEED, "472") and crop.get("dead") is False


def snapshot_key(snapshot, identity, date):
    require(isinstance(snapshot, dict) and snapshot, "缺少独立游戏快照")
    require((snapshot["save_key"], snapshot["player"]["farmer_id"], snapshot["session_id"]) == identity,
            "快照身份与同档、同农夫、同游戏会话要求不符")
    require(snapshot["game_date"] == date, "快照日期与验收阶段不符")
    require(type(snapshot["seq"]) is int and snapshot["seq"] > 0, "缺少可靠采样序号")
    return snapshot["seq"]


def wood_receipts(snapshot):
    ledger = snapshot.get("wood_pickups") or {}
    dropped, events = ledger.get("dropped_through"), ledger.get("events")
    require(type(dropped) is int and dropped >= 0 and isinstance(events, list), "缺少桥端原生木材实收记录")
    indexed = {}
    for seq, event in enumerate(events, start=dropped + 1):
        require(type(event.get("event_id")) is int and event["event_id"] == seq,
                "原生木材实收事件序列有缺口或重复")
        indexed[seq] = event
    return dropped, indexed


def validate_wood_pickup(evidence, identity, *, spent=0):
    source = evidence.get("source") or {}
    source_op = evidence.get("source_operation_id")
    drop_id = evidence.get("drop_id")
    require(text(source_op) and source.get("operation_id") == source_op and text(source.get("ref"))
            and text(source.get("intent_ref")) and source.get("tool") == "farm_clear"
            and WOOD_ORIGINS.get(source.get("obstacle")) == evidence["origin"]
            and source.get("target") == evidence["target"], "自然入包缺少原清障来源")
    before, after = evidence["before"], evidence["after"]
    source_before, source_after = source.get("before"), source.get("after")
    samples = (source_before, source_after, before, after)
    first, second, third, fourth = (snapshot_key(frame, identity, DAY1) for frame in samples)
    epoch = before.get("control_epoch")
    require(first < second <= third < fourth and type(epoch) is int and epoch >= 0
            and all(frame.get("map_id") == "Farm" and frame.get("control_epoch") == epoch for frame in samples),
            "自然入包与清障观测的地图、控制代次或采样次序不符")
    source_tile = tiles(source_before).get(ref(source["target"]))
    require(source_tile and source_tile.get("obstacle") == source["obstacle"], "原清障目标缺少树或树枝前态")
    old_floor, previous = wood_receipts(before)
    new_floor, current = wood_receipts(after)
    cursor = max(previous, default=old_floor)
    require(old_floor <= new_floor <= cursor and max(current, default=new_floor) > cursor
            and all(previous[key] == current[key] for key in previous.keys() & current.keys()),
            "自然入包的原生实收区间缺失、回滚或内容不一致")
    arrivals = [event for key, event in current.items() if key > cursor]
    event_ids = [event["event_id"] for event in arrivals]
    declared = evidence.get("event_ids")
    require(isinstance(declared, list) and all(type(event_id) is int for event_id in declared)
            and declared == event_ids, "木材实收事件编号必须完整并保持原始顺序")
    quality = arrivals[0].get("quality")
    require(type(quality) is int and quality >= 0 and all(
        text(event.get("drop_id")) and event.get("farmer_id") == identity[1]
        and event.get("item_id") == WOOD and type(event.get("quality")) is int and event["quality"] == quality
        and event.get("source_operation_id") == source_op and event.get("source_target") == source["target"]
        and event.get("origin") == evidence["origin"] and type(event.get("quantity")) is int and event["quantity"] > 0
        for event in arrivals
    ), "原生实收的木材 GUID、农夫、数量或清障来源不符")
    drop_ids = {event["drop_id"] for event in arrivals}
    require(drop_id in drop_ids, "原生实收的木材 GUID 未包含选中的目标")
    if "incidental_move" in evidence:
        move = evidence["incidental_move"]
        receipt = move["receipt"]
        selected = move["drop_id"]
        require(text(move["operation_id"]) and all(text(move.get(key)) for key in ("ref", "intent_ref", "receipt_ref"))
                and receipt.get("operation_id") == move["operation_id"]
                and receipt.get("session_id") == identity[2] and receipt.get("control_epoch") == epoch
                and receipt.get("status") == "succeeded" and receipt.get("reason") == "arrived"
                and receipt.get("target") == receipt.get("position") == move["target"]
                and (receipt.get("after") or {}).get("pending_items") in (None, []),
                "附带实收缺少已结束的原移动回执")
        require(text(selected) and selected not in drop_ids and drop_id == arrivals[0]["drop_id"],
                "附带实收必须排除未拾目标并以首条真实实收 GUID 为准")
        for frame, target in ((before, move["target"]), (after, move["next_target"])):
            matching = [drop for drop in frame.get("pickups") or () if drop.get("id") == selected]
            require(len(matching) == 1 and ref(target).map_id == "Farm"
                    and all(matching[0].get(key) == value for key, value in {
                        "item_id": WOOD, "quality": quality, "target": target, "source_operation_id": source_op,
                        "source_target": source["target"], "origin": evidence["origin"],
                    }.items()), "附带实收的未拾目标前后必须可定位且来源一致")
    require(all(item.get("id") not in drop_ids for item in source_before.get("pickups") or ()),
            "原清障前已可见相同木材 GUID")
    for frame in (before, after):
        for item in frame.get("pickups") or ():
            if item.get("id") in drop_ids:
                require(all(item.get(key) in (None, arrivals[0][key])
                            for key in ("source_operation_id", "source_target", "origin")),
                        "原生掉落观测与实收事件的清障来源冲突")
    amount = sum(event["quantity"] for event in arrivals)
    old, new = quantity(before, WOOD, quality), quantity(after, WOOD, quality)
    require(old is not None and new == old + amount - spent
            and quantity(after, WOOD) == quantity(before, WOOD) + amount - spent,
            "自然入包掉落与背包增量不守恒")
    return (source_before, source_after), set(event_ids)


def validate_craft_pickup(row, identity):
    evidence = row["evidence"]
    before, after, pickup = evidence["before"], evidence["after"], evidence["craft_wood_pickup"]
    source = pickup["source"]
    epoch = before["control_epoch"]
    receipt, clearance = pickup["receipt"], source["receipt"]
    wood = quantity(before, WOOD)
    report = receipt.get("after") or {}
    frames, ids = validate_wood_pickup({**pickup, "before": before, "after": after}, identity, spent=50)
    _, current = wood_receipts(after)
    arrivals = [current[key] for key in pickup["event_ids"]]
    require(text(pickup.get("receipt_ref")) and text(source.get("receipt_ref"))
            and receipt.get("operation_id") == row["operation_id"] and receipt.get("status") == "succeeded"
            and clearance.get("operation_id") == source["operation_id"] and clearance.get("target") == source["target"]
            and clearance.get("status") in ("succeeded", "partial")
            and all(r.get("session_id") == identity[2] and r.get("control_epoch") == epoch for r in (receipt, clearance))
            and any((receipt.get("before") or {}).get("ingredients") == {"388": count}
                    for count in accumulate((event["quantity"] for event in arrivals), initial=wood))
            and report.get("recipe") == "Chest" and report.get("cooking") is False
            and report.get("consumed") == {"388": 50} and report.get("item_id") == CHEST
            and type(report.get("gained")) is int and report["gained"] == 1,
            "制箱同窗实收缺少匹配的制箱及清障回执")
    require(type(pickup.get("quantity")) is int and pickup["quantity"] == sum(event["quantity"] for event in arrivals)
            and pickup["drop_id"] == arrivals[0]["drop_id"] and arrivals[0]["quality"] == 0
            and quantity(before, WOOD, 0) == wood,
            "制箱同窗实收数量、品质或首个 GUID 不符")
    return frames, ids


def index_evidence(run):
    records = run["records"]
    require(isinstance(records, list) and bool(records), "缺少验收记录")
    source = run["source_text"]
    ingress = run["ingress"]
    require(text(source) and isinstance(ingress, list) and len(ingress) == 1
            and ingress[0]["source_text"] == source and text(ingress[0]["ref"]),
            "需要且仅允许一次与 source_text 一致的用户输入")
    require(run["interventions"] == [], "存在外部干预或缺少干预日志")
    goals = run["goals"]
    goal_ids = {goal["id"] for goal in goals}
    require(bool(goal_ids) and len(goal_ids) == len(goals) and all(
        text(goal["id"]) and goal["deadline"] is not None and goal["success"] and goal["priority"] is not None
        for goal in goals
    ), "缺少宿主目标或目标字段不完整")
    first = records[0]
    run_id, save_id, farmer_id = (first[key] for key in ("run_id", "save_id", "farmer_id"))
    session = first["evidence"]["after"]["session_id"]
    identity = (save_id, farmer_id, session)
    require(all(text(value) for value in (run_id, *identity)), "缺少运行、存档或玩家身份")
    phases = {phase: [] for phase in PHASES}
    operations = set()
    wood_event_ids = set()
    observations = {}
    previous_after = 0
    for row in records:
        evidence = row["evidence"]
        phase = evidence["phase"]
        require(phase in phases, f"未知验收阶段 {phase}")
        require((row["run_id"], row["save_id"], row["farmer_id"]) == (run_id, save_id, farmer_id)
                and row["goal_id"] in goal_ids, "记录运行身份或目标不匹配")
        natural = row["status"] == WOOD_PICKUP
        require((row["status"] == "observed" or natural and phase == "wood") and text(evidence["ref"]),
                f"{phase} 缺少观测证据来源")
        op = row["operation_id"]
        if natural:
            require(op is None and text(evidence.get("drop_id")), "自然入包的掉落 GUID 或操作编号无效")
            if "incidental_move" in evidence:
                missed_op = evidence["incidental_move"]["operation_id"]
                require(text(missed_op) and missed_op not in operations, "未拾移动与其他操作重复")
                operations.add(missed_op)
        elif phase == "start":
            require(op is None and evidence["before"] is None and previous_after == 0, "开局记录必须在首位")
        elif phase == "claim_retry":
            require(phases["claim"] and op == phases["claim"][0]["operation_id"], "复核必须关联原领取操作")
        else:
            require(text(op) and op not in operations, f"{phase} 操作编号缺失或与其他操作重复")
            operations.add(op)
        require(natural or "incidental_move" not in evidence, "附带实收必须单列为无操作编号的观测")
        before, after = evidence["before"], evidence["after"]
        date = DAY2 if phase in ("sleep", "resume") else DAY1
        after_seq = snapshot_key(after, identity, date)
        snapshots = (after,) if before is None else (before, after)
        require(phase == "craft" or "craft_wood_pickup" not in evidence, "制箱同窗实收必须与原制箱操作配对")
        if natural or (phase == "wood" and "drop_id" in evidence):
            source_frames, event_ids = validate_wood_pickup(evidence, identity)
        elif "craft_wood_pickup" in evidence:
            source_frames, event_ids = validate_craft_pickup(row, identity)
        else:
            event_ids = set()
        if event_ids:
            require(not wood_event_ids.intersection(event_ids), "原生木材实收事件重复计数")
            wood_event_ids.update(event_ids)
            snapshots += source_frames
        require(row["game_date"] == date and after_seq > previous_after, f"{phase} 的日期或采样顺序不一致")
        previous_after = after_seq
        if phase != "start":
            before_seq = snapshot_key(before, identity, DAY2 if phase == "resume" else DAY1)
            require(before_seq < after_seq, f"{phase} 缺少更新的后态快照")
        for snapshot in snapshots:
            require(observations.setdefault(snapshot["seq"], snapshot) == snapshot, "同一采样编号包含不同状态")
        phases[phase].append(row)
    for phase, rows in phases.items():
        require(bool(rows) if phase == "wood" else len(rows) == 1, f"验收阶段 {phase} 缺失或重复")
    return phases


def validate_record(run):
    """Raise ValueError for a failed evidence check. The export is test-only."""
    require(run["mode"] in ("synthetic", "live"), "未知记录模式")
    phases = index_evidence(run)
    proof = {phase: rows[0]["evidence"] for phase, rows in phases.items()}
    start, claim, retry, crop = (proof[phase] for phase in ("start", "claim", "claim_retry", "crop"))
    craft, place, deposit, withdraw, sleep, resume = (
        proof[phase] for phase in ("craft", "place", "deposit", "withdraw", "sleep", "resume")
    )
    wood = [row["evidence"] for row in phases["wood"]]
    for chain in (
        (start, claim, retry, crop, sleep, resume),
        (start, *wood, craft, place, deposit, withdraw, sleep),
    ):
        for earlier, later in zip(chain, chain[1:]):
            require(earlier["after"]["seq"] <= later["before"]["seq"], "验收步骤的前后观测次序不一致")

    initial = start["after"]
    require(start["fresh_standard_save"] is True and initial["map_id"] == "FarmHouse"
            and initial["game_time"] == 600 and initial["wallet"] == 500, "缺少原生标准新档开局证据")
    starter = inventory(initial["inventory"]["items"])
    require({item.item_id for item in starter.items} == STARTER_TOOLS
            and all(item.quantity == 1 for item in starter.items)
            and len({item.item_id for item in starter.items}) == len(starter.items), "开局背包含预置物资")

    gift = ref(claim["target"])
    require(claim["tool"] == "interact" and interaction_at(initial, gift, "starter_gift"),
            "开局观测缺少原生礼盒交互")
    for step, present, counts in ((claim, (True, False), (0, 15)), (retry, (False, False), (15, 15))):
        require(ref(step["target"]) == gift and gift.map_id == "FarmHouse"
                and all(step[side]["map_id"] == gift.map_id for side in ("before", "after"))
                and tuple(interaction_at(step[side], gift, "starter_gift") for side in ("before", "after")) == present
                and tuple(quantity(step[side], SEED) for side in ("before", "after")) == counts,
                "原生礼盒与防风草种子数量变化不符")
    require(retry["host_restarted"] is True, "缺少宿主重启恢复证据")

    bare, planted = tiles(crop["before"]), tiles(crop["after"])
    wet_plot = {target for target, tile in planted.items() if parsnip(tile) and tile["watered"] is True}
    require(len(wet_plot) == 15 and {target for target, tile in planted.items() if tile["crop"] is not None} == wet_plot,
            "春1 后态需要恰好 15 格均为湿润且存活的防风草")
    require(all(target in bare and bare[target]["crop"] is None for target in wet_plot)
            and quantity(crop["before"], SEED) == 15 and quantity(crop["after"], SEED) == 0,
            "播种前后地块与防风草种子数量不符")

    balance = 0
    for pickup in wood:
        gathered = quantity(pickup["after"], WOOD)
        require(pickup["origin"] in ("tree", "branch") and ref(pickup["target"]).map_id == "Farm"
                and pickup["before"]["map_id"] == pickup["after"]["map_id"] == "Farm"
                and quantity(pickup["before"], WOOD) == balance and gathered is not None and gathered > balance,
                "自然木材的入包增量缺失或木材账目不连续")
        balance = gathered
    during_craft = craft.get("craft_wood_pickup", {}).get("quantity", 0)
    require(craft["tool"] == "farm_craft" and balance >= 50
            and (quantity(craft["before"], WOOD), quantity(craft["after"], WOOD)) == (balance, balance - 50 + during_craft)
            and (quantity(craft["before"], CHEST), quantity(craft["after"], CHEST)) == (0, 1),
            "制箱需要实扣 50 木且木箱入包 1 个")

    target = ref(place["target"])
    require(target.map_id == place["before"]["map_id"] == place["after"]["map_id"] == "Farm"
            and (quantity(place["before"], CHEST), quantity(place["after"], CHEST)) == (1, 0)
            and not interaction_at(place["before"], target)
            and interaction_at(place["after"], target, "chest"),
            "木箱必须离开背包并出现在空置的目标格")
    item, quality = deposit["item_id"], deposit["quality"]
    require(text(item) and type(quality) is int and quality >= 0 and (item, quality) == (
        withdraw["item_id"], withdraw["quality"]
    ), "存取项目的物品和品质必须一致")
    pack, boxes = [], []
    for step in (deposit, withdraw):
        require(ref(step["target"]) == target and step["tool"] == "chest_transfer", "存取操作必须指向新箱")
        for side in ("before", "after"):
            snapshot = step[side]
            pack.append(quantity(snapshot, item, quality))
            boxes.append(container(snapshot, target))
    require(not boxes[0].items and not boxes[-1].items, "新箱存取开始和结束时必须为空")
    stored = [box.quantity_of(item, quality=quality) for box in boxes]
    require(all(value is not None for value in (*pack, *stored)) and stored[1] > 0
            and stored == [0, stored[1], stored[1], 0]
            and pack == [pack[0], pack[0] - stored[1], pack[0] - stored[1], pack[0]],
            "新箱和背包的同品质物品存取差额不守恒")

    require(sleep["tool"] == "farm_sleep"
            and ref(sleep["target"]).map_id == sleep["before"]["map_id"] == sleep["after"]["map_id"] == "FarmHouse"
            and sleep["after"]["game_time"] == 600 and sleep["after"]["menu"] is None,
            "缺少原版床铺睡眠及春2可操作后态")
    dry, watered = tiles(resume["before"]), tiles(resume["after"])
    require(resume["trigger"] == "day_transition" and resume["tool"] in ("farm_water", "farm_batch")
            and any(target in dry and target in watered and parsnip(dry[target]) and parsnip(watered[target])
                    and dry[target]["watered"] is False and watered[target]["watered"] is True
                    for target in wet_plot),
            "春2 需要宿主自行把春1已种的一格由干地浇湿")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    args = parser.parse_args()
    try:
        run = json.loads(args.record.read_text(encoding="utf-8"))
        validate_record(run)
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as error:
        parser.exit(1, f"M1 记录校验失败: {error}\n")
    print(f"M1 记录校验通过 ({run['mode']})。实机结论需复核原始证据。")


if __name__ == "__main__":
    main()
