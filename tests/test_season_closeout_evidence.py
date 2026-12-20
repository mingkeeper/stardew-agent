"""Project scoped SeasonLoop provenance into the read-only season audit."""

from copy import deepcopy

import pytest

from stardew_agent.contracts import TileRef
from stardew_agent.season_closeout import read_spring_closeout
from stardew_agent.season_closeout_evidence import derive_spring_closeout_inputs
from stardew_agent.season_loop import PlannedAction, SeasonLoop
from stardew_agent.season_spring_harvest import MARKER

from test_season_closeout import CROP, FISH, FORAGE, ReadFixture, item, sample, shipping


RUN = "spring-run"
SAVE = "isolated-save"
FARMER = "farmer"
DATE = "Spring 5, Year 1"
POTATO, OLD, SEED, CHEST = "(O)192", "(O)145", "(O)472", "(BC)130"
BOX, ORIGINAL, PURCHASED, WATER, WILD = [TileRef("Farm", x, 2) for x in range(3, 8)]


@pytest.fixture
def anyio_backend():
    return "asyncio"


def derive(records):
    return derive_spring_closeout_inputs(records, run_id=RUN, save_id=SAVE, farmer_id=FARMER)


@pytest.fixture
async def harvested_journal(tmp_path, anyio_backend, request):
    with_disposals = getattr(request, "param", False)
    slots = [item(CHEST, 1, 0), item(CROP, 5, 1), item(OLD, 2, 2), item(SEED, 3, 3)]
    state = sample(DATE, items=slots)
    state["map_id"] = state["player"]["map_id"] = "Farm"
    tiles = {target: {**target.to_dict(), "in_bounds": True, "same_frame": True}
             for target in (BOX, ORIGINAL, PURCHASED, WATER, WILD)}
    tiles[ORIGINAL]["crop"] = {"crop_id": SEED, "dead": False, "fully_grown": True}
    tiles[PURCHASED]["crop"] = {"crop_id": "(O)475", "dead": False, "fully_grown": True}
    tiles[WILD]["obstacle"] = "forage"
    state.update(tiles=list(tiles.values()), interactions=[])
    schedule = [
        PlannedAction(None, "chest_place", {"target": BOX.to_dict(), "item_id": CHEST, "source_slot": 0, "quality": 0}),
        PlannedAction(None, "farm_harvest", {"target": ORIGINAL.to_dict()}, metadata={"harvest_item_id": CROP}),
        PlannedAction(None, "farm_harvest", {"target": PURCHASED.to_dict()},
                      metadata={MARKER: {"seed_id": "(O)475", "item_id": POTATO}}),
        PlannedAction(None, "fish_once", {"target": WATER.to_dict()}),
        PlannedAction(None, "fish_once", {"target": WATER.to_dict()}),
        PlannedAction(None, "farm_clear", {"target": WILD.to_dict(), "obstacle": "forage"}),
    ]
    if with_disposals:
        schedule.extend([
            PlannedAction(None, "farm_ship", {"target": BOX.to_dict(), "item_id": FISH, "source_slot": 6,
                                             "day": 4, "quality": 0, "quantity": 1, "expected_shipped": 0}),
            PlannedAction(None, "farm_ship", {"target": BOX.to_dict(), "item_id": FISH, "source_slot": 7,
                                             "day": 4, "quality": 1, "quantity": 1, "expected_shipped": 0}),
            PlannedAction(None, "bundle_donate", {"item_id": FORAGE, "quantity": 1, "slot": 10, "quality": 0,
                                                 "page_id": "spring", "bundle_id": 1, "ingredient_index": 0}),
        ])
    actions = iter(schedule)
    quality = 0

    async def call(tool, args):
        nonlocal quality
        if tool == "observe":
            state["seq"] += 1
            return {"ok": True, "observation": deepcopy(state)}
        bag = state["inventory"]["items"]
        receipt = {"status": "succeeded", "reason": "completed",
                   **{key: args[key] for key in ("operation_id", "session_id", "control_epoch")}}
        if tool == "chest_place":
            bag.pop(0)
            state["interactions"].append({"kind": "chest", "target": BOX.to_dict()})
            raise ConnectionError("box appeared before receipt")
        if tool == "farm_harvest":
            if args["target"] == ORIGINAL.to_dict():
                tiles[ORIGINAL]["crop"] = None
                bag.append(item(CROP, 1, 4, 2))
            else:
                assert args["target"] == PURCHASED.to_dict()
                tiles[PURCHASED]["crop"] = None
                bag.append(item(POTATO, 1, 5))
                bag[2]["quantity"] += 1  # Ignore seeds gained during the harvest window.
        elif tool == "fish_once":
            caught = item(FISH, 1, 6 + quality, quality)
            bag.append(caught)
            quality += 1
            receipt.update(reason="fish_caught", after={
                "items": [caught], "catch_kind": "fish", "landed": {"x": WATER.x, "y": WATER.y},
            })
        elif tool == "farm_ship":
            bag.remove(next(row for row in bag if row["slot"] == args["source_slot"]))
            state.setdefault("shipped", []).append(item(FISH, 1, quality=args["quality"]))
        elif tool == "bundle_donate":
            next(row for row in bag if row["item_id"] == FORAGE)["quantity"] -= 1
            state["bundle_completed"] = [FORAGE]
        else:
            assert tool == "farm_clear"
            tiles[WILD].pop("obstacle")
            amount = 2 if with_disposals else 1
            bag.append({**item(FORAGE, amount, 10), "category": "forage"})
            receipt.update(before={"obstacle": "forage"}, after={"cleared": True, "picked_up": {FORAGE: amount}})
        return receipt

    async def policy(state, plan, records, read):
        return next(actions, None)

    path = tmp_path / "spring.sqlite"
    plan = {"source_text": "收菜、钓鱼并采集", "goals": [], "start_date": None, "end_date": None,
            "constraints": [], "unrecognized": ["仅供执行证据测试"]}
    loop = SeasonLoop(call, path, run_id=RUN, decide=policy)
    assert (await loop.run(plan))["reason"] == "disconnected"
    loop = SeasonLoop(call, path, run_id=RUN, decide=policy)
    assert (await loop.run(plan))["status"] == "completed"
    return loop.records()


