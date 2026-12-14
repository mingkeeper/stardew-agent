using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Buildings;
using StardewValley.Characters;
using StardewValley.Objects;
using StardewValley.TerrainFeatures;
using StardewValley.Tools;
using SObject = StardewValley.Object;

namespace AgentControl;

/// <summary>One game-thread observation. Inspect interiors only after travelling into them.</summary>
internal static class FarmOperations
{
    internal const string Command = "farm_work";
    internal static readonly string[] Tasks =
    [
        "depot_expand", "depot_deposit", "depot_withdraw",
        "farm_clear", "farm_till", "farm_fertilize", "farm_plant", "farm_water", "farm_harvest", "farm_fill",
        "animal_pet", "animal_collect", "animal_feed", "animal_door", "hay_take", "ground_collect",
        "slime_water", "slime_collect", "pond_collect", "output_collect", "mill_load",
        "machine_load", "machine_collect", "farm_ship",
        "shrine_note", "obelisk_use", "horse_mount", "horse_dismount",
    ];

    internal static string? Block(Farm farm)
    {
        if (Context.IsSplitScreen || !FarmLayout.Calibrated(farm, Game1.whichFarm))
            return "layout_mismatch";
        if (Game1.IsClient && (Game1.serverHost?.Value is not { } host
            || !Game1.otherFarmers.ContainsKey(host.UniqueMultiplayerID)
            || Game1.client is not { readyToPlay: true, timedOut: false } || Game1.Multiplayer.isDisconnecting(host)))
            return "farm_host_unavailable";
        return null;
    }

    internal static object Sample(GameLocation location, Farmer player, string section, string session, int epoch, int seq)
    {
        var farm = Game1.getFarm();
        if (Block(farm) is { } block)
            return new SampleFailure(block, "标准农场地图或联机状态不满足图纸作业条件");
        object data = section == "layout" ? new
        {
            zones = FarmLayout.Zones, greenhouse = FarmLayout.Glass,
            depot_slots = FarmLayout.Slots.Select(p => Navigation.Reference("Farm", p)).ToArray(),
            categories = FarmCatalog.Groups.ToDictionary(pair => pair.Key, pair => pair.Value.name),
            buildings = Buildings(farm), shrine = Navigation.Reference("Farm", farm.GetGrandpaShrinePosition()),
            shrine_note_seen = farm.hasSeenGrandpaNote,
            horses = farm.characters.OfType<Horse>().Where(h => OwnedHorse(farm, h, player))
                .Select(h => new { horse_id = h.HorseId.ToString("N"), target = Navigation.Reference("Farm", h.TilePoint),
                    mounted = ReferenceEquals(player.mount, h) }).ToArray(),
            water = (from y in Enumerable.Range(0, 65) from x in Enumerable.Range(0, 80)
                     where FarmLayout.Water(farm, new Point(x, y)) select new { x, y }).ToArray(),
            exits = Navigation.Exits(farm).Select(exit => exit.Snapshot()).ToArray(),
        } : Current(location, farm, player);
        return new
        {
            schema = Protocol.SchemaVersion, ok = true, section, session_id = session, seq, control_epoch = epoch,
            day = Game1.Date.TotalDays, map_id = location.NameOrUniqueName, data,
        };
    }

    internal static string? Interior(GameLocation location)
    {
        var building = Game1.getFarm().buildings.FirstOrDefault(b => !b.isUnderConstruction()
            && ReferenceEquals(b.GetIndoors(), location));
        return building is null ? null : FarmLayout.BuildingZone(building)?.kind;
    }

    internal static bool CanGraze(Farm farm)
        => !farm.IsRainingHere() && !farm.IsWinterHere() && Game1.timeOfDay < 1700;

    internal static bool OwnedHorse(Farm farm, Horse horse, Farmer player)
        => horse.ownerId.Value == player.UniqueMultiplayerID && !string.IsNullOrEmpty(horse.Name)
            && farm.buildings.OfType<Stable>().Any(s => s.HorseId == horse.HorseId && !s.isUnderConstruction()
                && FarmLayout.BuildingZone(s) is not null);

