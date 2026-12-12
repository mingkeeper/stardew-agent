using System.Runtime.CompilerServices;
using HarmonyLib;
using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Monsters;
using SObject = StardewValley.Object;

namespace AgentControl;

internal static class MineWorld
{
    internal static readonly string[] Commands = ["mine_node", "mine_pickup", "mine_engage", "mine_transition"];
    private static GameLocation? lastLocation;
    private static int? lastFloor;
    private static string? visit;
    private static ConditionalWeakTable<object, TargetIdentity> targets = new();
    private static ConditionalWeakTable<Debris, Pickup> pickups = new();

    private sealed class TargetIdentity
    {
        internal string Id { get; } = Guid.NewGuid().ToString("N");
    }

    internal sealed record Transition(string Id, string Kind, Point Tile, int? Destination);

    internal sealed record Pickup(string ItemId, int Quality, int Quantity);
    private sealed record PickupCheck(string ItemId, int Quality, int Expected, int Before);

    private sealed record CollectionCheck(PickupCheck? Mine, WoodProvenance.Pickup? Wood, int WoodBefore);

    internal static void Install(string modId)
    {
        new Harmony(modId).Patch(AccessTools.DeclaredMethod(typeof(Debris), nameof(Debris.collect)),
            prefix: new HarmonyMethod(typeof(MineWorld), nameof(BeforePickup)),
            postfix: new HarmonyMethod(typeof(MineWorld), nameof(AfterPickup)));
    }

    private static int Count(Farmer farmer, string id, int quality)
        => farmer.Items.Where(item => item?.QualifiedItemId == id && item.Quality == quality).Sum(item => item.Stack);

    private static void BeforePickup(Debris __instance, Farmer __0, Chunk? __1, out CollectionCheck? __state)
    {
        __state = null;
        if (__0 != Game1.player || __0.currentLocation is not { } location)
            return;

        var mine = Floor(location) is > 0 && __instance.Chunks.Count == 1
            && BackpackPickup.Identify(__instance) is { } item
            ? new PickupCheck(item.QualifiedItemId, item.Quality, item.Stack, Count(__0, item.QualifiedItemId, item.Quality))
            : null;
        var wood = Context.IsMultiplayer ? null : WoodProvenance.InspectPickup(location, __instance, __1);
        if (mine is not null || wood is not null)
            __state = new CollectionCheck(mine, wood, wood is null ? 0 : Count(__0, WoodProvenance.WoodId, wood.Quality));
    }

    private static void AfterPickup(Debris __instance, Farmer __0, bool __result, CollectionCheck? __state)
    {
        if (__result && __state?.Wood is { } wood)
            WoodProvenance.RecordPickup(wood, __0.Name, __result,
                Count(__0, WoodProvenance.WoodId, wood.Quality) - __state.WoodBefore);

        if (__result && __state?.Mine is { } check && Count(__0, check.ItemId, check.Quality) - check.Before == check.Expected)
        {
            pickups.Remove(__instance);
            pickups.Add(__instance, new Pickup(check.ItemId, check.Quality, check.Expected));
        }
    }

    internal static Pickup? Collected(Debris drop) => pickups.TryGetValue(drop, out var pickup) ? pickup : null;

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

    internal static object? Snapshot(GameLocation location, Farmer player)
    {
        if (Game1.isWarping || player.TilePoint.X < 0 || player.TilePoint.Y < 0 || Visit(location) is not { } visitId)
            return null;
        int floor = Floor(location)!.Value;
        return new
        {
            floor, visit_id = visitId,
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
