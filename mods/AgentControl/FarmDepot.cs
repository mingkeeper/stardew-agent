using System.Runtime.CompilerServices;
using Microsoft.Xna.Framework;
using StardewValley;
using StardewValley.Objects;
using SObject = StardewValley.Object;

namespace AgentControl;

/// <summary>The automatic depot never adopts a chest from the player's configurable storage workflow.</summary>
internal static class FarmDepot
{
    private const string Key = "stardewagent.AgentControl/FarmDepot";
    private static readonly ConditionalWeakTable<Item, string> StackIds = new();

    // Two wines with identical ID, quality and count can have different parents. Never persist tokens to the save.
    internal static string StackId(Item item) => StackIds.GetValue(item, _ => Guid.NewGuid().ToString("N"));

    internal sealed record Box(Point Tile, Chest Chest, string Category, string Id);

    internal static void Mark(Chest chest, Point tile, string category)
    {
        chest.playerChoiceColor.Value = FarmCatalog.Groups[category].color;
        chest.modData[Key] = $"{tile.X},{tile.Y}/{category}/{Guid.NewGuid():N}";
    }

    internal static Box? Read(Farm farm, Point tile)
    {
        if (!FarmLayout.Slots.Contains(tile) || !farm.Objects.TryGetValue(tile.ToVector2(), out var obj)
            || obj is not Chest chest || !Economy.IsChest(chest) || !chest.modData.TryGetValue(Key, out var value)
            || value.Split('/') is not [var origin, var group, var id] || origin != $"{tile.X},{tile.Y}"
            || !FarmCatalog.Groups.TryGetValue(group, out var label) || chest.playerChoiceColor.Value != label.color
            || !Guid.TryParseExact(id, "N", out _))
            return null;
        return new(tile, chest, group, id);
    }

    internal static bool Protected(Item item, string[] keep)
        => item is Tool || item.specialItem || item.IsRecipe || item.isLostItem || item is SObject { questItem.Value: true }
            || !item.canBeTrashed() || keep.Contains(item.QualifiedItemId) || keep.Contains(item.ItemId);

    internal static object[] Stacks(IList<Item> inventory, string[] keep)
        => inventory.Select((item, slot) => (object?) (item is null ? null : new
        {
            slot, stack_id = StackId(item), item_id = item.QualifiedItemId, quality = item.Quality, quantity = item.Stack,
            category = FarmCatalog.Category(item.QualifiedItemId), reserved = Protected(item, keep),
            shippable = item is SObject obj && obj.canBeShipped(),
        })).OfType<object>().ToArray();

    internal static int MergeRoom(IEnumerable<Item> items, Item exemplar)
        => items.Where(item => item is not null && item.canStackWith(exemplar))
            .Sum(item => Math.Max(0, item.maximumStackSize() - item.Stack));

    internal static IEnumerable<Box> Boxes(Farm farm)
        => FarmLayout.Slots.Select(tile => Read(farm, tile)).OfType<Box>();

    internal static IEnumerable<Point> Candidates(string category, IEnumerable<Point> siblings, IEnumerable<Point> empty)
    {
        var same = siblings.ToArray();
        int index = Array.IndexOf(FarmCatalog.Groups.Keys.ToArray(), category);
        var anchor = FarmLayout.Slots[index * 2];
        int Distance(Point tile) => Math.Abs(tile.X - anchor.X) + Math.Abs(tile.Y - anchor.Y);
        // Each category starts a pair on one aisle. Grow horizontally, never into a walkway.
        return empty.Where(tile => FarmLayout.Slots.Contains(tile)
                && (same.Length == 0 || same.Any(p => p.Y == tile.Y && Math.Abs(p.X - tile.X) == 1)))
            .OrderBy(Distance).ThenByDescending(p => p.X).ThenBy(p => p.Y);
    }

    internal static object Snapshot(Farm farm, Farmer player, string[] keep)
    {
        var boxes = Boxes(farm).ToArray();
        var empty = FarmLayout.Slots.Where(p => !farm.Objects.ContainsKey(p.ToVector2())
            && !farm.terrainFeatures.ContainsKey(p.ToVector2()) && farm.getBuildingAt(p.ToVector2()) is null
            && farm.isTilePlaceable(p.ToVector2())).ToArray();
        return new
        {
            chests = boxes.Select(box =>
            {
                var chest = box.Chest;
                bool locked = chest.GetMutex().IsLocked();
                var items = chest.GetItemsForPlayer(player.UniqueMultiplayerID);
                return new
                {
                    target = Navigation.Reference("Farm", box.Tile), category = box.Category, chest_id = box.Id, locked,
                    free = locked ? 0 : Math.Max(0, chest.GetActualCapacity() - items.Count(item => item is not null)),
                    items = locked ? null : Stacks(items, keep),
                    merge = locked ? null : player.Items.Select((item, slot) => (item, slot))
                        .Where(pair => pair.item is not null && FarmCatalog.Category(pair.item.QualifiedItemId) == box.Category)
                        .ToDictionary(pair => pair.slot.ToString(), pair => MergeRoom(items, pair.item)),
                };
            }).ToArray(),
            candidates = FarmCatalog.Groups.Keys.ToDictionary(category => category, category =>
                Candidates(category, boxes.Where(box => box.Category == category).Select(box => box.Tile), empty)
                    .Select(p => Navigation.Reference("Farm", p)).ToArray()),
        };
    }
}
