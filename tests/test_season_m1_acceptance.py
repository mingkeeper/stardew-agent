"""M1 验收规则的合成正反例。"""

import asyncio
from copy import deepcopy

import pytest

from season_m1_acceptance import CHEST, DAY1, DAY2, SEED, WOOD, WOOD_MISSED, WOOD_PICKUP, validate_record
from season_m1_export import export_record
from stardew_agent.contracts import Crop, Inventory, InventoryItem, Observation, PlayerState, Tile, TileKind, TileRef
from stardew_agent.season_loop import PlannedAction, SeasonLoop


@pytest.fixture
def run():
    source_text = "春一领种，播浇十五格，采木制箱并存取，睡到春二继续浇水。"
    plot = [TileRef("Farm", x, 15) for x in range(60, 75)]
    chest = TileRef("Farm", 59, 15).to_dict()
    gift = TileRef("FarmHouse", 3, 7).to_dict()
    records = []
    seq = 0

    def snapshot(*, date=DAY1, room="Farm", seeds=0, wood=0, boxes=0, field=None, chest_state=None):
        nonlocal seq
        seq += 4  # Leave room for newly sampled frames in the actual-journal test.
        items = tuple(
            InventoryItem(item, item, quantity, slot, 0)
            for slot, (item, quantity) in enumerate(((SEED, seeds), (WOOD, wood), (CHEST, boxes)))
            if quantity
        )
        tiles = () if field is None else tuple(
            Tile(ref, TileKind.SOIL, True, True, field == "wet",
                 None if field == "empty" else Crop(SEED, growth_stage=0, dead=False), has_hoe_dirt=field != "empty")
            for ref in plot
        )
        menu_state = None if chest_state is None else {
            "container": {"target": chest, "items": (
                [InventoryItem(WOOD, WOOD, chest_state, 0, 0).to_dict()] if chest_state else []
            )},
        }
        return Observation(
            "save", PlayerState("farmer", TileRef(room, 5, 5), None),
            room, date, 600, Inventory(items, capacity=12), tiles, "session", seq,
            menu_state=menu_state, wallet=500, interactions=(),
        ).to_dict()

    def add(phase, before, after, *, operation_id=None, **evidence):
        records.append({
            "run_id": "run", "save_id": "save", "farmer_id": "farmer",
            "game_date": after["game_date"], "goal_id": "m1",
            "operation_id": operation_id if phase == "start" else operation_id or phase,
            "status": "observed",
            "evidence": {"phase": phase, "before": before, "after": after, "ref": phase, **evidence},
        })

    initial = snapshot(room="FarmHouse")
    initial["inventory"]["items"] = [
        InventoryItem(item, item, 1, slot, 0).to_dict()
        for slot, item in enumerate(("(T)Axe", "(T)Hoe", "(T)Pickaxe", "(T)WateringCan", "(W)47"))
    ]
    gift_interaction = {"kind": "starter_gift", "target": gift}
    initial["interactions"] = [gift_interaction]
    add("start", None, initial, fresh_standard_save=True)
    before_claim = snapshot(room="FarmHouse")
    before_claim["interactions"] = [gift_interaction]
    add("claim", before_claim, snapshot(room="FarmHouse", seeds=15), target=gift, tool="interact")
    add("claim_retry", snapshot(room="FarmHouse", seeds=15), snapshot(room="FarmHouse", seeds=15),
        operation_id="claim", target=gift, host_restarted=True)
    add("wood", snapshot(seeds=15), snapshot(seeds=15, wood=12), operation_id="wood-1",
        target=plot[0].to_dict(), origin="tree")
    add("crop", snapshot(seeds=15, field="empty"), snapshot(field="wet"))
    balances = (12, 25, 37, 49, 51)
    for index, (before, after) in enumerate(zip(balances, balances[1:]), start=2):
        add("wood", snapshot(wood=before), snapshot(wood=after), operation_id=f"wood-{index}",
            target=TileRef("Farm", 50 + index, 18).to_dict(), origin="tree" if index < 5 else "branch")
    add("craft", snapshot(wood=51), snapshot(wood=1, boxes=1), tool="farm_craft")
    before_place = snapshot(wood=1, boxes=1)
    placed = snapshot(wood=1)
    placed["interactions"] = [{"kind": "chest", "target": chest}]
    add("place", before_place, placed, target=chest)
    add("deposit", snapshot(wood=1, chest_state=0), snapshot(chest_state=1),
        target=chest, item_id=WOOD, quality=0, tool="chest_transfer")
    add("withdraw", snapshot(chest_state=1), snapshot(wood=1, chest_state=0),
        target=chest, item_id=WOOD, quality=0, tool="chest_transfer")
    add("sleep", snapshot(room="FarmHouse", wood=1), snapshot(date=DAY2, room="FarmHouse", wood=1),
        tool="farm_sleep", target=TileRef("FarmHouse", 9, 8).to_dict())
    add("resume", snapshot(date=DAY2, wood=1, field="dry"), snapshot(date=DAY2, wood=1, field="wet"),
        trigger="day_transition", tool="farm_water", target=plot[0].to_dict())
    return {
        "mode": "synthetic", "source_text": source_text,
        "goals": [{"id": "m1", "deadline": DAY2, "success": ["春二继续浇水"], "priority": 1}],
        "ingress": [{"source_text": source_text, "ref": "user-message-1"}],
        "interventions": [], "records": records,
    }


