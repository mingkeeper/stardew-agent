using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Objects;
using StardewValley.TerrainFeatures;
using StardewValley.Tools;

namespace AgentControl;

/// <summary>
/// 单帧读取姜岛 130 颗金核桃的完整原版进度、解锁标记、环境条件与背包物品。
/// </summary>
internal static class IslandWalnuts
{
    internal const string ObserveOp = "island_walnuts";
    internal const string ActionCommand = "walnut_action";

    internal static readonly string[] Tasks =
    [
        "bush",
        "dig",
        "journal_dig",
        "hut_tree",
        "slingshot",
        "whack_mole",
        "parrot_unlock",
        "banana_shrine",
        "gem_shrine",
        "crystal_cave",
        "bomb_boulder",
        "field_office_survey",
        "field_office_fossil",
        "gourmand_frog",
        "mermaid_song",
        "mussel_nodes",
        "pirate_darts",
        "tiger_slime",
        "island_farming",
        "golden_coconut",
        "birdie_quest",
        "volcano_enter",
        "volcano_exit",
        "volcano_dungeon",
        "volcano_west_exit",
        "island_ledge_warp",
        "north_bridge_cross",
        "refill_can",
        "eat_food",
        "bus_to_desert",
        "sleep_bed",
        "boat_return",
        "dismiss_popup",
    ];

    internal static bool IsHostAvailable()
        => !Game1.IsClient
            || (Game1.serverHost?.Value is { } host
                && Game1.otherFarmers.ContainsKey(host.UniqueMultiplayerID)
                && Game1.client is { readyToPlay: true, timedOut: false }
                && !Game1.Multiplayer.isDisconnecting(host));

    internal static bool CanUnilateralSleep()
        => !Context.IsMultiplayer || (Context.IsMainPlayer && Game1.getOnlineFarmers().Count <= 1);

    internal static List<ItemPedestal> ReadShrinePedestals(IslandShrine shrine)
    {
        var result = new List<ItemPedestal>(4);
        var seen = new HashSet<ItemPedestal>(ReferenceEqualityComparer.Instance);
        void AddIfValid(ItemPedestal? pedestal)
        {
            if (pedestal is not null && seen.Add(pedestal))
                result.Add(pedestal);
        }

        // 房主侧直接有缓存字段；联机客机 (Game1.IsClient) 上这四个字段默认未初始化，需回退到地图对象表读取同步的基座
        AddIfValid(shrine.northPedestal);
        AddIfValid(shrine.southPedestal);
        AddIfValid(shrine.eastPedestal);
        AddIfValid(shrine.westPedestal);
        foreach (var pt in new[] { new Point(24, 25), new Point(24, 28), new Point(27, 27), new Point(21, 27) })
            AddIfValid(shrine.getObjectAtTile(pt.X, pt.Y) as ItemPedestal);
        foreach (var obj in shrine.Objects.Values)
            if (obj is ItemPedestal pedestal && pedestal.isIslandShrinePedestal.Value)
                AddIfValid(pedestal);
        return result;
    }

    internal static object Sample(GameLocation location, Farmer player, string sessionId, int controlEpoch, int seq)
    {
        var south = Game1.getLocationFromName("IslandSouth") as IslandSouth;
        var north = Game1.getLocationFromName("IslandNorth") as IslandNorth;
        var east = Game1.getLocationFromName("IslandEast") as IslandEast;
        var west = Game1.getLocationFromName("IslandWest") as IslandWest;
        var hut = Game1.getLocationFromName("IslandHut") as IslandHut;
        var shrine = Game1.getLocationFromName("IslandShrine") as IslandShrine;
        var westCave = Game1.getLocationFromName("IslandWestCave1") as IslandWestCave1;
        var farmCave = Game1.getLocationFromName("IslandFarmCave") as IslandFarmCave;
        var southEast = Game1.getLocationFromName("IslandSouthEast") as IslandSouthEast;
        var fieldOffice = Game1.getLocationFromName("IslandFieldOffice") as IslandFieldOffice;

