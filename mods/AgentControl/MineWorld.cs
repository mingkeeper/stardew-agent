using System.Runtime.CompilerServices;
using HarmonyLib;
using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Monsters;
using StardewValley.Objects;
using StardewValley.Tools;
using SObject = StardewValley.Object;

namespace AgentControl;

internal static class MineWorld
{
    internal static readonly string[] Commands = ["mine_node", "mine_pickup", "mine_engage", "mine_transition", "mine_scythe", "mine_reward"];
    private static GameLocation? lastLocation;
    private static int? lastFloor;
    private static string? visit;
    private static ConditionalWeakTable<object, TargetIdentity> targets = new();
    private static ConditionalWeakTable<Debris, PickupBatch> pickups = new();

    private sealed class TargetIdentity
    {
        internal string Id { get; } = Guid.NewGuid().ToString("N");
    }

    internal sealed record Transition(string Id, string Kind, Point Tile, int? Destination);

    internal sealed record Pickup(string ItemId, int Quality, int Quantity);
    private sealed record PickupSource(string Visit, long FarmerId, Guid DropId, string ItemId, int Quality);
    private sealed record PickupCheck(PickupSource Source, GameLocation Location, Chunk Chunk, int Expected, int Before);
    private sealed class PickupBatch(PickupSource source)
    {
        internal PickupSource Source { get; } = source;
        internal HashSet<Chunk> Chunks { get; } = new(ReferenceEqualityComparer.Instance);
        internal int Quantity { get; set; }
    }

    private sealed record CollectionCheck(PickupCheck? Mine, WoodProvenance.Pickup? Wood, int WoodBefore);

    internal static void Install(string modId)
    {
        var harmony = new Harmony(modId);
        harmony.Patch(AccessTools.DeclaredMethod(typeof(Debris), nameof(Debris.collect)),
            prefix: new HarmonyMethod(typeof(MineWorld), nameof(BeforePickup)),
            postfix: new HarmonyMethod(typeof(MineWorld), nameof(AfterPickup)));
        MineRewards.Install(harmony);
    }

    private static int Count(Farmer farmer, string id, int quality)
        => farmer.Items.Where(item => item?.QualifiedItemId == id && item.Quality == quality).Sum(item => item.Stack);

    internal static Item? PickupItem(Debris drop)
        => !drop.isSinking.Value && (drop.Chunks.Count == 1
            || drop.Chunks.Count > 1 && drop.debrisType.Value == Debris.DebrisType.RESOURCE && drop.item is null)
            ? BackpackPickup.Identify(drop) : null;

    private static void BeforePickup(Debris __instance, Farmer __0, Chunk? __1, out CollectionCheck? __state)
    {
        __state = null;
        if (__0 != Game1.player || __0.currentLocation is not { } location)
            return;

        PickupCheck? mine = null;
        if (Floor(location) is > 0 && PickupItem(__instance) is { } item
            && location.debris.GuidOf(__instance) is var id && id != Guid.Empty
            && (__1 ?? (__instance.Chunks.Count == 1 ? __instance.Chunks[0] : null)) is { } chunk
            && __instance.Chunks.Contains(chunk))
        {
            var source = new PickupSource(Visit(location)!, __0.UniqueMultiplayerID, id, item.QualifiedItemId, item.Quality);
            mine = new PickupCheck(source, location, chunk, item.Stack, Count(__0, item.QualifiedItemId, item.Quality));
        }
        var wood = Context.IsMultiplayer ? null : WoodProvenance.InspectPickup(location, __instance, __1);
        if (mine is not null || wood is not null)
            __state = new CollectionCheck(mine, wood, wood is null ? 0 : Count(__0, WoodProvenance.WoodId, wood.Quality));
    }

    private static void AfterPickup(Debris __instance, Farmer __0, bool __result, CollectionCheck? __state)
    {
        if (__result && __state?.Wood is { } wood)
            WoodProvenance.RecordPickup(wood, __0.Name, __result,
                Count(__0, WoodProvenance.WoodId, wood.Quality) - __state.WoodBefore);

        if (__result && __state?.Mine is { } check && ReferenceEquals(__0.currentLocation, check.Location)
            && check.Source.Visit == Visit(check.Location) && check.Source.FarmerId == __0.UniqueMultiplayerID
            && check.Location.debris.GuidOf(__instance) == check.Source.DropId
            && check.Expected > 0 && Count(__0, check.Source.ItemId, check.Source.Quality) - check.Before == check.Expected)
        {
            if (!pickups.TryGetValue(__instance, out var batch) || batch.Source != check.Source)
            {
                pickups.Remove(__instance);
                pickups.Add(__instance, batch = new PickupBatch(check.Source));
            }
            if (batch.Chunks.Add(check.Chunk))
                batch.Quantity += check.Expected;
        }
    }

