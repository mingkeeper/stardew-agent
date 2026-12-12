"""Verify the formal CLI and progress replay on a synthetic MCP journal."""

import json
import shlex
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from stardew_agent.season import cli
from stardew_agent.season_community_center_flow import SCROLL_METRIC
from stardew_agent.season_loop import SeasonLoop

from test_season_community_wizard import GOAL_PLAN
from test_season_spring_foraging import GOALS


@pytest.mark.parametrize(("scenario", "reason"), [
    ("observe", None), ("close", None), ("receipt", "spring_foraging_receipt_missing"),
    ("missing", "spring_foraging_missing_items"), ("expired", "spring_foraging_outside_dates"),
    ("no_unlock", "spring_foraging_access_unverified"),
    ("legacy", None), ("scroll_only", None), ("retain_only", None),
])
def test_cli_foraging_authorization_and_resume(tmp_path, monkeypatch, capsys, scenario, reason):
    source = "应邀见巫师完成剧情并解读卷轴，每种春季采集材料在背包留一份。"
    goals = deepcopy(GOAL_PLAN["goals"])
    authorized = scenario not in {"legacy", "scroll_only", "retain_only"}
    if scenario == "scroll_only":
        source = "调查社区中心首张卷轴，每种春季采集材料在背包留一份。"
        goals[0]["success"][0]["metric"] = SCROLL_METRIC
    if scenario in {"retain_only", "no_unlock"}:
        goals = []
    inferred = {"start_date": None, "end_date": "Spring 6, Year 1", "goals": goals,
                "constraints": ["每种春季采集材料在背包留一份"], "unrecognized": []}
    if authorized:
        deadline = "Spring 4, Year 1" if scenario == "expired" else "Spring 5, Year 1"
        source += f"在{deadline}前完成春季采集包。"
        goals.append({**deepcopy(GOALS["goals"][0]), "deadline": deadline, "priority": 2})
        if scenario != "no_unlock":
            inferred["spring_daily_until"] = "Spring 6, Year 1"
            source += "明确安排春六照料农场。"
    elif scenario == "retain_only":
        source = "留存每种春季采集材料一份。"
        inferred["unrecognized"] = [source]

    codex = tmp_path / "codex"
    codex.write_text('#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\nshift\ncat > "$0.prompt"\n'
                     f"printf '%s' {shlex.quote(json.dumps(inferred, ensure_ascii=False))} > \"$1\"\n")
    codex.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    guide = tmp_path / "guide.txt"
    guide.write_text(source)
    assert cli.main(["plan", str(guide)]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["source_text"] == source
    assert document["constraints"] == inferred["constraints"]
    assert "春季采集包" in (tmp_path / "codex.prompt").read_text()
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(document))
    world, journal = tmp_path / "world.json", tmp_path / "bundle.sqlite"
    fixture = Path(__file__).parent / "fixtures" / "season_foraging_stdio.py"

    def parameters(_backend, _owner):
        return StdioServerParameters(command=sys.executable, args=[str(fixture), str(world), scenario])

    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    run = ["run", "--run-id", "forage", "--backend", "fake", "--journal", str(journal)]
    code = cli.main([*run, str(plan)])
    result = json.loads(capsys.readouterr().out)
    if scenario in {"observe", "receipt", "close"}:
        assert code == 3 and result["execution"]["reason"] == "disconnected", result
        code = cli.main(run)
        result = json.loads(capsys.readouterr().out)
    state = json.loads(world.read_text())
    writes = [name for name, _ in state["writes"]]
    assert "bundle_claim" not in writes
    if not authorized:
        assert not {"bundle_donate", "farm_sleep"} & set(writes)
        if scenario in {"legacy", "scroll_only"}:
            assert code == 0, result
        return
    assert code == (3 if reason else 0), result["execution"]
    assert result["execution"].get("reason") == reason
    report = result["progress"]
    goal = next(row for row in report["goals"] if row["id"] == "spring_bundle")
    if reason:
        assert goal["evidence"] is None and "farm_sleep" not in writes
        assert writes.count("bundle_donate") == int(scenario == "receipt")
        if scenario == "missing":
            assert result["execution"]["missing"][0]["reason"] == "keep_one"
    else:
        assert writes.count("bundle_donate") == 4
        assert all(state["bag"][str(slot)]["quantity"] == 1 for slot in range(4))
        assert writes.count("menu_close") == writes.count("farm_sleep") == 1
        assert writes.index("menu_close") < writes.index("farm_sleep")
        assert goal["status"] == "achieved" and report["evidence_mode"] == "synthetic"
        assert result["execution"]["game_date"] == "Spring 6, Year 1"
        assert result["execution"]["spring_foraging"]["completion_date"] == "Spring 5, Year 1"
        assert report["spring_daily"]["status"] == "completed"
        assert result["season_completion"] == "not_evaluated"
        assert cli.main(run) == 0
        assert json.loads(capsys.readouterr().out) == result
        assert json.loads(world.read_text())["writes"] == state["writes"]

    logs = SeasonLoop(None, journal, run_id="forage").records()
    export = tmp_path / "journal.jsonl"
    export.write_text("".join(json.dumps(row) + "\n" for row in logs))
    assert cli.main(["progress", str(plan), "--records", str(export), "--run-id", "forage",
                     "--save-id", "synthetic", "--farmer-id", "forager", "--game-date", result["execution"]["game_date"]]) == 0
    assert json.loads(capsys.readouterr().out) == report
