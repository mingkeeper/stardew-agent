using System.Runtime.CompilerServices;
using HarmonyLib;
using Microsoft.Xna.Framework;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Objects;
using xTile.Layers;

namespace AgentControl;

internal static partial class MineRewards
{
    internal const string CoalId = "(O)382";
    internal const int CoalQuantity = 6;
    private static string? visit;
    private static readonly Dictionary<string, Target> observedChests = new();
    private static readonly ConditionalWeakTable<Chest, ChestPickup> pickups = new();
    private static readonly ConditionalWeakTable<Item, PickupPrompt> prompts = new();

    private sealed record ChestPickup(Item Item, string Visit, long FarmerId, int Before, int Quantity = 0);
    private sealed record PickupPrompt(long FarmerId, string Visit, int Quantity, DialogueBox Dialogue);

    internal static void Install(Harmony harmony)
    {
        harmony.Patch(AccessTools.DeclaredMethod(typeof(Chest), nameof(Chest.dumpContents)),
            prefix: new HarmonyMethod(typeof(MineRewards), nameof(BeforeDump)),
            postfix: new HarmonyMethod(typeof(MineRewards), nameof(AfterDump)));
        harmony.Patch(AccessTools.DeclaredMethod(typeof(Farmer), nameof(Farmer.showReceiveNewItemMessage)),
            prefix: new HarmonyMethod(typeof(MineRewards), nameof(BeforePickupPrompt)),
            postfix: new HarmonyMethod(typeof(MineRewards), nameof(AfterPickupPrompt)));
        InstallStardropPrompt(harmony);
    }

    private static void BeforePickupPrompt(Farmer __0, Item __1, out MineShaft? __state)
        => __state = ReferenceEquals(__0, Game1.player) && ReferenceEquals(__1, __0.mostRecentlyGrabbedItem)
            && Game1.activeClickableMenu is null && !Game1.eventUp && Game1.CurrentEvent is null
            && Game1.currentLocation is MineShaft mine && MineWorld.Floor(mine) is > 0 ? mine : null;

    private static void AfterPickupPrompt(Farmer __0, Item __1, int __2, MineShaft? __state)
    {
        // This native callback creates the actual menu after the item hold-up animation.
        if (__state is not { } mine || !ReferenceEquals(mine, Game1.currentLocation)
            || Game1.activeClickableMenu is not DialogueBox dialogue)
            return;
        prompts.Remove(__1);
        prompts.Add(__1, new PickupPrompt(__0.UniqueMultiplayerID, MineWorld.Visit(mine)!, __2, dialogue));
    }

    internal static DialogueBox? RewardDialogue(Item item, Farmer player, string visitId, int quantity)
        => prompts.TryGetValue(item, out var prompt) && prompt.FarmerId == player.UniqueMultiplayerID
            && prompt.Visit == visitId && prompt.Quantity == quantity ? prompt.Dialogue : null;

    private static void BeforeDump(Chest __instance, out ChestPickup? __state)
    {
        __state = null;
        if (Game1.currentLocation is not MineShaft mine || MineWorld.Floor(mine) is not > 0
            || !mine.overlayObjects.TryGetValue(__instance.TileLocation, out var current)
            || !ReferenceEquals(__instance, current)
            || !IsOrdinaryChest(__instance) || __instance.Items is not { Count: 1 } items || items[0] is not { } item)
            return;
        var player = Game1.player;
        __state = new ChestPickup(item, MineWorld.Visit(mine)!, player.UniqueMultiplayerID, Count(player, item));
    }

    private static void AfterDump(Chest __instance, ChestPickup? __state)
    {
        if (__state is not { } check || Game1.currentLocation is not MineShaft mine
            || !Game1.player.chestConsumedMineLevels.ContainsKey(mine.mineLevel))
            return;
        pickups.Remove(__instance);
        pickups.Add(__instance, check with { Quantity = Count(Game1.player, check.Item) - check.Before });
        BindStardropSource(mine, Game1.player, check);
    }

    internal static int ChestQuantity(Chest chest, string visitId, Farmer player, Item item)
        => pickups.TryGetValue(chest, out var pickup) && pickup.Visit == visitId
            && pickup.FarmerId == player.UniqueMultiplayerID && ReferenceEquals(item, pickup.Item) ? pickup.Quantity : 0;

    internal static int Count(Farmer player, Item item)
        => player.Items.Where(entry => entry?.QualifiedItemId == item.QualifiedItemId && entry.Quality == item.Quality)
            .Sum(entry => entry.Stack);

    internal static string? SpecialKind(int floor, Item? item) => (floor, item) switch
    {
        (100, { QualifiedItemId: "(O)434" }) => "stardrop",
        (120, SpecialItem { which.Value: SpecialItem.skullKey }) => "skull_key",
        _ => null,
    };

