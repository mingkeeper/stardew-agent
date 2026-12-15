using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Objects;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    private void DepotTransfer(Job job, Farm farm, Farmer player, JObject args)
    {
        var tile = job.Request.Target;
        if (FarmDepot.Read(farm, tile) is not { } box || box.Id != ReadId(args["chest_id"]))
        {
            Finish(job, "failed", "container_changed");
            return;
        }
        WithFarmLock(job, farm, player, box.Chest.GetMutex(), () =>
        {
            if (FarmDepot.Read(farm, tile) != box)
            {
                Finish(job, "failed", "container_changed");
                return;
            }
            var items = box.Chest.GetItemsForPlayer(player.UniqueMultiplayerID);
            bool deposit = job.Request.Command == "depot_deposit";
            if (!MatchFarmStack(deposit ? player.Items : items, args, out var source))
            {
                Finish(job, "failed", "slot_changed");
                return;
            }
            if (FarmDepot.Protected(source, Storage.Keep(player)))
            {
                Finish(job, "failed", "protected_item");
                return;
            }
            if (deposit)
            {
                int room = FarmDepot.MergeRoom(items, source);
                if (box.Category != FarmCatalog.Category(source.QualifiedItemId)
                    || !Quantity(args, source.Stack, out int requested)
                    || ((bool?)args["merge_only"] == true && room < requested))
                {
                    Finish(job, "failed", "capacity_changed");
                    return;
                }
                if (requested > room && FarmDepot.Boxes(farm).Any(other =>
                    other.Id != box.Id && other.Category == box.Category && !other.Chest.GetMutex().IsLocked()
                    && FarmDepot.MergeRoom(other.Chest.GetItemsForPlayer(player.UniqueMultiplayerID), source) > 0
                    && FindRoute(farm, player, other.Tile, adjacent: true) is not null))
                {
                    Finish(job, "failed", "merge_available");
                    return;
                }
            }
            args["direction"] = deposit ? "deposit" : "withdraw";
            TransferStacks(job, player, args, items, box.Chest.GetActualCapacity());
        });
    }

    private static bool DepotPlaceable(Farm farm, Farmer player, Point tile, SObject chest)
    {
        if (!FarmLayout.Slots.Contains(tile) || farm.terrainFeatures.ContainsKey(tile.ToVector2())
            || !CanPlaceStorage(farm, tile, chest)
            || !Utility.playerCanPlaceItemHere(farm, chest, tile.X * 64 + 32, tile.Y * 64 + 32, player))
            return false;
        // Access from the reserved aisle must survive placement, even if the current approach was from the side.
        Point aisle = tile + new Point(0, 1);
        if (FindRoute(farm, player, aisle, adjacent: false, blocked: tile) is null)
            return false;
        return !Directions.Select(d => tile + d).Any(p => FindRoute(farm, player, p, adjacent: false, blocked: tile) is null
            && FindRoute(farm, player, p, adjacent: false) is not null);
    }

    private void ExpandDepot(Job job, Farm farm, Farmer player, JObject args)
    {
        var tile = job.Request.Target;
        if (!MatchFarmStack(player.Items, args, out var pending))
        {
            Finish(job, "failed", "slot_changed");
            return;
        }
        string category = FarmCatalog.Category(pending.QualifiedItemId);
        var siblings = FarmDepot.Boxes(farm).Where(box => box.Category == category).ToArray();
        foreach (var box in siblings)
        {
            if (box.Chest.GetMutex().IsLocked())
            {
                Finish(job, "failed", "container_locked");
                return;
            }
            if (AvailableSpace(box.Chest.GetItemsForPlayer(player.UniqueMultiplayerID), box.Chest.GetActualCapacity(), pending) > 0)
            {
                Finish(job, "failed", "existing_capacity");
                return;
            }
        }
        if (!FarmDepot.Candidates(category, siblings.Select(box => box.Tile), [tile]).Any())
        {
            Finish(job, "failed", "no_placement_tile");
            return;
        }
        string[] keep = Storage.Keep(player);
        if (ReadInt(args["chest_slot"], out int slot))
        {
            if (At(player.Items, slot) is not SObject held || held.QualifiedItemId != ReadId(args["chest_item_id"])
                || FarmDepot.StackId(held) != ReadId(args["chest_stack_id"])
                || held.QualifiedItemId is not ("(BC)130" or "(BC)232" or "(BC)BigChest" or "(BC)BigStoneChest")
                || FarmDepot.Protected(held, keep) || held == pending && held.Stack == 1)
                Finish(job, "failed", "chest_changed");
            else
                PlaceDepot(job, farm, player, held, tile, category, null);
            return;
        }
        // Crafting is a separate authorization. Never use nearby chests, the farm fridge, or alternate recipes.
        if (!ReadInt(args["wood_floor"], out int floor) || floor < 0 || !player.craftingRecipes.ContainsKey("Chest")
            || !CraftingRecipe.craftingRecipes.ContainsKey("Chest") || keep.Contains("(BC)130") || keep.Contains("130")
            || player.Items.Any(item => item?.QualifiedItemId == "(O)388" && FarmDepot.Protected(item, keep))
            || CountItem(player.Items, "(O)388") - 50 < Math.Max(floor, pending.QualifiedItemId == "(O)388" ? 1 : 0)
            || player.Items.Any(item => item?.QualifiedItemId == "(BC)130"))
        {
            Finish(job, "failed", "chest_resources_unavailable");
            return;
        }
        var recipe = new CraftingRecipe("Chest", false);
        if (recipe.recipeList.Count != 1 || !recipe.recipeList.TryGetValue("388", out int wood) || wood != 50
            || recipe.createItem() is not SObject { QualifiedItemId: "(BC)130", Stack: 1 } candidate)
        {
            Finish(job, "failed", "invalid_chest_recipe");
            return;
        }
        if (!DepotPlaceable(farm, player, tile, candidate))
        {
            Finish(job, "failed", "placement_blocked");
            return;
        }
        Craft(job, farm, player, new JObject { ["recipe"] = "Chest", ["cooking"] = false }, evidence =>
        {
            var crafted = player.Items.OfType<SObject>().FirstOrDefault(item => item.QualifiedItemId == "(BC)130");
            if (crafted is null)
                Finish(job, "unknown", "craft_not_verified", evidence);
            else
                PlaceDepot(job, farm, player, crafted, tile, category, evidence);
        });
    }

    private void PlaceDepot(Job job, Farm farm, Farmer player, SObject held, Point tile, string category, object? craft)
    {
        int slot = player.Items.IndexOf(held);
        if (slot < 0 || !DepotPlaceable(farm, player, tile, held))
        {
            Finish(job, "failed", "placement_blocked", new { craft, retained_slot = slot });
            return;
        }
        int stack = held.Stack;
        job.Invoked = true;
        bool placed = held.placementAction(farm, tile.X * 64 + 32, tile.Y * 64 + 32, player);
        if (!farm.Objects.TryGetValue(tile.ToVector2(), out var obj) && !placed)
        {
            Finish(job, "failed", "placement_blocked", new { craft, retained_slot = slot });
            return;
        }
        if (!placed || obj is not Chest chest || !Economy.IsChest(chest) || chest.QualifiedItemId != held.QualifiedItemId
            || !ReferenceEquals(At(player.Items, slot), held) || held.Stack != stack)
        {
            Finish(job, "unknown", "placement_not_verified", new { craft, slot });
            return;
        }
        DeductPlayer(player, slot, held, 1);
        FarmDepot.Mark(chest, tile, category);
        var box = FarmDepot.Read(farm, tile);
        bool verified = box?.Category == category && (At(player.Items, slot)?.Stack ?? 0) == stack - 1;
        Finish(job, verified ? "succeeded" : "unknown", verified ? "expanded" : "placement_not_verified",
            new { craft, category, chest_id = box?.Id, item_id = held.QualifiedItemId, target = Navigation.Reference("Farm", tile) });
    }
}