    internal static string? ObeliskDestination(Building b)
        => FarmLayout.BuildingZone(b)?.kind == "obelisk" && b.GetData()?.DefaultAction?.Split(' ')
            is ["ObeliskWarp", var destination, _, _, _] ? destination : null;

    internal static bool Beds(GameLocation location, Point tile)
        => location is Farm ? FarmLayout.Fields.Any(zone => zone.Contains(tile))
            : location.NameOrUniqueName == "Greenhouse" && location.IsGreenhouse && Game1.getFarm().greenhouseUnlocked.Value
                && FarmLayout.Glass.Contains(tile);

    internal static bool GroundProduct(GameLocation location, SObject obj)
        => obj.IsSpawnedObject && (location is Farm && obj.QualifiedItemId == "(O)430"
            || location is AnimalHouse && Interior(location) is "barn" or "coop"
                && (obj.Category is -5 or -18 || obj.QualifiedItemId == "(O)107"));

    internal static bool Machine(GameLocation location, Point tile, SObject obj)
    {
        string? area = location is Farm farm ? FarmLayout.Region(farm, tile) : Interior(location);
        string id = obj.QualifiedItemId;
        bool expected = area switch
        {
            "honey" => id == "(BC)10",
            "energy" => id is "(BC)9" or "(BC)231",
            "forest_products" => id is "(BC)MushroomLog" or "(BC)105" or "(BC)264" or "(BC)128",
            "brewery" => id == "(BC)12",
            "animal_products" or "barn" or "coop" => id is "(BC)16" or "(BC)17" or "(BC)19" or "(BC)24",
            "gems" => id == "(BC)21",
            "preserves" => id is "(BC)15" or "(BC)Dehydrator",
            "slime" => id == "(BC)158",
            "east_processing" or "west_processing" => id is "(BC)12" or "(BC)15" or "(BC)16" or "(BC)17" or "(BC)19"
                or "(BC)20" or "(BC)21" or "(BC)24" or "(BC)25" or "(BC)158" or "(BC)Dehydrator",
            _ => false,
        };
        return expected && obj.GetMachineData() is not null;
    }