        bool boatFixed = Game1.MasterPlayer.hasOrWillReceiveMail("willyBoatFixed");
        bool leoHut = hut?.firstParrotDone.Value == true;
        bool westTurtle = south?.westernTurtleMoved.Value == true;
        bool bridgeFixed = north?.bridgeFixed.Value == true;
        bool boulderCleared = north?.caveOpened.Value == true;
        bool farmhouse = west?.farmhouseRestored.Value == true;
        bool resort = south?.resortRestored.Value == true;
        bool trader = north?.traderActivated.Value == true;
        bool parrotExpress = Game1.MasterPlayer.hasOrWillReceiveMail("Island_UpgradeParrotPlatform")
            || Game1.netWorldState.Value.ParrotPlatformsUnlocked;
        bool calderaOrVolcano = location.NameOrUniqueName == "Caldera"
            || Game1.MasterPlayer.hasOrWillReceiveMail("reachedCaldera")
            || player.hasOrWillReceiveMail("reachedCaldera")
            || Game1.MasterPlayer.hasOrWillReceiveMail("Island_VolcanoShortcutOut");

        bool rainyIsland = south is not null && Game1.IsRainingHere(south);
        bool evenDayEvening = !rainyIsland && Game1.dayOfMonth % 2 == 0 && Game1.timeOfDay >= 2000;

        var limitedDrops = new Dictionary<string, int>(StringComparer.Ordinal);
        foreach (var pair in Game1.player.team.limitedNutDrops.Pairs)
            limitedDrops[pair.Key] = pair.Value;

        var collectedTracker = new HashSet<string>(Game1.player.team.collectedNutTracker, StringComparer.Ordinal);
        if (Game1.netWorldState.Value.GoldenCoconutCracked)
            collectedTracker.Add("GoldenCoconut");

        int onlinePlayers = Context.IsMultiplayer ? Game1.getOnlineFarmers().Count : 1;
        bool sharedWallet = Context.IsMultiplayer && !Game1.player.team.useSeparateWallets.Value;
        bool hostAvailable = IsHostAvailable();
        bool canAutoSleep = CanUnilateralSleep();

        var missingGems = ReadMissingShrineGems(shrine);
        var donatedFossils = ReadDonatedFossilIds(fieldOffice);
        bool grownMelon = HasGrownIslandCrop(west, "254");
        bool grownWheat = HasGrownIslandCrop(west, "262");
        bool grownGarlic = HasGrownIslandCrop(west, "248");

        var inventory = new List<object>();
        for (int slot = 0; slot < player.Items.Count; slot++)
        {
            var item = player.Items[slot];
            if (item is null)
                continue;
            inventory.Add(new
            {
                slot,
                item_id = item.QualifiedItemId,
                name = item.DisplayName,
                quantity = item.Stack,
                quality = item.Quality,
                category = Storage.Category(item),
                loaded_ammo = item is Slingshot sling && sling.attachments[0] is { } ammo ? ammo.Stack : 0,
            });
        }

