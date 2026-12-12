from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season.progress import summarize_progress


DAY_ONE, DAY_TWO = "Spring 1, Year 1", "Spring 2, Year 1"
SCOPE = {"run_id": "r", "save_id": "s", "farmer_id": "f"}
TARGETS = {"(O)473": 1, "(O)474": 1, "(O)475": 2}


def plan(*checks, budget=262, reserve=238, deadline=DAY_TWO):
    return SeasonPlan.model_validate({
        "source_text": "把青豆、花椰菜、马铃薯种子补到目标量。", "start_date": DAY_ONE, "end_date": None,
        "unrecognized": [], "constraints": [],
        "goals": [{"id": "purchase", "deadline": deadline, "priority": 1, "prerequisites": [], "alternatives": [],
                   "success": [{"metric": metric, "operator": operator, "value": value} for metric, operator, value in checks]}],
        "shopping": {"goal_id": "purchase", "targets": TARGETS, "budget": budget, "reserve_gold": reserve},
    })


def journal(goal_plan, *, existing=False):
    def snapshot(seq, wallet, stock, *, date=DAY_TWO, menu=None):
        return {"save_key": "s", "player": {"farmer_id": "f"}, "seq": seq, "game_date": date,
                "session_id": "session", "control_epoch": 0, "wallet": wallet,
                "map_id": "SeedShop" if menu is not None else "Town", "menu_state": menu,
                "inventory": {"items": [{"item_id": item, "quantity": count, "quality": 0} for item, count in stock.items()]}}

    def row(status, seq, *, date=DAY_TWO, goal_id=None, operation_id=None, metadata=None, **evidence):
        return {**SCOPE, "mode": "synthetic", "status": status, "game_date": date, "goal_id": goal_id,
                "operation_id": operation_id, "metadata": metadata or {}, "evidence": {"ref": f"log#{seq}", **evidence}}

    stock, wallet = dict(TARGETS) if existing else {}, 500
    rows = [row("started", 1, date=DAY_ONE, goals=goal_plan.model_dump(mode="json"),
                after=snapshot(1, wallet, stock, date=DAY_ONE))]
    round_metadata = {"purchase_round": {"operation_id": "r:shopping:purchase", "opening_wallet": wallet,
                                          "targets": TARGETS, "budget": goal_plan.shopping.budget,
                                          "reserve_gold": goal_plan.shopping.reserve_gold}}
    for seq, ((seed, count), price) in enumerate(zip(TARGETS.items(), (57, 83, 61)) if not existing else (), 1):
        operation = f"buy-{seq}"
        menu = {"id": "shop", "shop": {"currency": 0, "entries": [
            {"id": seed, "item_id": seed, "quality": 0, "price": price},
        ]}}
        args = {"offer_id": seed, "menu_id": "shop", "quantity": count, "expected_unit_price": price,
                "session_id": "session", "control_epoch": 0, "operation_id": operation}
        rows.append(row("intent", 2 * seq, goal_id="purchase", operation_id=operation, metadata=round_metadata,
                        before=snapshot(2 * seq, wallet, stock, menu=menu), tool="shop_buy", arguments=args))
        stock[seed] = count
        wallet -= price * count
        rows.append(row("verified", 2 * seq + 1, goal_id="purchase", operation_id=operation, metadata=round_metadata,
                        after=snapshot(2 * seq + 1, wallet, stock, menu=menu), tool="shop_buy",
                        verified_by="observation", metrics={}))
    rows.append(row("completed", 9, after=snapshot(9, wallet, stock)))
    return rows


def progress(goal_plan, rows, day=DAY_TWO):
    return summarize_progress(goal_plan, rows, **SCOPE, game_date=day)


def test_three_purchases_deduplicate_recovered_operations_and_keep_exact_legacy_conditions():
    goal_plan = plan(("unsupported_pierre_shopping_completed", "eq", True),
                     ("unsupported_inventory_potato_seeds", "gte", 2), ("unsupported_shopping_gold_spent", "lte", 262),
                     ("unsupported_gold_after_shopping", "gte", 238))
    rows = journal(goal_plan)
    repeated = deepcopy(rows[2])
    repeated["evidence"]["ref"] = "log#repeated"
    result = progress(goal_plan, rows + [deepcopy(rows[1]), repeated])
    assert result["goals"][0]["status"] == "achieved"
    proof = result["shopping"]["evidence"]["evidence"]
    assert proof["operation_ids"] == ["buy-1", "buy-2", "buy-3"]
    assert proof["metrics"]["unsupported_shopping_gold_spent"] == 262
    assert progress(goal_plan, rows, DAY_ONE)["goals"][0]["status"] == "pending"


