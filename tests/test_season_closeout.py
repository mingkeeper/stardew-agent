"""Season-boundary balance, storage and reserve evidence from read-only MCP replies."""

import asyncio
import json
from copy import deepcopy

import pytest

from stardew_agent.contracts import InventoryItem, TileRef
from stardew_agent.season_closeout import read_spring_closeout
from stardew_agent.season_loop import SeasonPaused

from test_mcp_server import connect


SPRING = "Spring 28, Year 1"
SUMMER = "Summer 1, Year 1"
FISH, CROP, FORAGE = "(O)136", "(O)24", "(O)16"
OPEN = TileRef("FarmHouse", 3, 4)
CLOSED = TileRef("FarmHouse", 4, 4)
REMOTE = TileRef("Farm", 10, 12)


def item(item_id, amount, slot=0, quality=0):
    return InventoryItem(item_id, "", amount, slot=slot, quality=quality).to_dict()


def sample(game_date=SPRING, *, wallet=500, items=()):
    return {
        "save_key": "isolated-save", "session_id": "fixture", "control_epoch": 0, "seq": 1,
        "game_date": game_date, "game_time": 2300, "map_id": "FarmHouse", "wallet": wallet,
        "player": {"map_id": "FarmHouse", "x": 2, "y": 4, "farmer_id": "farmer"},
        "inventory": {"capacity": 12, "items": list(items)}, "menu": None, "menu_state": None,
        "interactions": [{"kind": "chest", "target": CLOSED.to_dict(), "available": True}],
    }


def shipping(state, *, pending=False, total=None, items=()):
    return {"ok": True, "section": "shipping", "map_id": state["map_id"],
            "day": 27 if state["game_date"] == SPRING else 28,
            "menu_id": (state["menu_state"] or {}).get("id"),
            "data": {"wallet": state["wallet"], "pending_settlement": pending,
                     "shipping_income": total, "items": list(items)}}


class ReadFixture:
    def __init__(self, state, *, details=None, fresh=None):
        self.first = state
        self.last = {**state, "seq": 2, **(fresh or {})}
        self.details = details
        self.actions = []

    async def read(self, tool, args):
        self.actions.append(tool)
        if tool == "observe":
            assert args == {}
            return {"ok": True, "observation": deepcopy(self.first if len(self.actions) == 1 else self.last)}
        assert tool == "farm_details" and args == {"section": "shipping"}
        if self.details is None:
            raise SeasonPaused("unsupported_op")
        return deepcopy(self.details)


async def audit(fixture, **kwargs):
    result = await read_spring_closeout(fixture.read, **kwargs)
    assert fixture.actions == ["observe", "farm_details", "observe"]
    assert result["season_completion"] == "not_evaluated"
    return result


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_spring_cash_excludes_unpriced_bin_and_retention_is_item_scoped():
    state = sample(items=[item(FISH, 1, 0, 2)])
    state.update(menu="ItemGrabMenu", menu_state={
        "id": "opened-chest", "kind": "container", "container": {
            "target": OPEN.to_dict(), "items": [item(CROP, 1, 0, 4)],
        },
    })
    details = shipping(state, items=[item(FORAGE, 2)])
    report = await audit(ReadFixture(state, details=details),
                         retain_item_ids=(FISH, CROP, FORAGE), known_chests=(REMOTE,))
    assert report["game_date"] == SPRING and report["wallet"] == 500
    assert report["shipping"] == {
        "pending_settlement": False, "menu_total": None,
        "items": [{"item_id": FORAGE, "quality": 0, "quantity": 2}],
    }
    assert report["reserve"] == {"amount": None, "shortfall": None, "status": "amount_unspecified"}
    chests = {TileRef(**chest["target"]): chest["items"] for chest in report["inventory"]["chests"]}
    assert chests[OPEN][0]["item_id"] == CROP and chests[CLOSED] is None and chests[REMOTE] is None
    assert [report["keep_one"][key]["verified"] for key in (FISH, CROP, FORAGE)] == [True, True, None]


@pytest.mark.anyio
@pytest.mark.parametrize(("reserve", "shortfall", "status"), [
    (600, 100, "shortfall"), (400, 0, "covered"), (0, 0, "covered"), (None, None, "amount_unspecified"),
])
async def test_summer_uses_observed_wallet_without_adding_settlement_menu(reserve, shortfall, status):
    state = sample(SUMMER, items=[])
    state.update(menu="ShippingMenu", menu_state={"id": "settling", "kind": "ShippingMenu"})
    report = await audit(ReadFixture(state, details=shipping(state, pending=True, total=300)), reserve_gold=reserve)
    assert report["wallet"] == 500 and report["game_date"] == SUMMER
    assert report["shipping"] == {"pending_settlement": True, "menu_total": 300, "items": []}
    assert report["reserve"] == {"amount": reserve, "shortfall": shortfall, "status": status}
    assert report["inventory"]["backpack"] == []