    private static object Current(GameLocation location, Farm farm, Farmer player)
    {
        string[] keep = Storage.Keep(player);
        var water = player.Items.OfType<WateringCan>().FirstOrDefault();
        bool outside = location is Farm;
        var interior = outside ? null : Interior(location);
        var map = location.NameOrUniqueName;
        object Target(Point tile) => Navigation.Reference(map, tile);
        var objects = location.Objects.Pairs.ToArray();
        return new
        {
            position = Target(player.TilePoint), time = Game1.timeOfDay, season = Game1.currentSeason,
            day_of_month = Game1.dayOfMonth, rain = location.IsOutdoors && location.IsRainingHere(),
            can_graze = CanGraze(farm), energy = player.Stamina, multiplayer = Context.IsMultiplayer,
            busy = Game1.activeClickableMenu is not null || Game1.eventUp || player.isRidingHorse(),
            capacity = player.maxItems.Value, inventory = FarmDepot.Stacks(player.Items, keep), keep,
            water = water?.WaterLeft, water_max = water?.waterCanMax, hay = farm.piecesOfHay.Value,
            chest_recipe = player.craftingRecipes.ContainsKey("Chest"),
            buildings = Buildings(farm), interior, depot = outside ? FarmDepot.Snapshot(farm, player, keep) : null,
            fields = FieldRows(location, objects.Where(pair => pair.Value.IsSprinkler()).Select(pair => pair.Value)),
            refill = RefillTargets(location).ToArray(),
            machines = objects.Where(pair => Machine(location, pair.Key.ToPoint(), pair.Value))
                .Select(pair => new
                {
                    target = Target(pair.Key.ToPoint()), machine_id = pair.Value.QualifiedItemId,
                    state = Homestead.MachineState(pair.Value), minutes = pair.Value.MinutesUntilReady,
                    output_id = pair.Value.readyForHarvest.Value ? pair.Value.heldObject.Value?.QualifiedItemId : null,
                }).ToArray(),
            animals = location.Animals.Values.Where(animal => animal.home is { } home
                    && FarmLayout.BuildingZone(home)?.kind is "barn" or "coop")
                .Select(animal => new
                {
                    animal_id = animal.myID.Value.ToString(), target = Target(animal.TilePoint), petted = animal.wasPet.Value,
                    fed = animal.fullness.Value >= 200, produce = animal.currentProduce.Value,
                    harvest_type = animal.GetHarvestType()?.ToString(),
                }).ToArray(),
            residents = location is AnimalHouse house ? house.animalsThatLiveHere.Count : 0,
            troughs = FarmDetails.Troughs(location),
            hopper = objects.Where(pair => pair.Value.QualifiedItemId == "(BC)99")
                .Select(pair => Target(pair.Key.ToPoint())).FirstOrDefault(),
            ground = objects.Where(pair => GroundProduct(location, pair.Value))
                .Select(pair => new { target = Target(pair.Key.ToPoint()), item_id = pair.Value.QualifiedItemId,
                    quality = pair.Value.Quality }).ToArray(),
            slime_water = location is SlimeHutch hutch ? Enumerable.Range(0, 4).Where(i => !hutch.waterSpots[i])
                .Select(i => Target(new Point(16, i + 6))).ToArray() : [],
            slime_balls = objects.Where(pair => location is SlimeHutch && pair.Value.QualifiedItemId == "(BC)56")
                .Select(pair => Target(pair.Key.ToPoint())).ToArray(),
            outputs = Outputs(location, keep).ToArray(),
            shipped = outside ? farm.getShippingBin(player).Where(item => item is not null)
                .GroupBy(item => (item.QualifiedItemId, item.Quality))
                .Select(g => new { item_id = g.Key.QualifiedItemId, quality = g.Key.Quality, quantity = g.Sum(i => i.Stack) }).ToArray() : [],
        };
    }

    private static object[] Buildings(Farm farm) => farm.buildings.Select(b =>
    {
        string? kind = FarmLayout.BuildingZone(b)?.kind;
        var origin = new Point(b.tileX.Value, b.tileY.Value);
        var inside = b.GetIndoors();
        var warp = inside?.warps.FirstOrDefault();
        var pond = b as FishPond;
        return (object)new
        {
            building_id = b.id.Value.ToString("N"), type = b.buildingType.Value, kind,
            target = Navigation.Reference("Farm", origin), width = b.tilesWide.Value, height = b.tilesHigh.Value,
            ready = !b.isUnderConstruction() && (b.buildingType.Value != "Greenhouse" || farm.greenhouseUnlocked.Value),
            entry = inside is null || warp is null ? null : Navigation.Reference(inside.NameOrUniqueName, new Point(warp.X, warp.Y - 1)),
            door = b.humanDoor.X < 0 ? null : Navigation.Reference("Farm", b.getPointForHumanDoor()),
            animal_door = kind is "barn" or "coop" ? Navigation.Reference("Farm", origin + b.animalDoor.Value) : null,
            door_open = b.animalDoorOpen.Value,
            output_id = pond?.output.Value?.QualifiedItemId, quality = pond?.output.Value?.Quality,
            population = pond?.currentOccupants.Value,
            mill_input = kind == "mill" ? Navigation.Reference("Farm", origin + new Point(1, 1)) : null,
            obelisk = kind == "obelisk" ? Navigation.Reference("Farm", origin + new Point(1, 1)) : null,
            destination = ObeliskDestination(b),
        };
    }).ToArray();

