"""Schemas for vanilla board/letter acceptance and item delivery quests."""

from .social import NPC_ID, SLOT

QUEST_FIELDS = {
    "quest_accept": {"quest_id": NPC_ID, "page_id": NPC_ID},
    "quest_deliver": {"quest_id": NPC_ID, "npc_id": NPC_ID, **SLOT},
    "quest_claim": {"quest_id": NPC_ID},
}
