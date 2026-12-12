import itertools
from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season.progress import summarize_progress
from stardew_agent.season.wood_progress import WOOD_METRIC
from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_spring_daily import _require_due_work

DAY = "Spring 1, Year 1"
DAY5 = "Spring 5, Year 1"
WOOD = "(O)388"
CHEST = "(BC)130"
SOURCE = {"map_id": "Farm", "x": 60, "y": 18}
TARGET = {**SOURCE, "x": 61}
BLOCKER = {**TARGET, "y": 19}
GOAL = "gather"
SCOPE = {"run_id": "run", "save_id": "save", "farmer_id": "farmer"}
DESIRED = {"metric": WOOD_METRIC, "operator": "gte", "value": 50}


class Journal:
    def __init__(self, wood=0):
        self.rows = []
        self.seq = itertools.count(1)
        self.wood = wood
        self.events = []
        self.session = "first"
        self.date = DAY
        self.append("started", after=self.frame())

    def frame(self, *, picks=(), obstacle=None, chest=0):
        return {
            "save_key": "save", "session_id": self.session, "control_epoch": 0, "game_date": self.date,
            "map_id": "Farm", "seq": next(self.seq), "player": {"farmer_id": "farmer"},
            "inventory": {"items": [{"item_id": WOOD, "quality": 0, "quantity": self.wood}] + (
                [{"item_id": CHEST, "quality": 0, "quantity": chest}] if chest else [])},
            "pickups": list(picks),
            "tiles": [{**SOURCE, "same_frame": True, "obstacle": obstacle}],
            "wood_pickups": {"dropped_through": 0, "events": deepcopy(self.events)},
        }

    def append(self, status, operation=None, *, metadata=None, **details):
        row = {**SCOPE, "mode": "synthetic", "game_date": self.date, "goal_id": GOAL,
               "status": status, "operation_id": operation, "metadata": metadata or {},
               "evidence": {"ref": f"fixture:{len(self.rows) + 1}", **details}}
        self.rows.append(row)
        return row

    def args(self, operation, **extra):
        return {"operation_id": operation, "session_id": self.session, "control_epoch": 0, **extra}

    def pickup(self, amount, kind="natural"):
        clear = f"clear-{len(self.rows)}"
        clear_args = self.args(clear, target=SOURCE, obstacle="tree")
        self.append("intent", clear, tool="farm_clear", arguments=clear_args, before=self.frame(obstacle="tree"))
        clear_receipt = self.append("receipt", clear, receipt={**clear_args, "status": "succeeded"})
        self.append("observed", clear, tool="farm_clear", after=self.frame(), verified_by="observation")
        drop_id = f"drop-{clear}"
        source = {"source_operation_id": clear, "source_target": SOURCE, "origin": "tree"}
        drop = {**source, "id": drop_id, "target": TARGET, "item_id": WOOD, "quality": 0, "quantity": amount}
        missed_id = f"missed-{clear}"
        missed = {**drop, "id": missed_id, "target": BLOCKER, "quantity": 1}
        before = self.frame(picks=(drop, missed) if kind == "incidental" else (drop,))
        operation = f"action-{clear}"
        tool = "farm_craft" if kind == "craft" else "move_to"
        args = self.args(operation, recipe="Chest", cooking=False) if kind == "craft" else self.args(
            operation, target=BLOCKER if kind == "incidental" else TARGET,
        )
        receipt_row = None
        if kind != "natural":
            meta = {} if kind == "craft" else {"wood_drop_id": missed_id if kind == "incidental" else drop_id}
            self.append("intent", operation, tool=tool, before=before, arguments=args, metadata=meta)
            receipt_data = {**args, "status": "succeeded", "reason": "arrived", "position": args.get("target")}
            if kind == "blocked_move":
                receipt_data.update(status="failed", reason="unreachable")
            if kind == "craft":
                receipt_data.update(before={"ingredients": {"388": self.wood}}, after={
                    "recipe": "Chest", "cooking": False, "consumed": {"388": 50}, "item_id": CHEST, "gained": 1,
                })
            receipt_row = self.append("receipt", operation, receipt=receipt_data)
        event_id = len(self.events) + 1
        self.events.append({**source, "event_id": event_id, "drop_id": drop_id, "item_id": WOOD,
                            "farmer_id": "farmer", "quality": 0, "quantity": amount})
        self.wood += amount - (50 if kind == "craft" else 0)
        after = self.frame(picks=(missed,) if kind == "incidental" else (), chest=int(kind == "craft"))
        proof = {**source, "drop_id": drop_id, "event_ids": [event_id]}
        if kind == "natural":
            result = self.append("wood_pickup_observed", before=before, after=after, target=TARGET, **proof)
        elif kind == "incidental":
            self.append("wood_pickup_missed", operation, before=before, after=after, tool=tool, drop_id=missed_id,
                        next_target=BLOCKER, receipt=deepcopy(receipt_row["evidence"]["receipt"]))
            result = self.append("wood_pickup_observed", before=before, after=after, target=SOURCE,
                                 incidental_move_operation_id=operation, **proof)
        elif kind == "craft":
            result = self.append("verified", operation, tool=tool, after=after, verified_by="observation",
                                 metrics={"wood_chests_crafted": 1}, craft_wood_pickup={**proof, "quantity": amount})
        elif kind == "blocked_move":
            result = self.append("blocked", operation, tool=tool, after=after, target=TARGET, reason="unreachable")
        else:
            result = self.append("verified", operation, tool=tool, after=after, verified_by="observation", **proof)
        return before, result, clear_receipt, receipt_row