def evidence(run, phase):
    return next(row["evidence"] for row in run["records"] if row["evidence"]["phase"] == phase)


def test_accepts_native_same_save_run(run):
    validate_record(run)


@pytest.fixture
def host_export(run):
    plan = {
        "source_text": run["source_text"], "start_date": DAY1, "end_date": DAY2,
        "goals": [{
            **run["goals"][0], "prerequisites": [], "alternatives": [],
            "success": [{"metric": "spring_2_parsnip_tiles_watered", "operator": "gte", "value": 1}],
        }],
        "constraints": [], "unrecognized": [],
    }
    journal = []
    capture = {key: run[key] for key in ("ingress", "interventions")}
    capture.update(run_id="run", checkpoints=[], observations={})

    def append(row, status, **proof):
        source = f"/test/run.sqlite#journal:{len(journal) + 1}"
        journal.append({
            **row, "mode": "synthetic", "status": status, "metadata": {},
            "evidence": {"ref": source, **proof},
        })
        return source

    for record in run["records"]:
        row = {key: record[key] for key in ("run_id", "save_id", "farmer_id", "game_date", "goal_id", "operation_id")}
        proof = record["evidence"]
        phase, before, after = (proof[key] for key in ("phase", "before", "after"))
        if phase == "start":
            source = append({**row, "goal_id": None}, "started", goals=plan, after=after)
        elif phase == "claim_retry":
            source = append(row, "resumed", before=before, after=after)
        else:
            tool = proof.get("tool") or {"wood": "farm_clear", "place": "chest_place", "crop": "farm_water"}[phase]
            args = {key: proof[key] for key in ("target", "item_id", "quality") if key in proof}
            if phase == "claim":
                args["object_id"] = "starter_gift:3:7"
            if phase in ("deposit", "withdraw"):
                args["direction"] = phase
            args.update(operation_id=row["operation_id"], session_id=before["session_id"], control_epoch=0)
            action_before = before
            if phase == "crop":
                action_before = deepcopy(after)
                action_before["seq"] -= 1
                tile = action_before["tiles"][-1]
                tile["watered"] = False
                args["target"] = {key: tile[key] for key in ("map_id", "x", "y")}
            append({**row, "game_date": before["game_date"]}, "intent", before=action_before, tool=tool, arguments=args)
            source = append(row, "verified", after=after, tool=tool, verified_by="observation",
                            metrics={"spring_2_reached": True} if phase == "sleep" else {})
        point = {key: proof[key] for key in ("phase", "ref", "fresh_standard_save", "host_restarted", "origin", "trigger")
                 if key in proof}
        if phase == "crop":
            point["before"] = {"capture_ref": "observe.jsonl:4/observation"}
            capture["observations"]["observe.jsonl:4/observation"] = deepcopy(before)
        capture["checkpoints"].append({**point, "result": source})
    return journal, capture


def test_exports_host_records_without_rewriting_sources(host_export, run):
    journal, capture = host_export
    original = deepcopy((journal, capture))
    result = export_record(journal, capture)
    assert (journal, capture) == original
    assert result["source_text"] == run["source_text"] and result["ingress"] == run["ingress"]
    crop = evidence(result, "crop")
    assert crop["ref"] == evidence(run, "crop")["ref"]
    assert crop["before_ref"] == "observe.jsonl:4/observation"
    assert crop["before"] == evidence(run, "crop")["before"]
    assert crop["after"] == evidence(run, "crop")["after"]
    assert crop["intent_ref"] != crop["journal_ref"]


@pytest.fixture
def natural_export(host_export):
    journal, capture = host_export
    checkpoint = next(point for point in capture["checkpoints"] if point["phase"] == "wood")
    source_index = next(index for index, row in enumerate(journal) if row["evidence"]["ref"] == checkpoint["result"])
    intent, result = journal[source_index - 1:source_index + 1]
    target = intent["evidence"]["arguments"]["target"]
    before = intent["evidence"]["before"]
    after = result["evidence"]["after"]
    source_before = deepcopy(before)
    source_before["seq"] -= 1
    source_before["tiles"] = [
        Tile(TileRef(**target), TileKind.OBSTACLE, False, False, None, obstacle="tree").to_dict(),
    ]
    source_before["pickups"] = []
    intent["evidence"]["before"] = source_before
    intent["evidence"]["arguments"]["obstacle"] = "tree"
    before["pickups"] = [{
        "id": "native-wood-guid", "item_id": WOOD, "quality": 0,
        "target": target, "quantity": 12, "chunk_count": 4,
        "source_operation_id": intent["operation_id"], "source_target": target, "origin": "tree",
    }]
    before["wood_pickups"] = {"dropped_through": 0, "events": []}
    after["pickups"] = []
    after["wood_pickups"] = {"dropped_through": 0, "events": [{
        "event_id": 1, "drop_id": "native-wood-guid", "farmer_id": "farmer",
        "item_id": WOOD, "quality": 0, "quantity": 12,
        "source_operation_id": intent["operation_id"], "source_target": target, "origin": "tree",
    }]}
    result["evidence"]["after"] = before
    event = {
        **result, "status": WOOD_PICKUP, "operation_id": None, "goal_id": None,
        "evidence": {
            "ref": "/test/run.sqlite#journal:900", "origin": "tree", "drop_id": "native-wood-guid",
            "event_ids": [1], "source_operation_id": intent["operation_id"], "source_target": target,
            "before": before, "after": after,
        },
    }
    journal.insert(source_index + 1, event)
    checkpoint.pop("origin")
    checkpoint["result"] = event["evidence"]["ref"]
    return journal, capture, event


