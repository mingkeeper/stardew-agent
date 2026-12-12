"""Recover the outcome of an interrupted Egg Festival seed purchase."""

from typing import Any

from ..backends.agentcontrol import AgentControlBackend
from ..contracts import ActionRequest, BackendError, Observation
from ..host_economy import plan_purchase, verify_purchase

_STRAWBERRY_SEED = "(O)745"


def recover_spring13_purchase(
    backend: AgentControlBackend, request: ActionRequest, before: Observation,
) -> dict[str, Any]:
    """Query the original request using a backend restored with its original owner."""
    terms = request.action_args or {}
    purchase_before = before.to_dict()
    quote = plan_purchase(purchase_before, _STRAWBERRY_SEED, terms.get("quantity", 0), stack_limit=999)
    festival = (before.special or {}).get("festival") or {}
    if (request.command != "shop_buy" or festival.get("id") != "festival_spring13"
            or request.session_id != before.session_id or request.control_epoch != before.control_epoch
            or quote is None or quote != {"menu_id": request.menu_id, **terms}):
        raise ValueError("需要彩蛋节草莓种子的原始购种请求和购前快照")

    try:
        receipt = backend.action(request, poll=True)
    except BackendError as error:
        receipt = {"status": "unknown", "reason": error.reason}
    try:
        after = backend.observe()
    except BackendError as error:
        return {
            "status": "paused", "reason": error.reason, "operation_id": request.operation_id,
            "evidence": {"receipt": receipt},
        }

    matched_receipt = (
        receipt.get("operation_id") == request.operation_id and receipt.get("session_id") == request.session_id
        and receipt.get("control_epoch") == request.control_epoch
        and receipt.get("status") == "succeeded" and receipt.get("reason") == "purchased"
    )
    verified = verify_purchase(purchase_before, after.to_dict(), _STRAWBERRY_SEED, terms)
    # Matching deltas alone cannot attribute a purchase when the original receipt is unavailable.
    status = "paused"
    reason = "purchase_state_unverified" if matched_receipt else "purchase_receipt_unverified"
    if matched_receipt and verified is True:
        status, reason = "verified", "purchased"
    return {
        "status": status, "reason": reason, "operation_id": request.operation_id,
        "evidence": {
            "receipt": receipt,
            "seqs": [before.seq, after.seq],
            "wallet": [before.wallet, after.wallet],
            "seeds": [snapshot.inventory.quantity_of(_STRAWBERRY_SEED) for snapshot in (before, after)],
        },
    }