    private static object[] FieldRows(GameLocation location, IEnumerable<SObject> sprinklers)
    {
        var map = location.NameOrUniqueName;
        if (location is not Farm && (map != "Greenhouse" || !location.IsGreenhouse))
            return [];
        var covered = Game1.player.team.SpecialOrderRuleActive("NO_SPRINKLER") ? new HashSet<Vector2>()
            : sprinklers.SelectMany(obj => obj.GetSprinklerTiles()).ToHashSet();
        var fields = location is Farm ? FarmLayout.Fields : new[] { FarmLayout.Glass };
        return fields.SelectMany(z => z.Tiles().Select(p =>
        {
            Vector2 tile = p.ToVector2();
            location.Objects.TryGetValue(tile, out var obj);
            location.terrainFeatures.TryGetValue(tile, out var terrain);
            var dirt = terrain as HoeDirt;
            var clump = location.resourceClumps.FirstOrDefault(c => c.occupiesTile(p.X, p.Y));
            bool blocked = location.getBuildingAt(tile) is not null || location.largeTerrainFeatures.Any(f => f.Tile == tile)
                || location.doesTileHaveProperty(p.X, p.Y, "Diggable", "Back", false) is null;
            string? obstacle = Homestead.ClearKind(obj, terrain, clump);
            bool protectedTree = terrain is Tree tree && (tree.tapped.Value || obj is not null);
            return (object)new
            {
                target = Navigation.Reference(map, p), plot = $"{z.x},{z.y}", tilled = dirt is not null,
                blocked = blocked || protectedTree || obstacle is null && (obj is not null || terrain is not null and not HoeDirt),
                obstacle, crop = dirt?.crop is not null, dead = dirt?.crop?.dead.Value == true,
                mature = dirt?.crop is { dead.Value: false } && dirt.readyForHarvest(),
                seed_id = dirt?.crop?.netSeedIndex.Value, wet = dirt?.isWatered() == true, sprinkler = covered.Contains(tile),
                needs_water = dirt?.crop is { dead.Value: false } crop && crop.GetData()?.NeedsWatering != false && !dirt.isWatered(),
                fertilizer = dirt?.fertilizer.Value,
            };
        })).ToArray();
    }

    internal static IEnumerable<object> RefillTargets(GameLocation location)
    {
        if (location is not Farm && location.NameOrUniqueName != "Greenhouse")
            yield break;
        var back = location.Map.GetLayer("Back");
        for (int y = 1; y < back.LayerHeight - 1; y++)
        for (int x = 1; x < back.LayerWidth - 1; x++)
        {
            var p = new Point(x, y);
            if (location is Farm && !(x is >= 70 and <= 75 && y is >= 28 and <= 33 || x is >= 33 and <= 46 && y is >= 49 and <= 58))
                continue;
            if (location.CanRefillWateringCanOnTile(x, y)
                && Navigation.Directions.Any(d => !location.CanRefillWateringCanOnTile(x + d.X, y + d.Y)))
                yield return Navigation.Reference(location.NameOrUniqueName, p);
        }
    }

    internal static IEnumerable<(Point Tile, Chest Chest, string Id)> OutputChests(GameLocation location)
    {
        if (location is Farm farm)
            foreach (var b in farm.buildings.Where(b => !b.isUnderConstruction()))
            {
                string? kind = FarmLayout.BuildingZone(b)?.kind;
                if (kind is "mill" or "junimo" && b.GetBuildingChest("Output") is { } output)
                    yield return (new Point(b.tileX.Value + (kind == "mill" ? 3 : 1), b.tileY.Value + 1),
                        output, b.id.Value.ToString("N"));
            }
        if (location is AnimalHouse && Interior(location) is "barn" or "coop")
            foreach (var pair in location.Objects.Pairs)
                if (pair.Value is { QualifiedItemId: "(BC)165", heldObject.Value: Chest output })
                    yield return (pair.Key.ToPoint(), output, "grabber");
    }

    private static IEnumerable<object> Outputs(GameLocation location, string[] keep)
    {
        foreach (var (tile, chest, id) in OutputChests(location))
        {
            bool locked = chest.GetMutex().IsLocked();
            yield return new { target = Navigation.Reference(location.NameOrUniqueName, tile), building_id = id,
                locked, items = locked ? null : FarmDepot.Stacks(chest.Items, keep) };
        }
    }
}