def plan_for(*checks):
    return SeasonPlan.model_validate({
        "source_text": "春一用斧头从树和树枝实收木材；春五再检查", "start_date": DAY, "end_date": DAY5,
        "goals": [{"id": GOAL, "deadline": DAY, "success": list(checks) or [DESIRED],
                   "priority": 1, "prerequisites": [], "alternatives": []}],
        "constraints": [], "unrecognized": [],
    })


def progress(journal, plan=None, *, day=DAY):
    return summarize_progress(plan or plan_for(), journal.rows, game_date=day, **SCOPE)


@pytest.mark.parametrize(("units", "status"), [(49, "pending"), (50, "achieved"), (54, "achieved")])
def test_verified_wood_quantity_and_day_gate(units, status):
    journal = Journal(wood=20)
    journal.pickup(units)
    answer = progress(journal)
    assert answer["wood_gathering"]["verified_quantity"] == units
    assert answer["goals"][0]["status"] == status
    journal.date = DAY5
    if units >= 50:
        _require_due_work(journal.frame(), plan_for(), journal.rows)
    else:
        with pytest.raises(SeasonPaused, match="spring_daily_work_pending"):
            _require_due_work(journal.frame(), plan_for(), journal.rows)


def test_distinct_bounded_windows_include_failed_move_and_craft_arrival():
    journal = Journal()
    journal.pickup(40, "move")
    journal.pickup(7)
    journal.pickup(4, "incidental")
    journal.pickup(2, "blocked_move")
    journal.pickup(1, "craft")
    answer = progress(journal)
    assert answer["wood_gathering"]["verified_quantity"] == 54
    assert [(row["kind"], row["quantity"]) for row in answer["wood_gathering"]["pickup_windows"]] == [
        ("move", 40), ("natural", 7), ("incidental", 4), ("blocked_move", 2), ("craft", 1),
    ]
    assert answer["goals"][0]["evidence"]["evidence"]["metrics"][WOOD_METRIC] == 51
    assert [row["status"] for row in journal.rows if row["status"] in {"blocked", "wood_pickup_missed"}] == [
        "wood_pickup_missed", "blocked",
    ]


@pytest.mark.parametrize("fault", ["origin", "source_receipt", "quantity", "gap", "farmer", "session",
                                   "event_ids", "early", "unknown_source", "foreign_run"])
