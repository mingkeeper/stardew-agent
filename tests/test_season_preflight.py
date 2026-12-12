from pathlib import Path

from stardew_agent.season.contracts import (
    MINE_COAL_METRIC, MOUNTAIN_FISH_METRIC, PURCHASED_CROPS_METRIC, PURCHASED_PLANTING_METRIC, SPRING_12, SPRING_13,
    SPRING_13_STRAWBERRY_METRIC,
    SPRING_28, SPRING_FORAGING_METRIC, STRAWBERRY_ROUNDS_METRIC, SUMMER_1, SUMMER_1_RELOAD_METRIC, SeasonPlan,
)
from stardew_agent.season.preflight import preflight_season
from stardew_agent.season.progress import unsupported_goal_metrics
from stardew_agent.season.wood_progress import WOOD_METRIC


def spring(day):
    return f"Spring {day}, Year 1"


def goal(name, metric, deadline, value=True, operator="eq", *, priority=1):
    return {"id": name, "deadline": deadline, "priority": priority, "prerequisites": [], "alternatives": [],
            "success": [{"metric": metric, "operator": operator, "value": value}]}


def plan(goals, **options):
    return SeasonPlan.model_validate({
        "source_text": "原文", "start_date": spring(1), "end_date": SUMMER_1,
        "goals": goals, "unrecognized": [], "constraints": [], **options,
    })


def original_guide_plan():
    guide = Path(__file__).parent / "fixtures" / "spring5_original_guide.txt"
    return plan([
        goal("gift", "parsnip_seeds_claimed", spring(1), 15),
        goal("plant", "parsnip_tiles_planted", spring(1), 15),
        goal("water", "parsnip_tiles_watered", spring(1), 15),
        goal("craft", "wood_chests_crafted", spring(1), 1),
        goal("place", "wood_chests_placed", spring(1), 1),
        goal("transfer", "chest_round_trips", spring(1), 1),
        goal("wood", WOOD_METRIC, spring(1), 50, "gte"),
        goal("day_two", "spring_2_reached", spring(2)),
        goal("second_water", "spring_2_parsnip_tiles_watered", spring(2), 1, "gte"),
        goal("willy", "bamboo_pole_received", spring(2)),
        goal("harvest", "spring_5_original_parsnips_harvested", spring(5)),
        goal("center", "community_center_intro_completed", spring(5)),
        goal("catch_income", "unsupported_fishing_income", spring(2)),
        goal("stock", "unsupported_spring_seed_purchase", spring(4)),
        goal("purchased_crops", "unsupported_plant_spring_purchases", spring(4)),
        goal("keep_one", "unsupported_retain_one_of_each_crop_fish_forage", SPRING_28),
        goal("materials", "unsupported_conditional_copper_coal", spring(5)),
        goal("festival", "unsupported_strawberry_seeds_purchased_and_planted", SPRING_13),
        goal("rounds", STRAWBERRY_ROUNDS_METRIC, SPRING_28, 2, "gte"),
        goal("upgrades", "unsupported_ordered_tool_upgrades_without_missed_watering", SPRING_28),
        goal("closeout", "unsupported_guide_inventory_closeout", SPRING_28),
        goal("reserve", "unsupported_unquantified_summer_seed_reserve", SPRING_28),
        goal("summer", "unsupported_summer_reload", SUMMER_1),
    ], source_text=guide.read_text(encoding="utf-8"),
        constraints=["每种作物、鱼和采集物至少保留一份"],
        unrecognized=["钓鱼收益标准、地点与鱼获数量未定，未授权出售", "春种预算和最低留款未定"])


def test_original_guide_keeps_23_goals_and_surfaces_spring2_income_first():
    original = original_guide_plan()
    before = original.model_dump()
    result = preflight_season(original, game_date=spring(1))
    assert original.model_dump() == before
    assert len(result["goals"]) == len(original.goals) == 23
    for declared, diagnostic in zip(original.goals, result["goals"], strict=True):
        assert {key: diagnostic[key] for key in declared.model_dump()} == declared.model_dump()
        assert diagnostic["unsupported_metrics"] == unsupported_goal_metrics(original, declared)
    assert result["first_gap"] == {"date": spring(2), "goal_ids": ["catch_income"], "past_deadline": False}
    assert {row["id"] for row in result["stages"]} == {"opening", "spring_farm", "community_center"}
    statuses = {row["id"]: row["status"] for row in result["goals"]}
    assert statuses["wood"] == "runtime_check"
    assert statuses["stock"] == "unsupported"
    assert statuses["rounds"] == "needs_input"
    assert result["unrecognized"] == original.unrecognized and result["constraints"] == original.constraints
    assert result["season_completion"] == "not_evaluated"


