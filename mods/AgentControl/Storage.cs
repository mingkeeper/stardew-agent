using Microsoft.Xna.Framework;
using Microsoft.Xna.Framework.Graphics;
using Newtonsoft.Json;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Objects;

namespace AgentControl;

internal static class Storage
{
    private const string AreaKey = "mingkeeper.AgentControl/StorageArea";
    private const string KeepKey = "mingkeeper.AgentControl/BackpackKeep";
    private const string CategoryKey = "mingkeeper.AgentControl/StorageCategory";
    private const string IconKey = "mingkeeper.AgentControl/StorageIcon";
    private static readonly Dictionary<string, string> Icons = new()
    {
        ["fish"] = "(O)145", ["ore"] = "(O)378", ["materials"] = "(O)388", ["seeds"] = "(O)472",
        ["bait"] = "(O)685", ["food"] = "(O)194", ["crops"] = "(O)24", ["forage"] = "(O)16",
        ["artisan"] = "(O)344", ["animal"] = "(O)176",
    };
    private static readonly Dictionary<string, Item> RenderItems = new();

    internal readonly record struct Area(string map_id, int x1, int y1, int x2, int y2)
    {
        internal bool Contains(GameLocation location, Point tile) => location.NameOrUniqueName == map_id
            && tile.X >= x1 && tile.X <= x2 && tile.Y >= y1 && tile.Y <= y2;
    }

    internal static Area? CurrentArea => Game1.MasterPlayer.modData.TryGetValue(AreaKey, out var raw)
        ? JsonConvert.DeserializeObject<Area>(raw) : null;

    internal static string[] Keep(Farmer player) => player.modData.TryGetValue(KeepKey, out var raw)
        ? JsonConvert.DeserializeObject<string[]>(raw) ?? [] : [];

    internal static void SetArea(Area area) => Game1.MasterPlayer.modData[AreaKey] = JsonConvert.SerializeObject(area);
    internal static void SetKeep(Farmer player, string[] keep) => player.modData[KeepKey] = JsonConvert.SerializeObject(keep);

    internal static string? Label(Chest chest) => chest.modData.TryGetValue(CategoryKey, out var label) && Icons.ContainsKey(label)
        ? label : null;
    internal static bool ValidCategory(string? category) => category is not null && Icons.ContainsKey(category);
    internal static void SetLabel(Chest chest, string category)
    {
        chest.modData[CategoryKey] = category;
        chest.modData[IconKey] = Icons[category];
    }

    internal static string? Icon(Chest chest)
        => Label(chest) is { } category
            ? chest.modData.TryGetValue(IconKey, out var icon) ? icon : Icons[category]
            : null;
    internal static string? Category(Item item)
    {
        if (item is not StardewValley.Object obj || obj.bigCraftable.Value)
            return null;
        return item.QualifiedItemId switch
        {
            "(O)378" or "(O)380" or "(O)384" or "(O)386" or "(O)909" or "(O)382" => "ore",
            "(O)388" or "(O)390" or "(O)709" or "(O)330" or "(O)92" or "(O)771" => "materials",
            _ when item.HasContextTag("forage_item") => "forage",
            _ => item.Category switch
            {
                -4 => "fish", -74 => "seeds", -21 => "bait", -7 => "food", -75 or -79 or -80 => "crops",
                -26 => "artisan", -5 or -6 or -18 => "animal", _ => null,
            },
        };
    }

    internal static IEnumerable<(Point Tile, Chest Chest)> Chests(GameLocation location, Area area)
        => location.Objects.Pairs
            .Where(pair => pair.Value is Chest chest && Economy.IsChest(chest) && area.Contains(location, pair.Key.ToPoint()))
            .Select(pair => (pair.Key.ToPoint(), (Chest)pair.Value))
            .OrderBy(pair => pair.Item1.X).ThenBy(pair => pair.Item1.Y);

    internal static object Observe(GameLocation location, Farmer player)
    {
        var area = CurrentArea;
        var chests = area is { } region ? Chests(location, region).Select(entry => new
        {
            target = Navigation.Reference(location.NameOrUniqueName, entry.Tile),
            category = Label(entry.Chest), icon_id = Icon(entry.Chest),
        }).ToArray() : null;
        return new { area, keep = Keep(player), chests, is_host = Context.IsMainPlayer };
    }

    internal static void Draw(SpriteBatch batch)
    {
        if (!Context.IsWorldReady || Context.ScreenId != 0 || Game1.currentLocation is not { } location
            || CurrentArea is not { } area || area.map_id != location.NameOrUniqueName)
            return;
        foreach (var (tile, chest) in Chests(location, area))
        {
            if (Icon(chest) is not { } id || !Utility.isOnScreen(tile.ToVector2() * 64, 64))
                continue;
            if (!RenderItems.TryGetValue(id, out var item))
                RenderItems[id] = item = ItemRegistry.Create(id);
            item.drawInMenu(batch, Game1.GlobalToLocal(tile.ToVector2() * 64) + new Vector2(16, 12),
                0.5f, 1f, 1f, StackDrawType.Hide);
        }
    }
}
