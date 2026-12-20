"""每个后端实例从同一个起点开始，供离线调试和回归。"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from threading import RLock
from typing import Any

from ..contracts import (
    ActionRequest,
    BackendError,
    DoctorStatus,
    ECONOMY_COMMANDS,
    FISHING_COMMANDS,
    HOMESTEAD_COMMANDS,
    STORAGE_COMMANDS,
    MINING_COMMANDS,
    MINE_SURVIVAL_COMMAND,
    SPECIAL_COMMANDS,
    SOCIAL_COMMANDS,
    WALNUT_COMMANDS,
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
from ..knowledge.walnuts import PARROT_UNLOCKS, WALNUT_CATALOG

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
CHEST = TileRef("Farm", 63, 15)
SOCIAL_SITES = {
    "Town": (("board", 42, 55), ("event", 44, 55)),
    "CommunityCenter": (("bundle", 31, 18),),
    "JojaMart": (("joja", 10, 11),),
}
SELL_PRICES = {PARSNIP_SEEDS_ID: 10, "(O)24": 35}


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
        default = _default_inventory()
        self.inventory = Inventory(tuple(
            replace(item, slot=slot, quality=0, max_stack=999 if item.item_id == PARSNIP_SEEDS_ID else 1)
            for slot, item in enumerate(default.items)
        ) + (
            InventoryItem("(O)24", "防风草", 2, 3, 0, 999),
            InventoryItem("(O)24", "防风草", 3, 4, 2, 999),
            InventoryItem("(B)504", "皮靴", 1, 5, 0, 1),
        ), capacity=12, equipment={})
        self.wallet = 500
        self.seed_stock = 20
        self.chest_items: tuple[InventoryItem, ...] = ()
        self.player = PlayerState("fake-farmer", START_TILE, Facing.DOWN, 270, 0, 40)
        self.menu: str | None = None
        self.menu_state: dict[str, Any] | None = None
        self.menu_serial = 0
        self.shop_open = True
        self.epoch = 0
        self.seq = 0
        self.pending: ActionRequest | None = None
        self.receipts: dict[str, tuple[ActionRequest, dict[str, Any]]] = {}
        self.npc = {
            "npc_id": "Abigail", "name": "Abigail",
            "target": TileRef("Farm", 63, 16).to_dict(), "approach": TileRef("Farm", 64, 16).to_dict(),
            "talked_today": False, "gifts_today": 0, "gifts_this_week": 0,
            "accepts_gifts": True, "birthday_today": False, "sleeping": False, "friendship_points": 0,
        }
        self.quest = {
            "quest_id": "board:0", "source": "board", "status": "offered", "days_left": 2, "reward": 105,
            "delivery": {"npc_id": "Abigail", "item_id": "(O)24", "quantity": 2},
        }
        self.social_page: str | None = None
        self.event_active = False
        self.joja_member = False
        self.bundle_complete = False
        self.joja_purchased = False
        self.boat_repaired = False
        self.mounted = False
        self.game_time = 900
        self.multiplayer_mode = False
        self.is_host = True
        self.online_players = 1
        self.shared_wallet = False
        self.host_available = True
        self.walnut_found = 0
        self.walnut_balance = 0
        self.walnut_tracker: set[str] = set()
        self.walnut_limited: dict[str, int] = {}
        self.walnut_unlocks: dict[str, bool] = {
            "leo_hut": False,
            "west_turtle": False,
            "dig_site_bridge": False,
            "field_office_boulder": False,
            "farmhouse": False,
            "resort": False,
            "island_trader": False,
            "parrot_express": False,
            "caldera_or_volcano": False,
        }
        self.walnut_flags: dict[str, Any] = {
            "IslandHut:treeNutObtained": False,
            "IslandNorth:treeNutShot": False,
            "IslandEast:bananaShrineComplete": False,
            "IslandShrine:puzzleFinished": False,
            "IslandWestCave1:completed": False,
            "IslandSouthEast:mermaidPuzzleFinished": False,
            "IslandSouthEast:fishedWalnut": False,
            "IslandFarmCave:gourmandRequestsFulfilled": 0,
            "IslandFieldOffice:plantsRestoredLeft": False,
            "IslandFieldOffice:plantsRestoredRight": False,
            "IslandFieldOffice:large_animal": False,
            "IslandFieldOffice:snake": False,
            "IslandFieldOffice:frog": False,
            "IslandFieldOffice:bat": False,
            "IslandFieldOffice:donated_items": [],
        }
        self.walnut_conditions: dict[str, bool] = {
            "rainy_island": False,
            "even_day_evening_2000": False,
            "journal_scrap_4": False,
            "journal_scrap_6": False,
            "journal_scrap_10": False,
            "grown_melon": False,
            "grown_wheat": False,
            "grown_garlic": False,
            "clint_open": True,
        }
        self.walnut_gem_missing: list[str] = ["(O)60", "(O)62", "(O)64", "(O)66"]

    def capabilities(self) -> CapabilitySet:
        return CapabilitySet(
            backend=self.name,
            commands={
                **dict.fromkeys(("observe", "farm_snapshot", *WRITE_COMMANDS), CapabilityStatus.AVAILABLE),
                **dict.fromkeys((*HOMESTEAD_COMMANDS, *FISHING_COMMANDS, *STORAGE_COMMANDS, *MINING_COMMANDS, MINE_SURVIVAL_COMMAND, *SPECIAL_COMMANDS), CapabilityStatus.MISSING),
                "island_depart": CapabilityStatus.AVAILABLE if self.boat_repaired else CapabilityStatus.MISSING,
            },
            game_version="1.6.15-fake",
            bridge_build="fake-1",
        )

    def farm_snapshot(self, page_size: int = 64, cursor: str | None = None) -> dict[str, Any]:
        with self.lock:
            rows = []
            for tile in sorted(self.tiles.values(), key=lambda tile: (tile.ref.y, tile.ref.x)):
                if tile.ref.map_id != FARM_MAP_ID:
                    continue
                row = {
                    **tile.ref.to_dict(),
                    "needs_water": tile.crop is not None and tile.crop.dead is not True and tile.watered is False,
                    "mature": tile.crop is not None and tile.crop.dead is not True and tile.crop.fully_grown is True,
                    "tillable": tile.tillable is True,
                }
                if any(row[key] for key in ("needs_water", "mature", "tillable")):
                    rows.append(row)

            digest = sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
            snapshot_id = f"{START_SESSION_ID}:{digest}"
            offset = 0
            if cursor is not None:
                sample, _, raw_offset = cursor.rpartition(":")
                if sample != snapshot_id:
                    raise BackendError(DoctorStatus.OBSERVATION_INCOMPLETE, "snapshot_changed", "农场已变化，请从首页重新读取")
                if not raw_offset.isascii() or not raw_offset.isdecimal() or int(raw_offset) >= len(rows):
                    raise ValueError("无效的农场分页位置")
                offset = int(raw_offset)
            self.seq += 1
            end = offset + page_size
            summary = {key: sum(row[key] for row in rows) for key in ("needs_water", "mature", "tillable")}
            return {
                "snapshot_id": snapshot_id, "seq": self.seq, "regions": [FARM_MAP_ID],
                "summary": summary, "region_summaries": {FARM_MAP_ID: summary},
                "tiles": rows[offset:end], "next_cursor": f"{snapshot_id}:{end}" if end < len(rows) else None,
            }

    def island_walnuts(self) -> dict[str, Any]:
        with self.lock:
            self.seq += 1
            unlocks = {"island_boat": self.boat_repaired, **self.walnut_unlocks}
            return {
                "schema": 1,
                "op": "island_walnuts",
                "ok": True,
                "session_id": START_SESSION_ID,
                "control_epoch": self.epoch,
                "seq": self.seq,
                "day": 1,
                "game_time": self.game_time,
                "map_id": self.player.ref.map_id,
                "busy": self.menu is not None,
                "multiplayer": {
                    "is_multiplayer": self.multiplayer_mode,
                    "is_host": self.is_host,
                    "is_split_screen": False,
                    "online_players": self.online_players if self.multiplayer_mode else 1,
                    "shared_wallet": self.shared_wallet if self.multiplayer_mode else False,
                    "host_available": self.host_available if self.multiplayer_mode else True,
                    "can_auto_sleep": (not self.multiplayer_mode) or (self.is_host and self.online_players <= 1),
                },
                "player": {
                    "farmer_id": self.player.farmer_id,
                    "map_id": self.player.ref.map_id,
                    "x": self.player.ref.x,
                    "y": self.player.ref.y,
                    "energy": self.player.energy,
                    "max_energy": 270,
                    "health": 100,
                    "max_health": 100,
                    "wallet": self.wallet,
                    "watering_can_water": self.player.watering_can_water,
                },
                "inventory": [item.to_dict() for item in self.inventory.items],
                "island_walnuts": {
                    "golden_walnuts_found": self.walnut_found,
                    "golden_walnuts_balance": self.walnut_balance,
                    "collected_nut_tracker": sorted(self.walnut_tracker),
                    "limited_nut_drops": dict(self.walnut_limited),
                    "unlocks": unlocks,
                    "flags": deepcopy(self.walnut_flags),
                    "conditions": dict(self.walnut_conditions),
                    "gem_shrine_missing_gems": list(self.walnut_gem_missing),
                    "live_entities": {},
                },
            }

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
            interactions=self._interactions(map_id),
            menu_state=self._menu_snapshot(),
            wallet=self.wallet,
            social=self._social_snapshot(),
        )


    def action(self, request: ActionRequest, *, poll: bool = False) -> dict[str, Any]:
        def result(status: str, reason: str, **evidence: Any) -> dict[str, Any]:
            return {
                "status": status, "reason": reason, "operation_id": request.operation_id,
                "session_id": START_SESSION_ID, "control_epoch": self.epoch,
                "position": self.player.ref.to_dict(), **evidence,
            }

        with self.lock:
            if request.command in (*FISHING_COMMANDS, *STORAGE_COMMANDS, *MINING_COMMANDS, MINE_SURVIVAL_COMMAND, *SPECIAL_COMMANDS):
                return result("failed", "unsupported_op")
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

    def _social_snapshot(self) -> dict[str, Any]:
        here = self.npc["target"]["map_id"] == self.player.ref.map_id
        kind = self.social_page
        page = self.menu_state["id"] if kind and self.menu_state else kind
        return deepcopy({
            "source": "fake",
            "npcs": [{**self.npc, "in_current_map": here,
                      "interactable": here and not (self.menu or self.event_active or page or self.mounted or self.npc["sleeping"])}],
            "quests": [self.quest],
            "claimed_quests": [self.quest["quest_id"]] if self.quest["status"] == "claimed" else [],
            "quest_offer": {"page_id": page, "quest_id": self.quest["quest_id"], "available": True}
            if kind == "board" and self.quest["status"] == "offered" else None,
            "event_state": {"active": self.event_active, "event_id": "fake-event" if self.event_active else None,
                            "page_id": page if self.event_active else None, "controllable": not self.event_active,
                            "options": [{"id": "response:0", "label": "继续", "available": True}]
                            if self.event_active else []},
            "progression": {
                "route": "joja" if self.joja_member else "undecided",
                "joja_member": self.joja_member,
                "community_center_available": not self.joja_member,
                "community_center_complete": False,
                "bundle_progress": {"0": [self.bundle_complete]} if not self.joja_member else None,
                "bundle_page": {"page_id": page, "can_donate": not self.joja_member,
                                "bundles": [{"bundle_id": 0, "ingredients": [
                                    {"ingredient_index": 0, "item_id": "(O)24", "quantity": 1,
                                     "quality": 0, "complete": self.bundle_complete}]}]}
                if kind == "bundle" else None,
                "joja_page_id": page if kind == "joja" else None,
                "projects": [{"project_id": "Vault", "price": 40000 if kind == "joja" else None,
                              "complete": self.joja_purchased, "purchased": self.joja_purchased}],
                "island": {"boat_repaired": self.boat_repaired, "back_room_open": self.boat_repaired,
                           "ticket_price": 1000, "ticket_target": TileRef("BoatTunnel", 4, 8).to_dict()
                           if self.player.ref.map_id == "BoatTunnel" else None,
                           "map_id": self.player.ref.map_id, "destination": "IslandSouth", "wallet": self.wallet},
            },
        })

    def _social_action(self, request: ActionRequest) -> dict[str, Any]:
        args = request.action_args or {}
        command = request.command
        slot = args.get("slot")

        def evidence():
            social = self._social_snapshot()
            item = next((item for item in self.inventory.items if item.slot == slot), None)
            slot_state = {"slot": slot, "item_id": item.item_id if item else None,
                          "quality": item.quality if item else None, "quantity": item.quantity if item else 0}
            if command in {"talk_to", "give_gift"}:
                return {"npc": social["npcs"][0], "slot": slot_state, "menu": self._menu_snapshot()}
            if command == "quest_accept":
                return deepcopy(self.quest)
            if command in {"quest_deliver", "quest_claim"}:
                return {"quest": deepcopy(self.quest), "slot": slot_state, "wallet": self.wallet}
            if command == "event_choose":
                return social["event_state"]
            if command == "bundle_donate":
                return {"bundle_id": args.get("bundle_id"), "ingredient_index": args.get("ingredient_index"),
                        "complete": self.bundle_complete, "slot": slot_state}
            if command == "joja_purchase":
                return {"project_id": args.get("project_id"), "purchased": self.joja_purchased, "wallet": self.wallet}
            return social["progression"]["island"]

        before = evidence()

        def result(reason: str, *, success: bool = False):
            return {"status": "succeeded" if success else "failed", "reason": reason,
                    "before": before, "after": evidence()}

        def done(reason: str, **details):
            receipt = result(reason, success=True)
            receipt["after"].update(details)
            return receipt

        def deduct(item, amount):
            self.inventory = replace(self.inventory, items=tuple(
                replace(entry, quantity=entry.quantity - amount) if entry.slot == slot else entry
                for entry in self.inventory.items if entry.slot != slot or item.quantity > amount
            ))

        if command in {"quest_accept", "bundle_donate", "joja_purchase", "event_choose"}:
            page_id = self.menu_state["id"] if self.menu_state else self.social_page
            if not self.social_page or page_id != args.get("page_id"):
                return result("stale_event_page" if command == "event_choose" else "stale_menu")
        elif self.menu or self.social_page or self.event_active:
            return result("player_busy")
        target = request.target.to_dict() if request.target else None
        if command in {"talk_to", "give_gift", "quest_deliver"} and (
            target != self.npc["target"] or args.get("npc_id") != self.npc["npc_id"]
            or request.target.map_id != self.player.ref.map_id
        ):
            return result("npc_moved")
        if command in {"talk_to", "give_gift", "quest_deliver"}:
            if self.mounted or self.npc["sleeping"]:
                return result("player_mounted" if self.mounted else "npc_unavailable")
            self.player = replace(self.player, ref=TileRef(**self.npc["approach"]))
        if command in {"give_gift", "quest_deliver", "bundle_donate"}:
            item = next((entry for entry in self.inventory.items if entry.slot == slot), None)
            if item is None or item.item_id != args.get("item_id") or item.quality != args.get("quality"):
                return result("slot_changed")

        if command == "talk_to":
            self.npc["talked_today"] = True
            self._open_menu("dialogue", f"npc:{self.npc['npc_id']}")
            return done("talked")
        if command == "give_gift":
            if self.npc["gifts_today"] >= 1:
                return result("daily_gift_limit")
            if self.npc["gifts_this_week"] >= 2 and not self.npc["birthday_today"]:
                return result("weekly_gift_limit")
            if self.quest["status"] == "active" and item.item_id == self.quest["delivery"]["item_id"]:
                return result("quest_intercepts_gift")
            deduct(item, 1)
            self.npc["gifts_today"] += 1
            self.npc["gifts_this_week"] += 1
            self.npc["friendship_points"] += 20
            return done("gift_given")
        if command.startswith("quest_") and args.get("quest_id") != self.quest["quest_id"]:
            return result("quest_offer_changed" if command == "quest_accept" else "reward_unavailable")
        if command == "quest_accept":
            if self.social_page != "board" or self.quest["status"] != "offered":
                return result("quest_offer_changed")
            self.quest.update(status="active", source="journal")
            return done("quest_accepted")
        if command == "quest_deliver":
            delivery = self.quest["delivery"]
            if (self.quest["status"] != "active" or self.quest["days_left"] <= 0
                    or item.item_id != delivery["item_id"] or item.quantity < delivery["quantity"]):
                return result("delivery_requirements_changed")
            deduct(item, delivery["quantity"])
            self.quest["status"] = "completed"
            return done("quest_delivered")
        if command == "quest_claim":
            if self.quest["status"] == "claimed":
                return done("already_claimed", quest_id=self.quest["quest_id"], gold_gained=0)
            if self.quest["status"] != "completed":
                return result("reward_unavailable")
            reward = self.quest["reward"]
            self.wallet += reward
            self.quest.update(status="claimed", reward=0)
            return done("reward_claimed", quest_id=self.quest["quest_id"], gold_gained=reward, claimed=True)
        if command == "event_choose":
            if not self.event_active or args.get("choice_id") != "response:0":
                return result("invalid_event_choice")
            self.event_active = False
            self.social_page = self.menu = self.menu_state = None
            return done("event_finished")
        if command == "bundle_donate":
            if self.social_page != "bundle" or self.joja_member:
                return result("bundle_unavailable")
            if self.bundle_complete or args.get("bundle_id") != 0 or args.get("ingredient_index") != 0 or item.item_id != "(O)24":
                return result("bundle_requirements_changed")
            deduct(item, 1)
            self.bundle_complete = True
            return done("bundle_donated")
        if command == "joja_purchase":
            if self.social_page != "joja" or not self.joja_member:
                return result("joja_unavailable")
            if self.joja_purchased:
                return result("project_complete")
            if args.get("project_id") != "Vault" or args.get("price") != 40000:
                return result("project_quote_changed")
            if self.wallet < 40000:
                return result("insufficient_funds")
            self.wallet -= 40000
            self.joja_purchased = True
            return done("project_purchased", gold_spent=before["wallet"] - self.wallet)

        if not self.boat_repaired:
            return result("island_locked")
        if (self.player.ref.map_id != "BoatTunnel" or target != TileRef("BoatTunnel", 4, 8).to_dict()
                or args.get("price") != 1000):
            return result("ticket_quote_changed")
        if self.wallet < 1000:
            return result("insufficient_funds")
        self.wallet -= 1000
        self.player = replace(self.player, ref=TileRef("IslandSouth", 21, 43))
        return done("island_arrived", ticket_phase="arrived", gold_spent=before["wallet"] - self.wallet)

    def _apply(self, request: ActionRequest) -> dict[str, Any]:
        target = request.target
        tile = self.tiles.get(target)
        command = request.command
        if command in SOCIAL_COMMANDS:
            return self._social_action(request)
        if command in WALNUT_COMMANDS:
            return self._walnut_action(request)
        if command in HOMESTEAD_COMMANDS:
            return {"status": "failed", "reason": "unsupported_op"}
        if command in ECONOMY_COMMANDS:
            return self._economy_action(request)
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
        hoe = self.inventory.find(HOE_ID)
        can = self.inventory.find(WATERING_CAN_ID)
        if command == "farm_till":
            if tile.has_hoe_dirt:
                reason = "already_satisfied"
            elif tile.tillable:
                if hoe is None:
                    return {"status": "failed", "reason": "tool_missing"}
                if self.player.energy is None or self.player.energy < 2:
                    return {"status": "failed", "reason": "energy_low"}
                tile = replace(tile, has_hoe_dirt=True, watered=False, tillable=False, kind=TileKind.SOIL)
                self.player = replace(self.player, current_tool_slot=hoe.slot)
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
            self.inventory = replace(self.inventory, items=tuple(items))
            self.player = replace(self.player, current_tool_slot=items[index].slot)
        elif tile.watered:
            reason = "already_satisfied"
        elif can is None:
            return {"status": "failed", "reason": "tool_missing"}
        elif self.player.energy is None or self.player.energy < 2:
            return {"status": "failed", "reason": "energy_low"}
        elif not water_before:
            return {"status": "failed", "reason": "water_empty", "water_before": water_before}
        else:
            tile = replace(tile, watered=True)
            self.player = replace(self.player, current_tool_slot=can.slot, watering_can_water=water_before - 1)
        self.tiles[tile.ref] = tile
        return {
            "status": "succeeded", "reason": reason, "before": before, "after": tile.to_dict(),
            "seeds_before": seeds_before, "seeds_after": self.inventory.quantity_of("(O)472"),
            "water_before": water_before, "water_after": self.player.watering_can_water,
        }


    def _walnut_action(self, request: ActionRequest) -> dict[str, Any]:
        args = request.action_args or {}
        task = args.get("task")
        tracker_key = args.get("tracker_key")
        extra = args.get("extra")
        if self.multiplayer_mode and not self.is_host and not self.host_available:
            return {"status": "failed", "reason": "multiplayer_host_unavailable"}
        if request.target is None or request.target.map_id != self.player.ref.map_id:
            return {"status": "failed", "reason": "wrong_map"}
        before_found = self.walnut_found
        before_balance = self.walnut_balance

        def has_any(*ids: str) -> bool:
            bare = {i.split(")", 1)[1] for i in ids if ")" in i}
            for item in self.inventory.items:
                qid = item.item_id or ""
                if qid in ids or (qid and ")" not in qid and qid in bare):
                    return (item.quantity or 0) > 0
            return False

        def award(n: int) -> None:
            self.walnut_found = min(130, self.walnut_found + n)
            self.walnut_balance += n

        def ok(reason: str = "walnut_collected") -> dict[str, Any]:
            return {
                "status": "succeeded",
                "reason": reason,
                "before": {"golden_walnuts_found": before_found, "golden_walnuts_balance": before_balance},
                "after": {
                    "task": task,
                    "golden_walnuts_found": self.walnut_found,
                    "golden_walnuts_balance": self.walnut_balance,
                    "delta": self.walnut_found - before_found,
                },
            }

        if task == "island_ledge_warp":
            if extra == "north_to_south_ledge":
                self.player = replace(self.player, ref=TileRef("IslandSouth", 27, 1))
            elif extra == "south_ledge_to_north":
                self.player = replace(self.player, ref=TileRef("IslandNorth", 43, 89))
            elif extra == "west_bank_to_volcano":
                self.player = replace(self.player, ref=TileRef("VolcanoDungeon0", 6, 48))
            return ok("ledge_warped")

        if task == "north_bridge_cross":
            dest_x = 44 if extra != "west" else 37
            self.player = replace(self.player, ref=TileRef("IslandNorth", dest_x, 39))
            return ok("bridge_crossed")

        if task == "volcano_enter":
            self.player = replace(self.player, ref=TileRef("VolcanoDungeon0", 31, 52))
            return ok("volcano_entered")

        if task == "volcano_west_exit":
            self.player = replace(self.player, ref=TileRef("IslandNorth", 12, 31))
            return ok("volcano_west_exited")

        if task == "volcano_exit":
            self.player = replace(self.player, ref=TileRef("IslandNorth", 40, 24))
            return ok("volcano_exited")

        if task == "refill_can":
            self.player = replace(self.player, watering_can_water=100)
            return ok("can_refilled")

        if task == "boat_return":
            self.player = replace(self.player, ref=TileRef("Beach", 30, 34))
            return ok("returned_from_island")

        if task == "bus_to_desert":
            if extra == "return":
                self.player = replace(self.player, ref=TileRef("BusStop", 16, 11))
                return ok("returned_from_desert")
            self.player = replace(self.player, ref=TileRef("Desert", 18, 28))
            return ok("arrived_desert")

        if task == "eat_food":
            self.player = replace(self.player, energy=270.0)
            return ok("food_eaten")

        if task == "dismiss_popup":
            self.menu = self.menu_state = None
            return ok("popup_dismissed")

        if task == "sleep_bed":
            if self.multiplayer_mode and (not self.is_host or self.online_players > 1):
                return {"status": "failed", "reason": "multiplayer_sleep_requires_all_players"}
            self.game_time = 600
            return ok("slept_next_day")

        if task == "parrot_unlock":
            perch_id = args.get("perch_id")
            parrot = next((p for p in PARROT_UNLOCKS if p.perch_id == perch_id), None)
            if parrot is None:
                return {"status": "failed", "reason": "parrot_not_found"}
            if self.walnut_unlocks.get(parrot.unlock_key):
                return ok("already_unlocked")
            if self.walnut_balance < parrot.cost:
                return {"status": "failed", "reason": "insufficient_walnuts"}
            self.walnut_balance -= parrot.cost
            self.walnut_unlocks[parrot.unlock_key] = True
            return ok("parrot_unlocked")

        if task == "bomb_boulder":
            if self.walnut_unlocks.get("field_office_boulder"):
                return ok("already_unlocked")
            if not has_any("(O)286", "(O)287", "(O)288"):
                return {"status": "failed", "reason": "item_missing"}
            self.walnut_unlocks["field_office_boulder"] = True
            return ok("boulder_cleared")

        if task == "bush":
            if tracker_key in self.walnut_tracker:
                return ok("already_collected")
            self.walnut_tracker.add(str(tracker_key))
            award(1)
            return ok()

        if task in {"dig", "journal_dig"}:
            if task == "journal_dig":
                if self.walnut_limited.get(str(tracker_key), 0) >= 1:
                    return ok("already_collected")
            elif tracker_key in self.walnut_tracker:
                return ok("already_collected")
            if not has_any("(T)Hoe", "(T)CopperHoe", "(T)SteelHoe", "(T)GoldHoe", "(T)IridiumHoe", HOE_ID):
                return {"status": "failed", "reason": "tool_missing"}
            if task == "journal_dig":
                self.walnut_limited[str(tracker_key)] = 1
            else:
                self.walnut_tracker.add(str(tracker_key))
            award(1)
            return ok()

        if task == "hut_tree":
            if self.walnut_flags["IslandHut:treeNutObtained"]:
                return ok("already_collected")
            if not has_any("(T)Axe", "(T)CopperAxe", "(T)SteelAxe", "(T)GoldAxe", "(T)IridiumAxe"):
                return {"status": "failed", "reason": "tool_missing"}
            self.walnut_flags["IslandHut:treeNutObtained"] = True
            award(1)
            return ok()

        if task == "slingshot":
            if self.walnut_flags["IslandNorth:treeNutShot"]:
                return ok("already_collected")
            if not has_any("(W)32", "(W)33", "(W)34"):
                return {"status": "failed", "reason": "tool_missing"}
            if not has_any("(O)390", "(O)378", "(O)380", "(O)384", "(O)386", "(O)382", "(O)441", "(O)768"):
                return {"status": "failed", "reason": "ammo_missing"}
            self.walnut_flags["IslandNorth:treeNutShot"] = True
            award(1)
            return ok()

        if task == "whack_mole":
            if "SandDuggy" in self.walnut_tracker:
                return ok("already_collected")
            if not has_any("(T)Hoe", "(T)CopperHoe", "(T)SteelHoe", "(T)GoldHoe", "(T)IridiumHoe", HOE_ID):
                return {"status": "failed", "reason": "tool_missing"}
            self.walnut_tracker.add("SandDuggy")
            award(1)
            return ok()

        if task == "banana_shrine":
            if self.walnut_flags["IslandEast:bananaShrineComplete"]:
                return ok("already_collected")
            if not has_any("(O)91"):
                return {"status": "failed", "reason": "item_missing"}
            self.walnut_flags["IslandEast:bananaShrineComplete"] = True
            award(3)
            return ok()

        if task == "gem_shrine":
            if self.walnut_flags["IslandShrine:puzzleFinished"]:
                return ok("already_collected")
            for gem_id in list(self.walnut_gem_missing):
                if not has_any(gem_id):
                    return {"status": "failed", "reason": "item_missing"}
            self.walnut_gem_missing.clear()
            self.walnut_flags["IslandShrine:puzzleFinished"] = True
            award(5)
            return ok()

        if task == "crystal_cave":
            if self.walnut_flags["IslandWestCave1:completed"]:
                return ok("already_collected")
            self.walnut_flags["IslandWestCave1:completed"] = True
            award(3)
            return ok()

        if task == "mermaid_song":
            if self.walnut_flags["IslandSouthEast:mermaidPuzzleFinished"]:
                return ok("already_collected")
            if not self.walnut_conditions.get("rainy_island"):
                return {"status": "failed", "reason": "weather_not_rainy"}
            flute_qty = sum((i.quantity or 0) for i in self.inventory.items if i.item_id in {"(BC)464", "(O)464"})
            if flute_qty < 5:
                return {"status": "failed", "reason": "item_missing"}
            self.walnut_flags["IslandSouthEast:mermaidPuzzleFinished"] = True
            award(5)
            return ok()

        if task == "field_office_survey":
            flag_key = (
                "IslandFieldOffice:plantsRestoredRight"
                if extra == "purple_starfish"
                else "IslandFieldOffice:plantsRestoredLeft"
            )
            if self.walnut_flags[flag_key]:
                return ok("already_collected")
            self.walnut_flags[flag_key] = True
            award(1)
            return ok()

        if task == "field_office_fossil":
            mapping = {
                "large_animal": ("IslandFieldOffice:large_animal", 6, ("(O)820", "(O)821", "(O)822", "(O)823", "(O)824")),
                "snake": ("IslandFieldOffice:snake", 3, ("(O)825", "(O)826")),
                "frog": ("IslandFieldOffice:frog", 1, ("(O)828",)),
                "bat": ("IslandFieldOffice:bat", 1, ("(O)827",)),
            }
            if extra not in mapping:
                return {"status": "failed", "reason": "invalid_walnut_task"}
            flag_key, reward, reqs = mapping[extra]
            if self.walnut_flags[flag_key]:
                return ok("already_collected")
            if not all(has_any(r) for r in reqs):
                return {"status": "failed", "reason": "item_missing"}
            self.walnut_flags[flag_key] = True
            award(reward)
            return ok()

        if task == "gourmand_frog":
            stage = int(extra or 1)
            if int(self.walnut_flags["IslandFarmCave:gourmandRequestsFulfilled"]) >= stage:
                return ok("already_collected")
            self.walnut_flags["IslandFarmCave:gourmandRequestsFulfilled"] = stage
            award(5)
            return ok()

        if task == "mussel_nodes":
            if not has_any("(T)Pickaxe", "(T)CopperPickaxe", "(T)SteelPickaxe", "(T)GoldPickaxe", "(T)IridiumPickaxe"):
                return {"status": "failed", "reason": "tool_missing"}
            cur = self.walnut_limited.get("MusselStone", 0)
            if cur < 5:
                self.walnut_limited["MusselStone"] = cur + 1
                award(1)
            return ok("mussel_mined")

        return {"status": "failed", "reason": "invalid_walnut_task"}

    def _travel(self, target: TileRef | None) -> dict[str, Any]:
        if target is None or not (0 <= target.x < 128 and 0 <= target.y < 128):
            return {"status": "failed", "reason": "out_of_bounds"}
        island_maps = {spec.map_id for spec in WALNUT_CATALOG if spec.map_id.startswith(("Island", "Captain", "Caldera", "Volcano"))} | {"IslandSouth", "IslandFarmHouse"}
        if self.player.ref.map_id in island_maps and target.map_id in island_maps:
            if target.map_id in {"IslandNorth", "IslandFieldOffice", "Caldera", "VolcanoDungeon"} and not self.walnut_unlocks["leo_hut"]:
                return {"status": "failed", "reason": "route_unavailable"}
            if target.map_id == "IslandFieldOffice" and not (self.walnut_unlocks["dig_site_bridge"] and self.walnut_unlocks["field_office_boulder"]):
                return {"status": "failed", "reason": "route_unavailable"}
            if target.map_id in {"IslandWest", "IslandFarmHouse", "CaptainRoom", "IslandWestCave1", "IslandFarmCave"} and not self.walnut_unlocks["west_turtle"]:
                return {"status": "failed", "reason": "route_unavailable"}
            if target.map_id == "IslandFarmHouse" and not self.walnut_unlocks["farmhouse"]:
                return {"status": "failed", "reason": "route_unavailable"}
            if target.map_id in {"IslandSouthEast", "IslandSouthEastCave"} and not self.walnut_unlocks["resort"]:
                return {"status": "failed", "reason": "route_unavailable"}
            self.player = replace(self.player, ref=target)
            return {"status": "succeeded", "reason": "arrived", "route": [{"target": target.to_dict(), "available": True}]}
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
        entry = next((entry for entry in self._interactions(self.player.ref.map_id)
                      if entry["id"] == request.object_id), None)
        if entry is None or request.target is None or entry["target"] != request.target.to_dict():
            return {"status": "failed", "reason": "interaction_changed"}
        self.player = replace(self.player, ref=TileRef(**entry["approach"]))
        kind = entry["kind"]
        if kind in {"board", "event", "bundle", "joja"}:
            self.social_page = kind
            self.event_active = kind == "event"
            if kind == "joja":
                self.joja_member = True
            self._open_menu(kind, entry["id"])
        else:
            self._open_menu({"counter": "shop", "chest": "container", "npc": "dialogue"}[kind], entry["id"])
        return {"status": "succeeded", "reason": "menu_opened", "after": self.menu_state}

    def _open_menu(self, kind: str, object_id: str, *, page: int = 1) -> None:
        self.menu_serial += 1
        self.menu = {"shop": "ShopMenu", "dialogue": "DialogueBox", "container": "ItemGrabMenu",
                     "board": "Billboard", "event": "DialogueBox", "bundle": "JunimoNoteMenu",
                     "joja": "JojaCDMenu"}[kind]
        self.menu_state = {
            "id": f"fake-menu-{self.menu_serial}", "kind": kind, "object_id": object_id,
            "options": [{"id": "continue", "label": "继续", "available": True}]
            if kind == "dialogue" else [],
            "closable": kind != "event", "page": page,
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
        if not before["closable"]:
            return {"status": "failed", "reason": "menu_not_ready"}
        self.menu = self.menu_state = self.social_page = None
        return {"status": "succeeded", "reason": "menu_closed", "before": before}


    def _interactions(self, map_id: str):
        if map_id == CHEST.map_id:
            return ({"id": "chest:63:15", "kind": "chest", "target": CHEST.to_dict(),
                     "approach": START_TILE.to_dict(), "available": True},)
        return (*interactions_at(map_id), *(
            {"id": f"site:{kind}", "kind": kind, "target": TileRef(map_id, x, y).to_dict(),
             "approach": TileRef(map_id, x, y + 1).to_dict(), "available": True}
            for kind, x, y in SOCIAL_SITES.get(map_id, ())
        ))

    def _menu_snapshot(self):
        menu = self.menu_state
        if menu is None:
            return None
        if menu["kind"] == "shop":
            return {**menu, "shop": {"shop_id": "General", "currency": 0, "balance": self.wallet,
                     "sell_entries": [{"slot": item.slot, "item_id": item.item_id, "quality": item.quality,
                                       "price": SELL_PRICES[item.item_id]}
                                      for item in self.inventory.items if item.item_id in SELL_PRICES],
                     "entries": [{"id": "offer:parsnip", "item_id": "(O)472", "price": 20,
                                  "stock": self.seed_stock, "quality": 0, "available": self.seed_stock > 0}]}}
        if menu["kind"] == "container":
            return {**menu, "container": {"target": CHEST.to_dict(), "capacity": 36,
                     "items": [item.to_dict() for item in self.chest_items]}}
        return menu

    def _economy_action(self, request: ActionRequest) -> dict[str, Any]:
        args = request.action_args or {}
        command = request.command

        def failed(reason):
            return {"status": "failed", "reason": reason}

        def done(quantity, **after):
            return {"status": "succeeded", "reason": "completed", "after": {"quantity": quantity, **after}}

        if request.menu_id is not None and (self.menu_state is None or request.menu_id != self.menu_state["id"]):
            return failed("stale_menu")
        kind = self.menu_state["kind"] if self.menu_state else None
        amount = args.get("quantity", 1)
        pack = {item.slot: item for item in self.inventory.items if item.quantity}
        box = {item.slot: item for item in self.chest_items if item.quantity}
        if command == "shop_buy":
            if kind != "shop" or args["offer_id"] != "offer:parsnip":
                return failed("invalid_offer")
            if args["expected_unit_price"] != 20:
                return failed("price_changed")
            if amount > self.seed_stock:
                return failed("sold_out")
            if amount * 20 > self.wallet:
                return failed("insufficient_funds")
            seed = InventoryItem(PARSNIP_SEEDS_ID, PARSNIP_SEEDS_NAME, 1, quality=0, max_stack=999)
            if self._add_stack(pack, self.inventory.capacity, seed, amount) != amount:
                return failed("inventory_full")
            self.wallet -= amount * 20
            self.seed_stock -= amount
            self._save_inventory(pack)
            return done(amount, wallet=self.wallet, stock=self.seed_stock)

        source = box if args.get("direction") == "withdraw" else pack
        slot = args["source_slot"]
        item = source.get(slot)
        if item is None or (item.item_id, item.quality) != (args["item_id"], args["quality"]):
            return failed("slot_changed")
        if amount > item.quantity:
            return failed("quantity_unavailable")
        if command == "chest_transfer":
            if kind != "container" or request.target != CHEST:
                return failed("wrong_container")
            target, capacity = (pack, self.inventory.capacity) if source is box else (box, 36)
            amount = self._add_stack(target, capacity, item, amount)
            if not amount:
                return failed("inventory_full")
        elif command == "shop_sell":
            if kind != "shop" or item.item_id not in SELL_PRICES:
                return failed("item_not_sellable")
            price = SELL_PRICES[item.item_id]
            if args["expected_unit_price"] != price:
                return failed("price_changed")
            self.wallet += price * amount
        elif kind is not None:
            return failed("player_busy")
        elif command == "inventory_move":
            target_slot = args["destination_slot"]
            if target_slot == slot or target_slot >= self.inventory.capacity:
                return failed("invalid_destination")
            existing = pack.get(target_slot)
            if existing is not None and (existing.item_id != item.item_id or existing.quality != item.quality
                                         or existing.quantity + amount > item.max_stack):
                return failed("slot_blocked")
            amount = self._add_stack(pack, self.inventory.capacity, item, amount, target_slot)
            if not amount:
                return failed("slot_blocked")
        elif command == "inventory_use":
            if item.item_id != "(O)24":
                return failed("not_consumable")
            self.player = replace(self.player, energy=min(270, self.player.energy + 25))
        elif command == "inventory_equip":
            equipment_slot = args["equipment_slot"]
            prefix = {"hat": "(H)", "boots": "(B)"}.get(equipment_slot)
            if prefix is None or not item.item_id.startswith(prefix):
                return failed("equipment_mismatch")
            previous = self.inventory.equipment.get(equipment_slot)
            equipment = {**self.inventory.equipment, equipment_slot: item.to_dict()}
            self.inventory = replace(self.inventory, equipment=equipment)
            if previous is not None:
                pack[slot] = replace(InventoryItem(**previous), slot=slot)
                self._save_inventory(pack)
                return done(1, wallet=self.wallet)
        if (remaining := item.quantity - amount):
            source[slot] = replace(item, quantity=remaining)
        else:
            del source[slot]
        self._save_inventory(pack)
        self.chest_items = tuple(box[index] for index in sorted(box))
        return done(amount, wallet=self.wallet)

    def _save_inventory(self, slots):
        self.inventory = replace(self.inventory, items=tuple(slots[index] for index in sorted(slots)))

    @staticmethod
    def _add_stack(slots, capacity, item, amount, target_slot=None):
        indexes = [target_slot] if target_slot is not None else [*sorted(slots), *(
            index for index in range(capacity) if index not in slots
        )]
        remaining = amount
        for index in indexes:
            existing = slots.get(index)
            if existing and (existing.item_id, existing.quality) != (item.item_id, item.quality):
                continue
            old = existing.quantity if existing else 0
            added = min(remaining, max(0, item.max_stack - old))
            if added:
                slots[index] = replace(item, slot=index, quantity=old + added)
                remaining -= added
            if not remaining:
                break
        return amount - remaining


__all__ = [
    "FakeBackend",
    "HOE_ID",
    "PARSNIP_SEEDS_ID",
    "PARSNIP_SEEDS_NAME",
    "START_TILE",
    "WATERING_CAN_ID",
]