    internal static Pickup? Collected(Debris drop, Guid id, string visitId, long farmerId)
        => pickups.TryGetValue(drop, out var batch) && batch.Source.DropId == id
            && batch.Source.Visit == visitId && batch.Source.FarmerId == farmerId
            ? new Pickup(batch.Source.ItemId, batch.Source.Quality, batch.Quantity) : null;

    internal static int? Floor(GameLocation location) => location switch
    {
        MineShaft mine when mine.mineLevel is >= 1 and <= 120 => mine.mineLevel,
        _ when location.NameOrUniqueName == "Mine" => 0,
        _ => null,
    };

    internal static void Reset()
    {
        lastLocation = null;
        lastFloor = null;
        visit = null;
        targets = new();
        pickups = new();
    }

    internal static string? Visit(GameLocation location)
    {
        int? floor = Floor(location);
        if (!ReferenceEquals(lastLocation, location) || floor != lastFloor)
        {
            lastLocation = location;
            lastFloor = floor;
            visit = floor.HasValue ? Guid.NewGuid().ToString("N") : null;
            targets = new();
        }
        return visit;
    }

    internal static string Id(object entity) => targets.GetValue(entity, static _ => new TargetIdentity()).Id;

    internal static (int Slot, Pickaxe Tool)? FirstPickaxe(Farmer player)
    {
        for (int slot = 0; slot < player.Items.Count; slot++)
            if (player.Items[slot] is Pickaxe pickaxe)
                return (slot, pickaxe);
        return null;
    }

    private static object? PickaxeEvidence(Farmer player)
    {
        if (FirstPickaxe(player) is not { } selected)
            return null;
        var (slot, pickaxe) = selected;
        // Only the vanilla implementation has this damage formula and uncharged stamina cost.
        bool vanilla = pickaxe.GetType() == typeof(Pickaxe) && pickaxe.UpgradeLevel is >= 0 and <= 4;
        long damage = Math.Max(1L, (long)pickaxe.UpgradeLevel + 1) + (long)pickaxe.additionalPower.Value;
        return new
        {
            slot, item_id = pickaxe.QualifiedItemId, upgrade_level = pickaxe.UpgradeLevel,
            hit_damage = vanilla && damage is > 0 and <= int.MaxValue ? (int?)damage : null,
            stamina_per_hit_upper_bound = vanilla ? (pickaxe.isEfficient.Value ? 0 : 2) : (int?)null,
        };
    }

    internal static bool IsNativeScythe(MeleeWeapon weapon)
        => weapon.GetType() == typeof(MeleeWeapon) && MeleeWeapon.IsScythe(weapon.QualifiedItemId);

    private static object? ScytheEvidence(Farmer player)
    {
        // Only one slot is advertised so callers can bind a swing to that exact item and cost.
        int slot = Enumerable.Range(0, player.Items.Count).FirstOrDefault(
            i => player.Items[i] is MeleeWeapon weapon && IsNativeScythe(weapon), -1);
        if (slot < 0 || player.Items[slot] is not MeleeWeapon scythe)
            return null;
        string item_id = scythe.QualifiedItemId;
        return new { slot, item_id, hit_damage = item_id == "(W)47" ? 1 : 2, stamina_per_hit_upper_bound = 0 };
    }

    private static bool IsMineWeed(SObject item)
        // MineShaft.tryToAddAreaUniques and populateLevel generate these variants.
        => (item.GetType() == typeof(SObject) || item.GetType() == typeof(ColoredObject))
            && (item.QualifiedItemId is "(O)313" or "(O)314" or "(O)315" or "(O)316" or "(O)317" or "(O)318"
                or "(O)319" or "(O)320" or "(O)321" or "(O)674" or "(O)675" or "(O)676" or "(O)882" or "(O)883" or "(O)884")
            && item.IsWeeds() && !item.isTemporarilyInvisible;

    internal static SObject? Weed(GameLocation location, Point target)
        => Floor(location) is > 0 && location.Objects.TryGetValue(target.ToVector2(), out var item)
            && IsMineWeed(item) ? item : null;

