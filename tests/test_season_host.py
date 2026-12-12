import json
import subprocess
import sysconfig
from pathlib import Path

import pytest

from stardew_agent.season import cli
from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season.progress import summarize_progress


@pytest.fixture
def plan_data():
    return {
        "source_text": "第一年春 1 取种，春 2 结束前播 8 颗防风草。留 100 金。神秘暗号待解释。\n",
        "start_date": "Spring 1, Year 1",
        "end_date": "Spring 2, Year 1",
        "constraints": ["留 100 金"],
        "unrecognized": ["神秘暗号待解释"],
        "goals": [{
            "id": "plant_parsnips",
            "deadline": "Spring 2, Year 1",
            "success": [{"metric": "parsnip_tiles_planted", "operator": "gte", "value": 8}],
            "priority": 1,
            "prerequisites": ["取得防风草种子"],
            "alternatives": [],
        }],
    }


def test_entrypoint_preserves_source_and_validates_client_output(tmp_path, plan_data):
    client = tmp_path / "codex"
    inferred = {key: value for key, value in plan_data.items() if key != "source_text"}
    client.write_text(
        "#!/bin/sh\n[ -z \"${STARDEW_MCP_CONTROL_OWNER+x}\" ] || exit 9\n"
        "while [ \"$1\" != -o ]; do shift; done\n"
        "shift\ncat > \"$0.prompt\"\n"
        f"printf '%s' '{json.dumps(inferred, ensure_ascii=False)}' > \"$1\"\n",
        encoding="utf-8",
    )
    client.chmod(0o755)
    entrypoint = Path(sysconfig.get_path("scripts")) / "stardew-season"
    result = subprocess.run(
        [str(entrypoint), "plan", "-"], input=plan_data["source_text"],
        capture_output=True, text=True, check=True,
        env={"PATH": f"{tmp_path}:/usr/bin:/bin", "STARDEW_MCP_CONTROL_OWNER": "not_for_the_model"},
    )
    assert json.loads(result.stdout) == plan_data
    prompt = client.with_suffix(".prompt").read_text(encoding="utf-8")
    assert "parsnip_tiles_planted (int)" in prompt
    assert "spring_2_reached (bool)" in prompt
    assert "春 2 继续浇水单列目标，用 spring_2_parsnip_tiles_watered" in prompt
    assert "bamboo_pole_received eq true" in prompt
    assert "community_center_intro_completed eq true" in prompt
    assert "community_center_scroll_completed eq true" in prompt
    assert "mountain_lake_fish_caught gte" in prompt
    assert "抛竿次数不等于鱼获" in prompt
    assert "明确要求出货多余鱼获才将 ship_surplus 设为 true" in prompt
    assert "community_center_wizard_intro_completed eq true" in prompt
    assert "mine_first_floor_entered eq true" in prompt
    assert "不用入矿证明采到矿物" in prompt
    assert "不用剧情或解读推断献祭" in prompt
    assert "purchased_spring_crops_planted_and_watered eq true" in prompt
    assert "既有作物的浇水目标不授权给新购春种浇水" in prompt

    client.write_text(client.read_text().replace("parsnip_tiles_planted", "unsupported_planting"), encoding="utf-8")
    result = subprocess.run(
        [str(entrypoint), "plan", "-"], input=plan_data["source_text"],
        capture_output=True, text=True, check=True, env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
    )
    assert json.loads(result.stdout)["goals"][0]["success"][0]["metric"] == "unsupported_planting"
    assert "未支持指标 unsupported_planting" in result.stderr

    client.write_text(client.read_text().replace('"value": 8', '"value": "八"'), encoding="utf-8")
    result = subprocess.run(
        [str(entrypoint), "plan", "-"], input=plan_data["source_text"],
        capture_output=True, text=True, env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
    )
    assert result.returncode == 2
    assert result.stdout == ""


def test_progress_requires_matching_identity_and_evidence(plan_data):
    plan = SeasonPlan.model_validate(plan_data)
    scope = {"run_id": "run", "save_id": "save", "farmer_id": "farmer"}
    record = {
        **scope,
        "game_date": "Spring 2, Year 1",
        "goal_id": "plant_parsnips",
        "operation_id": "plant-8",
        "status": "verified",
        "evidence": {"metrics": {"parsnip_tiles_planted": 8}},
    }
    progress = summarize_progress(plan, [
        {**record, "save_id": "other"},
        {**record, "status": "unknown"},
        {**record, "evidence": {"metrics": {"parsnip_tiles_planted": True}}},
    ], **scope, game_date="Spring 3, Year 1")
    assert progress["goals"][0]["status"] == "overdue"
    assert progress["achieved"] == 0

    progress = summarize_progress(plan, [record], **scope, game_date="Spring 3, Year 1")
    assert progress["goals"][0]["status"] == "achieved"
    assert progress["goals"][0]["evidence"]["operation_id"] == "plant-8"
    assert progress["achieved"] == 1
    assert progress["next_deadline"] is None


