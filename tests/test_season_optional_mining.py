"""Isolate the original optional goal and exercise a bounded outing on SeasonLoop."""

from dataclasses import replace
from pathlib import Path

import pytest

from stardew_agent.season.contracts import MINE_COPPER_METRIC, SeasonPlan
from stardew_agent.season.preflight import preflight_season
from stardew_agent.season_loop import SeasonLoop, SeasonPaused
from stardew_agent.season_optional_mining import OptionalMineWindow, make_optional_mine_policy
from stardew_agent.season_spring_daily import make_spring_daily_decider

from test_mcp_server import anyio_backend
from test_season_mine_outing import COAL, COPPER, MAP, PLAN, Outing, item, steps
from test_season_spring_daily import DATES, PLAN as DAILY, DailyWorld

pytestmark = pytest.mark.anyio

DAY = DATES[5]
GOAL = {**PLAN["goals"][1], "id": "conditional_mine", "success": [
    {"metric": "unsupported_conditional_copper_coal", "operator": "eq", "value": True},
]}
ORIGINAL_GUIDE = (Path(__file__).parent / "fixtures" / "spring5_original_guide.txt").read_text(encoding="utf-8")
SOURCE_CLAUSE = "有条件时下矿收铜和煤"
RAW = {**PLAN, "source_text": ORIGINAL_GUIDE, "goals": [GOAL]}
OPTIONAL = SeasonPlan.model_validate(RAW)
WINDOW = OptionalMineWindow("conditional_mine", DAY, 830, 1310, 3, 1300, 10, source_clause=SOURCE_CLAUSE)
TOOL = "(T)Pickaxe"


class OptionalMine(Outing):
    def __init__(self):
        super().__init__()
        self.opened = True
        self.pack_tool = True
        self.native_tool = True
        self.change_tool = False
        self.exit_known = True
        for row in self.nodes:
            row["remaining_durability"] = 2 if row["item_id"] == "(O)751" else 1

    async def call(self, tool, args):
        reply = await super().call(tool, args)
        if tool == "observe":
            state = reply["observation"]
            if self.opened is not None:
                state["social"]["progression"]["mine_entrance_open"] = self.opened
            if self.pack_tool:
                state["inventory"]["items"].append({**item(TOOL, 1), "slot": 3})
            if self.map == MAP and self.native_tool:
                state["mining"]["pickaxe"] = {"slot": 3, "item_id": TOOL, "hit_damage": 1,
                                              "stamina_per_hit_upper_bound": 2}
            if self.map == MAP and not self.exit_known:
                state["mining"].pop("transitions")
            if self.change_tool and self.seq >= 2:
                state["inventory"]["items"] = [row for row in state["inventory"]["items"] if row["item_id"] != TOOL]
        return reply


def host(world, path, window=WINDOW, following=None):
    decide, call, report = make_optional_mine_policy(world.call, OPTIONAL, run_id="optional", window=window)

    async def combined(state, plan, records, read):
        action = await decide(state, plan, records, read)
        if action is None and following is not None:
            return await following(state, plan, records, read)
        return action

    return SeasonLoop(call, path, run_id="optional", decide=combined, observe_interval=0), report


async def run(world, path, window=WINDOW, following=None):
    loop, report = host(world, path, window, following)
    result = await loop.run(OPTIONAL)
    return result, report(result, loop.records())


async def test_unconfigured_optional_goal_blocks_existing_daily_gate(tmp_path):
    world = DailyWorld()

    async def nothing(*_):
        return None

    loop = SeasonLoop(world.call, tmp_path / "original.sqlite", run_id="original", observe_interval=0,
                      decide=make_spring_daily_decider(nothing, schedule={DATES[6]: nothing}))
    plan = SeasonPlan.model_validate({**DAILY, **{key: RAW[key] for key in ("source_text", "goals")}})
    assert preflight_season(plan, game_date=DAY)["goals"][0]["status"] == "unsupported"
    result = await loop.run(plan)
    assert result["reason"] == "spring_daily_work_pending" and not world.daily_writes


