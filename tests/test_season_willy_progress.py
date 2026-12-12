from copy import deepcopy

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season.progress import summarize_progress


DATE = "Spring 2, Year 1"
SCOPE = {"run_id": "r", "save_id": "s", "farmer_id": "f"}


def progress(rows):
    plan = SeasonPlan.model_validate({
        "source_text": "春二领竹竿", "start_date": None, "end_date": DATE, "constraints": [], "unrecognized": [],
        "goals": [{"id": "willy", "deadline": DATE, "priority": 1, "prerequisites": [], "alternatives": [],
                   "success": [{"metric": "bamboo_pole_received", "operator": "eq", "value": True}]}],
    })
    return summarize_progress(plan, rows, **SCOPE, game_date=DATE)["goals"][0]


def snapshot(seq, *, rod=0, active=False, controllable=True, seen=False):
    return {"save_key": "s", "player": {"farmer_id": "f"}, "seq": seq, "game_date": DATE,
            "session_id": "session", "control_epoch": 0, "map_id": "Beach", "menu": "DialogueBox" if active else None,
            "social": {"event_state": {"active": active, "controllable": controllable,
                                        "event_id": "739330" if active else None, "page_id": "p" if active else None},
                       "progression": {"willy_intro_seen": seen, "willy_intro_mail_received": True}},
            "inventory": {"items": [{"item_id": "(T)BambooPole", "quantity": rod}] if rod else []}}


def row(status, **evidence):
    action = status in ("intent", "verified")
    return {**SCOPE, "mode": "synthetic", "status": status, "game_date": DATE,
            "operation_id": "take-rod" if action else None, "goal_id": "willy" if action else None,
            "evidence": {"ref": f"log#{status}", **evidence}}


def journal():
    return [
        row("started", after=snapshot(1)),
        row("intent", tool="event_choose", before=snapshot(3, active=True, controllable=False),
            arguments={"page_id": "p", "choice_id": "continue", "operation_id": "take-rod",
                       "session_id": "session", "control_epoch": 0}),
        row("verified", tool="event_choose", after=snapshot(5, rod=1, seen=True), metrics={}),
        row("completed", after=snapshot(8, rod=1, seen=True)),
    ]


def test_received_rod_requires_paired_event_backpack_and_returned_control():
    result = progress(journal())
    assert result["status"] == "achieved"
    assert result["evidence"]["evidence"]["reward_operation_id"] == "take-rod"
    assert result["evidence"]["evidence"]["after"]["inventory"]["items"][0]["quantity"] == 1


def test_early_reward_waits_for_the_playable_post_event_snapshot():
    rows = journal()[:-1]
    rows[2]["evidence"].update(after=snapshot(5, rod=1, active=True, controllable=False))
    assert progress(rows)["status"] == "pending"
    later_intent = row("intent", tool="event_choose", before=snapshot(6, rod=1, active=True, controllable=False),
                       arguments={**rows[1]["evidence"]["arguments"], "operation_id": "finish-event"})
    later_observation = row("verified", tool="event_choose", after=snapshot(7, rod=1, seen=True), metrics={})
    later_intent["operation_id"] = later_observation["operation_id"] = "finish-event"
    assert progress(rows + [later_intent, later_observation])["status"] == "achieved"


def test_preexisting_rod_is_distinct_from_a_reward():
    rows = [row("started", after=snapshot(1, rod=1, seen=True)), row("completed", after=snapshot(8, rod=1, seen=True))]
    result = progress(rows)
    assert result["status"] == "already_owned"
    assert result["evidence"]["evidence"]["after"]["inventory"]["items"][0]["quantity"] == 1


@pytest.mark.parametrize("remove_evidence", [
    lambda rows: rows.pop(1),
    lambda rows: rows[2].update(save_id="foreign"),
    lambda rows: rows[2].update(goal_id="foreign"),
    lambda rows: rows[1]["evidence"]["before"]["social"]["event_state"].update(event_id="another-event"),
    lambda rows: rows[2]["evidence"].update(after=snapshot(5, seen=True)),
    lambda rows: rows[-1]["evidence"].update(after=snapshot(8, rod=1, controllable=False, seen=True)),
    lambda rows: rows[-1]["evidence"].update(after=snapshot(8, seen=True)),
])
def test_flags_or_receipts_alone_do_not_prove_received_rod(remove_evidence):
    rows = journal()
    remove_evidence(rows)
    assert progress(rows)["status"] == "pending"


def test_letter_open_even_with_claimed_metric_cannot_be_a_reward():
    receipt = deepcopy(journal()[2])
    receipt["evidence"].update(tool="special_open", metrics={"bamboo_pole_received": True})
    rows = [row("started", after=snapshot(1)), receipt, row("completed", after=snapshot(8, seen=True))]
    assert progress(rows)["status"] == "pending"
