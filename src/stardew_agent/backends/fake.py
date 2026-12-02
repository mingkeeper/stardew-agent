"""确定性的离线假农场。

假后端用于在没有游戏、没有密钥的情况下开发与回归。它每次从同一个起点生成
同一份快照：固定的会话、坐标、背包和地块，因此“两次载入结果相同”可以直接
断言。农场里同时存在可耕干地、障碍和未知地块，用来防止把未知水分当成干地。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from ..contracts import (
    CapabilitySet,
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
    """不接触游戏的稳定后端，只实现已经验证过的能力。"""

    name = "fake"

    def capabilities(self) -> CapabilitySet:
        # 只登记已有实现的命令；写入类能力等 T3/T4 实装后再加入。
        return CapabilitySet(
            backend=self.name,
            commands={"observe": CapabilityStatus.AVAILABLE},
            game_version="1.6.15-fake",
            bridge_build="fake-1",
        )

    def observe(self, targets: Iterable[TileRef] = ()) -> Observation:
        """返回同一份起点快照；``targets`` 只用于校验地图和坐标。"""
        requested: Sequence[TileRef] = tuple(targets)
        tiles = list(_default_tiles())
        known = {tile.ref: tile for tile in tiles}

        for ref in requested:
            if ref.map_id != FARM_MAP_ID:
                raise ValueError(f"目标地块不在 {FARM_MAP_ID}：{ref.to_dict()}")
            # 假农场只认识自己的固定格；其余同图格一律报告未知，而不是猜测。
            if ref not in known:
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
            player=PlayerState(
                farmer_id="fake-farmer",
                ref=START_TILE,
                facing=Facing.DOWN,
                energy=270,
            ),
            location_name="Farm",
            game_date=START_DATE,
            game_time=600,
            inventory=_default_inventory(),
            tiles=tuple(tiles),
            session_id=START_SESSION_ID,
            seq=1,
            control_epoch=0,
            menu=None,
        )


__all__ = [
    "FakeBackend",
    "HOE_ID",
    "PARSNIP_SEEDS_ID",
    "PARSNIP_SEEDS_NAME",
    "START_TILE",
    "WATERING_CAN_ID",
]
