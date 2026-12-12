import asyncio

from stardew_agent.backends.fake import FakeBackend
from stardew_agent.contracts import BackendError, DoctorStatus
from stardew_agent.skills.farming import run_action


def test_quest_claim_recovers_lost_reward_receipt_without_paying_again(monkeypatch):
    game = FakeBackend()
    game.quest["status"] = "completed"
    initial = game.observe()
    quest_id = initial.social["quests"][0]["quest_id"]
    reward = initial.social["quests"][0]["reward"]
    submit = game.action
    calls = []
    lost_receipts = []

    def drop_first_reward_receipt(request, *, poll=False):
        calls.append((request, poll))
        receipt = submit(request, poll=poll)
        if receipt["reason"] == "reward_claimed" and not lost_receipts:
            lost_receipts.append(receipt)
            raise BackendError(DoctorStatus.BRIDGE_ERROR, "response_timeout", "领奖回执丢失")
        return receipt

    monkeypatch.setattr(game, "action", drop_first_reward_receipt)
    receipt = asyncio.run(run_action(game, "quest_claim", {
        "session_id": initial.session_id,
        "control_epoch": initial.control_epoch,
        "operation_id": "claim-with-lost-receipt",
        "quest_id": quest_id,
    }))

    request = calls[0][0]
    assert calls == [(request, False), (request, True), (request, True)]
    assert lost_receipts == [receipt]
    assert receipt["after"]["gold_gained"] == reward
    after = game.observe()
    assert after.social["claimed_quests"] == [quest_id]
    assert after.wallet == initial.wallet + reward