def test_three_purchases_stay_achieved_using_checkout_before_later_inventory_changes():
    goal_plan = plan(("shopping_targets_met", "eq", True))
    rows = journal(goal_plan)
    checkout = deepcopy(rows[-1])
    checkout.update(status="observed", operation_id="close", metadata={"purchase_departure": "r:shopping:purchase"})
    checkout["evidence"].update(tool="menu_close", verified_by="observation")
    checkout["evidence"]["after"]["seq"] = 8
    rows.insert(-1, checkout)
    rows[-1]["evidence"]["after"]["inventory"]["items"].append({"item_id": "(O)145", "quantity": 1, "quality": 0})
    rows[-1]["evidence"]["after"]["wallet"] += 50
    result = progress(goal_plan, rows)
    assert result["goals"][0]["status"] == "achieved"
    assert result["shopping"]["evidence"]["evidence"]["operation_ids"] == ["buy-1", "buy-2", "buy-3"]


@pytest.mark.parametrize(("condition", "expected"), [
    (("unsupported_plant_seeds", "eq", True), "unsupported"),
    (("unsupported_inventory_potato_seeds", "gte", 3), "pending"),
    (("spring_2_reached", "eq", True), "pending"),
])
def test_purchase_evidence_does_not_complete_extra_conditions(condition, expected):
    goal_plan = plan(("shopping_targets_met", "eq", True), condition)
    result = progress(goal_plan, journal(goal_plan))
    assert result["shopping"]["status"] == "achieved"
    assert result["goals"][0]["status"] == expected


def test_existing_stock_is_confirmed_at_zero_spend_with_no_shop_visit_claim():
    goal_plan = plan(("shopping_targets_met", "eq", True), ("unsupported_shopping_gold_spent", "eq", 0))
    rows = journal(goal_plan, existing=True)
    result = progress(goal_plan, rows)
    assert result["goals"][0]["status"] == "achieved"
    assert result["shopping"]["evidence"]["evidence"]["operation_ids"] == []
    assert result["shopping"]["evidence"]["evidence"]["metrics"]["unsupported_pierre_shopping_completed"] is False
    assert progress(goal_plan, rows[1:])["goals"][0]["status"] == "pending"


@pytest.mark.parametrize("break_proof", [
    lambda rows: rows.pop(2),
    lambda rows: rows.pop(),
    lambda rows: rows[2].update(farmer_id="other"),
    lambda rows: rows[2].update(run_id="other"),
    lambda rows: rows[2].update(save_id="other"),
    lambda rows: rows[2].update(goal_id="other"),
    lambda rows: rows[2]["evidence"]["after"].update(save_key="other"),
    lambda rows: rows[2]["evidence"].update(verified_by="receipt"),
    lambda rows: rows[2]["evidence"].pop("ref"),
    lambda rows: rows[2].update(mode="live"),
    lambda rows: rows[2].update(metadata={"purchase_round": {"operation_id": "other"}}),
    lambda rows: rows[1]["evidence"]["before"]["menu_state"]["shop"]["entries"][0].update(price=1),
    lambda rows: rows[-1]["evidence"]["after"]["inventory"]["items"].pop(),
    lambda rows: rows[-1]["evidence"]["after"].update(wallet=237),
    lambda rows: rows.append({**deepcopy(rows[2]), "metadata": {}}),
])
def test_missing_mismatched_or_short_purchase_evidence_stays_pending(break_proof):
    goal_plan = plan(("shopping_targets_met", "eq", True))
    rows = journal(goal_plan)
    break_proof(rows)
    # A verified receipt metric alone cannot substitute for the derived shopping result.
    verified = next(row for row in rows if row["status"] == "verified")
    verified["evidence"]["metrics"]["shopping_targets_met"] = True
    result = progress(goal_plan, rows)
    assert result["shopping"]["status"] == "pending"
    assert result["goals"][0]["status"] == "pending"


@pytest.mark.parametrize("bounds", [{"budget": 261}, {"reserve": 239}, {"deadline": DAY_ONE}])
def test_cost_reserve_and_deadline_are_required(bounds):
    goal_plan = plan(("shopping_targets_met", "eq", True), **bounds)
    result = progress(goal_plan, journal(goal_plan))
    assert result["achieved"] == 0
    assert result["shopping"]["status"] == ("overdue" if "deadline" in bounds else "pending")
