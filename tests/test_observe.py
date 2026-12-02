"""T1：离线假农场观测必须可重复，并把干地与未知水分区分开。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from stardew_agent.backends.fake import FakeBackend
from stardew_agent.cli import main


def _parse_last_json(text: str) -> dict[str, Any]:
    """取标准输出中最后一个能解析为 JSON 的段落。"""
    decoder = json.JSONDecoder()
    for index in range(len(text)):
        if text[index] not in "{[":
            continue
        try:
            value, end = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            continue
        if text[end:].strip():
            continue
        if isinstance(value, dict):
            return value
    raise AssertionError(f"标准输出中没有可解析的 JSON 快照：\n{text}")


def _run_cli(capsys: pytest.CaptureFixture[str]) -> str:
    exit_code = main(["--backend", "fake", "observe"])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    return captured.out


def test_fake_observe_distinguishes_unknown_from_dry(
    capsys: pytest.CaptureFixture[str],
) -> None:
    snapshot = _parse_last_json(_run_cli(capsys))

    assert snapshot["schema_version"] == 1
    assert snapshot["backend"] == "fake"
    assert snapshot["capabilities"]["commands"]["observe"] == "available"

    observation = snapshot["observation"]
    assert observation["map_id"] == "Farm"
    assert observation["location_name"] == "Farm"
    player = observation["player"]
    assert (player["map_id"], player["x"], player["y"]) == ("Farm", 64, 15)
    assert player["facing"] == "down"

    seeds = observation["inventory"]["items"]
    parsnip = next(item for item in seeds if item["item_id"] == "472")
    assert parsnip["name"] == "防风草种子"
    assert parsnip["quantity"] == 15

    tiles = {(tile["map_id"], tile["x"], tile["y"]): tile for tile in observation["tiles"]}
    assert len(tiles) >= 5

    dry = tiles[("Farm", 64, 16)]
    assert dry["kind"] == "soil"
    assert dry["tillable"] is True
    assert dry["watered"] is False
    assert dry["crop"] is None

    obstacle = tiles[("Farm", 65, 16)]
    assert obstacle["kind"] == "obstacle"
    assert obstacle["walkable"] is False

    unknown = tiles[("Farm", 66, 16)]
    assert unknown["kind"] == "unknown"
    assert unknown["watered"] is None
    assert unknown["tillable"] is None
    assert unknown["walkable"] is None


def test_fake_observe_is_reproducible(capsys: pytest.CaptureFixture[str]) -> None:
    first = _parse_last_json(_run_cli(capsys))
    second = _parse_last_json(_run_cli(capsys))

    assert first == second

    direct = FakeBackend().observe().to_dict()
    assert direct["tiles"] == first["observation"]["tiles"]
    assert direct["inventory"] == first["observation"]["inventory"]


def test_fake_farm_preconditions_preserve_target_and_seeds():
    from dataclasses import replace

    from stardew_agent.backends.fake import FakeBackend
    from stardew_agent.contracts import ActionRequest, Inventory, TileRef

    backend = FakeBackend()
    target = TileRef("Farm", 64, 16)
    start = backend.observe()
    player, inventory = backend.player, backend.inventory

    def act(command, operation_id):
        request = ActionRequest(command, start.session_id, start.control_epoch, operation_id, target)
        assert backend.action(request)["status"] == "running"
        return backend.action(request, poll=True)

    backend.inventory = Inventory()
    assert act("farm_till", "no-tool")["reason"] == "tool_missing"
    backend.inventory = inventory
    backend.menu = "InventoryPage"
    assert act("farm_till", "menu")["reason"] == "player_busy"
    backend.menu = None
    backend.player = replace(player, energy=0)
    assert act("farm_till", "tired")["reason"] == "energy_low"
    assert backend.observe().tile(target) == start.tile(target)
    backend.player = replace(player, watering_can_water=0)
    assert act("farm_till", "till")["status"] == "succeeded"
    assert act("farm_water", "empty")["reason"] == "water_empty"
    after = backend.observe()
    assert after.tile(target).watered is False
    assert after.inventory.quantity_of("(O)472") == 15
