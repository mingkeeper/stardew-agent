"""One explicitly authorized Spring Foraging Bundle donation phase."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

from .host_economy import _inventory, _mapping, _newer, _number, _rows
from .season.contracts import SPRING_FORAGING_METRIC, SeasonGoal, SeasonPlan, date_order
from .season.shopping_progress import journal_snapshot
from .season_community_scroll import _CENTER, _FIRST_SCROLL, _FIRST_SCROLL_ID
from .season_fishing import _observed_route
from .season_loop import COMPLETED_ACTION_STATUSES, CallTool, Data, Decide, PlannedAction, SeasonPaused

_ITEMS = {"(O)16", "(O)18", "(O)20", "(O)22"}
_MARKER = "spring_foraging_donation"
_CLOSE = "spring_foraging_close"
_ROUTE = {"WizardHouse": ("Forest",), "Forest": ("Farm", "Town"), "FarmHouse": ("Farm",),
          "Farm": ("BusStop",), "BusStop": ("Town",), "Town": (_CENTER,)}


def _progress(state: Mapping) -> Mapping:
    return _mapping(_mapping(state.get("social")).get("progression"))


def _access(state: Mapping) -> None:
    progress = _progress(state)
    if (progress.get("community_center_available") is not True or progress.get("joja_member") is not False
            or progress.get("route") == "joja"
            or progress.get("community_center_wizard_intro_seen") is not True
            or progress.get("community_center_scroll_deciphered") is not True):
        raise SeasonPaused("spring_foraging_access_unverified")


def _flags(state: Mapping, bundle_id: int) -> tuple[bool, ...]:
    flags = _mapping(_progress(state).get("bundle_progress")).get(str(bundle_id))
    if not isinstance(flags, (list, tuple)) or len(flags) < len(_ITEMS) or any(type(flag) is not bool for flag in flags):
        raise SeasonPaused("spring_foraging_slots_unverified")
    # The native net array can allocate one flag per ingredient data token, not per ingredient.
    return tuple(flags[:len(_ITEMS)])


def _page(state: Mapping) -> tuple[str, int, list[Mapping], bool]:
    menu = _mapping(state.get("menu_state"))
    page = _mapping(_progress(state).get("bundle_page"))
    page_id = page.get("page_id")
    if (state.get("map_id") != _CENTER or menu.get("kind") != "JunimoNoteMenu" or menu.get("object_id") != _FIRST_SCROLL_ID
            or not isinstance(page_id, str) or not page_id or menu.get("id") != page_id or "bundle_id" not in page):
        raise SeasonPaused("spring_foraging_page_unverified")
    candidates = []
    for bundle in _rows(page.get("bundles")) or ():
        ingredients = _rows(bundle.get("ingredients")) or ()
        if (len(ingredients) == len(_ITEMS)
                and {item.get("item_id") for item in ingredients if isinstance(item.get("item_id"), str)} == _ITEMS
                and all(item.get("category") is None and item.get("preserves_id") is None for item in ingredients)):
            candidates.append((bundle, ingredients))
    if len(candidates) != 1:
        raise SeasonPaused("spring_foraging_bundle_unavailable")
    bundle, ingredients = candidates[0]
    bundle_id = _number(bundle.get("bundle_id"))
    detail = page["bundle_id"]
    if (bundle_id is None or detail is not None and _number(detail) != bundle_id or type(bundle.get("complete")) is not bool
            or any(_number(row.get("ingredient_index")) is None or not _number(row.get("quantity"))
                   or _number(row.get("quality")) is None or type(row.get("complete")) is not bool for row in ingredients)
            or sorted(row["ingredient_index"] for row in ingredients) != list(range(len(_ITEMS)))):
        raise SeasonPaused("spring_foraging_slots_unverified")
    ordered = sorted(ingredients, key=lambda row: row["ingredient_index"])
    flags = _flags(state, bundle_id)
    if tuple(row["complete"] for row in ordered) != flags or bundle["complete"] != all(flags):
        raise SeasonPaused("menu_not_ready")
    return page_id, bundle_id, ordered, bundle["complete"]


def _inventory_slots(state: Mapping) -> dict[int, Data]:
    inventory = _inventory(state.get("inventory"))
    if inventory is None or inventory.capacity is None:
        raise SeasonPaused("spring_foraging_inventory_unknown")
    slots = {}
    for item in inventory.items:
        if (item.slot is None or item.slot >= inventory.capacity or item.slot in slots
                or not item.quantity or item.quality is None):
            raise SeasonPaused("spring_foraging_inventory_unknown")
        slots[item.slot] = {"slot": item.slot, "item_id": item.item_id, "quality": item.quality, "quantity": item.quantity}
    return slots


def _assess(state: Mapping, ingredients: list[Mapping]) -> tuple[list[Data], list[Data]]:
    slots = _inventory_slots(state)
    choices, missing = [], []
    for requirement in ingredients:
        if requirement["complete"]:
            continue
        item, quality, needed = (requirement[key] for key in ("item_id", "quality", "quantity"))
        same_item = [row for row in slots.values() if row["item_id"] == item]
        eligible = [row for row in same_item if row["quality"] >= quality]
        total = sum(row["quantity"] for row in same_item)
        acceptable = sum(row["quantity"] for row in eligible)
        stack = min((row for row in eligible if row["quantity"] >= needed),
                    key=lambda row: (row["quality"], row["slot"]), default=None)
        if stack is None or total - needed < 1:
            reason = ("ingredients_missing" if acceptable < needed else "keep_one" if total - needed < 1
                      else "single_stack_required")
            missing.append({"ingredient_index": requirement["ingredient_index"], "item_id": item,
                            "quantity": needed, "minimum_quality": quality, "in_backpack": total,
                            "qualifying": acceptable, "reserve": 1, "reason": reason})
        else:
            choices.append({"ingredient_index": requirement["ingredient_index"], "slot": stack["slot"],
                            "item_id": item, "quality": stack["quality"]})
    return choices, missing


def _intent_arguments(state: Mapping) -> tuple[Data | None, list[Data]]:
    page_id, bundle_id, ingredients, complete = _page(state)
    if complete:
        return None, []
    choices, missing = _assess(state, ingredients)
    if missing:
        return None, missing
    if _mapping(_progress(state).get("bundle_page")).get("can_donate") is not True:
        raise SeasonPaused("menu_not_ready")
    return {"page_id": page_id, "bundle_id": bundle_id, **choices[0]}, []


def _verified(intent: Data, receipt: Mapping, after_row: Data) -> Data:
    before, after = journal_snapshot(intent, "before"), journal_snapshot(after_row, "after")
    _access(before)
    args = intent["evidence"]["arguments"]
    page_id, bundle_id, ingredients, _ = _page(before)
    index, slot = args["ingredient_index"], args["slot"]
    action, _ = _intent_arguments(before)
    native_first, native_last = (_mapping(receipt.get(key)) for key in ("before", "after"))
    slots, final_slots = _inventory_slots(before), _inventory_slots(after)
    expected = slots.get(slot)
    if (action is None or any(args.get(key) != value for key, value in action.items())
            or args["page_id"] != page_id or args["bundle_id"] != bundle_id
            or args["operation_id"] != intent["operation_id"] or not _newer(before, after)
            or args["session_id"] != before["session_id"] or args["control_epoch"] != before["control_epoch"]
            or any(receipt.get(key) != args[key] for key in ("operation_id", "session_id", "control_epoch"))
            or receipt.get("status") != "succeeded" or receipt.get("reason") != "bundle_donated"
            or native_first.get("bundle_id") != bundle_id or native_last.get("bundle_id") != bundle_id
            or native_first.get("ingredient_index") != index or native_last.get("ingredient_index") != index
            or native_first.get("complete") is not False or native_last.get("complete") is not True
            or expected != _mapping(native_first.get("slot")) or expected is None):
        raise SeasonPaused("spring_foraging_donation_unverified")
    ingredient = ingredients[index]
    needed = ingredient["quantity"]
    remaining = expected["quantity"] - needed
    post = ({**expected, "quantity": remaining} if remaining else
            {"slot": slot, "item_id": None, "quality": None, "quantity": 0})
    first_flags, final_flags = _flags(before, bundle_id), _flags(after, bundle_id)
    before_count, after_count = (sum(row["quantity"] for row in snapshot.values()
                                     if row["item_id"] == ingredient["item_id"]) for snapshot in (slots, final_slots))
    if (remaining < 0 or post != _mapping(native_last.get("slot"))
            or final_slots.get(slot, {"slot": slot, "item_id": None, "quality": None, "quantity": 0}) != post
            or first_flags[index] is not False or not final_flags[index]
            or any(was != is_now for i, (was, is_now) in enumerate(zip(first_flags, final_flags)) if i != index)
            or before_count - after_count != needed or after_count < 1):
        raise SeasonPaused("spring_foraging_donation_unverified")
    return {"bundle_id": bundle_id, "ingredient_index": index, "item_id": ingredient["item_id"],
            "quantity": needed, "quality": args["quality"], "operation_id": args["operation_id"],
            "ref": after_row["evidence"]["ref"]}


def _phase_rows(state: Mapping, records: Sequence[Data], *, run_id: str, goal_id: str) -> list[Data]:
    return [row for row in records if row["metadata"].get(_MARKER) is True and row.get("goal_id") == goal_id
            and (row.get("run_id"), row.get("save_id"), row.get("farmer_id")) ==
            (run_id, state["save_key"], state["player"]["farmer_id"])]


def _restored(state: Mapping, records: Sequence[Data], *, run_id: str, goal_id: str) -> list[Data]:
    rows = _phase_rows(state, records, run_id=run_id, goal_id=goal_id)
    donations = []
    for intent in (row for row in rows if row["status"] == "intent" and row["evidence"]["tool"] == "bundle_donate"):
        matches = [row for row in rows if row["operation_id"] == intent["operation_id"]]
        native = [row["evidence"].get("receipt") for row in matches if row["status"] == "receipt"]
        if len(native) != 1:
            raise SeasonPaused("spring_foraging_receipt_missing")
        done = next((row for row in matches if row["status"] in COMPLETED_ACTION_STATUSES), None)
        if done is None:
            raise SeasonPaused("spring_foraging_donation_unverified")
        proof = _verified(intent, _mapping(native[0]), done)
        if any((proof["bundle_id"], proof["ingredient_index"]) == (old["bundle_id"], old["ingredient_index"])
               for old in donations):
            raise SeasonPaused("spring_foraging_duplicate_donation")
        if not _flags(state, proof["bundle_id"])[proof["ingredient_index"]]:
            raise SeasonPaused("spring_foraging_slots_changed")
        donations.append(proof)
    return donations


def _complete_bundle(state: Mapping, donations: list[Data]) -> int | None:
    if donations and all(_flags(state, donations[0]["bundle_id"])):
        return donations[0]["bundle_id"]
    if state.get("menu_state") or state.get("menu"):
        _, bundle_id, _, complete = _page(state)
        return bundle_id if complete else None
    return None


def _check_dates(game_date: str, plan: SeasonPlan, goal: SeasonGoal) -> None:
    today = date_order(game_date)
    if (today[1] != 0 or plan.start_date and today < date_order(plan.start_date)
            or any(today > date_order(limit) for limit in (plan.end_date, goal.deadline) if limit)):
        raise SeasonPaused("spring_foraging_outside_dates")


def _control_restored(state: Mapping) -> bool:
    event = _mapping(_mapping(state.get("social")).get("event_state"))
    return (not state.get("menu") and not state.get("menu_state")
            and event.get("active") is False and event.get("controllable") is True)


def _close_page(state: Mapping) -> tuple[str, int]:
    page, bundle, _, complete = _page(state)
    if not complete:
        raise SeasonPaused("spring_foraging_completion_unverified")
    if _mapping(_mapping(state.get("social")).get("event_state")).get("active") is not False:
        raise SeasonPaused("spring_foraging_control_unavailable")
    # The native completion animation automatically returns from detail to overview.
    if (_mapping(_progress(state).get("bundle_page")).get("bundle_id") is not None
            or _mapping(state.get("menu_state")).get("closable") is not True):
        raise SeasonPaused("menu_not_ready")
    return page, bundle


def spring_foraging_completion(
    state: Mapping, plan: SeasonPlan, records: list[Data], *, run_id: str, goal: SeasonGoal,
) -> Data | None:
    """Recheck the dated, scoped donation and note-exit evidence without a tool call."""
    goal_id = goal.id
    rows = _phase_rows(state, records, run_id=run_id, goal_id=goal_id)
    intents = {row["operation_id"]: row for row in rows if row["status"] == "intent"}
    for done in reversed(rows):
        if done["status"] not in COMPLETED_ACTION_STATUSES:
            continue
        tool = done["evidence"].get("tool")
        if tool not in {"bundle_donate", "menu_close"}:
            continue
        after = journal_snapshot(done, "after")
        if after.get("map_id") != _CENTER or not _control_restored(after):
            continue
        _access(after)
        history = records[:records.index(done) + 1]
        donations = _restored(after, history, run_id=run_id, goal_id=goal_id)
        if tool == "menu_close":
            intent = intents[done["operation_id"]]
            before = journal_snapshot(intent, "before")
            _access(before)
            page, bundle_id = _close_page(before)
            if (intent["metadata"].get(_CLOSE) is not True
                    or intent["evidence"]["arguments"]["menu_id"] != page
                    or done["evidence"].get("verified_by") != "observation"
                    or not _newer(before, after) or not all(_flags(after, bundle_id))):
                raise SeasonPaused("spring_foraging_handoff_unverified")
        else:
            bundle_id = _complete_bundle(after, donations)
            if bundle_id is None:
                continue
        _check_dates(after["game_date"], plan, goal)
        if date_order(after["game_date"]) > date_order(state["game_date"]):
            raise SeasonPaused("spring_foraging_handoff_unverified")
        return {"bundle_id": bundle_id, "bundle_complete": True, "completion_date": after["game_date"],
                "completion_ref": done["evidence"]["ref"], "donations": donations}
    return None


def make_spring_foraging_policy(
    call_tool: CallTool, *, run_id: str, goal_id: str, wizard: Decide | None = None, following: Decide | None = None,
) -> tuple[Decide, CallTool, Callable[[Data, list[Data]], Data]]:
    """Bind one journal and optionally continue into the caller's following schedule.

    When the plan requests a donation, wizard runs the prerequisites and following
    runs after the verified note exit. Otherwise wizard retains its original role.
    """
    if not run_id or not goal_id:
        raise ValueError("春季采集包需要运行编号与明确目标")
    if (wizard is None) != (following is None):
        raise ValueError("组合阶段须提供巫师决策和后续日程")
    latest = planned = planned_close = None

    def authorized_goal(plan: SeasonPlan) -> SeasonGoal:
        goal = next((goal for goal in plan.goals if goal.id == goal_id), None)
        if not goal or not all(check.metric == SPRING_FORAGING_METRIC and check.operator == "eq"
                               and check.value is True for check in goal.success):
            raise SeasonPaused("spring_foraging_not_authorized")
        return goal

    def goal_requested(plan: SeasonPlan) -> bool:
        return any(check.metric == SPRING_FORAGING_METRIC for goal in plan.goals for check in goal.success)

    async def decide(state, plan, records, _read):
        nonlocal planned, planned_close
        planned_close = None
        if wizard is not None and not goal_requested(plan):
            return await wizard(state, plan, records, _read)
        goal = authorized_goal(plan)
        if wizard is not None and following is not None:
            if spring_foraging_completion(state, plan, records, run_id=run_id, goal=goal) is not None:
                return await following(state, plan, records, _read)
            if not _phase_rows(state, records, run_id=run_id, goal_id=goal_id):
                action = await wizard(state, plan, records, _read)
                if action is not None:
                    return action
        _access(state)
        donations = _restored(state, records, run_id=run_id, goal_id=goal_id)
        _check_dates(state["game_date"], plan, goal)
        if _complete_bundle(state, donations) is not None:
            if following is not None:
                page = _close_page(state)
                planned_close = (state, page)
                return PlannedAction(goal_id, "menu_close", {"menu_id": page[0]}, metadata={_MARKER: True, _CLOSE: True})
            return None
        event = _mapping(_mapping(state.get("social")).get("event_state"))
        if event.get("active") is not False:
            raise SeasonPaused("spring_foraging_control_unavailable")
        if state.get("menu_state") or state.get("menu"):
            args, missing = _intent_arguments(state)
            if missing:
                raise SeasonPaused("spring_foraging_missing_items")
            if args is None or donations and args["bundle_id"] != donations[0]["bundle_id"]:
                raise SeasonPaused("spring_foraging_slots_changed")
            planned = (state, args)
            return PlannedAction(goal_id, "bundle_donate", args, metadata={_MARKER: True})
        if event.get("controllable") is not True:
            raise SeasonPaused("spring_foraging_control_unavailable")
        if state["map_id"] != _CENTER:
            return replace(_observed_route(state, _ROUTE, reason="spring_foraging_route_unavailable"), goal_id=goal_id,
                           metadata={_MARKER: True} if following is not None else {})
        if any(row.get("id") == _FIRST_SCROLL_ID and row.get("kind") == "bundle_note"
               and row.get("target") == _FIRST_SCROLL and row.get("available") is True
               for row in _rows(state.get("interactions")) or ()):
            return PlannedAction(goal_id, "interact", {"target": dict(_FIRST_SCROLL), "object_id": _FIRST_SCROLL_ID},
                                 metadata={_MARKER: True} if following is not None else {})
        raise SeasonPaused("spring_foraging_note_unavailable")

    async def call(tool: str, args: Data):
        nonlocal latest, planned, planned_close
        if tool == "menu_close" and planned_close is not None:
            frame, page = planned_close
            planned_close = None
            if latest is None or not _newer(frame, latest) or args["menu_id"] != page[0]:
                raise SeasonPaused("spring_foraging_preflight_changed")
            _access(latest)
            if _close_page(latest) != page:
                raise SeasonPaused("spring_foraging_preflight_changed")
        if tool == "bundle_donate" and planned is not None:
            frame, offered = planned
            planned = None
            if latest is None or not _newer(frame, latest):
                raise SeasonPaused("spring_foraging_preflight_changed")
            _access(latest)
            current, missing = _intent_arguments(latest)
            if (missing or offered != current or any(args.get(key) != value for key, value in offered.items())
                    or _page(frame)[2] != _page(latest)[2]):
                raise SeasonPaused("spring_foraging_preflight_changed")
        response = await call_tool(tool, args)
        if tool == "observe":
            payload = response if isinstance(response, dict) else response.structuredContent
            latest = payload.get("observation") if isinstance(payload, dict) and payload.get("ok") is True else None
        return response

    def report(result: Data, records: list[Data]) -> Data:
        if latest is None or result.get("reason") in {"run_mismatch", "mode_mismatch", "goals_mismatch", "save_mismatch",
                                                      "spring_foraging_not_authorized"}:
            return result
        try:
            if following is not None and records:
                plan = SeasonPlan.model_validate(records[0]["evidence"]["goals"])
                if not goal_requested(plan):
                    return result
                completion = spring_foraging_completion(latest, plan, records, run_id=run_id, goal=authorized_goal(plan))
                if completion is not None:
                    return {**result, "spring_foraging": completion}
                if result["status"] == "completed":
                    raise SeasonPaused("spring_foraging_handoff_unverified")
            if following is None and (result["status"] == "completed" or result.get("reason") == "date_mismatch"):
                completion = next((row for row in reversed(records) if row["status"] != "paused"), None)
                if (completion is None or completion["status"] != "completed"
                        or (completion["run_id"], completion["save_id"], completion["farmer_id"])
                        != (run_id, latest["save_key"], latest["player"]["farmer_id"])
                        or (result.get("reason") == "date_mismatch"
                            and date_order(latest["game_date"]) <= date_order(completion["game_date"]))):
                    raise SeasonPaused("spring_foraging_completion_unverified")
                # A later observation cannot establish when an already-completed bundle was filled.
                proved = journal_snapshot(completion, "after")
                plan = SeasonPlan.model_validate(records[0]["evidence"]["goals"])
                _check_dates(proved["game_date"], plan, authorized_goal(plan))
                _access(proved)
                donations = _restored(proved, records, run_id=run_id, goal_id=goal_id)
                bundle_id = _complete_bundle(proved, donations)
                if bundle_id is None:
                    raise SeasonPaused("spring_foraging_completion_unverified")
                return {"status": "completed", "game_date": result["game_date"], "bundle_id": bundle_id,
                        "bundle_complete": True, "completion_date": proved["game_date"],
                        "completion_ref": completion["evidence"]["ref"], "donations": donations}
            donations = _restored(latest, records, run_id=run_id, goal_id=goal_id)
            if result.get("reason") == "spring_foraging_missing_items":
                _, bundle_id, ingredients, _ = _page(latest)
                return {**result, "bundle_id": bundle_id, "missing": _assess(latest, ingredients)[1], "donations": donations}
            return {**result, "donations": donations}
        except SeasonPaused as error:
            if result.get("reason") in (None, "effect_unverified", "no_progress"):
                return {**result, "status": "paused", "reason": str(error)}
            return result

    return decide, call, report