@pytest.mark.anyio
@pytest.mark.parametrize("disagreement", ["wallet", "date", "unsupported"])
async def test_unscoped_shipping_reads_leave_wallet_and_stock_available(disagreement):
    state = sample(items=[item(FISH, None)])
    details = shipping(state, items=[item(FORAGE, 2)])
    if disagreement == "wallet":
        details["data"]["wallet"] = 400
    elif disagreement == "date":
        details["day"] += 1
    else:
        details = None
    report = await audit(ReadFixture(state, details=details), retain_item_ids=(FISH,), reserve_gold=550)
    assert report["wallet"] == 500 and report["reserve"]["shortfall"] == 50
    assert report["shipping"] == {"pending_settlement": None, "menu_total": None, "items": None}
    assert report["inventory"]["backpack"][0]["quantity"] is None
    assert report["keep_one"][FISH]["verified"] is None


@pytest.mark.anyio
async def test_unknown_wallet_and_inventory_do_not_count_as_zero():
    state = sample(wallet=None)
    state["inventory"] = None
    report = await audit(ReadFixture(state), reserve_gold=25, retain_item_ids=(FISH,))
    assert report["wallet"] is None and report["inventory"]["backpack"] is None
    assert report["reserve"] == {"amount": 25, "shortfall": None, "status": "wallet_unknown"}
    assert report["keep_one"][FISH]["verified"] is None


@pytest.mark.anyio
async def test_context_change_leaves_no_cross_save_report():
    state = sample()
    fixture = ReadFixture(state, details=shipping(state), fresh={"save_key": "other-save"})
    with pytest.raises(SeasonPaused, match="spring_closeout_context_changed"):
        await read_spring_closeout(fixture.read)
    assert fixture.actions == ["observe", "farm_details", "observe"]


@pytest.mark.anyio
async def test_another_date_never_advances_to_closeout():
    fixture = ReadFixture(sample("Spring 27, Year 1"))
    with pytest.raises(SeasonPaused, match="outside_spring_closeout_dates"):
        await read_spring_closeout(fixture.read)
    assert fixture.actions == ["observe"]


@pytest.mark.anyio
async def test_a_chest_closed_during_reads_cannot_prove_retention():
    state = sample()
    state.update(menu="ItemGrabMenu", menu_state={
        "id": "previous", "kind": "container",
        "container": {"target": CLOSED.to_dict(), "items": [item(FISH, 1)]},
    })
    fixture = ReadFixture(state, details=shipping(state), fresh={"menu": None, "menu_state": None})
    report = await audit(fixture, retain_item_ids=(FISH,))
    assert report["inventory"]["chests"] == [{"items": None, "target": CLOSED.to_dict()}]
    assert report["keep_one"][FISH]["verified"] is None
    assert report["shipping"]["items"] is None


@pytest.mark.anyio
async def test_closeout_reads_native_reply_shapes_over_mcp_stdio(tmp_path):
    state = sample(SUMMER, wallet=0, items=[item(FISH, 1, quality=2)])
    state["storage"] = {"chests": [{"target": CLOSED.to_dict(), "category": "fish"}]}
    requests = []

    async def bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request["op"])
            if request["op"] == "observe":
                reply = {
                    **state, "schema": 1, "ok": True, "action_protocol": 1, "seq": len(requests),
                    "game_date": {"year": 1, "season": "summer", "day": 1},
                    "inventory": state["inventory"]["items"], "inventory_capacity": 12, "tiles": [],
                }
            else:
                assert request["op"] == "farm_details" and request["section"] == "shipping"
                reply = {"schema": 1, **shipping(state, items=[item(FORAGE, 1)])}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        env = {"STARDEW_BRIDGE_PORT": str(listener.sockets[0].getsockname()[1]), "STARDEW_GAME_DIR": str(tmp_path)}
        async with connect("--bridge", "agentcontrol", env=env) as client:
            async def read(tool, args):
                result = await client.call_tool(tool, args)
                assert not result.isError
                return result.structuredContent

            report = await read_spring_closeout(read, retain_item_ids=(FISH, FORAGE), reserve_gold=25)
    assert requests == ["observe", "farm_details", "observe"]
    assert report["game_date"] == SUMMER and report["wallet"] == 0
    assert report["reserve"]["shortfall"] == 25
    assert report["inventory"]["chests"] == [{"target": CLOSED.to_dict(), "items": None}]
    assert report["keep_one"][FISH]["verified"] is True and report["keep_one"][FORAGE]["verified"] is None
    assert report["shipping"]["items"] == [{"item_id": FORAGE, "quality": 0, "quantity": 1}]