    internal static IEnumerable<Transition> Transitions(GameLocation location)
    {
        if (Floor(location) is not { } floor || location.Map.GetLayer("Buildings") is not { } buildings)
            yield break;
        for (int x = 0; x < buildings.LayerWidth; x++)
            for (int y = 0; y < buildings.LayerHeight; y++)
            {
                if (buildings.Tiles[x, y] is not { } tile)
                    continue;
                var point = new Point(x, y);
                var action = location.doesTileHaveProperty(x, y, "Action", "Buildings")?.Split(' ', 2)[0];
                bool mineTile = tile.TileSheet.Id == "mine";
                if (action == "MineElevator" || floor > 0 && mineTile && tile.TileIndex == 112)
                    yield return new Transition($"elevator:{Id(tile)}", "elevator", point, null);
                else if (floor == 0 && action is "Mine" or "NextMineLevel" || floor == 0 && mineTile && tile.TileIndex == 173)
                    yield return new Transition($"entrance:{Id(tile)}", "entrance", point, 1);
                else if (floor is > 0 and < 120 && mineTile && tile.TileIndex == 173)
                    yield return new Transition($"ladder_down:{Id(tile)}", "ladder_down", point, floor + 1);
                else if (floor > 0 && mineTile && tile.TileIndex == 115)
                    yield return new Transition($"exit:{Id(tile)}", "exit", point, 0);
            }
    }

    internal static bool SameDownLadder(GameLocation location, Transition transition)
    {
        var tile = transition.Tile;
        return Floor(location) is int floor and > 0 and < 120 && transition.Destination == floor + 1
            && location.Map.GetLayer("Buildings") is { } buildings
            && tile.X >= 0 && tile.Y >= 0 && tile.X < buildings.LayerWidth && tile.Y < buildings.LayerHeight
            && buildings.Tiles[tile.X, tile.Y] is { TileSheet.Id: "mine", TileIndex: 173 } native
            && transition.Id == $"ladder_down:{Id(native)}";
    }

    internal static object? Snapshot(GameLocation location, Farmer player, object[]? isolatedNodeRoutes = null,
        object[]? engagementNodeRoutes = null, object[]? ladderRoutes = null, object[]? targetRoutes = null)
    {
        if (Game1.isWarping || player.TilePoint.X < 0 || player.TilePoint.Y < 0 || Visit(location) is not { } visitId)
            return null;
        int floor = Floor(location)!.Value;
        return new
        {
            floor, visit_id = visitId,
            special_reward = MineRewards.SpecialSnapshot(location, player),
            isolated_node_routes = isolatedNodeRoutes ?? [],
            engagement_node_routes = engagementNodeRoutes ?? [],
            ladder_routes = ladderRoutes ?? [],
            target_routes = targetRoutes ?? [],
            rewards = MineRewards.Observe(location, player, visitId),
            pickaxe = floor > 0 ? PickaxeEvidence(player) : null,
            scythe = floor > 0 ? ScytheEvidence(player) : null,
            elevator_floors = Enumerable.Range(0, Math.Min(120, MineShaft.lowestLevelReached) / 5 + 1).Select(index => index * 5).ToArray(),
            transitions = Transitions(location).Select(entry => new
            {
                id = entry.Id, kind = entry.Kind, destination_level = entry.Destination,
                target = Navigation.Reference(location.NameOrUniqueName, entry.Tile),
                approach = Navigation.Approach(location, entry.Tile),
            }).ToArray(),
            nodes = floor == 0 ? [] : location.Objects.Pairs.Where(pair => pair.Value.IsBreakableStone()).Select(pair => new
            {
                id = Id(pair.Value), item_id = pair.Value.QualifiedItemId, name = pair.Value.DisplayName,
                target = Navigation.Reference(location.NameOrUniqueName, pair.Key.ToPoint()),
                remaining_durability = Math.Max(0, pair.Value.MinutesUntilReady),
            }).ToArray(),
            weeds = floor == 0 ? [] : location.Objects.Pairs.Where(pair => IsMineWeed(pair.Value)).Select(pair => new
            {
                id = Id(pair.Value), item_id = pair.Value.QualifiedItemId,
                target = Navigation.Reference(location.NameOrUniqueName, pair.Key.ToPoint()),
                remaining_durability = Math.Max(0, pair.Value.MinutesUntilReady),
            }).ToArray(),
            monsters = location.characters.OfType<Monster>().Where(monster => monster.Health > 0).Select(monster => new
            {
                id = Id(monster), name = monster.Name, health = monster.Health, max_health = monster.MaxHealth,
                target = Navigation.Reference(location.NameOrUniqueName, monster.TilePoint),
            }).ToArray(),
        };
    }

    internal static SObject? Node(GameLocation location, Point target)
        => location.Objects.TryGetValue(target.ToVector2(), out var item) && item.IsBreakableStone() ? item : null;
}
