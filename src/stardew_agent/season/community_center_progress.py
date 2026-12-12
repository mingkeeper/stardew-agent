"""Project Community Center milestones from scoped journal snapshots."""

from collections.abc import Mapping, Sequence
from typing import Any

from ..host_economy import _mapping
from ..season_community_center import _confirmed_open
from ..season_community_center_flow import INTRO_METRIC, SCROLL_METRIC, STORY_METRICS
from ..season_community_scroll import _CONFIRMED_LETTER
from ..season_community_wizard_flow import WIZARD_METRIC
from ..season_loop import COMPLETED_ACTION_STATUSES, SeasonPaused
from .contracts import GoalCheck, SeasonGoal, date_order
from .shopping_progress import journal_snapshot


COMMUNITY_METRICS = STORY_METRICS | {WIZARD_METRIC}


def community_center_check(check: GoalCheck) -> bool:
    return check.metric in COMMUNITY_METRICS and check.operator == "eq" and check.value is True


def community_center_goal(goal: SeasonGoal) -> bool:
    metrics = {check.metric for check in goal.success}
    return all(map(community_center_check, goal.success)) and (
        WIZARD_METRIC not in metrics or metrics == {WIZARD_METRIC}
    )


def community_center_evidence(goal: SeasonGoal, records: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    candidates = []
    for row in records:
        if row.get("status") not in COMPLETED_ACTION_STATUSES | {"started", "resumed", "completed"}:
            continue
        try:
            state = journal_snapshot(row, "after")
        except SeasonPaused:
            continue
        social = _mapping(state.get("social"))
        event = _mapping(social.get("event_state"))
        flags = _mapping(social.get("progression"))
        playable = (event.get("active") is False and event.get("controllable") is True
                    and state.get("menu") is None and not state.get("menu_state"))
        if not playable or flags.get("route") == "joja" or flags.get("joja_member") is True:
            continue
        invitation = flags.get("community_center_wizard_letter")
        metrics = {
            INTRO_METRIC: _confirmed_open(dict(state)),
            SCROLL_METRIC: (flags.get("community_center_available") is True
                            and flags.get("community_center_scroll_seen") is True
                            and isinstance(invitation, str) and invitation in _CONFIRMED_LETTER),
            WIZARD_METRIC: (flags.get("community_center_wizard_intro_seen") is True
                            and flags.get("community_center_scroll_deciphered") is True
                            and not _mapping(state.get("special")).get("menu")),
        }
        if all(check.matches(metrics.get(check.metric)) for check in goal.success):
            candidates.append({**row, "goal_id": goal.id, "evidence": {
                **row["evidence"], "metrics": {check.metric: True for check in goal.success},
            }})
    return min(candidates, key=lambda row: date_order(row["game_date"]), default=None)
