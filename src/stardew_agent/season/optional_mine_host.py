"""Bind the verified Spring 5 permission to the existing optional mine policy."""

from dataclasses import asdict

from ..season_fishing import _clock_minutes
from ..season_loop import Data, SeasonPaused
from ..season_mine_materials import _ACTION_MINUTES
from ..season_optional_mining import OptionalMineWindow, make_optional_mine_handoff
from .contracts import OptionalMining, SeasonPlan, date_order
from .shopping_progress import journal_snapshot

RUNTIME_LIMITS = ("opens_at", "return_by", "max_hits", "stamina_reserve")
# Leave allowances for the four return legs from the lobby to the farmhouse
# and a bed interaction. The mine policy rechecks the actual clock and stamina.
_LAST_LOBBY_MINUTE = 26 * 60 - 4 * 60 - _ACTION_MINUTES


def optional_mine_window(booking: OptionalMining) -> OptionalMineWindow | None:
    opens = booking.opens_at if booking.opens_at is not None else 600
    start = _clock_minutes(opens)
    last = _clock_minutes(booking.return_by) if booking.return_by is not None else _LAST_LOBBY_MINUTE
    cutoff = min(last, _LAST_LOBBY_MINUTE)
    if start >= cutoff:
        return None
    returns = cutoff // 60 * 100 + cutoff % 60
    hits = (cutoff - start) // _ACTION_MINUTES
    if booking.max_hits is not None:
        hits = min(hits, booking.max_hits)
    return OptionalMineWindow(booking.goal_id, booking.game_date, opens, returns, hits, returns,
                              max(2, booking.stamina_reserve or 0), booking.source_clause)


def optional_mining_progress(plan: SeasonPlan, window: OptionalMineWindow, records: list[Data], run_id: str | None) -> Data:
    pending = {"window": asdict(window), "status": "pending", "evidence_mode": "unverified"}
    if not records or run_id is None:
        return pending
    row = next((row for row in reversed(records) if "after" in row["evidence"]), None)
    if row is None:
        return pending
    try:
        state = dict(journal_snapshot(row, "after"))
        _, _, report, _ = make_optional_mine_handoff(None, plan, run_id=run_id, window=window, single_day_only=True)
        result = report({"status": row["status"]}, records, state=state)
    except (KeyError, TypeError, ValueError, SeasonPaused):
        return {**pending, "status": "unknown"}
    if result["status"] == "unknown" and date_order(state["game_date"]) <= date_order(window.game_date) and not any(
        record["metadata"].get("optional_mine_window") or record["metadata"].get("optional_mine_night") for record in records
    ):
        return pending
    evidence = result.get("closure", {}).get("settlement_ref") or result.get("return_ref")
    source = next((item for item in records if item["evidence"].get("ref") == evidence), None) if evidence else None
    if source is None and result["status"] == "conditions_not_met" and row["status"] == "completed":
        source = row
    mode = source["mode"] if source and source["mode"] in {"synthetic", "live"} else "unverified"
    return {**result, "evidence_mode": mode}
