import asyncio
import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path

from mcp import StdioServerParameters

from stardew_agent.season import cli
from stardew_agent.season.contracts import SeasonPlan
from stardew_agent.season_loop import PlannedAction, SeasonLoop


DAY_ONE = "Spring 1, Year 1"


def plan_for(source, metric, count):
    return SeasonPlan.model_validate({
        "source_text": source, "start_date": DAY_ONE, "end_date": DAY_ONE,
        "constraints": [], "unrecognized": [], "goals": [
            {"id": name, "deadline": DAY_ONE, "priority": priority, "prerequisites": [], "alternatives": [],
             "success": [{"metric": key, "operator": "eq", "value": value}]}
            for priority, (name, key, value) in enumerate([
                ("supported", metric, count), ("other", "unsupported_blueberry_harvest", 1),
            ], 1)
        ],
    })


def test_installed_run_uses_real_mcp_stdio(tmp_path):
    plan = tmp_path / "plan.json"
    plan.write_text(plan_for("春 1 种 1 格防风草。", "parsnip_tiles_planted", 1).model_dump_json(), encoding="utf-8")
    entrypoint = Path(sysconfig.get_path("scripts")) / "stardew-season"
    run = subprocess.run([
        str(entrypoint), "run", str(plan), "--journal", str(tmp_path / "run.sqlite"),
        "--run-id", "farm", "--backend", "fake",
    ], capture_output=True, text=True, check=True, timeout=30)

    report = json.loads(run.stdout)
    assert report["execution"] == {"status": "completed", "game_date": DAY_ONE}
    progress = report["progress"]
    assert progress["evidence_mode"] == "synthetic"
    assert progress["live_acceptance"] == "not_evaluated"
    assert progress["achieved"] == 1
    assert [goal["status"] for goal in progress["goals"]] == ["achieved", "unsupported"]
    assert progress["goals"][0]["evidence"]["evidence"]["metrics"] == {"parsnip_tiles_planted": 1}


def test_run_resumes_durable_intent_without_second_input_or_claim(tmp_path, monkeypatch, capsys):
    source = tmp_path / "strategy.txt"
    source.write_text("春 1 只领取一次礼盒，再试着收一颗蓝莓。", encoding="utf-8")
    inputs = []

    def infer(text, date):
        inputs.append(text)
        return plan_for(text, "parsnip_seeds_claimed", 15)

    def parameters(backend, owner):
        assert backend == "fake" and owner is None
        return StdioServerParameters(command=sys.executable, args=[str(fixture), str(world)])

    fixture = Path(__file__).parent / "fixtures" / "season_stdio.py"
    world = tmp_path / "world.json"
    monkeypatch.setattr(cli, "_infer", infer)
    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    assert cli.main(["plan", str(source)]) == 0
    plan = tmp_path / "plan.json"
    plan.write_text(capsys.readouterr().out, encoding="utf-8")
    args = ["run", "--backend", "fake", "--run-id", "gift", "--journal", str(tmp_path / "run.sqlite")]

    assert cli.main([*args, str(plan)]) == 3
    paused = json.loads(capsys.readouterr().out)
    assert paused["execution"]["status"] == "paused"
    assert paused["execution"]["reason"] == "disconnected"
    assert paused["progress"]["achieved"] == 0
    first_operation = paused["execution"]["operation_id"]
    assert first_operation

    plan.unlink()
    assert cli.main(args) == 0
    resumed = json.loads(capsys.readouterr().out)
    assert resumed["execution"]["status"] == "completed"
    assert [goal["status"] for goal in resumed["progress"]["goals"]] == ["achieved", "unsupported"]
    assert resumed["progress"]["goals"][0]["evidence"]["operation_id"] == first_operation
    assert json.loads(world.read_text())["claims"] == [first_operation]
    assert inputs == [source.read_text(encoding="utf-8")]


def test_live_owner_is_private_and_scoped_to_run(tmp_path, monkeypatch, capsys):
    plan = tmp_path / "plan.json"
    plan.write_text(plan_for("领取礼盒。", "parsnip_seeds_claimed", 15).model_dump_json(), encoding="utf-8")
    original = cli._mcp_parameters
    spawned = []

    def parameters(backend, owner):
        params = original(backend, owner)
        assert params.env["STARDEW_MCP_CONTROL_OWNER"] == owner
        assert owner not in params.args
        assert params.args[:3] == ["-I", "-m", "stardew_agent.mcp_server"]
        spawned.append(owner)
        return params

    monkeypatch.setattr(cli, "_mcp_parameters", parameters)
    monkeypatch.setenv("STARDEW_MCP_CONTROL_OWNER", "legacy_ambient_owner")
    monkeypatch.setenv("STARDEW_BRIDGE", "agentcontrol")
    monkeypatch.setenv("STARDEW_BRIDGE_PORT", "invalid")
    args = ["run", str(plan), "--journal", str(tmp_path / "first.sqlite"), "--run-id"]
    for run_id in ("first", "first", "different"):
        assert cli.main([*args, run_id]) == 3
    assert cli.main(["run", str(plan), "--journal", str(tmp_path / "second.sqlite"), "--run-id", "first"]) == 3
    assert len(spawned) == 3
    first, recovered, isolated = spawned
    assert first == recovered and first != isolated
    assert first != "legacy_ambient_owner"
    if os.name == "posix":
        assert (tmp_path / "first.sqlite.owner").stat().st_mode & 0o777 == 0o600
    output = capsys.readouterr()
    assert all(token not in output.out + output.err for token in spawned)
    assert "control_owner_unavailable" in output.out


def test_lost_live_owner_pauses_pending_purchase_before_mcp_start(tmp_path, monkeypatch, capsys):
    journal = tmp_path / "purchase.sqlite"
    plan = plan_for("采购种子。", "unsupported_purchase", 1)
    assert cli._control_owner(journal, "purchase", fresh=True)
    state = {"save_key": "save", "session_id": "session", "control_epoch": 0, "seq": 0,
             "player": {"farmer_id": "farmer"}, "game_date": DAY_ONE, "wallet": 500}
    writes = []

    async def call_tool(name, args):
        if name == "observe":
            state["seq"] += 1
            return {"ok": True, "backend": "live", "capabilities": {"bridge_build": "fixture"}, "observation": state.copy()}
        assert name == "shop_buy"
        writes.append(args["operation_id"])
        state["wallet"] -= 20
        raise ConnectionError("response lost after debit")

    async def decide(state, plan, records, read):
        return PlannedAction("supported", "shop_buy", {"menu_id": "shop", "offer_id": "seed", "quantity": 1})

    loop = SeasonLoop(call_tool, journal, run_id="purchase", mode="live", decide=decide)
    assert asyncio.run(loop.run(plan))["reason"] == "disconnected"
    pending = loop.records()
    journal.with_suffix(".sqlite.owner").unlink()

    def unexpected_connection(backend, owner):
        raise AssertionError("MCP must not start without the original owner")

    monkeypatch.setattr(cli, "_mcp_parameters", unexpected_connection)
    assert cli.main(["run", "--journal", str(journal), "--run-id", "purchase", "--resume-control"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["execution"]["reason"] == "control_owner_unavailable"
    assert state["wallet"] == 480 and len(writes) == 1
    assert loop.records() == pending
