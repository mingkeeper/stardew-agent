"""Selected vanilla examples for 1.6.15. Schedules have conditional overrides."""

# NPC keys are the internal names in Data/Characters. Gifts use qualified IDs.
_NPCS = {
    "Abigail": ("fall", 13, "Wednesday, 10:00: leaves home for the museum.", "(O)66"),
    "Leah": ("winter", 23, "Spring, regular schedule, 12:00: leaves her cottage for the river.",
             "(O)196"),
    "Willy": ("summer", 24, "Regular shop day, 9:00: opens the Fish Shop.", "(O)336"),
}


def npc_info(npc_id: str) -> dict | None:
    if npc_id not in _NPCS:
        return None
    season, day, schedule, loved_item = _NPCS[npc_id]
    source = f"https://stardewvalleywiki.com/{npc_id}"
    return {
        "npc_id": npc_id,
        "game_version": "1.6.15",
        "source": "reference",
        "birthday": {"season": season, "day": day, "source_url": source},
        "schedule_examples": [{"description": schedule, "source_url": source + "#Schedule"}],
        "gift_examples": [{"item_id": loved_item, "preference": "love", "source_url": source + "#Gifts"}],
    }
