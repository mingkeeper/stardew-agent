"""Mine actions keep their receipt separate from incidental backpack changes."""

from copy import deepcopy
from dataclasses import replace

import pytest

from stardew_agent.season_loop import COMPLETED_ACTION_STATUSES

from test_mcp_server import anyio_backend
from test_season_mine_descent import DescentWorld, GOALS, LIMITS, host, stack, terrain, tile

ORE = "(O)384"
COAL = "(O)382"
DEBIT = "(O)424"
KINDS = {
    "stone": "mine_node", "pickup": "mine_pickup", "scythe": "mine_scythe",
    "engagement": "mine_node", "defense": "mine_node", "reward": "mine_reward",
    "ladder": "mine_transition",
}
PRINCIPAL = {"stone": ORE, "pickup": ORE, "engagement": ORE, "defense": ORE, "reward": COAL}
INDEPENDENT = "e" * 32


class PickupMatrixWorld(DescentWorld):
    def __init__(self, kind, case):
        super().__init__()
        self.reenter(82)
        self.kind, self.case = kind, case
        self.operation = self.original_receipt = None
        self.post_reads = 0
        main_item = PRINCIPAL.get(kind, ORE)
        self.extra = main_item if case == "same_item" else ORE if main_item == COAL else COAL
        self.state["mining"]["nodes"] = []
        self.state["inventory"]["items"].append(stack(DEBIT, 2, slot=3))
        self.mine = self.state["mining"]
        self.watch = self.state["mine_survival"]
        self.watch.update(enabled=True, clearance_supported=True, min_health=35, recovered_epoch=None,
                          interrupted_operation_id=None, reason=None)
        if kind in {"stone", "engagement", "defense"}:
            self.node("gold", "(O)764", 2, 3)
        elif kind == "pickup":
            self.state["pickups"] = [stack(ORE, id="a" * 32, target=tile(82, 2, 1), mine_level=82, chunk_count=1)]
        elif kind == "reward":
            self.mine["rewards"] = [{"id": "coal", "kind": "coal_bag", "state": "available",
                                     "target": tile(82, 2, 1), "approach": tile(82, 2, 0)}]
        else:
            self.ladder()
        if kind == "scythe":
            self.weed(3, 0, durability=0)
            self.state["tiles"][3] = terrain(82, 3, 0, "w")
        if kind == "engagement":
            self.configure_engagement()
        else:
            self.state["tiles"].append(terrain(82, 2, 1, "."))
        if case == "independent":
            self.state["pickups"].append(stack(ORE, id=INDEPENDENT, target=tile(82, 3, 1),
                                               mine_level=82, chunk_count=1))

    def configure_engagement(self):
        self.state["player"].update(tile(82, 4, 6))
        node = self.mine["nodes"][0]
        node["target"] = tile(82, 4, 8)
        self.mine["monsters"] = [{"id": "brute", "health": 160, "target": tile(82, 4, 12)}]
        self.mine["engagement_node_routes"] = [{
            "target_id": node["id"], "target": node["target"], "visit_id": "visit-82",
            "control_epoch": self.state["control_epoch"], "start": tile(82, 4, 6), "stand": tile(82, 4, 7),
            "path": [tile(82, 4, 7)], "monster_id": "brute",
            "engagement_stand": tile(82, 4, 11), "engagement_path": [tile(82, 4, y) for y in range(7, 12)],
            "required_hits": 1, "hit_stamina": 2,
        }]
        self.state["tiles"] = [terrain(82, 4, y, "n" if y == 8 else ".") for y in range(6, 12)]

    async def call(self, tool, args):
        state = self.state
        if tool == "observe":
            if self.operation and len(self.writes) == 1:
                self.post_reads += 1
                if self.case == "disconnect" and self.post_reads == 1:
                    raise ConnectionError("receipt journaled before a transport drop")
                if self.kind in {"engagement", "defense"} and self.post_reads == 3 and self.case != "takeover":
                    state["control_epoch"] = 2
                    self.watch.update(state="watching", recovered_epoch=2, reason=None, remaining_ms=58_000)
                    self.mine["monsters"] = []
                    if self.kind == "defense" and self.case in {"same_item", "different_item", "disconnect", "lost_frame"}:
                        self.gain(self.extra, 1)
                if self.case == "late_extra" and self.post_reads == 2:
                    self.gain(self.extra, 1)
                if self.case == "late_primary" and self.post_reads == 2:
                    self.gain(PRINCIPAL[self.kind], 1)
                if self.case == "lost_frame" and self.post_reads == 1:
                    return {"ok": True, "observation": deepcopy(state)}
            return await super().call(tool, args)

        sources = state["pickups"] if tool == "mine_pickup" else state["mining"]["nodes"]
        original = deepcopy(sources) if self.case == "source_unchanged" and self.operation is None else None
        response = await super().call(tool, args)
        if self.operation is not None:
            return response
        assert tool == KINDS[self.kind]
        self.operation = args["operation_id"]
        if self.kind in {"stone", "pickup", "reward", "defense"}:
            self.ladder()
        if self.kind == "engagement":
            before = response["before"]
            before.update(hits=0, node_present=True, remaining_durability=3, stamina=270)
            response["after"].update(remaining_durability=None, stamina=268)
            next(row for row in state["tiles"] if row["y"] == 8)["route_passable"] = True
            self.mine["engagement_node_routes"] = []
            self.mine["transitions"] = [{"id": "ladder", "kind": "ladder_down", "target": tile(82, 5, 9),
                                         "destination_level": 83}]
        if self.kind in {"engagement", "defense"}:
            response["before"].update(hits=0, node_present=True)
            state["control_epoch"] = 1
            self.watch.update(state="defending", reason="approaching_threat", remaining_ms=59_000)
        if self.case in {"same_item", "different_item", "disconnect", "lost_frame"} and self.kind != "defense":
            self.gain(self.extra, 1)
        if self.case == "independent":
            state["pickups"] = [row for row in state["pickups"] if row["id"] != INDEPENDENT]
            self.gain(ORE, 1)
        if original is not None:
            # A same-item increase is visible but the position-bound source is unchanged.
            sources[:] = original
        if self.case == "debit":
            next(row for row in state["inventory"]["items"] if row["item_id"] == DEBIT)["quantity"] -= 1
        if self.case in {"late_primary", "never_primary"}:
            next(row for row in state["inventory"]["items"] if row["item_id"] == PRINCIPAL[self.kind])["quantity"] -= 1
            state["inventory"]["items"] = [row for row in state["inventory"]["items"] if row["quantity"] > 0]
        if self.case == "contradictory":
            if self.kind == "scythe":
                response["after"]["target_cleared"] = False
            elif self.kind == "ladder":
                response["after"]["floor"] = 84
            elif self.kind == "reward":
                response["after"]["reward_state"] = "available"
            else:
                response["after"]["inventory_gains"] = []
        if self.case == "takeover":
            state["control_epoch"] += 3
            self.watch.update(enabled=False, state="disabled", reason="player_takeover", remaining_ms=0)
        self.original_receipt = deepcopy(response)
        return response