@pytest.mark.anyio
async def test_verified_gains_supply_closeout_without_inferring_storage(harvested_journal):
    manifest = derive(harvested_journal)
    assert set(manifest["retain_item_ids"]) == {CROP, POTATO, FISH, FORAGE}
    assert len(manifest["retain_item_ids"]) == 4 and len(manifest["retention_evidence"][FISH]) == 2
    assert manifest["known_chests"] == [BOX]
    placement, = manifest["chest_evidence"]
    assert placement["target"] == BOX.to_dict()
    assert placement["operation_id"] and placement["intent_ref"] and placement["after_ref"]
    assert placement["game_date"] == DATE

    state = sample(wallet=500, items=[item(CROP, 1, quality=2), item(OLD, 9)])
    state["interactions"] = []
    reads = ReadFixture(state, details=shipping(state, items=[item(FISH, 1)]))
    direct = await read_spring_closeout(reads.read)
    assert direct["keep_one"] == {} and direct["inventory"]["chests"] == []

    reads = ReadFixture(state, details=shipping(state, items=[item(FISH, 1)]))
    report = await read_spring_closeout(
        reads.read, retain_item_ids=manifest["retain_item_ids"], known_chests=manifest["known_chests"], reserve_gold=525,
    )
    assert reads.actions == ["observe", "farm_details", "observe"]
    assert report["wallet"] == 500 and report["reserve"]["shortfall"] == 25
    assert report["inventory"]["chests"] == [{"target": BOX.to_dict(), "items": None}]
    assert report["keep_one"][CROP]["verified"] is True
    assert report["keep_one"][FISH]["verified"] is None  # The only current fish is in the shipping bin.
    assert report["season_completion"] == "not_evaluated"


@pytest.mark.anyio
@pytest.mark.parametrize("invalid", ["run", "farmer", "save", "summer", "bad_snapshot", "ambiguous_pickup", "wrong_category",
                                      "unconfirmed_catch", "bad_harvest", "existing_chest"])
async def test_unverified_or_non_target_evidence_does_not_make_retain_targets(harvested_journal, invalid):
    rows = deepcopy(harvested_journal)
    tool = "fish_once" if invalid == "unconfirmed_catch" else "farm_harvest" if invalid == "bad_harvest" else (
        "chest_place" if invalid == "existing_chest" else "farm_clear"
    )
    ops = {row["operation_id"] for row in rows if row["status"] == "intent" and row["evidence"]["tool"] == tool}
    for row in rows:
        if row.get("operation_id") not in ops:
            continue
        evidence = row["evidence"]
        if invalid in {"run", "farmer", "save"}:
            row[f"{invalid}_id"] = "another"
        elif invalid == "summer":
            row["game_date"] = "Summer 1, Year 1"
            if "before" in evidence:
                evidence["before"]["game_date"] = row["game_date"]
            if "after" in evidence:
                evidence["after"]["game_date"] = row["game_date"]
        elif invalid == "bad_snapshot" and "after" in evidence:
            evidence["after"]["save_key"] = "another"
        elif invalid == "ambiguous_pickup" and row["status"] == "receipt":
            evidence["receipt"]["after"]["picked_up"][SEED] = 1
        elif invalid == "wrong_category" and "after" in evidence:
            next(slot for slot in evidence["after"]["inventory"]["items"] if slot["item_id"] == FORAGE)["category"] = "seeds"
        elif invalid == "unconfirmed_catch" and row["status"] == "receipt":
            evidence["receipt"]["after"]["pending_items"] = [item(FISH, 1)]
        elif invalid == "bad_harvest" and "after" in evidence:
            evidence["after"]["inventory"]["items"] = [item(CROP, 5)]
        elif invalid == "existing_chest" and "before" in evidence:
            evidence["before"]["interactions"].append({"kind": "chest", "target": BOX.to_dict()})

    manifest = derive(rows)
    expected = {CROP, POTATO, FISH, FORAGE}
    if invalid == "unconfirmed_catch":
        expected.remove(FISH)
    elif invalid == "bad_harvest":
        expected -= {CROP, POTATO}
    elif invalid != "existing_chest":
        expected.remove(FORAGE)
    assert set(manifest["retain_item_ids"]) == expected
    assert manifest["known_chests"] == ([] if invalid == "existing_chest" else [BOX])
