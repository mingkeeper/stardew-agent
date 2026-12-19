from stardew_agent.mcp_server import ACTION_TOOLS
from stardew_agent.skills.storage import assign_chests, backpack_difference
from stardew_agent.skills.storage_workflow import run_storage


def stack(item_id, quantity, quality=0, category=None):
    return dict(item_id=item_id, quantity=quantity, quality=quality, category=category)


def test_storage_configuration_is_discoverable():
    tool = next(tool for tool in ACTION_TOOLS if tool.name == "storage_configure")
    schema = tool.inputSchema
    assert "session_id" in schema["required"]
    assert set(schema["properties"]) >= {"area", "keep"}


def test_classification_prefers_pure_chest_and_breaks_mixed_ties_by_coordinates():
    fish = stack("(O)145", 5, category="fish")
    ore = stack("(O)378", 4, 2, "ore")
    unknown = stack("(O)9999", 20)
    chests = [
        {"target": {"x": x, "y": 3}, "category": None, "items": items}
        for x, items in [(8, [fish, ore]), (7, [ore, unknown]), (6, [fish])]
    ]
    assert assign_chests(chests) == {(6, 3): "fish", (7, 3): "ore"}


def test_backpack_preparation_calculates_deficit_and_keeps_quality_separate():
    bait = stack("(O)685", 20)
    food = stack("(O)194", 2, 2)
    assert backpack_difference([stack("(O)685", 7), stack("(O)194", 2)], [bait, food]) == [
        stack("(O)685", 13), food,
    ]
    assert backpack_difference([bait, food], [bait, food]) == []


def test_move_and_fishing_allow_a_task_specific_pickup_list():
    from stardew_agent.mcp_server import FISHING_TOOLS

    for name in ("move_to", "fish_once"):
        tool = next(tool for tool in (*ACTION_TOOLS, *FISHING_TOOLS) if tool.name == name)
        schema = tool.inputSchema
        assert "pickup" not in schema["required"]
        assert "carry" in schema["properties"]["pickup"]["properties"]
import asyncio
from dataclasses import replace
from threading import Event

import pytest

from stardew_agent.backends.fake import CHEST, FakeBackend
from stardew_agent.contracts import InventoryItem


class BaitStorage(FakeBackend):
    def __init__(self):
        super().__init__()
        self.inventory = replace(self.inventory, items=(InventoryItem("(O)685", "Bait", 7, 0, 0, 999, storage_category="bait"),))
        self.chest_items = (replace(self.inventory.items[0], quantity=22),)

    def observe(self, targets=()):
        return replace(super().observe(targets), storage={
            "area": {"map_id": "Farm"}, "keep": [], "chests": [{"target": CHEST.to_dict(), "category": "bait"}],
        })

    def _menu_snapshot(self):
        menu = super()._menu_snapshot()
        if menu and "container" in menu:
            menu["container"]["category"] = "bait"
        return menu


def test_backpack_workflow_replays_and_takes_only_the_deficit():
    backend = BaitStorage()
    snapshot = backend.observe()
    arguments = {"session_id": snapshot.session_id, "control_epoch": snapshot.control_epoch,
                 "operation_id": "prepare", "keep": [], "empty_slots": 4,
                 "carry": [dict(item_id="(O)685", quality=0, quantity=20)]}

    async def verify():
        plans = {}
        result = await run_storage(backend, "backpack_prepare", arguments, plans)
        assert result["status"] == "succeeded" and result["missing"] == []
        assert result["items"][0]["quantity"] == 20
        assert backend.chest_items[0].quantity == 9
        assert await run_storage(backend, "backpack_prepare", arguments, plans) == result
        conflict = await run_storage(backend, "backpack_prepare", {**arguments, "empty_slots": 5}, plans)
        assert conflict["reason"] == "operation_conflict"
        assert backend.menu is None and backend.chest_items[0].quantity == 9

    asyncio.run(verify())