def test_exports_natural_pickup_with_its_actual_clear_source(natural_export):
    journal, capture, event = natural_export
    original = deepcopy((journal, capture))
    export = export_record(journal, capture)
    projected = next(row for row in export["records"] if row["status"] == WOOD_PICKUP)
    assert projected["operation_id"] is None
    assert projected["evidence"]["drop_id"] == event["evidence"]["drop_id"]
    assert projected["evidence"]["source"]["operation_id"] == event["evidence"]["source_operation_id"]
    assert projected["evidence"]["before"] == event["evidence"]["before"]
    assert projected["evidence"]["after"] == event["evidence"]["after"]
    assert (journal, capture) == original


@pytest.fixture
def multi_guid_export(natural_export):
    journal, capture, event = natural_export
    proof = event["evidence"]
    first, = proof["after"]["wood_pickups"]["events"]
    first["quantity"] = 5
    other_guid = "second-native-wood-guid"
    ground = proof["before"]["pickups"]
    ground[0]["quantity"] = 5
    ground.append({**ground[0], "id": other_guid, "quantity": 7})
    proof["after"]["wood_pickups"]["events"].append({
        **first, "event_id": 2, "drop_id": other_guid, "quantity": 7,
    })
    proof["drop_id"] = other_guid  # The selected target need not be first.
    proof["event_ids"] = [1, 2]
    return journal, capture, event


def test_exports_two_guids_from_one_source_without_splitting_frames(multi_guid_export):
    journal, capture, event = multi_guid_export
    original = deepcopy((journal, capture))
    rows = [row for row in export_record(journal, capture)["records"] if row["status"] == WOOD_PICKUP]
    proof = event["evidence"]
    projected, = rows
    assert projected["evidence"]["drop_id"] == proof["drop_id"]
    assert projected["evidence"]["event_ids"] == [1, 2]
    assert projected["evidence"]["before"] == proof["before"]
    assert projected["evidence"]["after"] == proof["after"]
    assert (journal, capture) == original


@pytest.mark.parametrize(("key", "value"), [
    ("source_operation_id", "other-clear"),
    ("source_target", TileRef("Farm", 1, 2).to_dict()),
    ("origin", "branch"),
    ("farmer_id", "other-farmer"),
    ("drop_id", None),
])
def test_rejects_mixed_or_unknown_native_pickup_events(multi_guid_export, key, value):
    journal, capture, event = multi_guid_export
    event["evidence"]["after"]["wood_pickups"]["events"][0][key] = value
    with pytest.raises(ValueError, match="实收的木材 GUID.*清障来源不符"):
        export_record(journal, capture)


@pytest.mark.parametrize("event_ids", [None, [1], [2, 1], [1, 1], [True, 2]])
def test_rejects_incomplete_or_reordered_pickup_event_ids(multi_guid_export, event_ids):
    journal, capture, event = multi_guid_export
    event["evidence"]["event_ids"] = event_ids
    with pytest.raises(ValueError, match="事件编号必须完整并保持原始顺序"):
        export_record(journal, capture)


def test_rejects_duplicate_native_events_in_one_window(multi_guid_export):
    journal, capture, event = multi_guid_export
    event["evidence"]["after"]["wood_pickups"]["events"][1]["event_id"] = 1
    with pytest.raises(ValueError, match="事件序列有缺口或重复"):
        export_record(journal, capture)


def test_other_native_pickups_do_not_prove_selected_target(multi_guid_export):
    journal, capture, event = multi_guid_export
    proof = event["evidence"]
    proof["drop_id"] = "still-on-ground"
    pending = {**proof["before"]["pickups"][0], "id": proof["drop_id"]}
    proof["before"]["pickups"].append(pending)
    proof["after"]["pickups"].append(pending)
    with pytest.raises(ValueError, match="未包含选中的目标"):
        export_record(journal, capture)