def test_deadlines_follow_game_calendar_and_do_not_sort_alphabetically(plan_data):
    plan_data["start_date"] = "Fall 28, Year 1"
    plan_data["end_date"] = "Spring 2, Year 2"
    plan_data["goals"][0]["deadline"] = "Spring 1, Year 2"
    plan_data["goals"].append({**plan_data["goals"][0], "id": "next", "deadline": "Winter 1, Year 1"})
    plan = SeasonPlan.model_validate(plan_data)
    assert summarize_progress(plan)["next_deadline"] == "Winter 1, Year 1"
    plan_data["goals"][0]["deadline"] = "Spring 30, Year 2"
    with pytest.raises(ValueError, match="日期"):
        SeasonPlan.model_validate(plan_data)


def test_progress_cli_requires_all_checks_from_one_verified_record(tmp_path, plan_data):
    plan_data["goals"][0]["success"].append(
        {"metric": "parsnip_tiles_watered", "operator": "eq", "value": 8},
    )
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(plan_data, ensure_ascii=False), encoding="utf-8")
    records = tmp_path / "evidence.jsonl"
    record = {
        "run_id": "run", "save_id": "save", "farmer_id": "farmer", "goal_id": "plant_parsnips",
        "operation_id": "plant-8", "game_date": "Spring 2, Year 1", "status": "verified",
    }
    planted = {**record, "evidence": {"metrics": {"parsnip_tiles_planted": 8}}}
    watered = {**record, "operation_id": "water-8", "evidence": {"metrics": {"parsnip_tiles_watered": 8}}}
    records.write_text(json.dumps(planted) + "\n" + json.dumps(watered) + "\n", encoding="utf-8")
    command = [
        str(Path(sysconfig.get_path("scripts")) / "stardew-season"), "progress", str(plan),
        "--records", str(records), "--run-id", "run", "--save-id", "save", "--farmer-id", "farmer",
        "--game-date", "Spring 3, Year 1",
    ]
    progress = json.loads(subprocess.check_output(command, text=True))
    assert progress["goals"][0]["status"] == "overdue"

    combined = {
        **record, "operation_id": "verify-8", "game_date": "Spring 3, Year 1",
        "evidence": {"metrics": {"parsnip_tiles_planted": 8, "parsnip_tiles_watered": 8}},
    }
    with records.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(combined) + "\n")
    progress = json.loads(subprocess.check_output(command, text=True))
    assert progress["goals"][0]["status"] == "achieved_late"
    assert progress["achieved"] == 0


def test_m1_day_two_water_requires_its_own_metric(plan_data):
    plan_data["goals"][0]["success"] = [
        {"metric": "spring_2_parsnip_tiles_watered", "operator": "gte", "value": 1},
    ]
    plan = SeasonPlan.model_validate(plan_data)
    scope = {"run_id": "run", "save_id": "save", "farmer_id": "farmer"}
    row = {**scope, "goal_id": "plant_parsnips", "operation_id": "water", "status": "verified"}
    day_one = {**row, "game_date": "Spring 1, Year 1", "evidence": {"metrics": {"parsnip_tiles_watered": 15}}}
    day_two = {**row, "game_date": "Spring 2, Year 1", "evidence": {"metrics": {"spring_2_reached": True}}}
    confirmed = {**day_two, "evidence": {"metrics": {"spring_2_parsnip_tiles_watered": 1}}}
    assert summarize_progress(plan, [day_one, day_two], **scope)["achieved"] == 0
    assert summarize_progress(plan, [{**confirmed, "game_date": day_one["game_date"]}], **scope)["achieved"] == 0
    assert summarize_progress(plan, [day_one, day_two, confirmed], **scope)["achieved"] == 1


def test_unknown_or_wrongly_typed_m1_metrics_cannot_complete(plan_data):
    plan_data["goals"][0]["success"] += [
        {"metric": "instant_blueberry_harvest", "operator": "eq", "value": True},
        {"metric": "spring_2_reached", "operator": "eq", "value": 1},
    ]
    plan = SeasonPlan.model_validate(plan_data)
    scope = {"run_id": "run", "save_id": "save", "farmer_id": "farmer"}
    row = {
        **scope, "goal_id": "plant_parsnips", "operation_id": "plant", "status": "verified",
        "game_date": "Spring 2, Year 1",
        "evidence": {"metrics": {"parsnip_tiles_planted": 8, "instant_blueberry_harvest": True, "spring_2_reached": 1}},
    }
    progress = summarize_progress(plan, [row], **scope)
    assert progress["achieved"] == 0
    assert progress["goals"][0]["status"] == "unsupported"
    assert progress["goals"][0]["unsupported_metrics"] == ["instant_blueberry_harvest", "spring_2_reached"]


