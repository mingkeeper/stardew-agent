import asyncio

import pytest

from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import SeasonLoop
from stardew_agent.season_m1 import decide_m1

from test_season_loop import World


DATE = "Spring 1, Year 1"
GIFT = {"map_id": "FarmHouse", "x": 4, "y": 7}
EXIT = {"map_id": "Farm", "x": 64, "y": 15}
PLAN = SeasonPlan.model_validate({
    "source_text": "春一领取礼盒并到农场种防风草", "start_date": DATE, "end_date": DATE,
    "constraints": [], "unrecognized": [], "goals": [{
        "id": "plant", "deadline": DATE, "priority": 1, "prerequisites": [], "alternatives": [],
        "success": [{"metric": "parsnip_tiles_planted", "operator": "eq", "value": 1}],
    }],
})


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["dialogue", "deadline_dialogue", "thaw", "freeze", "ready_retracted",
                                  "control", "save", "farmer", "restart", "legacy"])
async def test_first_farm_travel_waits_read_only_after_gift_recovery(tmp_path, case):
    world = World()
    state = world.state
    state.update(map_id="FarmHouse", tiles=[], exits=[{"destination": EXIT, "available": True}],
                 interactions=[{"id": "starter_gift:4:7", "target": GIFT, "kind": "starter_gift", "available": True}])
    state["player"].update(GIFT)
    if case != "legacy":
        state["special"] = {"position": {"ready": True}}
    resumed_reads = 0
    finished_reads = 0

    async def call(tool, args):
        nonlocal resumed_reads, finished_reads
        if tool == "observe":
            if state["map_id"] == "FarmHouse" and any(row["status"] == "resumed" for row in loop.records()):
                resumed_reads += 1
                if (case, resumed_reads) in {("deadline_dialogue", 12), ("dialogue", 2)}:
                    state.update(menu="DialogueBox", menu_state={"id": "gift-message", "kind": "dialogue",
                                 "options": [{"id": "continue", "available": True}]})
                if case == "ready_retracted" and resumed_reads == 1:
                    state["special"]["position"]["ready"] = False
                if resumed_reads == 2:
                    if case == "thaw":
                        state["special"]["position"]["ready"] = True
                    if case == "control":
                        state["control_epoch"] += 1
                    if case == "save":
                        state["save_key"] = "other-save"
                    if case == "farmer":
                        state["player"]["farmer_id"] = "other-farmer"
                await asyncio.sleep(0)
                finished_reads += 1
            return await world.call(tool, args)
        receipt = await world.call(tool, args)
        if tool == "interact":
            assert state["interactions"] and args["target"] == GIFT
            state["interactions"] = []
            state["inventory"]["items"] = [{"slot": 0, "item_id": "(O)472", "quantity": 15}]
            if case not in {"legacy", "ready_retracted"}:
                state["special"]["position"]["ready"] = False
            raise ConnectionError("disconnected after the gift was granted")
        if tool == "menu_choose":
            assert args["menu_id"] == "gift-message"
            state.update(menu=None, menu_state=None)
            state["special"]["position"]["ready"] = True
        elif tool == "travel_to":
            assert args["target"] == EXIT and state["menu"] is None
            if case != "legacy" and state["special"]["position"]["ready"] is False:
                return {**receipt, "status": "failed", "reason": "movement_timeout"}
            state["player"].update(EXIT)
            state.update(map_id="Farm", exits=[])
        else:
            pytest.fail(f"unexpected write {tool}")
        return receipt

    async def decide(snapshot, plan, records, read):
        if snapshot["map_id"] == "Farm":
            return None
        return await decide_m1(snapshot, plan, records, read)

    path = tmp_path / "gift.sqlite"

    def new_loop():
        return SeasonLoop(call, path, run_id="gift", decide=decide, observe_interval=0)

    loop = new_loop()
    assert (await loop.run(PLAN))["reason"] == "disconnected"
    loop = new_loop()
    result = await loop.run(PLAN)
    if case in {"freeze", "restart", "ready_retracted", "control", "save", "farmer"}:
        reason = {"control": "control_changed", "save": "save_mismatch", "farmer": "save_mismatch"}.get(
            case, "starter_gift_travel_not_ready",
        )
        assert (result["status"], result["reason"], result["operation_id"]) == ("paused", reason, None)
        assert [tool for tool, _ in world.writes] == ["interact"]
        assert [row["evidence"]["tool"] for row in loop.records() if row["status"] == "intent"] == ["interact"]
        assert resumed_reads == finished_reads == (12 if case in {"freeze", "restart", "ready_retracted"} else 2)
        if case != "restart":
            return
        state["special"]["position"]["ready"] = True
        loop = new_loop()
        result = await loop.run(PLAN)

    assert result == {"status": "completed", "game_date": DATE}
    menus = ["menu_choose"] if case in {"dialogue", "deadline_dialogue"} else []
    assert [tool for tool, _ in world.writes] == ["interact", *menus, "travel_to"]
    move, = (row for row in loop.records() if row["status"] == "intent" and row["evidence"]["tool"] == "travel_to")
    before = move["evidence"]["before"]
    if case == "legacy":
        assert "special" not in before
    else:
        assert before["special"]["position"]["ready"] is True
    assert before["menu"] is None and state["inventory"]["items"][0]["quantity"] == 15
