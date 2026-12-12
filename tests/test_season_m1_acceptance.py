"""M1 验收规则的合成正反例。"""

from copy import deepcopy

import pytest

from season_m1_acceptance import CHEST, DAY1, DAY2, SEED, WOOD, validate_record
from season_m1_export import export_record
from stardew_agent.contracts import Crop, Inventory, InventoryItem, Observation, PlayerState, Tile, TileKind, TileRef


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
        seq += 2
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