@pytest.mark.parametrize(("live_ref", "second_mode", "mode"), [
    ("log#plant", None, "live"),
    (None, None, "unverified"),
    ("log#plant", "synthetic", "mixed"),
    ("log#plant", "unverified", "mixed"),
])
def test_progress_labels_record_sources_without_making_acceptance_claims(plan_data, live_ref, second_mode, mode):
    plan = SeasonPlan.model_validate(plan_data)
    scope = {"run_id": "run", "save_id": "save", "farmer_id": "farmer"}
    record = {
        **scope, "goal_id": "plant_parsnips", "operation_id": "plant", "status": "verified",
        "game_date": "Spring 2, Year 1", "mode": "live",
        "evidence": {"ref": live_ref, "metrics": {"parsnip_tiles_planted": 8}},
    }
    observed = {
        **record, "status": "observed", "mode": second_mode or "synthetic", "operation_id": None,
        "evidence": {"after": {"game_date": "Spring 2, Year 1"}, **record["evidence"]},
    }
    observed_only = summarize_progress(plan, [observed], **scope)
    assert observed_only["evidence_mode"] == (second_mode or "synthetic")
    assert observed_only["achieved"] == 0
    progress = summarize_progress(plan, [record, observed] if second_mode else [record], **scope)
    assert progress["achieved"] == 1
    assert progress["evidence_mode"] == mode
    assert progress["live_acceptance"] == "not_evaluated"


def test_legacy_plan_keeps_its_journal_representation(plan_data):
    plan = SeasonPlan.model_validate(plan_data)
    assert plan.shopping is None
    assert plan.model_dump(mode="json") == plan_data
    assert json.loads(plan.model_dump_json()) == plan_data


@pytest.mark.parametrize(("field", "value"), [
    ("targets", {}), ("targets", {"(O)745": 2}), ("targets", {"(O)475": True}),
    ("targets", {"(O)475": 0}), ("budget", -1), ("reserve_gold", 0.5), ("goal_id", "unknown"),
])
def test_shopping_rejects_unsafe_or_unbound_parameters(plan_data, field, value):
    plan_data["shopping"] = {
        "targets": {"(O)475": 2}, "budget": 180, "reserve_gold": 100,
        "goal_id": plan_data["goals"][0]["id"], field: value,
    }
    with pytest.raises(ValueError):
        SeasonPlan.model_validate(plan_data)


def test_shopping_inherits_a_required_spring_deadline(plan_data):
    goal = plan_data["goals"][0]
    plan_data["end_date"] = None
    plan_data["shopping"] = {"targets": {"(O)475": 1}, "budget": 200, "reserve_gold": 0, "goal_id": goal["id"]}
    assert SeasonPlan.model_validate(plan_data).shopping_deadline == goal["deadline"]
    for deadline in (None, "Summer 2, Year 1"):
        goal["deadline"] = deadline
        with pytest.raises(ValueError, match="明确春季期限"):
            SeasonPlan.model_validate(plan_data)


@pytest.mark.parametrize("explicit", [True, False])
def test_plan_entrypoint_preserves_uncertainty_or_emits_typed_shopping(tmp_path, monkeypatch, capsys, explicit, plan_data):
    raw = ("春 2 把背包马铃薯种子补到 2 颗，预算 180 金，至少保留 100 金。\n" if explicit
           else "春 2 买些马铃薯种子，预算 180 金，至少保留 100 金。\n")
    source = tmp_path / "strategy.txt"
    source.write_text(raw, encoding="utf-8")
    goal = {**plan_data["goals"][0], "id": "buy_potato", "deadline": "Spring 2, Year 1", "success": [
        {"metric": "unsupported_potato_seed_stock", "operator": "gte", "value": 2},
    ]}
    inferred = {key: value for key, value in plan_data.items() if key != "source_text"}
    inferred["goals"] = [goal]
    inferred["unrecognized"] = [] if explicit else ["买些马铃薯种子（数量未定）"]
    inferred["shopping"] = ({"targets": {"(O)473": None, "(O)474": None, "(O)475": 2},
                             "budget": 180, "reserve_gold": 100, "goal_id": "buy_potato"} if explicit else None)

    def fake_model(command, **kwargs):
        schema = json.loads(Path(command[command.index("--output-schema") + 1]).read_text())
        assert "shopping" in schema["required"]
        targets = schema["$defs"]["SpringShopping"]["properties"]["targets"]
        assert targets["additionalProperties"] is False
        assert set(targets["required"]) == {"(O)473", "(O)474", "(O)475"}
        assert "仅给库存目标不授权采购" in kwargs["input"]
        assert "数量或期限含糊" in kwargs["input"]
        Path(command[command.index("-o") + 1]).write_text(json.dumps(inferred), encoding="utf-8")

    monkeypatch.setattr(cli.subprocess, "run", fake_model)
    assert cli.main(["plan", str(source)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["source_text"] == raw
    if explicit:
        assert result["shopping"] == {**inferred["shopping"], "targets": {"(O)475": 2}}
        assert SeasonPlan.model_validate(result).shopping_deadline == "Spring 2, Year 1"
    else:
        assert "shopping" not in result
        assert result["unrecognized"] == inferred["unrecognized"]
