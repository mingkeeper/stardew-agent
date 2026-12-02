"""每个后端实例从同一个起点开始，供离线调试和回归。"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace
from threading import RLock
from typing import Any

from ..contracts import (
    ActionRequest,
    CapabilitySet,
    WRITE_COMMANDS,
    CapabilityStatus,
    Crop,
    Facing,
    Inventory,
    InventoryItem,
    Observation,
    PlayerState,
    Tile,
    TileKind,
    TileRef,
)

from ..skills.navigation import exits_from, find_route, interactions_at

# 稳定物品 ID：星露谷原版 ID，中文名只用于展示。
HOE_ID = "21"
WATERING_CAN_ID = "24"
PARSNIP_SEEDS_ID = "472"
PARSNIP_SEEDS_NAME = "防风草种子"

FARM_MAP_ID = "Farm"
START_TILE = TileRef(FARM_MAP_ID, 64, 15)
START_SAVE_KEY = "fake-farm-spring-1"
START_SESSION_ID = "fake-session-1"
START_DATE = "Spring 1, Year 1"


def _dry_soil(x: int, y: int) -> Tile:
    """未耕、缺水、无作物的可耕干地。"""
    return Tile(
        ref=TileRef(FARM_MAP_ID, x, y),
        kind=TileKind.SOIL,
        tillable=True,
        walkable=True,
        watered=False,
        crop=None,
        has_hoe_dirt=False,
        in_bounds=True,
    )


def _default_tiles() -> tuple[Tile, ...]:
    """农舍门口的一小块农场：三块干地、一块障碍、一块未知。"""
    return (
        _dry_soil(64, 16),
        Tile(
            ref=TileRef(FARM_MAP_ID, 65, 16),
            kind=TileKind.OBSTACLE,
            tillable=False,
            walkable=False,
            watered=None,
            crop=None,
            has_hoe_dirt=False,
            in_bounds=True,
        ),
        Tile(
            ref=TileRef(FARM_MAP_ID, 66, 16),
            kind=TileKind.UNKNOWN,
            tillable=None,
            walkable=None,
            watered=None,
            crop=None,
        ),
        _dry_soil(67, 16),
        _dry_soil(68, 16),
        Tile(
            ref=TileRef(FARM_MAP_ID, 63, 16),
            kind=TileKind.GRASS,
            tillable=True,
            walkable=True,
            watered=None,
            crop=None,
            has_hoe_dirt=False,
            in_bounds=True,
        ),
    )


def _default_inventory() -> Inventory:
    """足够开始种三株防风草的起始物资。"""
    return Inventory(
        items=(
            InventoryItem(item_id=HOE_ID, name="锄头", quantity=1),
            InventoryItem(item_id=WATERING_CAN_ID, name="水壶", quantity=1),
            InventoryItem(
                item_id=PARSNIP_SEEDS_ID,
                name=PARSNIP_SEEDS_NAME,
                quantity=15,
            ),
        )
    )


class FakeBackend:
    """每个实例维护一份离线农场和操作回执。"""

    name = "fake"

    def __init__(self) -> None:
        self.lock = RLock()
        self.tiles = {tile.ref: tile for tile in _default_tiles()}
        self.inventory = _default_inventory()
        self.player = PlayerState("fake-farmer", START_TILE, Facing.DOWN, 270, 0, 40)
        self.menu: str | None = None
        self.menu_state: dict[str, Any] | None = None
        self.menu_serial = 0
        self.shop_open = True
        self.epoch = 0
        self.seq = 0
        self.pending: ActionRequest | None = None
        self.receipts: dict[str, tuple[ActionRequest, dict[str, Any]]] = {}

    def capabilities(self) -> CapabilitySet:
        return CapabilitySet(
            backend=self.name,
            commands=dict.fromkeys(("observe", *WRITE_COMMANDS), CapabilityStatus.AVAILABLE),
            game_version="1.6.15-fake",
            bridge_build="fake-1",
        )

    def observe(self, targets: Iterable[TileRef] = ()) -> Observation:
        """读取本实例的当前快照和同图定点。"""
        requested: Sequence[TileRef] = tuple(targets)
        with self.lock:
            return self._observe(requested)

    def _observe(self, requested: Sequence[TileRef]) -> Observation:
        map_id = self.player.ref.map_id
        tiles = [tile for tile in self.tiles.values() if tile.ref.map_id == map_id]
        self.seq += 1

        for ref in requested:
            if ref.map_id != map_id:
                raise ValueError(f"目标地块不在 {map_id}：{ref.to_dict()}")
            # 假农场只认识自己的固定格；其余同图格一律报告未知，而不是猜测。
            if ref not in self.tiles:
                tiles.append(
                    Tile(
                        ref=ref,
                        kind=TileKind.UNKNOWN,
                        tillable=None,
                        walkable=None,
                        watered=None,
                        crop=None,
                    )
                )

        tiles.sort(key=lambda tile: (tile.ref.map_id, tile.ref.y, tile.ref.x))

        return Observation(
            save_key=START_SAVE_KEY,
            player=self.player,
            location_name=map_id,
            game_date=START_DATE,
            game_time=600,
            inventory=self.inventory,
            tiles=tuple(tiles),
            session_id=START_SESSION_ID,
            seq=self.seq,
            control_epoch=self.epoch,
            menu=self.menu,
            exits=exits_from(map_id, shop_open=self.shop_open),
            interactions=interactions_at(map_id),
            menu_state=self.menu_state,
        )


    def action(self, request: ActionRequest, *, poll: bool = False) -> dict[str, Any]:
        def result(status: str, reason: str, **evidence: Any) -> dict[str, Any]:
            return {
                "status": status, "reason": reason, "operation_id": request.operation_id,
                "session_id": START_SESSION_ID, "control_epoch": self.epoch,
                "position": self.player.ref.to_dict(), **evidence,
            }

        with self.lock:
            if request.session_id != START_SESSION_ID:
                return result("failed", "stale_session")
            cached = self.receipts.get(request.operation_id)
            if cached:
                return cached[1] if cached[0] == request else result("failed", "operation_conflict")
            if request.control_epoch != self.epoch:
                return result("failed", "stale_control")
            if self.pending and self.pending.operation_id == request.operation_id and self.pending != request:
                return result("failed", "operation_conflict")
            if request.command == "stop":
                self.epoch += 1
                if self.pending:
                    cancelled = self.pending
                    receipt = {**result("cancelled", "stopped"), "operation_id": cancelled.operation_id}
                    self.receipts[cancelled.operation_id] = (cancelled, receipt)
                    self.pending = None
                receipt = result("succeeded", "stopped")
            elif self.pending == request:
                self.pending = None
                receipt = {**self._apply(request), "operation_id": request.operation_id,
                           "session_id": START_SESSION_ID, "control_epoch": self.epoch,
                           "position": self.player.ref.to_dict()}
            elif poll:
                return result("unknown", "operation_missing")
            elif self.pending:
                return result("failed", "control_busy")
            else:
                self.pending = request
                return result("running", "in_progress")
            self.receipts[request.operation_id] = (request, receipt)
            return receipt

    def _apply(self, request: ActionRequest) -> dict[str, Any]:
        target = request.target
        tile = self.tiles.get(target)
        command = request.command
        if command in ("menu_choose", "menu_close"):
            return self._menu_action(request)
        if command != "travel_to" and target is not None and target.map_id != self.player.ref.map_id:
            return {"status": "failed", "reason": "wrong_map"}
        if self.menu:
            return {"status": "failed", "reason": "player_busy"}
        if command == "travel_to":
            return self._travel(target)
        if command == "interact":
            return self._interact(request)
        if tile is None or tile.walkable is not True:
            return {"status": "failed", "reason": "unreachable"}
        if command == "move_to":
            self.player = replace(self.player, ref=tile.ref)
            return {"status": "succeeded", "reason": "arrived"}
        before = tile.to_dict()
        seeds_before = self.inventory.quantity_of("(O)472")
        water_before = self.player.watering_can_water
        reason = "completed"
        if command == "farm_till":
            if tile.has_hoe_dirt:
                reason = "already_satisfied"
            elif tile.tillable:
                if self.inventory.find(HOE_ID) is None:
                    return {"status": "failed", "reason": "tool_missing"}
                if self.player.energy is None or self.player.energy < 2:
                    return {"status": "failed", "reason": "energy_low"}
                tile = replace(tile, has_hoe_dirt=True, watered=False, tillable=False, kind=TileKind.SOIL)
                self.player = replace(self.player, current_tool_slot=0)
            else:
                return {"status": "failed", "reason": "not_tillable"}
        elif not tile.has_hoe_dirt:
            return {"status": "failed", "reason": "not_tilled"}
        elif command == "farm_plant":
            if request.seed_id not in ("472", "(O)472"):
                return {"status": "failed", "reason": "unsupported_seed"}
            if tile.crop:
                return {"status": "failed", "reason": "occupied"}
            if not seeds_before:
                return {"status": "failed", "reason": "seed_missing"}
            tile = replace(tile, crop=Crop("472", growth_stage=0))
            items = list(self.inventory.items)
            index = next(
                index for index, item in enumerate(items)
                if item.item_id in ("472", "(O)472") and item.quantity
            )
            items[index] = replace(items[index], quantity=items[index].quantity - 1)
            self.inventory = Inventory(tuple(items))
            self.player = replace(self.player, current_tool_slot=2)
        elif tile.watered:
            reason = "already_satisfied"
        elif self.inventory.find(WATERING_CAN_ID) is None:
            return {"status": "failed", "reason": "tool_missing"}
        elif self.player.energy is None or self.player.energy < 2:
            return {"status": "failed", "reason": "energy_low"}
        elif not water_before:
            return {"status": "failed", "reason": "water_empty", "water_before": water_before}
        else:
            tile = replace(tile, watered=True)
            self.player = replace(self.player, current_tool_slot=1, watering_can_water=water_before - 1)
        self.tiles[tile.ref] = tile
        return {
            "status": "succeeded", "reason": reason, "before": before, "after": tile.to_dict(),
            "seeds_before": seeds_before, "seeds_after": self.inventory.quantity_of("(O)472"),
            "water_before": water_before, "water_after": self.player.watering_can_water,
        }


    def _travel(self, target: TileRef | None) -> dict[str, Any]:
        if target is None or not (0 <= target.x < 128 and 0 <= target.y < 128):
            return {"status": "failed", "reason": "out_of_bounds"}
        route = find_route(self.player.ref.map_id, target.map_id)
        if route is None:
            return {"status": "failed", "reason": "route_unavailable"}
        traversed = []
        for source, entry in route:
            if entry.map_id == "SeedShop" and not self.shop_open:
                self.player = replace(self.player, ref=source)
                return {"status": "failed", "reason": "exit_closed", "route": traversed,
                        "after": {"target": source.to_dict(), "destination": entry.to_dict(), "available": False}}
            self.player = replace(self.player, ref=entry)
            traversed.append({"target": source.to_dict(), "destination": entry.to_dict(), "available": True})
        if (tile := self.tiles.get(target)) is not None and tile.walkable is False:
            return {"status": "failed", "reason": "unreachable"}
        self.player = replace(self.player, ref=target)
        return {"status": "succeeded", "reason": "arrived", "route": traversed}

    def _interact(self, request: ActionRequest) -> dict[str, Any]:
        entry = next((entry for entry in interactions_at(self.player.ref.map_id)
                      if entry["id"] == request.object_id), None)
        if entry is None or request.target is None or entry["target"] != request.target.to_dict():
            return {"status": "failed", "reason": "interaction_changed"}
        self.player = replace(self.player, ref=TileRef(**entry["approach"]))
        self._open_menu("shop" if entry["kind"] == "counter" else "dialogue", entry["id"])
        return {"status": "succeeded", "reason": "menu_opened", "after": self.menu_state}

    def _open_menu(self, kind: str, object_id: str, *, page: int = 1) -> None:
        self.menu_serial += 1
        self.menu = "ShopMenu" if kind == "shop" else "DialogueBox"
        self.menu_state = {
            "id": f"fake-menu-{self.menu_serial}", "kind": kind, "object_id": object_id,
            "options": [{"id": "continue", "label": "继续", "available": True}]
            if kind == "dialogue" else [],
            "closable": True, "page": page,
        }

    def _menu_action(self, request: ActionRequest) -> dict[str, Any]:
        before = self.menu_state
        if before is None or before["id"] != request.menu_id:
            return {"status": "failed", "reason": "stale_menu"}
        if request.command == "menu_choose":
            if not any(option["id"] == request.option_id for option in before["options"]):
                return {"status": "failed", "reason": "invalid_option"}
            if before["page"] == 1:
                self._open_menu("dialogue", before["object_id"], page=2)
                return {"status": "succeeded", "reason": "menu_changed", "before": before, "after": self.menu_state}
        self.menu = None
        self.menu_state = None
        return {"status": "succeeded", "reason": "menu_closed", "before": before}


__all__ = [
    "FakeBackend",
    "HOE_ID",
    "PARSNIP_SEEDS_ID",
    "PARSNIP_SEEDS_NAME",
    "START_TILE",
    "WATERING_CAN_ID",
]