@pytest.fixture
def incidental_move_export(multi_guid_export):
    journal, capture, event = multi_guid_export
    proof = event["evidence"]
    before, after = proof["before"], proof["after"]
    target = before["pickups"][0]["target"]
    next_target = {**target, "x": target["x"] + 1}
    selected = {**before["pickups"][0], "id": "uncollected"}
    before["pickups"].append(selected)
    after["pickups"].append({**selected, "target": next_target})
    op = "missed-move"
    args = {"target": target, "operation_id": op, "session_id": before["session_id"],
            "control_epoch": before["control_epoch"]}
    receipt = {**args, "position": target, "status": "succeeded", "reason": "arrived",
               "after": {"pending_items": []}}
    move = {**event, "operation_id": op, "goal_id": "m1", "metadata": {"wood_drop_id": selected["id"]}}
    intent = {**move, "status": "intent", "evidence": {
        "ref": "move:intent", "tool": "move_to", "arguments": args, "before": before,
    }}
    received = {**move, "status": "receipt", "evidence": {"ref": "move:receipt", "receipt": receipt}}
    missed = {**move, "status": WOOD_MISSED, "evidence": {
        "ref": "move:missed", "tool": "move_to", "drop_id": selected["id"],
        "next_target": next_target, "receipt": receipt, "before": before, "after": after,
    }}
    proof.update(incidental_move_operation_id=op, drop_id=after["wood_pickups"]["events"][0]["drop_id"])
    index = journal.index(event)
    journal[index:index] = [intent, received, missed]
    return journal, capture, event, missed


def test_exports_incidental_pickup_without_success_for_missed_move(incidental_move_export):
    journal, capture, event, missed = incidental_move_export
    original = deepcopy((journal, capture))
    result = export_record(journal, capture)
    pickup, = [row for row in result["records"] if row["status"] == WOOD_PICKUP]
    observed = pickup["evidence"]
    assert pickup["operation_id"] is None
    assert observed["event_ids"] == [1, 2]
    assert observed["before"] == event["evidence"]["before"]
    assert observed["after"] == event["evidence"]["after"]
    assert observed["incidental_move"]["operation_id"] == missed["operation_id"]
    assert observed["incidental_move"]["next_target"] == missed["evidence"]["next_target"]
    assert all(row["operation_id"] != missed["operation_id"] for row in result["records"])
    assert (journal, capture) == original


@pytest.mark.parametrize("fault, error", [
    ("no_intent", "缺少原移动意图"),
    ("no_miss", "唯一的未拾终态和原移动回执"),
    ("no_receipt", "唯一的未拾终态和原移动回执"),
    ("duplicate_miss", "唯一的未拾终态和原移动回执"),
    ("also_verified", "唯一的未拾终态和原移动回执"),
    ("no_link", "缺少与未拾移动配对"),
    ("only_pickup", "缺少与未拾移动配对"),
    ("different_frame", "原意图或回执不一致"),
    ("wrong_target", "未拾目标前后必须可定位"),
    ("uncollected_accounted", "必须排除未拾目标"),
    ("wrong_first_guid", "首条真实实收 GUID"),
    ("unfinished", "缺少已结束的原移动回执"),
])
def test_rejects_invalid_incidental_pickup(incidental_move_export, fault, error):
    journal, capture, event, missed = incidental_move_export
    proof = event["evidence"]
    move = missed["evidence"]
    if fault == "no_intent":
        proof["incidental_move_operation_id"] = "wrong-move"
    elif fault == "no_miss":
        journal.remove(missed)
    elif fault == "no_receipt":
        journal.remove(next(row for row in journal if row["status"] == "receipt"
                            and row["operation_id"] == missed["operation_id"]))
    elif fault == "duplicate_miss":
        journal.append({**missed, "evidence": {**move, "ref": "move:duplicate"}})
    elif fault == "also_verified":
        journal.append({**missed, "status": "verified", "evidence": {**move, "ref": "move:false-success"}})
    elif fault in {"no_link", "only_pickup"}:
        proof.pop("incidental_move_operation_id")
        if fault == "only_pickup":
            journal.remove(missed)
    elif fault == "different_frame":
        move["after"] = {**move["after"], "seq": move["after"]["seq"] + 1}
    elif fault == "wrong_target":
        move["next_target"] = move["before"]["pickups"][0]["target"]
    elif fault == "uncollected_accounted":
        proof["drop_id"] = proof["after"]["wood_pickups"]["events"][0]["drop_id"] = move["drop_id"]
    elif fault == "wrong_first_guid":
        proof["drop_id"] = proof["after"]["wood_pickups"]["events"][1]["drop_id"]
    else:
        move["receipt"]["status"] = "running"
    with pytest.raises(ValueError, match=error):
        export_record(journal, capture)


@pytest.fixture
def native_move_export(multi_guid_export):
    journal, capture, event = multi_guid_export
    evidence = event["evidence"]
    before = evidence.pop("before")
    event.update(status="verified", operation_id="pickup-move", goal_id="m1",
                 metadata={"native_wood_drop": evidence["drop_id"]})
    evidence["tool"] = "move_to"
    intent = {**event, "status": "intent", "evidence": {
        "ref": "/test/run.sqlite#journal:899", "before": before, "tool": "move_to", "arguments": {
            "target": before["pickups"][1]["target"], "operation_id": event["operation_id"],
            "session_id": before["session_id"], "control_epoch": before["control_epoch"],
        },
    }}
    journal.insert(journal.index(event), intent)
    return journal, capture, intent, event


def test_exports_native_move_with_same_window_and_operation_id(native_move_export):
    journal, capture, intent, event = native_move_export
    projected = next(row for row in export_record(journal, capture)["records"]
                     if row["operation_id"] == event["operation_id"])
    assert projected["status"] == "observed"
    proof = projected["evidence"]
    assert proof["tool"] == "move_to" and proof["event_ids"] == [1, 2]
    assert proof["before"] == intent["evidence"]["before"]
    assert proof["after"] == event["evidence"]["after"]