    internal static object? SpecialSnapshot(GameLocation location, Farmer player) => MineWorld.Floor(location) switch
    {
        100 => new
        {
            kind = "stardrop", received = player.mailReceived.Contains("CF_Mines"),
            chest_consumed = player.chestConsumedMineLevels.ContainsKey(100), base_max_stamina = player.maxStamina.Value,
        },
        120 => new
        {
            kind = "skull_key", received = player.hasSkullKey,
            chest_consumed = player.chestConsumedMineLevels.ContainsKey(120),
        },
        _ => null,
    };

    internal sealed record Target(string Id, Point Tile, Chest? Chest)
    {
        internal string Kind => Chest is null ? "coal_bag" : "chest";

        internal string? State(MineShaft mine, Farmer player)
        {
            if (Chest is null)
                return CoalState(mine, Tile);
            if (player.chestConsumedMineLevels.ContainsKey(mine.mineLevel))
                return "consumed";
            return mine.overlayObjects.TryGetValue(Tile.ToVector2(), out var current)
                && ReferenceEquals(Chest, current) && Chest.Items.Count == 1 ? "available" : null;
        }

        internal Item? Item() => Chest is null ? ItemRegistry.Create(CoalId, CoalQuantity)
            : Chest.Items is { Count: 1 } items ? items[0] : null;

        internal object Snapshot(MineShaft mine, Farmer player, string state) => new
        {
            id = Id, kind = Kind, state, target = Navigation.Reference(mine.NameOrUniqueName, Tile),
            approach = state == "available" ? Control.MineRewardApproach(mine, player, Tile) : null,
            native_reward = Chest?.Items is { Count: 1 } items ? SpecialKind(mine.mineLevel, items[0]) : null,
        };
    }

    internal static object[] Observe(GameLocation location, Farmer player, string visitId)
    {
        if (location is not MineShaft mine || MineWorld.Floor(mine) is not > 0)
            return [];
        return Targets(mine, visitId).Select(target => (Target: target, State: target.State(mine, player)))
            .Where(entry => entry.State is not null)
            .Select(entry => entry.Target.Snapshot(mine, player, entry.State!)).ToArray();
    }

    internal static Target? Find(MineShaft mine, string visitId, string id, Point tile)
    {
        // The coal target IDs are tied to tiles within the current visit.
        if (id == CoalTargetId(tile))
            return CoalState(mine, tile) is not null ? new Target(id, tile, null) : null;
        RefreshChests(mine, visitId);
        return observedChests.GetValueOrDefault(id) is { } chest && chest.Tile == tile ? chest : null;
    }

    internal static IEnumerable<Target> Targets(MineShaft mine, string visitId)
    {
        RefreshChests(mine, visitId);
        foreach (var chest in observedChests.Values)
            yield return chest;
        if (mine.Map.GetLayer("Buildings") is not { } buildings || mine.Map.GetLayer("Front") is not { } front)
            yield break;
        for (int y = 1; y < buildings.LayerHeight; y++)
            for (int x = 0; x < buildings.LayerWidth; x++)
            {
                var tile = new Point(x, y);
                if (CoalState(buildings, front, tile) is not null)
                    yield return new Target(CoalTargetId(tile), tile, null);
            }
    }

    private static void RefreshChests(MineShaft mine, string visitId)
    {
        if (visit != visitId)
        {
            visit = visitId;
            observedChests.Clear();
        }
        // Normal floor rewards are non-player chests in MineShaft.addLevelChests' overlay.
        if (mine.overlayObjects is not { } overlay)
            return;
        foreach (var pair in overlay)
            if (pair.Value is Chest chest && IsOrdinaryChest(chest))
            {
                string id = $"chest:{MineWorld.Id(chest)}";
                observedChests.TryAdd(id, new Target(id, pair.Key.ToPoint(), chest));
            }
    }

    private static bool IsOrdinaryChest(Chest chest)
        => chest.GetType() == typeof(Chest) && !chest.playerChest.Value && !chest.giftbox.Value
            && !chest.synchronized.Value && !chest.dropContents.Value && chest.GlobalInventoryId is null
            && chest.SpecialChestType == Chest.SpecialChestTypes.None;

    private static string CoalTargetId(Point tile) => $"coal_bag:{tile.X}:{tile.Y}";

    private static string? CoalState(MineShaft mine, Point tile)
        => mine.Map.GetLayer("Buildings") is { } buildings && mine.Map.GetLayer("Front") is { } front
            ? CoalState(buildings, front, tile) : null;

    internal static string? CoalState(Layer buildings, Layer front, Point tile)
    {
        int x = tile.X, y = tile.Y;
        if (x < 0 || y < 1 || x >= buildings.LayerWidth || y >= buildings.LayerHeight
            || x >= front.LayerWidth || y - 1 >= front.LayerHeight
            || buildings.Tiles[x, y] is not { TileSheet.Id: "mine" } lower
            || front.Tiles[x, y - 1] is not { TileSheet.Id: "mine" } upper)
            return null;
        return (lower.TileIndex, upper.TileIndex) switch
        {
            (194, 178) => "available",
            (195, 179) => "consumed",
            _ => null,
        };
    }

    internal static int ProvedPickup(int expected, int gain, int attributed)
        => gain > 0 && gain <= expected && gain == attributed ? gain : 0;
}
