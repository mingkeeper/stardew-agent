"""Read retention from one scoped journal and the current inventory only."""

from copy import deepcopy

import pytest

from stardew_agent.season_closeout import read_spring_closeout
from stardew_agent.season_loop import SeasonPaused

from test_season_closeout import CROP, FISH, FORAGE, REMOTE, ReadFixture, item, sample, shipping
from test_season_closeout_evidence import BOX, FARMER, OLD, POTATO, RUN, SAVE, SEED, anyio_backend, derive, harvested_journal


def open_box(frame, items=()):
    frame.update(menu="ItemGrabMenu", menu_state={
        "id": "open-box", "kind": "container", "container": {"target": BOX.to_dict(), "items": list(items)},
    })
    return frame


@pytest.mark.anyio
@pytest.mark.parametrize("harvested_journal", [True], indirect=True)
async def test_existing_closeout_cannot_distinguish_zero_from_unknown(harvested_journal):
    history = derive(harvested_journal)
    frame = open_box(sample(items=[item(CROP, 1), item(FORAGE, 1, 1)]))
    frame["map_id"] = frame["player"]["map_id"] = "Farm"
    frame["interactions"] = []
    read = ReadFixture(frame, details=shipping(frame, items=[item(FISH, 2)]))
    report = await read_spring_closeout(read.read, retain_item_ids=history["retain_item_ids"], known_chests=[BOX])
    assert report["keep_one"][FISH] == {
        "backpack_quantity": 0, "observed_chest_quantity": 0, "verified": None,
    }
    assert report["season_completion"] == "not_evaluated"


async def progress(frame, history, *, audited_chests=None):
    from stardew_agent.season_retention_progress import read_spring_retention_progress

    calls = []

    async def read(tool, args):
        calls.append((tool, args))
        assert tool == "observe" and args == {}
        return {"ok": True, "observation": deepcopy(frame)}

    report = await read_spring_retention_progress(read, history, run_id=RUN, save_id=SAVE,
                                                  farmer_id=FARMER, audited_chests=audited_chests)
    assert calls == [("observe", {})]
    return report


@pytest.mark.anyio
@pytest.mark.parametrize("harvested_journal", [True], indirect=True)
async def test_retention_uses_actual_balances_after_shipping_and_donation(harvested_journal):
    frame = deepcopy(harvested_journal[-1]["evidence"]["after"])
    assert frame["bundle_completed"] == [FORAGE] and len(frame["shipped"]) == 2
    assert [row["evidence"]["tool"] for row in harvested_journal if row["status"] == "intent"][-3:] == [
        "farm_ship", "farm_ship", "bundle_donate",
    ]
    open_box(frame)
    audit = await progress(frame, harvested_journal, audited_chests=[BOX])
    assert audit["status"] == "shortfall"
    assert set(audit["keep_one"]) == {CROP, POTATO, FISH, FORAGE}
    assert audit["keep_one"][FISH]["status"] == "shortfall"
    assert audit["keep_one"][FISH]["shortfall"] == 1
    assert audit["keep_one"][FORAGE]["backpack_quantity"] == 1
    assert audit["keep_one"][FORAGE]["status"] == "verified"
    assert audit["keep_one"][CROP]["backpack_quantity"] == 6  # one obtained, five already in the bag
    assert {category: result["status"] for category, result in audit["categories"].items()} == {
        "crops": "verified", "fish": "shortfall", "forage": "verified",
    }

    unscoped = await progress(frame, harvested_journal)
    assert unscoped["keep_one"][FISH]["status"] == "unknown"
    incomplete_scope = await progress(frame, harvested_journal, audited_chests=[])
    assert not incomplete_scope["storage_complete"]
    assert incomplete_scope["keep_one"][FISH]["status"] == "unknown"
    remote = await progress(frame, harvested_journal, audited_chests=[BOX, REMOTE])
    assert remote["unknown_chests"] == [REMOTE.to_dict()]
    assert remote["keep_one"][FISH]["status"] == "unknown"
    frame.update(menu=None, menu_state=None)
    closed = await progress(frame, harvested_journal, audited_chests=[BOX])
    assert closed["keep_one"][FISH]["status"] == "unknown" and closed["unknown_chests"] == [BOX.to_dict()]
    assert closed["keep_one"][FORAGE]["status"] == "verified"