def test_unproved_window_cannot_spend_opening_stock_or_complete_the_goal(fault):
    journal = Journal(wood=99)
    before, result, clear_receipt, _ = journal.pickup(54)
    proof = result["evidence"]
    event = proof["after"]["wood_pickups"]["events"][0]
    if fault == "origin":
        event["origin"] = "unknown"
    elif fault == "source_receipt":
        clear_receipt["evidence"]["receipt"]["target"] = TARGET
    elif fault == "quantity":
        event["quantity"] += 1
    elif fault == "gap":
        event["event_id"] = 2
        proof["event_ids"] = [2]
    elif fault == "farmer":
        event["farmer_id"] = "different"
    elif fault == "session":
        before["session_id"] = proof["after"]["session_id"] = "different"
    elif fault == "event_ids":
        proof["event_ids"] = [9]
    elif fault == "early":
        before["seq"] = 1
    elif fault == "unknown_source":
        event["source_operation_id"] = "unknown"
    elif fault == "foreign_run":
        clear_receipt["run_id"] = "different"
    answer = progress(journal)
    assert answer["wood_gathering"]["verified_quantity"] == 0
    assert answer["goals"][0]["status"] == "pending"


def test_deduplication_uses_session_and_keeps_partial_evidence():
    journal = Journal()
    _, result, _, _ = journal.pickup(24)
    journal.rows.append(deepcopy(result))
    assert progress(journal)["wood_gathering"]["verified_quantity"] == 24
    journal.session = "second"
    journal.seq = itertools.count(1)
    journal.events.clear()
    journal.pickup(26)
    answer = progress(journal)
    assert answer["wood_gathering"]["verified_quantity"] == 50
    assert [row["event_ids"] for row in answer["wood_gathering"]["pickup_windows"]] == [[1], [1]]


def test_future_pickup_is_excluded_and_late_evidence_stays_late():
    journal = Journal()
    journal.pickup(49)
    journal.date = DAY5
    journal.pickup(1)
    assert progress(journal)["wood_gathering"]["verified_quantity"] == 49
    answer = progress(journal, day=DAY5)
    assert answer["wood_gathering"]["verified_quantity"] == 50
    assert answer["goals"][0]["status"] == "achieved_late"


def test_mixed_conditions_require_actual_same_frame_proof():
    journal = Journal(wood=10)
    journal.pickup(49)
    _, result, _, _ = journal.pickup(1, "craft")
    check = {"metric": "wood_chests_crafted", "operator": "eq", "value": 1}
    plan = plan_for(DESIRED, check)
    assert progress(journal, plan)["goals"][0]["status"] == "achieved"
    result["evidence"]["metrics"]["wood_chests_crafted"] = 0
    journal.append("verified", "unrelated", after=journal.frame(chest=1),
                   metrics={"wood_chests_crafted": 1, WOOD_METRIC: 999})
    assert progress(journal, plan)["goals"][0]["status"] == "pending"


@pytest.mark.parametrize("kind", ["incidental", "blocked_move", "craft"])
def test_missing_or_mismatched_operation_proof_only_preserves_earlier_wood(kind):
    journal = Journal(wood=10)
    journal.pickup(49)
    _, _, _, receipt = journal.pickup(2, kind)
    if kind == "incidental":
        missed = next(row for row in journal.rows if row["status"] == "wood_pickup_missed")
        missed["evidence"].pop("next_target")
    elif kind == "blocked_move":
        receipt["evidence"]["receipt"]["reason"] = "unknown"
    else:
        receipt["evidence"]["receipt"]["after"]["consumed"]["388"] = 49
    answer = progress(journal)
    assert answer["wood_gathering"]["verified_quantity"] == 49
    assert answer["goals"][0]["status"] == "pending"


@pytest.mark.parametrize("check", [
    {"metric": WOOD_METRIC, "operator": "eq", "value": 50},
    {"metric": WOOD_METRIC, "operator": "gte", "value": 0},
    {"metric": "unsupported_wood_gathered_by_any_means", "operator": "gte", "value": 50},
])
def test_only_exact_positive_lower_bound_is_supported(check):
    journal = Journal()
    journal.pickup(54)
    assert progress(journal, plan_for(check))["goals"][0]["status"] == "unsupported"
