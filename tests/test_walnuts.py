"""姜岛 130 颗金核桃预检、缺件审计、确定性一键收集器与 MCP 集成回归测试。"""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from stardew_agent.backends.agentcontrol import AgentControlBackend, AgentControlConfig, AgentControlTransport
from stardew_agent.backends.fake import FakeBackend, START_SESSION_ID
from stardew_agent.contracts import Inventory, InventoryItem, TileRef
from stardew_agent.knowledge.walnuts import TOTAL_WALNUTS, WALNUT_CATALOG
from stardew_agent.walnuts.audit import audit_walnuts
from stardew_agent.walnuts.cli import main as walnut_cli_main
from stardew_agent.walnuts.runner import WalnutRunConfig, WalnutRunner


def _full_kit_inventory() -> Inventory:
    """备齐姜岛全部确定性金核桃所需的工具与消耗品。"""
    raw = [
        ("(T)Hoe", "锄头", 1),
        ("(T)Axe", "斧头", 1),
        ("(T)WateringCan", "水壶", 1),
        ("(T)Pickaxe", "十字镐", 1),
        ("(T)IridiumRod", "铱金鱼竿", 1),
        ("(W)33", "高级弹弓", 1),
        ("(O)390", "石头", 50),
        ("(W)4", "银河剑", 1),
        ("(O)287", "炸弹", 3),
        ("(O)91", "香蕉", 1),
        ("(O)60", "绿宝石", 1),
        ("(O)62", "海蓝宝石", 1),
        ("(O)64", "红宝石", 1),
        ("(O)66", "紫水晶", 1),
        ("(O)68", "黄水晶", 1),
        ("(BC)464", "长笛块", 5),
        ("(O)820", "化石头骨", 1),
        ("(O)821", "化石脊椎", 2),
        ("(O)822", "化石尾巴", 1),
        ("(O)823", "化石腿", 2),
        ("(O)824", "化石肋骨", 1),
        ("(O)825", "蛇头骨", 1),
        ("(O)826", "蛇脊椎骨", 2),
        ("(O)827", "木乃伊蝙蝠", 1),
        ("(O)828", "木乃伊青蛙", 1),
    ]
    return Inventory(
        items=tuple(
            InventoryItem(item_id=iid, name=name, quantity=qty, slot=idx, quality=0, max_stack=999)
            for idx, (iid, name, qty) in enumerate(raw)
        ),
        capacity=36,
    )


def _setup_island_fake(*, full_kit: bool = True, rainy: bool = True, scraps: bool = True, gourmand_ready: bool = True) -> FakeBackend:
    backend = FakeBackend()
    backend.boat_repaired = True
    backend.wallet = 5000
    backend.player = replace(backend.player, ref=TileRef("IslandSouth", 21, 35))
    if full_kit:
        backend.inventory = _full_kit_inventory()
    if rainy:
        backend.walnut_conditions["rainy_island"] = True
    if scraps:
        backend.walnut_conditions["journal_scrap_4"] = True
        backend.walnut_conditions["journal_scrap_6"] = True
        backend.walnut_conditions["journal_scrap_10"] = True
    if gourmand_ready:
        backend.walnut_conditions["grown_melon"] = True
        backend.walnut_conditions["grown_wheat"] = True
        backend.walnut_conditions["grown_garlic"] = True
    return backend


def test_walnut_catalog_totals_exactly_130():
    assert sum(spec.amount for spec in WALNUT_CATALOG) == TOTAL_WALNUTS == 130
    assert len({spec.walnut_id for spec in WALNUT_CATALOG}) == len(WALNUT_CATALOG)
    assert len({spec.tracker_key for spec in WALNUT_CATALOG}) == len(WALNUT_CATALOG)