@pytest.mark.parametrize(("case", "reason"), [
    ("closed", "mine_entrance_blocked"), ("tool_missing", "mine_optional_pickaxe_missing"),
    ("energy", "mine_materials_energy_limit"), ("clock", "mine_materials_time_limit"),
    ("no_hits", "mine_materials_hit_budget"), ("unknown", "mine_entrance_unknown"),
    ("early", "mine_optional_window_not_started"), ("lost_tool", "mine_optional_preflight_changed"),
])
async def test_observed_negative_and_unknown_have_distinct_window_reports(tmp_path, case, reason):
    mine, path = OptionalMine(), tmp_path / "condition.sqlite"
    window = WINDOW
    if case in {"closed", "unknown"}:
        mine.opened = False if case == "closed" else None
    elif case == "tool_missing":
        mine.pack_tool = False
    elif case == "energy":
        mine.energy = 11
    elif case in {"clock", "early"}:
        mine.clock = 1130 if case == "clock" else 810
    elif case == "no_hits":
        window = replace(WINDOW, max_hits=0)
    else:
        mine.change_tool = True
    result, progress = await run(mine, path, window)
    blocked = case in {"closed", "tool_missing", "energy", "clock", "no_hits"}
    assert progress["status"] == ("conditions_not_met" if blocked else "unknown"), progress
    assert progress["reason"] == reason and not progress["attempted"] and not mine.actions
    if blocked:
        assert progress["observation"]["game_date"] == DAY and progress["observation"]["seq"] > 0
        assert (await run(mine, path, window))[1] == progress
    else:
        assert result["status"] == "paused" and "observation" not in progress


@pytest.mark.parametrize(("mode", "hits", "expected", "stop"), [
    ("normal", 3, {COPPER: 2, COAL: 1}, "mine_materials_hit_budget"),
    ("normal", 2, {COPPER: 2, COAL: 0}, "mine_materials_hit_budget"),
    ("normal", 1, {COPPER: 0, COAL: 1}, "mine_materials_hit_budget"),
    ("no_source", 3, {COPPER: 0, COAL: 0}, "mine_materials_no_source"),
])
async def test_budgeted_attempt_reports_net_receipts_and_hands_back_safely(tmp_path, mode, hits, expected, stop):
    mine, path = OptionalMine(), tmp_path / "attempt.sqlite"
    if mode == "no_source":
        mine.nodes.clear()

    async def following(*_):
        raise SeasonPaused("later_work_waiting")

    result, progress = await run(mine, path, replace(WINDOW, max_hits=hits), following)
    assert result["reason"] == "later_work_waiting"
    assert progress["status"] == ("collected" if any(expected.values()) else "attempted"), progress
    assert progress["reason"] == stop and progress["collected"] == expected
    assert progress["attempted"] and progress["returned_to_lobby"] and progress["return_ref"]
    assert steps(mine)[0] == 1 and steps(mine)[-1] == 0
    assert progress["hits_confirmed"] == (hits if mode == "normal" else 0)
    writes = list(mine.actions)
    assert (await run(mine, path, replace(WINDOW, max_hits=hits), following))[1] == progress
    assert mine.actions == writes


@pytest.mark.parametrize("mode", ["lost_observe", "lost_receipt", "partial_pickup", "wrong_batch"])
async def test_recovery_preserves_spent_hits_and_never_repeats_the_pickup(tmp_path, mode):
    mine, path = OptionalMine(), tmp_path / "reconnect.sqlite"
    mine.mode = mode
    await run(mine, path)
    result, progress = await run(mine, path)
    if mode == "lost_observe":
        assert progress["status"] == "collected" and progress["collected"] == {COPPER: 2, COAL: 1}
        assert [args["max_hits"] for tool, args in mine.actions if tool == "mine_node"] == [2, 1]
    else:
        assert result["status"] == "paused" and progress["status"] == "unknown" and progress["hits_confirmed"] == 2
        assert progress["collected"] == {COPPER: int(mode == "partial_pickup"), COAL: 0}
    assert steps(mine).count("mine_pickup") == 1


async def test_stale_authorization_and_mandatory_material_goals_do_not_enable_optional_actions(tmp_path):
    mine, path = OptionalMine(), tmp_path / "changed.sqlite"
    mine.mode = "lost_observe"
    await run(mine, path)
    writes = list(mine.actions)
    result, progress = await run(mine, path, replace(WINDOW, max_hits=10))
    assert result["reason"] == "mine_optional_window_changed" and progress["status"] == "unknown"
    assert mine.actions == writes
    required = {**GOAL, "success": [{"metric": MINE_COPPER_METRIC, "operator": "gte", "value": 2}]}
    for document, window in (({**RAW, "goals": [required]}, WINDOW), (RAW, replace(WINDOW, closes_at=1200)),
                             ({**RAW, "source_text": "春5必须下矿收铜和煤。"}, WINDOW)):
        with pytest.raises(ValueError):
            make_optional_mine_policy(mine.call, SeasonPlan.model_validate(document), run_id="mandatory", window=window)


