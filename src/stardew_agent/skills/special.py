"""Schemas for vanilla furniture, facilities and special interfaces."""

_ID = {"type": "string", "minLength": 1, "maxLength": 128}
_SLOT = {"type": "integer", "minimum": 0, "maximum": 35}
_ITEM = {"slot": _SLOT, "item_id": _ID}
_MENU = {"menu_id": _ID}
_TILE = {
    "type": "object", "required": ["map_id", "x", "y"], "additionalProperties": False,
    "properties": {"map_id": _ID, "x": {"type": "integer"}, "y": {"type": "integer"}},
}

SPECIAL_FIELDS = {
    "furniture_place": {**_ITEM, "rotation": {"type": "integer", "minimum": 0, "maximum": 3}},
    "furniture_rotate": {"furniture_id": _ID},
    "furniture_pickup": {"furniture_id": _ID},
    "special_open": {"entry_id": _ID},
    "special_choose": {**_MENU, "option_id": _ID},
    "special_close": _MENU,
    "museum_donate": {**_MENU, **_ITEM},
    "museum_move": {**_MENU, "source": _TILE, "item_id": _ID},
    "arcade_input": {
        "arcade_id": _ID,
        "action": {"enum": ["start", "up", "down", "left", "right", "fire_up", "fire_down",
                            "fire_left", "fire_right", "jump", "release", "pause", "resume", "exit"]},
        "milliseconds": {"type": "integer", "minimum": 0, "maximum": 3000},
    },
    "horse_dismount": {"horse_id": _ID},
    "forge_apply": {**_MENU, "equipment_slot": _SLOT, "equipment_id": _ID,
                    "material_slot": _SLOT, "material_id": _ID},
    "letter_page": {**_MENU, "direction": {"enum": ["previous", "next"]}},
    "collection_check": {"item_id": _ID},
    "festival_game_end": {"activity_id": _ID},
}

SPECIAL_TARGETS = {
    "furniture_place", "furniture_rotate", "furniture_pickup", "special_open", "museum_donate", "museum_move",
}

SPECIAL_DESCRIPTIONS = {
    "furniture_place": "在目标格放置指定格位的家具或应用壁纸／地板，朝向使用原版旋转编号",
    "furniture_rotate": "按 observe.special 中的家具实例标识旋转已摆放的家具",
    "furniture_pickup": "按家具实例标识取回至背包",
    "special_open": "在目标格开启 observe.special 中的原版界面、设施、节日交互或上马",
    "special_choose": "选择 observe.special 当前问答中的选项，核对转场或界面变化",
    "special_close": "用当前特殊界面标识退出，保留原版待领取物品",
    "museum_donate": "在当前博物馆界面将指定物品捐到空展格",
    "museum_move": "核对原展格的物品并移动到空展格",
    "arcade_input": "操作当前草原之王或祝尼魔赛车。持续动作限 1–3000 毫秒并自动释放，其他动作传 0。可用 stop 或 F8 提前释放",
    "horse_dismount": "从 observe.special 核对的当前坐骑下马",
    "forge_apply": "在当前锻造台用指定装备、材料与原版碎片费用锻造",
    "letter_page": "对当前信件向前或向后翻页",
    "collection_check": "查询指定物品在玩家收藏与博物馆中的登记状态",
    "festival_game_end": "结束集市钓鱼或弹弓小游戏，读回原版得分、获得的星星币和返回位置",
}