def test_audit_detects_missing_tools_and_clears_after_restock():
    backend = _setup_island_fake(full_kit=False, rainy=True)
    snap = backend.island_walnuts()
    report = audit_walnuts(snap["island_walnuts"], backend.inventory.items, scope="fast_auto")

    assert report.agent_recommendation == "fetch_missing_items"
    missing_keys = {item["key"] for item in report.missing_items_fast_auto}
    assert {"slingshot", "slingshot_ammo", "axe", "banana", "bomb", "flute_block"} <= missing_keys
    assert "hoe" not in missing_keys  # FakeBackend 默认背包已有锄头与水壶

    # 若巨石已经炸开，炸弹不再计入缺件
    backend.walnut_unlocks["field_office_boulder"] = True
    snap2 = backend.island_walnuts()
    report2 = audit_walnuts(snap2["island_walnuts"], backend.inventory.items, scope="fast_auto")
    assert "bomb" not in {item["key"] for item in report2.missing_items_fast_auto}

    # Agent 从箱子补齐全部工具与物品后，直接变为 ready_to_run
    backend.inventory = _full_kit_inventory()
    snap3 = backend.island_walnuts()
    report3 = audit_walnuts(snap3["island_walnuts"], backend.inventory.items, scope="fast_auto")
    assert report3.agent_recommendation == "ready_to_run"
    assert report3.missing_items_fast_auto == []


def test_runner_skips_already_collected_and_runs_full_progressive_unlock_chain(tmp_path: Path):
    backend = _setup_island_fake(full_kit=True, rainy=True, scraps=True, gourmand_ready=True)
    # 预先标记 3 颗已收集，验证运行器自动跳过
    backend.walnut_tracker.update({"Bush_IslandSouth_31_5", "Buried_IslandNorth_26_81"})
    backend.walnut_flags["IslandHut:treeNutObtained"] = True
    backend.walnut_found = 3
    backend.walnut_balance = 3

    journal = tmp_path / "walnut-run.json"
    runner = WalnutRunner(
        backend,
        WalnutRunConfig(
            scope="all_ready",
            auto_unlock_parrots=True,
            poll_interval=0.0,
            max_actions=300,
            journal_path=journal,
        ),
        session_id=START_SESSION_ID,
        control_epoch=0,
        operation_prefix="test-full",
    )
    result = runner.run()

    assert result.found_before == 3
    # 应该在一次确定性运行中跳过已收集 3 项，自动解锁全部 5 个主通道鹦鹉并收完所有可立即收集的核桃
    assert set(result.skipped_already_collected) == {
        "bush_island_south_31_5",
        "buried_island_north_26_81",
        "hut_tree",
    }
    collected_ids = {row["walnut_id"] for row in result.collected_this_run}
    assert "bush_island_south_31_5" not in collected_ids
    assert "buried_island_north_26_81" not in collected_ids
    assert "hut_tree" not in collected_ids
    assert {
        "slingshot_tree",
        "banana_shrine",
        "gem_birds_shrine",
        "crystal_cave",
        "sand_duggy",
        "mermaid_song",
        "field_office_survey_flowers",
        "field_office_survey_starfish",
        "field_office_large_animal",
        "field_office_snake",
        "field_office_frog",
        "field_office_bat",
        "journal_scrap_4",
        "journal_scrap_6",
        "journal_scrap_10",
        "gourmand_melon",
        "gourmand_wheat",
        "gourmand_garlic",
    } <= collected_ids

    unlocked_keys = [row["unlock_key"] for row in result.unlocked_parrots]
    assert unlocked_keys[:5] == ["leo_hut", "west_turtle", "dig_site_bridge", "farmhouse", "resort"]
    assert backend.walnut_unlocks["field_office_boulder"] is True
    assert result.found_after >= 85
    assert journal.exists()
    saved = json.loads(journal.read_text(encoding="utf-8"))
    assert saved["found_after"] == result.found_after


def test_runner_strict_items_pauses_then_succeeds_after_agent_restocks():
    backend = _setup_island_fake(full_kit=False, rainy=False, scraps=False, gourmand_ready=False)
    runner = WalnutRunner(
        backend,
        WalnutRunConfig(scope="fast_auto", strict_items=True, poll_interval=0.0),
    )
    paused = runner.run()
    assert paused.status == "paused"
    assert paused.reason == "missing_required_items"
    assert paused.actions_executed == 0
    assert any(item["key"] == "slingshot" for item in paused.blocked_missing_items)

    # 模拟 Agent 去箱子取回缺失物品后再一键运行
    backend.inventory = _full_kit_inventory()
    resumed = WalnutRunner(
        backend,
        WalnutRunConfig(scope="fast_auto", strict_items=True, poll_interval=0.0, max_actions=200),
    ).run()
    assert resumed.found_after > 50
    assert "slingshot_tree" in {row["walnut_id"] for row in resumed.collected_this_run}


