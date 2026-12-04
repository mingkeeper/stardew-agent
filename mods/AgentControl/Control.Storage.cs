using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Menus;
using StardewValley.Objects;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    private static bool StorageInteractionAllowed(Request request, GameLocation location)
    {
        if (Storage.CurrentArea is not { } area)
            return false;
        if (request.Command == "menu_close")
            return Economy.OpenChest(Game1.activeClickableMenu, location) is { } opened && area.Contains(location, opened.Tile);
        return request.Map == location.NameOrUniqueName && area.Contains(location, request.Target)
            && location.Objects.TryGetValue(request.Target.ToVector2(), out var item)
            && item is StardewValley.Objects.Chest chest && Economy.IsChest(chest)
            && (request.Command != "interact" || request.ObjectId == $"chest:{request.Target.X}:{request.Target.Y}");
    }
    private void TickStorage(Job job, GameLocation location, Farmer player)
    {
        var request = job.Request;
        var args = JObject.Parse(request.ActionArgs!);
        if (request.Command == "storage_configure")
        {
            ConfigureStorage(job, player, args);
            return;
        }
        string? category = ReadId(args["category"]);
        if (!Storage.ValidCategory(category))
        {
            Finish(job, "failed", "invalid_category");
            return;
        }
        if (Storage.CurrentArea is not { } area || area.map_id != location.NameOrUniqueName)
        {
            Finish(job, "failed", "outside_storage");
            return;
        }
        if (request.Command == "storage_expand")
        {
            ExpandStorage(job, location, player, area, category!, args);
            return;
        }
        if (!area.Contains(location, request.Target)
            || Economy.OpenChest(Game1.activeClickableMenu, location) is not { } opened
            || opened.Tile != request.Target || Menus.Read()?.id != request.MenuId
            || Game1.activeClickableMenu is not ItemGrabMenu { heldItem: null })
        {
            Finish(job, "failed", "wrong_container");
            return;
        }
        if (Storage.Label(opened.Chest) is { } existing && existing != category)
        {
            Finish(job, "failed", "category_changed");
            return;
        }
        job.Invoked = true;
        Storage.SetLabel(opened.Chest, category!);
        Finish(job, "succeeded", "labeled", new { category, icon_id = Storage.Icon(opened.Chest) });
    }

    private void ConfigureStorage(Job job, Farmer player, JObject args)
    {
        if (args["keep"] is not JArray values || values.Count > 48
            || values.Any(value => ReadId(value) is null))
        {
            Finish(job, "failed", "invalid_keep");
            return;
        }
        if (args["area"] is not { } areaValue)
        {
            Finish(job, "failed", "invalid_area");
            return;
        }
        if (areaValue.Type != JTokenType.Null)
        {
            if (!Context.IsMainPlayer)
            {
                Finish(job, "failed", "host_required");
                return;
            }
            if (areaValue is not JObject area || ReadId(area["map_id"]) is not { } map
                || Game1.getLocationFromName(map) is not { } location || location.NameOrUniqueName != map
                || !ReadInt(area["x1"], out int x1) || !ReadInt(area["y1"], out int y1)
                || !ReadInt(area["x2"], out int x2) || !ReadInt(area["y2"], out int y2)
                || x1 > x2 || y1 > y2 || !InBounds(location, new Point(x1, y1))
                || !InBounds(location, new Point(x2, y2)))
            {
                Finish(job, "failed", "invalid_area");
                return;
            }
            job.Invoked = true;
            var region = new Storage.Area(map, x1, y1, x2, y2);
            Storage.SetArea(region);
        }
        job.Invoked = true;
        Storage.SetKeep(player, values.Values<string>().Distinct(StringComparer.Ordinal).ToArray()!);
        Finish(job, "succeeded", "configured", Storage.Observe(Game1.currentLocation, player));
    }

    private void ExpandStorage(Job job, GameLocation location, Farmer player, Storage.Area area, string category, JObject args)
    {
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || player.controller is not null)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (ReadId(args["item_id"]) is not { } id || !ReadInt(args["quality"], out int quality)
            || !ReadInt(args["quantity"], out int quantity) || quantity <= 0 || quantity > 999
            || Total(player.Items, id, quality) < quantity
            || !player.Items.Any(item => item?.QualifiedItemId == id && item.Quality == quality && Storage.Category(item) == category))
        {
            Finish(job, "failed", "no_pending_items");
            return;
        }
        if (Context.IsMultiplayer)
        {
            if (job.ExpansionTicket is null)
            {
                job.ExpansionTicket = Guid.NewGuid().ToString("N");
                job.WaitUntil = Environment.TickCount64 + 4000;
                ExpansionCoordination.Start(job.ExpansionTicket, area);
            }
            var ticket = ExpansionCoordination.Read(job.ExpansionTicket);
            if (ticket is { Granted: false } || Environment.TickCount64 >= job.WaitUntil)
            {
                Finish(job, "failed", "expansion_locked");
                return;
            }
            if (ticket is null || !ExpansionCoordination.LayoutMatches(ticket, location, area))
                return;
        }
        ExpandLocked(job, location, player, area, category, id, quality);
    }

    private void ExpandLocked(Job job, GameLocation location, Farmer player, Storage.Area area,
        string category, string id, int quality)
    {
        var pending = player.Items.FirstOrDefault(item => item?.QualifiedItemId == id && item.Quality == quality);
        if (pending is null)
        {
            Finish(job, "failed", "no_pending_items");
            return;
        }
        foreach (var (tile, chest) in Storage.Chests(location, area))
        {
            if (Storage.Label(chest) is { } label && label != category)
                continue;
            var mutex = chest.GetMutex();
            if (mutex.IsLocked())
            {
                // Capacity can change while another farmer holds the chest.
                Finish(job, "failed", "container_locked");
                return;
            }
            var items = chest.GetItemsForPlayer(player.UniqueMultiplayerID);
            if ((Storage.Label(chest) == category || !items.Any(item => item is not null))
                && AvailableSpace(items, chest.GetActualCapacity(), pending) > 0)
            {
                Finish(job, "succeeded", "existing_capacity", new { target = Navigation.Reference(area.map_id, tile) });
                return;
            }
        }

        var held = player.Items.OfType<SObject>().FirstOrDefault(IsBigChest);
        string? recipeName = new[] { "Big Chest", "Big Stone Chest" }
            .FirstOrDefault(recipe => player.craftingRecipes.ContainsKey(recipe) && CraftingRecipe.craftingRecipes.ContainsKey(recipe));
        if (held is null && recipeName is null)
        {
            Finish(job, "failed", "recipe_not_learned");
            return;
        }
        var candidate = held ?? new CraftingRecipe(recipeName!, false).createItem() as SObject;
        if (candidate is null || !IsBigChest(candidate))
        {
            Finish(job, "failed", "invalid_chest_recipe");
            return;
        }
        Point? target = StoragePlacement(location, player, area, candidate);
        if (target is not { } tileToPlace)
        {
            Finish(job, "failed", "no_placement_tile");
            return;
        }
        if (held is not null)
            PlaceStorage(job, location, player, held, category, tileToPlace, null);
        else
            Craft(job, location, player, new JObject { ["recipe"] = recipeName, ["cooking"] = false }, evidence =>
            {
                var crafted = player.Items.OfType<SObject>().FirstOrDefault(IsBigChest);
                if (crafted is null)
                    Finish(job, "unknown", "craft_not_verified", evidence);
                else
                    PlaceStorage(job, location, player, crafted, category, tileToPlace, evidence);
            });
    }

    private static bool IsBigChest(SObject item) => item.QualifiedItemId is "(BC)BigChest" or "(BC)BigStoneChest";

    private static bool CanPlaceStorage(GameLocation location, Point tile, SObject chest)
        => !location.Objects.ContainsKey(tile.ToVector2()) && Navigation.Approach(location, tile) is not null
            && location.isTilePlaceable(tile.ToVector2()) && chest.canBePlacedHere(location, tile.ToVector2());

    private static Point? StoragePlacement(GameLocation location, Farmer player, Storage.Area area, SObject chest)
    {
        for (int y = area.y1; y <= area.y2; y++)
            for (int x = area.x1; x <= area.x2; x++)
            {
                var tile = new Point(x, y);
                if (tile == player.TilePoint || !CanPlaceStorage(location, tile, chest)
                    || FindRoute(location, player, tile, adjacent: true) is null)
                    continue;
                bool blocksPassage = Directions.Select(offset => tile + offset).Where(point => InBounds(location, point))
                    .Any(point => FindRoute(location, player, point, adjacent: false, blocked: tile) is null
                        && FindRoute(location, player, point, adjacent: false) is not null);
                if (!blocksPassage)
                    return tile;
            }
        return null;
    }

    private void PlaceStorage(Job job, GameLocation location, Farmer player, SObject held, string category, Point tile, object? craft)
    {
        int slot = player.Items.IndexOf(held);
        if (slot < 0 || !CanPlaceStorage(location, tile, held))
        {
            Finish(job, "failed", "placement_blocked", new { craft, retained_slot = slot });
            return;
        }
        job.Invoked = true;
        if (!held.placementAction(location, tile.X * 64, tile.Y * 64, player))
        {
            Finish(job, "failed", "placement_blocked", new { craft, retained_slot = slot });
            return;
        }
        if (!location.Objects.TryGetValue(tile.ToVector2(), out var placed) || placed is not Chest chest
            || chest.SpecialChestType != Chest.SpecialChestTypes.BigChest)
        {
            Finish(job, "unknown", "placement_not_verified", new { craft, retained_slot = slot });
            return;
        }
        var placedItem = new { item_id = held.QualifiedItemId, quality = held.Quality, quantity = 1 };
        DeductPlayer(player, slot, held, 1);
        Storage.SetLabel(chest, category);
        job.ExpansionPlaced = new ExpansionCoordination.LayoutChest(tile.X, tile.Y, category, chest.QualifiedItemId);
        Finish(job, "succeeded", "expanded", new { craft, placed_item = placedItem, target = Navigation.Reference(location.NameOrUniqueName, tile), category });
    }
}
