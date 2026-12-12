from dataclasses import replace

import pytest

from test_season_mine_descent import GOALS, LIMITS, DescentWorld, host, stack


class Floor80(DescentWorld):
    def __init__(self, *, early_receipt):
        super().__init__()
        self.early_receipt = early_receipt
        self.prompt_pending = False
        self.state["mining"]["rewards"] = self.state["mining"]["rewards"][:1]
        self.state["mining"]["nodes"] = []
        self.state["pickups"] = []
        self.continuations = 0

    def show_prompt(self):
        self.state["menu"] = "DialogueBox"
        self.state["menu_state"] = {"id": "fixture-prompt", "kind": "dialogue", "object_id": None,
                                    "options": [{"id": "continue", "available": True}], "closable": True}
        self.state["social"]["event_state"]["controllable"] = False

    async def call(self, tool, args):
        if tool == "observe" and self.prompt_pending:
            self.prompt_pending = False
            self.show_prompt()
        receipt = await super().call(tool, args)
        if tool == "mine_reward":
            # Redacted native receipt. The boots enter the bag while the prompt is still pending.
            self.state["inventory"]["items"][-1]["item_id"] = "(B)512"
            receipt["after"]["picked_up"] = [stack("(B)512")]
            if self.early_receipt:
                self.prompt_pending = True
            else:
                self.show_prompt()
                # The bridge confirms its source-bound menu before returning the reward receipt.
                self.continuations += 1
                self.state.update(menu=None, menu_state=None)
                self.state["social"]["event_state"]["controllable"] = True
        return receipt


@pytest.mark.anyio
@pytest.mark.parametrize("early_receipt", [True, False], ids=["reported-before-prompt", "settled-before-receipt"])
async def test_floor80_reward_receipt_must_wait_for_prompt_before_descent(tmp_path, early_receipt):
    world = Floor80(early_receipt=early_receipt)
    journal = tmp_path / "reward-prompt.sqlite"
    limits = replace(LIMITS, finish_floor=81)
    result = await host(world, journal, limits).run(GOALS)
    if early_receipt:
        assert result["reason"] == "mine_descent_control_unverified"
        assert [tool for _, tool, _ in world.writes] == ["mine_reward"]
        assert world.continuations == 0
    else:
        assert result["status"] == "completed"
        assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
        assert [tool for _, tool, _ in world.writes] == ["mine_reward", "mine_transition"]
        assert world.state["mining"]["floor"] == 81
        assert world.continuations == 1
    boots = [item for item in world.state["inventory"]["items"] if item["item_id"] == "(B)512"]
    assert len(boots) == 1 and boots[0]["quantity"] == 1