@pytest.mark.parametrize("also_forge_result", [False, True], ids=["wrong-result", "other-guids-only"])
def test_rejects_native_move_that_does_not_prove_its_target(native_move_export, also_forge_result):
    journal, capture, intent, event = native_move_export
    intent["metadata"] = {"native_wood_drop": "uncollected"}
    if also_forge_result:
        event["evidence"]["drop_id"] = "uncollected"
    with pytest.raises(ValueError, match="未包含选中的目标" if also_forge_result else "选中 GUID 不一致"):
        export_record(journal, capture)


@pytest.mark.parametrize(("field", "value", "message"), [
    ("drop_id", "other-guid", "实收的木材 GUID"),
    ("source_operation_id", None, "原清障来源"),
    ("origin", "branch", "原清障来源"),
    ("source_target", TileRef("Farm", 1, 2).to_dict(), "来源坐标与原清障意图不一致"),
])
def test_rejects_unknown_or_unrelated_drop_sources(natural_export, field, value, message):
    journal, capture, event = natural_export
    event["evidence"][field] = value
    with pytest.raises(ValueError, match=message):
        export_record(journal, capture)


def test_rejects_source_guids_that_were_present_before_clearing(natural_export):
    journal, capture, event = natural_export
    source = next(row for row in journal if row["operation_id"] == event["evidence"]["source_operation_id"]
                  and row["status"] == "intent")
    source["evidence"]["before"]["pickups"] = event["evidence"]["before"]["pickups"]
    with pytest.raises(ValueError, match="清障前已可见"):
        export_record(journal, capture)


@pytest.mark.parametrize(("key", "value", "message"), [
    ("save_key", "other-save", "快照身份"),
    ("control_epoch", 1, "控制代次"),
])
def test_rejects_natural_pickup_outside_source_scope(natural_export, key, value, message):
    journal, capture, event = natural_export
    event["evidence"]["after"][key] = value
    with pytest.raises(ValueError, match=message):
        export_record(journal, capture)


def test_rejects_natural_pickup_with_incorrect_wood_delta(natural_export):
    journal, capture, event = natural_export
    event["evidence"]["after"]["inventory"]["items"][-1]["quantity"] = 11
    with pytest.raises(ValueError, match="掉落与背包增量不守恒"):
        export_record(journal, capture)


def test_rejects_counting_same_natural_pickup_twice(natural_export):
    journal, capture, event = natural_export
    duplicate = deepcopy(event)
    duplicate["evidence"]["ref"] = "/test/run.sqlite#journal:901"
    journal.append(duplicate)
    point = next(point for point in capture["checkpoints"] if point["result"] == event["evidence"]["ref"])
    capture["checkpoints"].append({**point, "result": duplicate["evidence"]["ref"]})
    with pytest.raises(ValueError, match="实收事件重复计数"):
        export_record(journal, capture)


def test_accepts_two_native_events_from_the_same_drop(natural_export):
    journal, capture, row = natural_export
    proof = row["evidence"]
    final = proof["after"]
    first = deepcopy(final)
    first["seq"] -= 1
    first["inventory"]["items"][-1]["quantity"] = 5
    first["wood_pickups"]["events"][0]["quantity"] = 5
    first["pickups"] = [{**proof["before"]["pickups"][0], "quantity": 7, "chunk_count": 3}]
    final["wood_pickups"]["events"] = [
        first["wood_pickups"]["events"][0], {**final["wood_pickups"]["events"][0], "event_id": 2, "quantity": 7},
    ]
    proof["after"] = first
    second = {**row, "evidence": {**proof, "ref": "/test/run.sqlite#journal:901", "event_ids": [2],
                                  "before": first, "after": final}}
    journal.insert(journal.index(row) + 1, second)
    point = next(point for point in capture["checkpoints"] if point["result"] == proof["ref"])
    capture["checkpoints"].append({**point, "result": second["evidence"]["ref"]})
    export = export_record(journal, capture)
    assert [entry["evidence"]["drop_id"] for entry in export["records"] if entry["status"] == WOOD_PICKUP] == [
        "native-wood-guid", "native-wood-guid",
    ]


def test_rejects_inferred_pickup_when_bridge_has_no_native_events(natural_export):
    journal, capture, row = natural_export
    for side in ("before", "after"):
        del row["evidence"][side]["wood_pickups"]
    with pytest.raises(ValueError, match="缺少桥端原生木材实收记录"):
        export_record(journal, capture)


def test_rejects_native_pickup_across_evicted_events(natural_export):
    journal, capture, row = natural_export
    after = row["evidence"]["after"]["wood_pickups"]
    after["dropped_through"] = 1
    after["events"][0]["event_id"] = 2
    with pytest.raises(ValueError, match="原生实收区间缺失"):
        export_record(journal, capture)