def journal_result(loop, operation):
    return [row for row in loop.records()
            if row["operation_id"] == operation and row["status"] in COMPLETED_ACTION_STATUSES]


@pytest.mark.anyio
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("case", ["clean", "same_item", "different_item", "late_extra", "disconnect", "lost_frame",
                                  "debit", "contradictory", "takeover"])
async def test_mine_receipt_and_incidental_pickup_matrix(tmp_path, kind, case):
    world = PickupMatrixWorld(kind, case)
    journal = tmp_path / "matrix.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    loop = host(world, journal, limits)
    first = await loop.run(GOALS)
    if case in {"disconnect", "lost_frame"}:
        assert first["status"] == "paused" and len(world.writes) == 1, first
        loop = host(world, journal, limits)
        first = await loop.run(GOALS)
    if case in {"debit", "contradictory", "takeover"}:
        assert first["status"] == "paused", first
        assert len(world.writes) == 1
        before_reopen = deepcopy(world.writes)
        assert (await host(world, journal, limits).run(GOALS))["status"] == "paused"
        assert world.writes == before_reopen
        return
    assert first["status"] == "completed", first
    settled, = journal_result(loop, world.operation)
    receipts = [row["evidence"]["receipt"] for row in loop.records()
                if row["operation_id"] == world.operation and row["status"] == "receipt"]
    assert receipts == [world.original_receipt]
    if kind in {"stone", "pickup"} and case in {"same_item", "different_item", "disconnect", "lost_frame"}:
        evidence = settled["evidence"]
        assert evidence["pickup_batches"] == world.original_receipt["after"]["pickup_batches"]
        assert evidence["independent_pickup_batches"] == []
        assert evidence["unattributed_inventory_gains"] == [{"item_id": world.extra, "quality": 0, "quantity": 1}]
    if kind not in {"stone", "pickup"} and case in {"same_item", "different_item"}:
        assert settled["evidence"]["non_action_inventory_gains"] == [
            {"item_id": world.extra, "quality": 0, "quantity": 1}
        ]
    before_reopen = deepcopy(world.writes)
    assert (await host(world, journal, limits).run(GOALS))["status"] == "completed"
    assert world.writes == before_reopen
    assert len({args["operation_id"] for _, _, args in world.writes}) == len(world.writes)


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["stone", "pickup", "reward", "engagement"])
@pytest.mark.parametrize("case", ["late_primary", "never_primary"])
async def test_primary_effect_requires_a_sufficient_frame(tmp_path, kind, case):
    world = PickupMatrixWorld(kind, case)
    journal = tmp_path / "late.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    loop = host(world, journal, limits)
    first = await loop.run(GOALS)
    if case == "late_primary":
        assert first["status"] == "completed", first
    if first["status"] == "paused":
        assert len(world.writes) == 1, first
        assert not journal_result(loop, world.operation)
        loop = host(world, journal, limits)
        outcome = await loop.run(GOALS)
    else:
        outcome = first
    if case == "never_primary":
        assert outcome["status"] == "paused", outcome
        assert not journal_result(loop, world.operation)
        assert len(world.writes) == 1
        return
    assert outcome["status"] == "completed", outcome
    settled, = journal_result(loop, world.operation)
    assert sum(row["quantity"] for row in settled["evidence"]["after"]["inventory"]["items"]
               if row["item_id"] == PRINCIPAL[kind]) >= 1
    assert sum(call["operation_id"] == world.operation for _, _, call in world.writes) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["stone", "pickup"])