        return new
        {
            schema = Protocol.SchemaVersion,
            op = ObserveOp,
            ok = true,
            session_id = sessionId,
            control_epoch = controlEpoch,
            seq,
            day = Game1.Date.TotalDays,
            game_time = Game1.timeOfDay,
            map_id = location.NameOrUniqueName,
            busy = !Context.IsPlayerFree || !player.CanMove || player.UsingTool || Game1.activeClickableMenu is not null
                || Game1.eventUp || Game1.dialogueUp || Game1.currentMinigame is not null,
            multiplayer = new
            {
                is_multiplayer = Context.IsMultiplayer,
                is_host = Context.IsMainPlayer,
                is_split_screen = Context.IsSplitScreen,
                online_players = onlinePlayers,
                shared_wallet = sharedWallet,
                host_available = hostAvailable,
                can_auto_sleep = canAutoSleep,
            },
            player = new
            {
                farmer_id = player.Name,
                map_id = location.NameOrUniqueName,
                x = player.TilePoint.X,
                y = player.TilePoint.Y,
                energy = (double)player.Stamina,
                max_energy = player.MaxStamina,
                health = player.health,
                max_health = player.maxHealth,
                wallet = player.Money,
                watering_can_water = (player.CurrentTool as WateringCan)?.WaterLeft
                    ?? player.Items.OfType<WateringCan>().FirstOrDefault()?.WaterLeft,
            },
            inventory,
            island_walnuts = new
            {
                golden_walnuts_found = Game1.netWorldState.Value.GoldenWalnutsFound,
                golden_walnuts_balance = Game1.netWorldState.Value.GoldenWalnuts,
                collected_nut_tracker = collectedTracker.ToArray(),
                limited_nut_drops = limitedDrops,
                unlocks = new Dictionary<string, bool>
                {
                    ["island_boat"] = boatFixed,
                    ["leo_hut"] = leoHut,
                    ["west_turtle"] = westTurtle,
                    ["dig_site_bridge"] = bridgeFixed,
                    ["field_office_boulder"] = boulderCleared,
                    ["farmhouse"] = farmhouse,
                    ["resort"] = resort,
                    ["island_trader"] = trader,
                    ["parrot_express"] = parrotExpress,
                    ["caldera_or_volcano"] = calderaOrVolcano,
                },
                flags = new Dictionary<string, object?>
                {
                    ["IslandHut:treeNutObtained"] = hut?.treeNutObtained.Value == true,
                    ["IslandNorth:treeNutShot"] = north?.treeNutShot.Value == true,
                    ["IslandEast:bananaShrineComplete"] = east?.bananaShrineComplete.Value == true,
                    ["IslandShrine:puzzleFinished"] = shrine?.puzzleFinished.Value == true,
                    ["IslandWestCave1:completed"] = westCave?.completed.Value == true,
                    ["IslandSouthEast:mermaidPuzzleFinished"] = southEast?.mermaidPuzzleFinished.Value == true,
                    ["IslandSouthEast:fishedWalnut"] = southEast?.fishedWalnut.Value == true,
                    ["IslandFarmCave:gourmandRequestsFulfilled"] = farmCave?.gourmandRequestsFulfilled.Value ?? 0,
                    ["IslandFieldOffice:plantsRestoredLeft"] = fieldOffice?.plantsRestoredLeft.Value == true,
                    ["IslandFieldOffice:plantsRestoredRight"] = fieldOffice?.plantsRestoredRight.Value == true,
                    ["IslandFieldOffice:large_animal"] = fieldOffice?.centerSkeletonRestored.Value == true,
                    ["IslandFieldOffice:snake"] = fieldOffice?.snakeRestored.Value == true,
                    ["IslandFieldOffice:frog"] = fieldOffice?.frogRestored.Value == true,
                    ["IslandFieldOffice:bat"] = fieldOffice?.batRestored.Value == true,
                    ["IslandFieldOffice:donated_items"] = donatedFossils,
                    ["World:GoldenCoconutCracked"] = Game1.netWorldState.Value.GoldenCoconutCracked,
                },
                conditions = new Dictionary<string, bool>
                {
                    ["rainy_island"] = rainyIsland,
                    ["even_day_evening_2000"] = evenDayEvening,
                    ["journal_scrap_4"] = player.secretNotesSeen.Contains(1004),
                    ["journal_scrap_6"] = player.secretNotesSeen.Contains(1006),
                    ["journal_scrap_10"] = player.secretNotesSeen.Contains(1010),
                    ["grown_melon"] = grownMelon,
                    ["grown_wheat"] = grownWheat,
                    ["grown_garlic"] = grownGarlic,
                    ["clint_open"] = Game1.timeOfDay >= 900 && Game1.timeOfDay < 1600,
                },
                gem_shrine_missing_gems = missingGems,
                birdie_next = ReadBirdieNext(player),
                volcano_state = ReadVolcanoState(location),
                live_entities = ReadLiveEntities(location),
            },
        };
    }

    private static object? ReadBirdieNext(Farmer player)
    {
        if (Game1.player.team.collectedNutTracker.Contains("Birdie") || player.mailReceived.Contains("birdieQuestFinished"))
            return null;
        string npcName = "Birdie";
        string? itemId = null;
        string[] chain = ["(O)870", "(O)869", "(O)868", "(O)867", "(O)866", "(O)865", "(O)864"];
        string[] npcs = ["Birdie", "Willy", "Wizard", "George", "Sandy", "Gus", "Kent"];
        for (int i = 0; i < chain.Length; i++)
        {
            if (player.Items.Any(it => it is not null && it.Stack > 0 && ItemRegistry.HasItemId(it, chain[i])))
            {
                itemId = chain[i];
                npcName = npcs[i];
                break;
            }
        }
        var npc = Game1.getCharacterFromName(npcName);
        if (npc is null && npcName == "Birdie")
            npc = Game1.getLocationFromName("IslandWest")?.getCharacterFromName("Birdie");
        return new
        {
            npc_name = npcName,
            item_id = itemId,
            map_id = npc?.currentLocation?.NameOrUniqueName ?? (npcName == "Birdie" ? "IslandWest" : null),
            x = npc?.TilePoint.X,
            y = npc?.TilePoint.Y,
        };
    }

