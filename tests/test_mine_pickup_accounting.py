"""Verify lower-mine pickups against both the original receipt and the whole backpack."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_loop import SeasonPaused
from stardew_agent.season_mine_descent_evidence import mine_pickup_accounting
from stardew_agent.season_mine_materials import _reconcile
from test_mcp_server import anyio_backend
from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, stack, tile


PRIMARY, INCIDENTAL = "1" * 32, "2" * 32
COAL = "(O)382"


def sample(tool):
    world = DescentWorld()
    world.reenter(84)
    before = world.state
    before["seq"] = 64
    drop = stack(COAL, id=INCIDENTAL, target=tile(84, 4, 1), mine_level=84)
    target = {"id": PRIMARY, "target": tile(84, 3, 1)}
    if tool == "mine_node":
        target.update(id="stone", item_id="(O)40", remaining_durability=4)
        before["mining"]["nodes"] = [target]
        before["pickups"] = [drop]
    else:
        before["pickups"] = [drop, {**drop, **target}]
    args = {"operation_id": "mine-action", "session_id": before["session_id"], "control_epoch": before["control_epoch"],
            "visit_id": "visit-84", "target": target["target"], "target_id": target["id"], "max_hits": 2}
    intent = {"operation_id": args["operation_id"], "metadata": {},
              "evidence": {"before": before, "arguments": args, "tool": tool}}
    after = deepcopy(before)
    after["seq"] = 65
    after["pickups"] = []
    after["mining"]["nodes"] = []
    after["inventory"]["items"].extend([stack(COAL, 2, slot=3), stack(COAL, 1, slot=4, quality=2)])
    receipt = {key: args[key] for key in ("operation_id", "session_id", "control_epoch", "target")}
    bound = {"floor": 84, "visit_id": "visit-84", "target_id": target["id"]}
    gain = {"item_id": COAL, "quality": 0, "quantity": 1}
    receipt.update(
        status="succeeded", reason="node_broken" if tool == "mine_node" else "picked_up", before=bound,
        after={**bound, "node_present": False, "drop_present": False, "hits": 2,
               "pickup_batches": [{**gain, "drop_id": PRIMARY}], "picked_up": [gain], "inventory_gains": [dict(gain)]},
    )
    return intent, receipt, after


@pytest.mark.parametrize("tool", ["mine_node", "mine_pickup"])
def test_same_item_with_distinct_native_and_independent_guids(tool):
    intent, receipt, after = sample(tool)
    evidence = mine_pickup_accounting(intent, receipt, after)
    row = {"item_id": COAL, "quality": 0, "quantity": 1}
    assert evidence == {
        "pickup_batches": [{**row, "drop_id": PRIMARY}],
        "independent_pickup_batches": [{**row, "drop_id": INCIDENTAL}],
        "unattributed_inventory_gains": [{**row, "quality": 2}],
    }
    with pytest.raises(SeasonPaused, match="mine_materials_gain_unverified"):
        _reconcile(intent, receipt, after)

    # A native inventory report can include the extra unit before observation.
    receipt["after"]["inventory_gains"][0]["quantity"] = 2
    assert mine_pickup_accounting(intent, receipt, after) == evidence


@pytest.mark.parametrize("fault", ["missing_ground", "duplicate", "wrong_floor", "double_claim", "debit", "missing_primary",
                                  "contradictory_native", "takeover"])
def test_unknown_additions_do_not_override_required_pickup_evidence(fault):
    intent, receipt, after = sample("mine_node")
    ground = intent["evidence"]["before"]["pickups"]
    if fault == "missing_ground":
        ground.clear()
        evidence = mine_pickup_accounting(intent, receipt, after)
        assert evidence["independent_pickup_batches"] == []
        assert evidence["unattributed_inventory_gains"] == [
            {"item_id": COAL, "quality": 0, "quantity": 1}, {"item_id": COAL, "quality": 2, "quantity": 1},
        ]
        return
    if fault == "duplicate":
        ground.append(deepcopy(ground[0]))
    if fault == "wrong_floor":
        ground[0]["mine_level"] = 83
    if fault == "double_claim":
        ground[0]["id"] = PRIMARY
    if fault == "debit":
        after["inventory"]["items"].pop(0)
    if fault == "missing_primary":
        after["inventory"]["items"].pop(3)
    if fault == "contradictory_native":
        receipt["after"]["inventory_gains"][0]["quantity"] = 3
    if fault == "takeover":
        after["control_epoch"] += 1
    with pytest.raises(SeasonPaused):
        mine_pickup_accounting(intent, receipt, after)


@pytest.mark.anyio
async def test_receipt_reopen_with_independent_ground_batch_never_replays_original_node(tmp_path):
    world = DescentWorld()
    world.reenter(82)
    world.state["pickups"] = [stack(COAL, id=INCIDENTAL, target=tile(82, 0, 0), mine_level=82)]
    native = world.call

    async def call(tool, args):
        ticket = await native(tool, args)
        if tool == "mine_node":
            world.state["pickups"] = []
            world.gain(COAL, 1)
            world.ladder()
            world.lose_observation = True
        return ticket

    world.call = call
    limits = replace(LIMITS, start_floor=82, finish_floor=83, objective="depth")
    journal = tmp_path / "mine.sqlite"
    first = await host(world, journal, limits).run(GOALS)
    assert first["reason"] == "disconnected" and len(world.writes) == 1
    loop = host(world, journal, limits)
    assert (await loop.run(GOALS))["status"] == "completed"
    result, = [row["evidence"] for row in loop.records() if row["status"] == "observed"
               and row["operation_id"] == first["operation_id"]]
    assert result["pickup_batches"] == []
    assert [batch["drop_id"] for batch in result["independent_pickup_batches"]] == [INCIDENTAL]
    assert [tool for _, tool, _ in world.writes] == ["mine_node", "mine_transition"]