@pytest.mark.parametrize(("fault", "reason"), [
    ("late_exit", "mine_outing_return_late"),
    ("no_exit_evidence", "mine_return_route_unavailable"),
    ("no_native_tool_evidence", "mine_optional_pickaxe_unverified"),
    ("missing_entry_receipt", "effect_unverified"),
])
async def test_safety_gaps_never_release_the_window_as_a_completed_attempt(tmp_path, fault, reason):
    mine, path = OptionalMine(), tmp_path / "unsafe.sqlite"
    if fault == "late_exit":
        mine.exit_at = 1310
    elif fault == "no_exit_evidence":
        mine.exit_known = False
    elif fault == "no_native_tool_evidence":
        mine.native_tool = False
    else:
        mine.failed_transition = "lost_entry_receipt"

    async def following(*_):
        pytest.fail("an unresolved window cannot hand back")

    result, progress = await run(mine, path, following=following)
    if fault == "missing_entry_receipt":
        assert result["reason"] == "disconnected"
        result, progress = await run(mine, path, following=following)
        assert progress["attempted"] is None
    assert result["status"] == "paused" and progress["status"] == "unknown", (result, progress)
    assert progress["reason"] == reason
    if fault != "late_exit":
        assert progress["collected"] == {COPPER: 0, COAL: 0} and steps(mine) == [1]
    else:
        assert progress["returned_to_lobby"] and progress["collected"] == {COPPER: 2, COAL: 1}


@pytest.mark.parametrize(("source", "extra", "goal_id", "clause"), [
    ("即使有条件也不要下矿采铜和煤。", [], "conditional_mine", "即使有条件也不要下矿采铜和煤"),
    ("有条件就钓鱼，铜和煤必须采到。", [], "conditional_mine", "有条件就钓鱼，铜和煤必须采到"),
    ("有条件时下矿收铜和煤。春6铜和煤必须采到。", [
        {**GOAL, "id": "required_mine", "deadline": DATES[6]},
    ], "required_mine", SOURCE_CLAUSE),
    ("有条件时下矿收铜和煤。", [{**GOAL, "id": "other_raw_mine"}], "other_raw_mine", SOURCE_CLAUSE),
    ("有条件时下矿收铜和煤。不要下矿。", [], "conditional_mine", SOURCE_CLAUSE),
    (ORIGINAL_GUIDE, [], "conditional_mine", "有条件时下矿采铜和煤"),
    ("春6：有条件时下矿收铜和煤。", [], "conditional_mine", "春6：有条件时下矿收铜和煤"),
])
async def test_ambiguous_or_negative_source_cannot_authorize_an_outing(tmp_path, source, extra, goal_id, clause):
    mine = OptionalMine()
    plan = SeasonPlan.model_validate({**RAW, "source_text": source, "goals": [GOAL, *extra]})
    with pytest.raises(ValueError, match="原文"):
        decide, call, _ = make_optional_mine_policy(
            mine.call, plan, run_id="optional", window=replace(WINDOW, goal_id=goal_id, source_clause=clause),
        )
        loop = SeasonLoop(call, tmp_path / "wrong-binding.sqlite", run_id="optional", decide=decide, observe_interval=0)
        await loop.run(plan)
    assert mine.actions == []


async def test_original_clause_is_bound_to_goal_in_window_report_and_action_journal(tmp_path):
    mine = OptionalMine()
    loop, report = host(mine, tmp_path / "bound.sqlite")
    result = report(await loop.run(OPTIONAL), loop.records())
    assert result["status"] == "collected" and result["window"]["source_clause"] == SOURCE_CLAUSE
    intents = [row for row in loop.records() if row["status"] == "intent"]
    assert intents and all(row["goal_id"] == WINDOW.goal_id
                           and row["metadata"]["optional_mine_window"]["source_clause"] == SOURCE_CLAUSE
                           for row in intents)


async def test_standalone_permission_with_matching_day_remains_authorized(tmp_path):
    mine = OptionalMine()
    clause = "春5有条件时下矿收铜和煤"
    plan = SeasonPlan.model_validate({**RAW, "source_text": clause + "。"})
    decide, call, report = make_optional_mine_policy(
        mine.call, plan, run_id="optional", window=replace(WINDOW, source_clause=clause),
    )
    loop = SeasonLoop(call, tmp_path / "same-day.sqlite", run_id="optional", decide=decide, observe_interval=0)
    assert report(await loop.run(plan), loop.records())["status"] == "collected"