def test_runner_respects_stale_control_and_dry_run():
    backend = _setup_island_fake(full_kit=True)
    preview = WalnutRunner(backend, WalnutRunConfig(dry_run=True, poll_interval=0.0)).run()
    assert preview.status == "preview"
    assert preview.actions_executed == 0
    assert backend.walnut_found == 0

    # 控制代次过期（模拟玩家按 F8 接管）
    stale = WalnutRunner(backend, WalnutRunConfig(poll_interval=0.0), control_epoch=99).run()
    assert stale.status == "paused"
    assert stale.reason == "stale_control"


def test_runner_auto_departs_from_farm_to_island():
    backend = _setup_island_fake(full_kit=True, rainy=False, scraps=False, gourmand_ready=False)
    backend.player = replace(backend.player, ref=TileRef("Farm", 64, 15))
    result = WalnutRunner(
        backend,
        WalnutRunConfig(
            scope="fast_auto",
            zones=("IslandEast",),
            walnut_ids=("bush_island_east_17_37",),
            auto_depart_island=True,
            auto_unlock_parrots=False,
            poll_interval=0.0,
        ),
    ).run()
    assert result.status == "succeeded"
    assert result.found_after == 1
    assert backend.player.ref.map_id == "IslandEast"
    assert backend.wallet == 4000


def test_agentcontrol_backend_island_walnuts_query():
    class StubTransport(AgentControlTransport):
        def __init__(self) -> None:
            self.requests: list[dict] = []

        def request(self, payload):
            self.requests.append(dict(payload))
            return {
                "schema": 1,
                "op": "island_walnuts",
                "ok": True,
                "session_id": "s-1",
                "control_epoch": 0,
                "seq": 7,
                "map_id": "IslandSouth",
                "inventory": [],
                "island_walnuts": {
                    "golden_walnuts_found": 12,
                    "golden_walnuts_balance": 5,
                    "collected_nut_tracker": ["Bush_IslandSouth_31_5"],
                    "limited_nut_drops": {"IslandFishing": 2},
                    "unlocks": {"island_boat": True},
                    "flags": {},
                    "conditions": {},
                },
            }

    transport = StubTransport()
    backend = AgentControlBackend(AgentControlConfig(), transport=transport)
    snap = backend.island_walnuts()
    assert transport.requests == [{"op": "island_walnuts"}]
    assert snap["island_walnuts"]["golden_walnuts_found"] == 12


def test_walnut_cli_check_and_preview(capsys):
    rc_check = walnut_cli_main(["--backend", "fake", "check"])
    assert rc_check == 0
    check_out = json.loads(capsys.readouterr().out)
    assert check_out["ok"] is True
    assert check_out["total_walnuts"] == 130
    assert check_out["agent_recommendation"] == "unlock_island_first"

    rc_run = walnut_cli_main(["--backend", "fake", "run"])
    assert rc_run == 0
    run_out = json.loads(capsys.readouterr().out)
    assert run_out["status"] == "preview"


@asynccontextmanager
async def _connect_mcp(*args: str):
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "stardew_agent.mcp_server", *args],
    )
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


def test_mcp_stdio_walnut_status_and_collect():
    async def run() -> None:
        async with _connect_mcp("--backend", "fake") as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert "walnut_status" in tools
            assert "walnut_collect" in tools
            assert tools["walnut_status"].annotations.readOnlyHint is True
            assert tools["walnut_collect"].annotations.readOnlyHint is False

            status_reply = await client.call_tool("walnut_status", {"scope": "fast_auto"})
            assert not status_reply.isError
            status_payload = status_reply.structuredContent
            assert status_payload["ok"] is True
            assert status_payload["total_walnuts"] == 130
            assert status_payload["agent_recommendation"] == "unlock_island_first"

            collect_reply = await client.call_tool(
                "walnut_collect",
                {
                    "session_id": status_payload["session_id"],
                    "control_epoch": status_payload["control_epoch"],
                    "operation_id": "mcp-walnut-preview-1",
                    "dry_run": True,
                },
            )
            assert not collect_reply.isError
            assert collect_reply.structuredContent["status"] == "preview"

    asyncio.run(run())
