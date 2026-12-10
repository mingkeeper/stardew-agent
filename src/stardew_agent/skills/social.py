"""Schemas binding social actions to observed targets and menu pages."""

NPC_ID = {"type": "string", "minLength": 1, "maxLength": 128}
INDEX = {"type": "integer", "minimum": 0, "maximum": 2147483647}
PRICE = {**INDEX, "minimum": 1}
SLOT = {"slot": INDEX, "item_id": NPC_ID, "quality": {"type": "integer", "enum": [0, 1, 2, 4]}}
SOCIAL_TARGETS = {"talk_to", "give_gift", "quest_deliver", "island_depart"}

SOCIAL_FIELDS = {
    "talk_to": {"npc_id": NPC_ID},
    "give_gift": {"npc_id": NPC_ID, **SLOT},
    "event_choose": {"page_id": NPC_ID, "choice_id": NPC_ID},
    "bundle_donate": {"page_id": NPC_ID, "bundle_id": INDEX, "ingredient_index": INDEX, **SLOT},
    "joja_purchase": {"page_id": NPC_ID, "project_id": NPC_ID, "price": PRICE},
    "island_depart": {"price": PRICE},
}