def test_rejects_native_event_without_source(natural_export):
    journal, capture, row = natural_export
    row["evidence"]["after"]["wood_pickups"]["events"][0]["source_operation_id"] = None
    with pytest.raises(ValueError, match="实收的木材 GUID"):
        export_record(journal, capture)


@pytest.mark.parametrize(("floor", "retained", "receipts", "rewrite", "accepted"), [
    pytest.param(0, None, ((1, 5), (2, 7)), False, True, id="same-guid-two-receipts"),
    pytest.param(0, 2, ((3, 12),), False, False, id="retained-window-gap"),
    pytest.param(0, 1, ((3, 12),), False, False, id="new-window-gap"),
    pytest.param(0, 1, ((2, 12),), True, False, id="rewritten-overlap"),
    pytest.param(1, 2, ((3, 12),), False, True, id="continuous-after-eviction"),
])
def test_acceptance_uses_actual_wood_pickup_journal(host_export, tmp_path, floor, retained, receipts, rewrite, accepted):
    journal, capture = host_export
    checkpoint = next(point for point in capture["checkpoints"] if point["phase"] == "wood")
    index = next(i for i, row in enumerate(journal) if row["evidence"]["ref"] == checkpoint["result"])
    original = journal[index - 1]["evidence"]
    target = original["arguments"]["target"]
    frame = deepcopy(original["before"])
    frame["seq"] -= 2
    frame["tiles"] = [Tile(TileRef(**target), TileKind.OBSTACLE, False, False, None, obstacle="tree").to_dict()]
    ledger = {"dropped_through": floor, "events": []}
    frame.update(pickups=[], wood_pickups=ledger)
    pending = False
    writes = []
    arrivals = iter(receipts)

    async def decide(state, plan, records, read):
        nonlocal pending
        if not writes:
            return PlannedAction("m1", "farm_clear", {"target": target, "obstacle": "tree"})
        if state["pickups"]:
            pending = True
            return PlannedAction("m1", "move_to", {"target": target}, metadata={"wood_drop_id": "native-guid"})
        return None

    async def call(tool, args):
        nonlocal pending
        if tool == "observe":
            if pending:
                pending = False
                drop, = frame["pickups"]
                event_id, amount = next(arrivals)
                remaining = drop["quantity"] - amount
                frame["inventory"]["items"] = [
                    row for row in frame["inventory"]["items"] if row["item_id"] != WOOD
                ] + [InventoryItem(WOOD, WOOD, 12 - remaining, 6, 0).to_dict()]
                frame["pickups"] = [{**drop, "quantity": remaining, "chunk_count": remaining}] if remaining else []
                if rewrite:
                    ledger["events"][0]["quantity"] = 2
                ledger["events"].append(receipt(event_id, amount))
            frame["seq"] += 1
            return {"ok": True, "observation": deepcopy(frame)}
        assert tool == "farm_clear", "自然入包后不应向陈旧目标发送移动"
        writes.append(args)
        frame["tiles"][0].update(obstacle=None, kind="soil")
        frame["pickups"] = [{"id": "native-guid", "target": target, "item_id": WOOD, "quality": 0,
                             "quantity": 12, "chunk_count": 12, **source()}]
        if retained is not None:
            ledger["events"].append({**receipt(retained, 1), "drop_id": "other-drop"})
        return {"operation_id": args["operation_id"], "session_id": args["session_id"],
                "control_epoch": args["control_epoch"], "status": "succeeded", "reason": "completed"}

    def source():
        return {"source_operation_id": writes[0]["operation_id"], "source_target": target, "origin": "tree"}

    def receipt(event_id, amount):
        return {"event_id": event_id, "drop_id": "native-guid", "farmer_id": "farmer",
                "item_id": WOOD, "quality": 0, "quantity": amount, **source()}

    loop = SeasonLoop(call, tmp_path / "wood.sqlite", run_id="run", decide=decide, observe_interval=0)
    assert asyncio.run(loop.run(journal[0]["evidence"]["goals"]))["status"] == "completed"
    actual = loop.records()
    pickups = [row for row in actual if row["status"] == WOOD_PICKUP]
    assert len(pickups) == len(receipts)
    assert all(row["operation_id"] is None and row["evidence"]["drop_id"] == "native-guid" for row in pickups)

    # The surrounding M1 steps are the independent fixture's. The wood segment is unmodified SQLite readback.
    records = journal[:index - 1] + actual[1:-1] + journal[index + 1:]
    capture["checkpoints"].remove(checkpoint)
    for row in pickups:
        capture["checkpoints"].append({
            "phase": "wood", "ref": "synthetic MCP arrival", "result": row["evidence"]["ref"],
        })
    if not accepted:
        proof = pickups[0]["evidence"]
        assert proof["origin"] is None and proof["source_operation_id"] is None and "event_ids" not in proof
        with pytest.raises(ValueError, match="原清障来源"):
            export_record(records, capture)
    else:
        assert [row["evidence"]["event_ids"] for row in pickups] == [[event_id] for event_id, _ in receipts]
        projected = [row for row in export_record(records, capture)["records"] if row["status"] == WOOD_PICKUP]
        assert [row["evidence"]["drop_id"] for row in projected] == ["native-guid"] * len(receipts)
        assert [row["evidence"]["after"]["wood_pickups"]["events"][-1]["quantity"]
                for row in projected] == [amount for _, amount in receipts]