@pytest.mark.anyio
async def test_retention_keeps_unknown_coverage_and_deduplicates_grade_and_event(harvested_journal):
    history = [row for row in harvested_journal if row["evidence"].get("tool") != "farm_clear"]
    frame = deepcopy(harvested_journal[-1]["evidence"]["after"])
    old_hat = item(OLD, 50, 11)
    frame["inventory"]["items"].append(old_hat)
    foreign = [{**row, "run_id": "unrelated"} for row in harvested_journal if row["evidence"].get("tool") == "farm_clear"]
    base = await progress(frame, history)
    report = await progress(frame, [*history, *deepcopy(history), *foreign])
    assert report == base
    assert report["status"] == "unknown"
    assert report["categories"]["forage"]["status"] == "unknown"
    assert {SEED, OLD, FORAGE}.isdisjoint(report["keep_one"])
    assert report["keep_one"][FISH]["backpack_quantity"] == 2
    assert report["keep_one"][FISH]["status"] == "verified"
    assert len(report["keep_one"][FISH]["acquisition_evidence"]) == 2


@pytest.mark.anyio
async def test_retention_verifies_all_covered_species_without_assuming_chest_absence(harvested_journal):
    frame = deepcopy(harvested_journal[-1]["evidence"]["after"])
    stack = next(row for row in frame["inventory"]["items"] if row["item_id"] == FISH)
    stack["quantity"] = None
    report = await progress(frame, harvested_journal)
    assert report["status"] == "verified" and not report["storage_complete"]
    assert report["keep_one"][FISH]["backpack_quantity"] is None
    assert report["keep_one"][FISH]["status"] == "verified"  # Another grade is visibly present.
    frame["inventory"]["items"] = [row for row in frame["inventory"]["items"] if row["item_id"] != FISH or row is stack]
    report = await progress(open_box(frame), harvested_journal, audited_chests=[BOX])
    assert report["storage_complete"]
    assert report["keep_one"][FISH]["status"] == "unknown"


@pytest.mark.anyio
async def test_ambiguous_operation_does_not_prove_complete_category(harvested_journal):
    frame = deepcopy(harvested_journal[-1]["evidence"]["after"])
    duplicate = deepcopy(next(row for row in harvested_journal
                              if row["status"] == "intent" and row["evidence"]["tool"] == "fish_once"))
    duplicate["evidence"]["ref"] += ":ambiguous"
    report = await progress(frame, [*harvested_journal, duplicate])
    assert report["keep_one"][FISH]["status"] == "verified"
    assert len(report["keep_one"][FISH]["acquisition_evidence"]) == 1
    assert report["categories"]["fish"]["unverified_operations"] == [duplicate["operation_id"]]
    assert report["categories"]["fish"]["status"] == report["status"] == "unknown"


@pytest.mark.anyio
@pytest.mark.parametrize(("conflict", "reason"), [
    ("acquisition_mode", "spring_retention_journal_mode_mismatch"),
    ("shared_ref", "spring_retention_evidence_ref_conflict"),
])
async def test_retention_rejects_conflicting_same_run_provenance(harvested_journal, conflict, reason):
    frame = deepcopy(harvested_journal[-1]["evidence"]["after"])
    clean = await progress(frame, harvested_journal)
    assert clean["status"] == "verified"
    assert await progress(frame, [*harvested_journal, *deepcopy(harvested_journal)]) == clean

    history = deepcopy(harvested_journal)
    intents = {row["evidence"]["tool"]: row for row in history if row["status"] == "intent"}
    forage = intents["farm_clear"]
    if conflict == "acquisition_mode":
        started = next(row for row in history if row["status"] == "started")
        for row in history:
            if row["operation_id"] == forage["operation_id"]:
                row["mode"] = "live" if started["mode"] == "synthetic" else "synthetic"
    else:
        fish = intents["fish_once"]
        assert fish["operation_id"] != forage["operation_id"]
        forage["evidence"]["ref"] = fish["evidence"]["ref"]

    with pytest.raises(SeasonPaused, match=reason):
        await progress(frame, history)


@pytest.mark.anyio
@pytest.mark.parametrize("problem", ["another_save", "stale_observation"])
async def test_retention_refuses_unbound_current_stock(harvested_journal, problem):
    frame = deepcopy(harvested_journal[-1]["evidence"]["after"])
    if problem == "another_save":
        frame["save_key"] = "other"
    else:
        frame["seq"] -= 2
    with pytest.raises(SeasonPaused, match="spring_retention_"):
        await progress(frame, harvested_journal)