@pytest.mark.parametrize("stored_bait", [0, 22])
def test_sort_recounts_after_another_farmer_removes_a_chest(stored_bait):
    class RemovedChestStorage(BaitStorage):
        closes = 0

        def observe(self, targets=()):
            state = super().observe(targets)
            state.storage["keep"] = ["(O)685"]
            if self.closes >= 2:
                state.storage["chests"] = []
            return state

        def _interactions(self, map_id):
            return () if self.closes >= 2 else super()._interactions(map_id)

        def _apply(self, request):
            result = super()._apply(request)
            if request.command == "menu_close" and result["status"] == "succeeded":
                self.closes += 1
                if self.closes == 2:
                    self.chest_items = ()
            return result

    backend = RemovedChestStorage()
    if not stored_bait:
        backend.chest_items = ()
    snapshot = backend.observe()
    arguments = {"session_id": snapshot.session_id, "control_epoch": snapshot.control_epoch,
                 "operation_id": "sort-removed-chest"}

    result = asyncio.run(run_storage(backend, "storage_sort", arguments, {}))

    if stored_bait:
        assert (result["status"], result["reason"]) == ("unknown", "totals_changed")
        assert result["differences"] == [dict(item_id="(O)685", quality=0, before=29, after=7)]
    else:
        assert (result["status"], result["reason"]) == ("succeeded", "completed")
        assert result["differences"] == []


def test_cancelling_the_last_workflow_caller_stops_new_chest_actions():
    class PausingStorage(BaitStorage):
        entered = Event()
        release = Event()
        calls = []

        def action(self, request, *, poll=False):
            self.calls.append((request.command, poll))
            if len(self.calls) == 1:
                self.entered.set()
                self.release.wait(3)
            return super().action(request, poll=poll)

    backend = PausingStorage()
    snapshot = backend.observe()
    arguments = {"session_id": snapshot.session_id, "control_epoch": snapshot.control_epoch,
                 "operation_id": "cancel", "keep": [], "empty_slots": 4,
                 "carry": [dict(item_id="(O)685", quality=0, quantity=20)]}

    async def verify():
        plans = {}
        caller = asyncio.create_task(run_storage(backend, "backpack_prepare", arguments, plans))
        assert await asyncio.to_thread(backend.entered.wait, 3)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        backend.release.set()
        result = await run_storage(backend, "backpack_prepare", arguments, plans)
        assert (result["status"], result["reason"]) == ("unknown", "caller_cancelled")
        assert result["in_flight"]["command"] == "interact"
        assert backend.calls == [("interact", False)]
        assert backend.chest_items[0].quantity == 22

    asyncio.run(verify())


def test_fast_chest_poll_preserves_submission_and_timeout_budget(monkeypatch):
    from stardew_agent.skills.farming import run_action

    polls, waits = [], []

    class BusyChest:
        def action(self, request, *, poll):
            polls.append(poll)
            return {"status": "running"}

    async def wait(seconds):
        waits.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", wait)
    result = asyncio.run(run_action(BusyChest(), "menu_close", {
        "session_id": "session", "control_epoch": 1, "operation_id": "close", "menu_id": "chest",
    }))
    assert result["status"] == "unknown" and result["reason"] == "action_timeout"
    assert polls[0] is False and all(polls[1:])
    assert waits[0] <= 0.04 and sum(waits[:2]) == pytest.approx(0.2)
    assert sum(waits) == pytest.approx(30)


def test_lost_early_chest_receipt_never_resubmits():
    from stardew_agent.contracts import BackendError, DoctorStatus
    from stardew_agent.skills.farming import run_action

    polls = []

    class LostReceipt:
        def action(self, request, *, poll):
            polls.append(poll)
            if len(polls) == 2:
                raise BackendError(DoctorStatus.BRIDGE_ERROR, "read_timeout", "lost receipt")
            return {"status": "running" if len(polls) == 1 else "succeeded"}

    result = asyncio.run(run_action(LostReceipt(), "menu_close", {
        "session_id": "session", "control_epoch": 1, "operation_id": "close", "menu_id": "chest",
    }))
    assert result["status"] == "succeeded"
    assert polls == [False, True, True]