def test_export_reports_all_missing_checkpoints(host_export):
    journal, capture = host_export
    capture["checkpoints"] = [point for point in capture["checkpoints"] if point["phase"] not in ("claim_retry", "resume")]
    with pytest.raises(ValueError, match="claim_retry, resume"):
        export_record(journal, capture)


@pytest.mark.parametrize("key", ["ingress", "interventions"])
def test_export_requires_independent_audit_logs(host_export, key):
    journal, capture = host_export
    del capture[key]
    with pytest.raises(ValueError, match=key):
        export_record(journal, capture)


def test_export_rejects_a_source_from_another_save(host_export):
    journal, capture = host_export
    next(iter(capture["observations"].values()))["save_key"] = "chest-fixture-save"
    with pytest.raises(ValueError, match="快照身份"):
        export_record(journal, capture)


def test_export_rejects_journals_spliced_across_runs(host_export):
    journal, capture = host_export
    journal[-1]["run_id"] = "different-run"
    with pytest.raises(ValueError, match="不同运行"):
        export_record(journal, capture)


def test_export_rejects_missing_spring_two_snapshot_even_with_metric(host_export):
    journal, capture = host_export
    result = journal[-1]
    assert result["evidence"]["tool"] == "farm_water"
    del result["evidence"]["after"]
    result["evidence"]["metrics"] = {"spring_2_reached": True, "spring_2_parsnip_tiles_watered": 1}
    with pytest.raises(ValueError, match="缺少原始快照"):
        export_record(journal, capture)


def test_export_requires_water_change_on_actual_spring_two_action_target(host_export):
    journal, capture = host_export
    journal[-2]["evidence"]["arguments"]["target"]["y"] = 30
    with pytest.raises(ValueError, match="操作目标缺少干到湿"):
        export_record(journal, capture)


@pytest.mark.parametrize("item_id", [SEED, WOOD, CHEST, "(O)24"])
def test_rejects_preloaded_inventory(run, item_id):
    evidence(run, "start")["after"]["inventory"]["items"] = [
        InventoryItem(item_id, "预置物资", 1, 0, 0).to_dict(),
    ]
    with pytest.raises(ValueError, match="开局背包"):
        validate_record(run)


@pytest.mark.parametrize("field", ["save_key", "session_id", "farmer_id"])
def test_rejects_spliced_observations(run, field):
    snapshot = evidence(run, "withdraw")["after"]
    (snapshot["player"] if field == "farmer_id" else snapshot)[field] = "other"
    with pytest.raises(ValueError, match="快照身份"):
        validate_record(run)


@pytest.mark.parametrize(("phase", "field", "value", "message"), [
    ("claim", "tool", "chest_transfer", "礼盒"),
    ("claim_retry", "host_restarted", False, "重启"),
    ("wood", "origin", "bought", "自然木材"),
    ("deposit", "after", {}, "快照"),
    ("sleep", "tool", "date_edit", "睡眠"),
    ("resume", "trigger", "new_instruction", "春2"),
])
def test_rejects_invalid_evidence(run, phase, field, value, message):
    evidence(run, phase)[field] = value
    with pytest.raises(ValueError, match=message):
        validate_record(run)


@pytest.mark.parametrize(("change", "message"), [
    ("dry", "15 格"),
    ("duplicate", "重复坐标"),
    ("other_frame", "同帧"),
    ("preplanted", "播种前"),
    ("dead", "15 格"),
])
def test_rejects_false_crop_completion(run, change, message):
    crop = evidence(run, "crop")
    tiles = crop["after"]["tiles"]
    if change == "dry":
        tiles[0]["watered"] = False
    elif change == "duplicate":
        tiles[0] = tiles[1]
    elif change == "other_frame":
        tiles[0]["same_frame"] = False
    elif change == "dead":
        tiles[0]["crop"]["dead"] = True
    else:
        crop["before"]["tiles"][0]["crop"] = tiles[0]["crop"]
    with pytest.raises(ValueError, match=message):
        validate_record(run)


def test_rejects_success_receipt_without_crop_readback(run):
    crop = evidence(run, "crop")
    crop["receipt"] = {"status": "succeeded"}
    crop["after"]["tiles"] = []
    with pytest.raises(ValueError, match="15 格"):
        validate_record(run)


def test_rejects_extra_instruction(run):
    run["ingress"].append({"source_text": "继续", "ref": "user-message-2"})
    with pytest.raises(ValueError, match="一次"):
        validate_record(run)


def test_rejects_manual_intervention(run):
    run["interventions"].append({"kind": "manual_water"})
    with pytest.raises(ValueError, match="干预"):
        validate_record(run)


def test_rejects_date_without_new_game_effect(run):
    evidence(run, "resume")["after"]["tiles"] = evidence(run, "resume")["before"]["tiles"]
    with pytest.raises(ValueError, match="春2"):
        validate_record(run)


def test_rejects_double_claim_after_restart(run):
    evidence(run, "claim_retry")["after"]["inventory"]["items"][0]["quantity"] = 30
    with pytest.raises(ValueError, match="礼盒"):
        validate_record(run)