    private static object? ReadVolcanoState(GameLocation location)
    {
        if (location is not VolcanoDungeon dungeon)
            return null;
        return new
        {
            level = dungeon.level.Value,
            end_x = dungeon.endPosition?.X,
            end_y = dungeon.endPosition?.Y,
            chests = dungeon.Objects.Values.OfType<Chest>().Count(c => !c.playerChest.Value && c.Items.Count > 0),
            barrels = dungeon.Objects.Values.OfType<BreakableContainer>().Count(),
            rocks = dungeon.Objects.Values.Count(o => o.IsBreakableStone()),
            monsters = dungeon.characters.OfType<StardewValley.Monsters.Monster>().Count(m => m.Health > 0),
        };
    }

    private static string[] ReadMissingShrineGems(IslandShrine? shrine)
    {
        if (shrine is null || shrine.puzzleFinished.Value)
            return [];
        var missing = new List<string>();
        foreach (var pedestal in ReadShrinePedestals(shrine))
        {
            if (pedestal.match.Value)
                continue;
            string? reqId = pedestal.requiredItem.Value?.QualifiedItemId;
            if (!string.IsNullOrWhiteSpace(reqId))
                missing.Add(reqId);
        }
        return missing.ToArray();
    }

    private static string[] ReadDonatedFossilIds(IslandFieldOffice? office)
    {
        if (office is null)
            return [];
        var donated = new List<string>();
        // 原版 FieldOfficeMenu.getDonationPieceIndexNeededForSpot 槽位映射：
        // 0=腿(823), 1=肋骨(824), 2=腿(823), 3=尾巴(822), 4=脊椎(821), 5=头骨(820),
        // 6=蛇尾(826), 7=蛇脊(826), 8=蛇头(825), 9=蝙蝠(827), 10=青蛙(828)
        string[] slotItems =
        [
            "(O)823", "(O)824", "(O)823", "(O)822", "(O)821", "(O)820",
            "(O)826", "(O)826", "(O)825", "(O)827", "(O)828",
        ];
        for (int i = 0; i < Math.Min(office.piecesDonated.Count, slotItems.Length); i++)
        {
            if (office.piecesDonated[i])
                donated.Add(slotItems[i]);
        }
        return donated.Distinct().ToArray();
    }

    private static bool HasGrownIslandCrop(IslandWest? west, string harvestIndex)
    {
        if (west is null)
            return false;
        foreach (var feature in west.terrainFeatures.Values)
        {
            if (feature is HoeDirt { crop: { } crop } && !crop.dead.Value
                && crop.currentPhase.Value >= crop.phaseDays.Count - 1
                && crop.indexOfHarvest.Value == harvestIndex)
                return true;
        }
        return false;
    }

    private static object ReadLiveEntities(GameLocation location)
    {
        var bushes = location.largeTerrainFeatures
            .OfType<Bush>()
            .Where(b => b.size.Value == Bush.walnutBush && b.tileSheetOffset.Value == 1)
            .Select(b => new { x = (int)b.Tile.X, y = (int)b.Tile.Y })
            .ToArray();

        var parrots = location is IslandLocation island
            ? island.parrotUpgradePerches
                .Where(p => p.IsAvailable())
                .Select(p => new
                {
                    perch_id = p.upgradeName.Value,
                    x = p.tilePosition.Value.X,
                    y = p.tilePosition.Value.Y,
                    cost = p.requiredNuts.Value,
                })
                .ToArray()
            : [];

        var mussels = location.Objects.Pairs
            .Where(pair => pair.Value.QualifiedItemId == "(O)25")
            .Select(pair => new { x = (int)pair.Key.X, y = (int)pair.Key.Y })
            .Take(16)
            .ToArray();

        object? sandDuggy = null;
        if (location is IslandWest westLoc && westLoc.sandDuggy.Value is { } duggy && !duggy.whacked.Value)
        {
            int holeIdx = duggy.currentHoleIndex.Value;
            if (holeIdx >= 0 && holeIdx < duggy.holeLocations.Count)
            {
                var hole = duggy.holeLocations[holeIdx];
                sandDuggy = new { x = hole.X, y = hole.Y, hole_index = holeIdx };
            }
        }

        return new
        {
            walnut_bushes = bushes,
            available_parrots = parrots,
            mussel_nodes = mussels,
            sand_duggy = sandDuggy,
        };
    }
}