def test_missing_bookings_distinguish_derived_values_and_user_decisions():
    document = plan([
        goal("stock", "shopping_targets_met", spring(4)),
        goal("plant", PURCHASED_CROPS_METRIC, spring(4), priority=2),
        goal("fish", MOUNTAIN_FISH_METRIC, None, 1, "gte"),
        goal("coal", MINE_COAL_METRIC, spring(5), 3, "gte"),
        goal("festival", SPRING_13_STRAWBERRY_METRIC, SPRING_13),
        goal("summer", SUMMER_1_RELOAD_METRIC, SUMMER_1),
    ])
    result = preflight_season(document, game_date=spring(5))
    assert result["stages"] == []
    assert result["first_gap"] == {"date": spring(4), "goal_ids": ["stock", "plant"], "past_deadline": True}
    assert result["undated_gap_goal_ids"] == ["fish"]
    rows = {row["id"]: row for row in result["goals"]}
    assert all(row["status"] == "needs_input" for row in rows.values())
    assert rows["stock"]["inputs"] == rows["plant"]["inputs"] == [
        {"field": "shopping.targets", "source": "plan_or_shopping_preview"},
    ]
    assert rows["fish"]["inputs"] == [{"field": "fishing.outing_date", "source": "user_decision"}]
    assert "shipping" not in str(rows["fish"])
    assert {"spring_daily_until", "spring13_festival.budget", "late_spring_until", "summer1_reload_goal_id"} <= {
        item["field"] for item in rows["summer"]["inputs"]
    }


def test_explicit_plan_uses_runtime_conditions_without_new_authorization():
    document = plan([
        goal("stock", "shopping_targets_met", spring(4)),
        goal("fish", MOUNTAIN_FISH_METRIC, spring(4), 1, "gte"),
        goal("bundle", SPRING_FORAGING_METRIC, spring(6)),
        goal("festival", SPRING_13_STRAWBERRY_METRIC, SPRING_13),
        goal("rounds", STRAWBERRY_ROUNDS_METRIC, SPRING_28, 2, "gte"),
        goal("summer", SUMMER_1_RELOAD_METRIC, SUMMER_1),
    ], shopping={"goal_id": "stock", "targets": {"(O)473": 1}, "budget": 0, "reserve_gold": 0},
        fishing={"goal_id": "fish", "outing_date": spring(2), "ship_surplus": False},
        spring_daily_until=SPRING_12, spring13_festival={"goal_id": "festival", "budget": 50, "reserve_gold": 0},
        late_spring_until=SPRING_28, summer1_reload_goal_id="summer")
    result = preflight_season(document)
    assert result["first_gap"] is None
    assert all(row["status"] == "runtime_check" and not row["inputs"] for row in result["goals"])
    stages = {row["id"]: row for row in result["stages"]}
    assert stages["fishing"]["outing_dates"] == [spring(2)]
    assert "settlement_evidence" not in stages["fishing"]["runtime_reads"]
    assert stages["spring_foraging"]["goal_ids"] == ["bundle"]
    assert stages["spring_daily"]["through"] == SPRING_12
    assert stages["spring_closeout"]["through"] == SPRING_28
    assert "wallet" in stages["summer1_reload"]["runtime_reads"]
    assert result["season_completion"] == "not_evaluated"


def test_minimum_purchase_and_planting_only_are_runtime_checks():
    document = plan([
        goal("stock", "shopping_targets_met", spring(4)),
        goal("plant", PURCHASED_PLANTING_METRIC, spring(4), priority=2),
    ], shopping={"goal_id": "stock", "targets": {"(O)473": 1}, "budget": None,
                 "reserve_gold": None, "minimum_mode": "buy"})
    result = preflight_season(document)
    assert result["first_gap"] is None
    assert all(row["status"] == "runtime_check" and row["inputs"] == [] for row in result["goals"])
    stages = {row["id"]: row for row in result["stages"]}
    assert stages["spring_farm"]["goal_ids"] == ["plant"]
    assert stages["shopping"]["minimum_mode"] == "buy"


def test_missing_and_unsupported_conditions_coexist_without_executing_a_partial_goal():
    combined = goal("mixed", "shopping_targets_met", spring(4))
    combined["success"].append({"metric": "unsupported_other", "operator": "eq", "value": True})
    result = preflight_season(plan([combined]))
    [row] = result["goals"]
    assert row["status"] == "unsupported"
    assert row["unmapped_metrics"] == ["unsupported_other"]
    assert row["inputs"] and not result["stages"]
    assert row["success"] == combined["success"]


def test_an_undated_unrecognized_plan_does_not_invent_a_deadline():
    result = preflight_season(plan([goal("other", "unsupported_other", None)], unrecognized=["待明确"]),
                              game_date=spring(13))
    assert result["first_gap"] is None
    assert result["undated_gap_goal_ids"] == ["other"]
    assert result["unrecognized"] == ["待明确"]