def test_rejects_claim_while_original_gift_remains(run):
    claim = evidence(run, "claim")
    claim["after"]["interactions"] = claim["before"]["interactions"]
    with pytest.raises(ValueError, match="礼盒"):
        validate_record(run)


def test_rejects_wood_gap_and_incorrect_crafting_cost(run):
    craft = evidence(run, "craft")
    craft["before"]["inventory"]["items"][0]["quantity"] = 52
    with pytest.raises(ValueError, match="实扣 50 木"):
        validate_record(run)
    craft["before"]["inventory"]["items"][0]["quantity"] = 51
    craft["after"]["inventory"]["items"][0]["quantity"] = 2
    with pytest.raises(ValueError, match="实扣 50 木"):
        validate_record(run)


def test_rejects_reused_chest(run):
    place = evidence(run, "place")
    place["before"]["interactions"] = place["after"]["interactions"]
    with pytest.raises(ValueError, match="空置"):
        validate_record(run)


def test_rejects_withdrawal_from_another_chest(run):
    state = evidence(run, "withdraw")["after"]["menu_state"]
    state["container"]["target"] = TileRef("Farm", 1, 1).to_dict()
    with pytest.raises(ValueError, match="同一个新箱"):
        validate_record(run)


def test_rejects_unbalanced_transfer(run):
    evidence(run, "withdraw")["after"]["inventory"]["items"][0]["quantity"] = 2
    with pytest.raises(ValueError, match="不守恒"):
        validate_record(run)


def test_rejects_reused_frame(run):
    sleep = evidence(run, "sleep")
    sleep["after"]["seq"] = sleep["before"]["seq"]
    with pytest.raises(ValueError, match="更新的后态"):
        validate_record(run)


@pytest.mark.parametrize("fault", [None, "missing_proof", "receipt", "source_receipt", "wrong_events", "wrong_quantity"])
def test_exports_craft_and_native_wood_as_one_observation(natural_export, fault):
    journal, capture, event = natural_export
    wood = event["evidence"]
    source_id = wood["source_operation_id"]
    source_intent = next(row for row in journal if row["operation_id"] == source_id and row["status"] == "intent")
    target = source_intent["evidence"]["arguments"]["target"]
    craft = next(row for row in journal if row["status"] == "intent" and row["evidence"]["tool"] == "farm_craft")
    result = next(row for row in journal if row["operation_id"] == craft["operation_id"] and row["status"] == "verified")
    before, after = craft["evidence"]["before"], result["evidence"]["after"]
    craft["evidence"]["arguments"].update(recipe="Chest", cooking=False)
    previous = wood["after"]["wood_pickups"]
    before["wood_pickups"] = deepcopy(previous)
    native = {**previous["events"][0], "event_id": 2, "quantity": 1}
    after["wood_pickups"] = {"dropped_through": 0, "events": [*deepcopy(previous["events"]), native]}

    # Pickup adds one more wood throughout the later chest round trip.
    for row in journal[journal.index(result):]:
        for key in ("before", "after"):
            frame = row["evidence"].get(key)
            if frame:
                material = next((item for item in frame["inventory"]["items"] if item["item_id"] == WOOD), None)
                if material:
                    material["quantity"] += 1
                else:
                    frame["inventory"]["items"].append(InventoryItem(WOOD, "Wood", 1, 1, 0).to_dict())

    def add_receipt(intent, proof):
        receipt = {
            **{key: intent["evidence"]["arguments"][key] for key in ("operation_id", "session_id", "control_epoch")},
            **proof,
        }
        row = {**intent, "status": "receipt",
               "evidence": {"ref": f"receipt-{intent['operation_id']}", "receipt": receipt}}
        journal.insert(journal.index(intent) + 1, row)
        return receipt

    clear_receipt = add_receipt(source_intent, {"status": "partial", "target": target})
    receipt = add_receipt(craft, {
        "status": "succeeded", "before": {"ingredients": {"388": 51}},
        "after": {"recipe": "Chest", "cooking": False, "consumed": {"388": 50}, "item_id": CHEST, "gained": 1},
    })
    pickup = {key: wood[key] for key in ("source_operation_id", "origin", "drop_id")}
    pickup.update(source_target=target, event_ids=[2], quantity=1)
    result["evidence"]["craft_wood_pickup"] = pickup
    if fault == "missing_proof":
        result["evidence"].pop("craft_wood_pickup")
    elif fault == "receipt":
        receipt["after"]["consumed"]["388"] = 49
    elif fault == "source_receipt":
        clear_receipt["target"] = {**target, "x": 0}
    elif fault == "wrong_events":
        pickup["event_ids"] = [1]
    elif fault == "wrong_quantity":
        pickup["quantity"] = 2
    original = deepcopy((journal, capture))
    if fault:
        with pytest.raises(ValueError):
            export_record(journal, capture)
    else:
        projected = evidence(export_record(journal, capture), "craft")
        assert projected["before"] == before and projected["after"] == after
        assert projected["craft_wood_pickup"]["event_ids"] == [2]
        assert projected["craft_wood_pickup"]["receipt"] == receipt
    assert (journal, capture) == original