async def test_same_item_increment_cannot_substitute_for_an_unchanged_target(tmp_path, kind):
    world = PickupMatrixWorld(kind, "source_unchanged")
    journal = tmp_path / "unchanged.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    loop = host(world, journal, limits)
    assert (await loop.run(GOALS))["status"] == "paused"
    assert (await host(world, journal, limits).run(GOALS))["status"] == "paused"
    assert len(world.writes) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["stone", "pickup"])
async def test_independent_same_item_drop_has_its_own_guid(tmp_path, kind):
    world = PickupMatrixWorld(kind, "independent")
    journal = tmp_path / "independent.sqlite"
    limits = replace(LIMITS, start_floor=82, finish_floor=83, objective="depth" if kind == "stone" else "ore")
    loop = host(world, journal, limits)
    outcome = await loop.run(GOALS)
    assert outcome["status"] == "completed", outcome
    settled, = journal_result(loop, world.operation)
    evidence = settled["evidence"]
    assert evidence["pickup_batches"] == world.original_receipt["after"]["pickup_batches"]
    assert evidence["independent_pickup_batches"] == [
        {"drop_id": INDEPENDENT, "item_id": ORE, "quality": 0, "quantity": 1}
    ]
    assert evidence["unattributed_inventory_gains"] == []
    assert len(world.writes) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("fault", ["takeover", "debit", "new_visit", "stale"])
async def test_delayed_posting_rechecks_control_and_inventory_before_commit(tmp_path, fault):
    world = PickupMatrixWorld("stone", "late_primary")
    native = world.call

    async def call(tool, args):
        reply = await native(tool, args)
        if tool == "observe" and world.post_reads == 2:
            frame = reply["observation"]
            if fault == "takeover":
                frame["control_epoch"] += 1
                frame["mine_survival"].update(enabled=False, reason="player_takeover")
            elif fault == "debit":
                next(row for row in frame["inventory"]["items"] if row["item_id"] == DEBIT)["quantity"] -= 1
            elif fault == "new_visit":
                frame["mining"]["visit_id"] = "revisited"
            else:
                frame["seq"] -= 1
        return reply

    world.call = call
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    loop = host(world, tmp_path / "late-guard.sqlite", limits)
    assert (await loop.run(GOALS))["status"] == "paused"
    assert not journal_result(loop, world.operation)
    assert len(world.writes) == 1


@pytest.mark.anyio
async def test_replay_rejects_an_inflated_non_action_gain(tmp_path):
    from stardew_agent.season_loop import SeasonPaused
    from stardew_agent.season_mine_descent import _ledger

    world = PickupMatrixWorld("reward", "same_item")
    limits = replace(LIMITS, start_floor=82, finish_floor=83)
    loop = host(world, tmp_path / "surplus.sqlite", limits)
    assert (await loop.run(GOALS))["status"] == "completed"
    rows = loop.records()
    record = next(row for row in rows if row["status"] == "observed")
    evidence = record["evidence"]
    evidence["non_action_inventory_gains"][0]["quantity"] += 1
    with pytest.raises(SeasonPaused, match="mine_materials_gain_unverified"):
        _ledger(evidence["after"], rows[:rows.index(record) + 1], {"limits": limits.document()})
