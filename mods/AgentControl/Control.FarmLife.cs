using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Inventories;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Tools;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    private static IList<Item>? KitchenInventory(GameLocation location)
        => location is FarmHouse { upgradeLevel: >= 1 } house ? house.fridge.Value?.Items : null;

    private void Craft(Job job, GameLocation location, Farmer player, JObject args, Action<object>? onCompleted = null)
    {
        string? name = ReadId(args["recipe"]);
        bool cooking = (bool?)args["cooking"] == true;
        if (name is null || !(cooking ? player.cookingRecipes : player.craftingRecipes).ContainsKey(name)
            || !(cooking ? CraftingRecipe.cookingRecipes : CraftingRecipe.craftingRecipes).ContainsKey(name))
        {
            Finish(job, "failed", "recipe_not_learned");
            return;
        }
        if (cooking && (location is not FarmHouse { upgradeLevel: >= 1 } house
            || house.getKitchenStandingSpot() != player.TilePoint))
        {
            Finish(job, "failed", "kitchen_required");
            return;
        }

        var recipe = new CraftingRecipe(name, cooking);
        var fridge = cooking ? KitchenInventory(location) : null;
        var available = fridge is null ? player.Items.AsEnumerable() : player.Items.Concat(fridge);
        Dictionary<(string, int), int> ReadStacks() => available.Where(item => item is not null)
            .GroupBy(item => (item.QualifiedItemId, item.Quality)).ToDictionary(group => group.Key, group => group.Sum(item => item.Stack));
        var stacksBefore = onCompleted is null ? null : ReadStacks();
        Dictionary<string, int> ReadIngredients() => recipe.recipeList.ToDictionary(pair => pair.Key,
            pair => available.Where(item => item is not null && CraftingRecipe.ItemMatchesForCrafting(item, pair.Key)).Sum(item => item.Stack));
        var before = ReadIngredients();
        var missing = recipe.recipeList.Where(pair => pair.Value > before[pair.Key])
            .ToDictionary(pair => pair.Key, pair => pair.Value - before[pair.Key]);
        job.NavigationBefore = new { ingredients = before };
        if (missing.Count > 0 || !recipe.doesFarmerHaveIngredientsInInventory(fridge))
        {
            Finish(job, "failed", "missing_ingredients", new { missing });
            return;
        }

        Item result = recipe.createItem();
        int amount = result.Stack;
        string id = result.QualifiedItemId;
        int countBefore = Total(player.Items, id, result.Quality);
        if (AvailableSpace(player.Items, player.maxItems.Value, result) < amount)
        {
            Finish(job, "failed", "inventory_full");
            return;
        }
        job.Invoked = true;
        recipe.consumeIngredients(fridge is IInventory items ? [items] : []);
        var remaining = ReadIngredients();
        bool accepted = player.addItemToInventoryBool(result);
        if (accepted && cooking)
            player.cookedRecipe(result.ItemId);
        else if (accepted)
            player.craftingRecipes[name]++;

        int gained = Total(player.Items, id, result.Quality) - countBefore;
        var consumed = before.ToDictionary(pair => pair.Key, pair => pair.Value - remaining[pair.Key]);
        bool verified = accepted && gained == amount && recipe.recipeList.All(pair => consumed[pair.Key] == pair.Value);
        var evidence = new { recipe = name, cooking, consumed, item_id = id, gained };
        if (verified && onCompleted is not null && stacksBefore is not null)
        {
            var stacksAfter = ReadStacks();
            var consumedItems = stacksBefore.Select(pair => new { item_id = pair.Key.Item1, quality = pair.Key.Item2,
                quantity = pair.Value - stacksAfter.GetValueOrDefault(pair.Key) }).Where(item => item.quantity > 0).ToArray();
            onCompleted(new { recipe = name, cooking, consumed, item_id = id, quality = result.Quality, gained, consumed_items = consumedItems });
        }
        else
            Finish(job, verified ? "succeeded" : "unknown", verified ? "completed" : "effect_unverified", evidence);
    }

    private bool RequireDay(Job job, JObject args)
    {
        if (ReadInt(args["day"], out int day) && Game1.Date.TotalDays == day)
            return true;
        Finish(job, "failed", "stale_day", new { day = Game1.Date.TotalDays });
        return false;
    }

    private void FeedAnimalHouse(Job job, GameLocation location, Farmer player, JObject args)
    {
        if (!RequireDay(job, args))
            return;
        var tile = job.Request.Target;
        var point = tile.ToVector2();
        if (location is not AnimalHouse || location.doesTileHaveProperty(tile.X, tile.Y, "Trough", "Back", false) is null)
        {
            Finish(job, "failed", "not_feed_trough");
            return;
        }
        if (location.Objects.TryGetValue(point, out var existing))
        {
            bool stocked = existing.QualifiedItemId == "(O)178";
            Finish(job, stocked ? "succeeded" : "failed", stocked ? "already_satisfied" : "trough_occupied",
                new { day = Game1.Date.TotalDays, stocked });
            return;
        }
        if (!MatchSlot(player.Items, args, out int slot, out var item) || item is not SObject hay || hay.QualifiedItemId != "(O)178")
        {
            Finish(job, "failed", "hay_missing");
            return;
        }
        int before = hay.Stack;
        job.NavigationBefore = new { hay = before, stocked = false, day = Game1.Date.TotalDays };
        player.CurrentToolIndex = slot;
        job.Invoked = true;
        job.NativeAccepted = location.checkAction(new xTile.Dimensions.Location(tile.X, tile.Y), Game1.viewport, player);
        int after = At(player.Items, slot)?.Stack ?? 0;
        bool verified = before - after == 1 && location.Objects.TryGetValue(point, out var placed) && placed.QualifiedItemId == "(O)178";
        Finish(job, verified ? "succeeded" : job.NativeAccepted ? "unknown" : "failed",
            verified ? "completed" : job.NativeAccepted ? "effect_unverified" : "placement_rejected",
            new { day = Game1.Date.TotalDays, hay = after, stocked = verified });
    }

    private void HandleAnimal(Job job, GameLocation location, Farmer player, JObject args)
    {
        if (!RequireDay(job, args))
            return;
        if (!long.TryParse(ReadId(args["animal_id"]), out long id) || !location.Animals.TryGetValue(id, out var animal)
            || animal.TilePoint != job.Request.Target)
        {
            Finish(job, "failed", "animal_moved");
            return;
        }
        job.NavigationBefore = new
        {
            animal_id = id.ToString(), day = Game1.Date.TotalDays,
            petted = animal.wasPet.Value, produce = animal.currentProduce.Value,
        };
        if (job.Request.Command == "animal_pet")
        {
            if (animal.wasPet.Value)
            {
                Finish(job, "succeeded", "already_satisfied", job.NavigationBefore);
                return;
            }
            job.Invoked = true;
            animal.pet(player);
            bool petted = animal.wasPet.Value;
            Finish(job, petted ? "succeeded" : "unknown", petted ? "completed" : "effect_unverified",
                new { animal_id = id.ToString(), day = Game1.Date.TotalDays, petted });
            return;
        }
        if (string.IsNullOrEmpty(animal.currentProduce.Value))
        {
            Finish(job, "failed", "no_animal_produce", job.NavigationBefore);
            return;
        }
        int slot = Enumerable.Range(0, player.Items.Count).FirstOrDefault(index =>
            At(player.Items, index) is Tool tool && tool is MilkPail or Shears && animal.CanGetProduceWithTool(tool), -1);
        if (At(player.Items, slot) is not Tool selected)
        {
            Finish(job, "failed", "harvest_tool_missing");
            return;
        }
        Item exemplar = ItemRegistry.Create(animal.currentProduce.Value, 1, animal.produceQuality.Value);
        if (AvailableSpace(player.Items, player.maxItems.Value, exemplar) < (animal.hasEatenAnimalCracker.Value ? 2 : 1))
        {
            Finish(job, "failed", "inventory_full");
            return;
        }
        var toolPoint = player.GetToolLocation(false);
        var hit = new Rectangle((int)toolPoint.X - 32, (int)toolPoint.Y - 32, 64, 64);
        if (Utility.GetBestHarvestableFarmAnimal(location.Animals.Values, selected, hit) != animal)
        {
            Finish(job, "failed", "animal_out_of_reach");
            return;
        }
        player.CurrentToolIndex = slot;
        job.TargetAnimal = animal;
        job.HarvestOutput = exemplar.QualifiedItemId;
        job.HarvestBefore = CountItem(player.Items, job.HarvestOutput);
        job.Invoked = true;
        selected.beginUsing(location, (int)toolPoint.X, (int)toolPoint.Y, player);
    }

    private void VerifyAnimalCollect(Job job, Farmer player)
    {
        var animal = job.TargetAnimal!;
        var id = job.HarvestOutput!;
        int gained = CountItem(player.Items, id) - job.HarvestBefore;
        bool collected = gained > 0 && string.IsNullOrEmpty(animal.currentProduce.Value);
        if (!collected && player.UsingTool && job.Elapsed.ElapsedMilliseconds < 30000)
            return;
        Finish(job, collected ? "succeeded" : "unknown", collected ? "completed" : "effect_unverified",
            new { animal_id = animal.myID.Value.ToString(), day = Game1.Date.TotalDays, item_id = id, gained });
    }

    private void Sleep(Job job, GameLocation location, Farmer player, JObject args)
    {
        if (!RequireDay(job, args))
            return;
        if (location is not FarmHouse house || house.GetPlayerBed() is null || house.GetPlayerBedSpot() != job.Request.Target)
        {
            Finish(job, "failed", "bed_mismatch");
            return;
        }
        job.NavigationBefore = new { day = Game1.Date.TotalDays, wallet = player.Money };
        job.Invoked = true;
        bool accepted = location.answerDialogueAction("Sleep_Yes", []);
        Finish(job, accepted ? "succeeded" : "unknown", accepted ? "sleep_started" : "effect_unverified", new { day = Game1.Date.TotalDays, time_went_to_bed = player.timeWentToBed.Value });
    }

    private void InvokeFarmMenu(Job job, GameLocation location, Farmer player, JObject args)
    {
        var command = job.Request.Command;
        if (command == "farm_settle" && job.Invoked)
        {
            if (Game1.activeClickableMenu is not ShippingMenu)
                Finish(job, "succeeded", "settled", new { day = Game1.Date.TotalDays, wallet = player.Money });
            else if (job.Elapsed.ElapsedMilliseconds >= 25000)
                Finish(job, "unknown", "effect_unverified");
            return;
        }
        if (command != "tool_upgrade_collect" && (job.Request.MenuId is null || Menus.Read()?.id != job.Request.MenuId))
        {
            Finish(job, "failed", "stale_menu");
            return;
        }
        switch (command)
        {
            case "farm_settle":
                SettleShipping(job, player, args);
                break;
            case "farm_build_order":
                OrderBuilding(job, player, args);
                break;
            case "tool_upgrade_order":
                OrderToolUpgrade(job, player, args);
                break;
            case "tool_upgrade_collect":
                CollectToolUpgrade(job, location, player, args);
                break;
        }
    }
    private void SettleShipping(Job job, Farmer player, JObject args)
    {
        if (!RequireDay(job, args))
            return;
        if (Game1.activeClickableMenu is not ShippingMenu { okButton: { } ok } shipping)
        {
            Finish(job, "failed", "wrong_menu");
            return;
        }
        if (!FarmDetails.ShippingReady(shipping))
        {
            if (job.Elapsed.ElapsedMilliseconds >= 10000)
                Finish(job, "failed", "settlement_not_ready");
            return;
        }

        job.NavigationBefore = new { day = Game1.Date.TotalDays, wallet = player.Money };
        var center = ok.bounds.Center;
        shipping.receiveLeftClick(center.X, center.Y);
        job.Invoked = FarmDetails.ShippingAccepted(shipping) || Game1.activeClickableMenu != shipping;
        if (!job.Invoked && job.Elapsed.ElapsedMilliseconds >= 10000)
            Finish(job, "failed", "settlement_not_ready");
    }

    private void OrderBuilding(Job job, Farmer player, JObject args)
    {
        if (Game1.activeClickableMenu is not CarpenterMenu { readOnly: false } menu
            || menu.TargetLocation is not Farm farm || farm.NameOrUniqueName != job.Request.Map)
        {
            Finish(job, "failed", "wrong_carpenter_menu");
            return;
        }
        string? id = ReadId(args["blueprint_id"]);
        var blueprint = menu.Blueprints.FirstOrDefault(entry => entry.Id == id);
        if (blueprint is null)
        {
            Finish(job, "failed", "invalid_blueprint");
            return;
        }
        if (blueprint.Data.BuildingToUpgrade is not null || blueprint.MagicalConstruction)
        {
            Finish(job, "failed", "unsupported_blueprint");
            return;
        }
        if (!job.NavigationInvoked && Game1.currentLocation != farm)
            menu.SetNewActiveBlueprint(blueprint);
        if (menu.Blueprint != blueprint)
        {
            Finish(job, "failed", "blueprint_changed");
            return;
        }
        var materials = (blueprint.BuildMaterials ?? []).GroupBy(item => ItemRegistry.QualifyItemId(item.ItemId))
            .ToDictionary(group => group.Key, group => group.Sum(item => item.Amount));
        var counts = materials.Keys.ToDictionary(key => key, key => CountItem(player.Items, key));
        if (!menu.DoesFarmerHaveEnoughResourcesToBuild())
        {
            var missing = materials.Where(pair => counts[pair.Key] < pair.Value)
                .ToDictionary(pair => pair.Key, pair => pair.Value - counts[pair.Key]);
            Finish(job, "failed", "missing_build_resources", new { missing, gold = Math.Max(0, blueprint.BuildCost - player.Money) });
            return;
        }
        if (!menu.CanBuildCurrentBlueprint())
        {
            Finish(job, "failed", "construction_unavailable");
            return;
        }
        if (Game1.currentLocation != farm)
        {
            if (job.Elapsed.ElapsedMilliseconds >= 12000)
            {
                Finish(job, "failed", "placement_menu_not_ready");
                return;
            }
            if (!job.NavigationInvoked && menu.okButton is { } ok)
            {
                Point center = ok.bounds.Center;
                menu.receiveLeftClick(center.X, center.Y);
                job.NavigationInvoked = true;
            }
            return;
        }
        Point point = job.Request.Target;
        if (!InBounds(farm, point) || farm.getBuildingAt(point.ToVector2()) is not null)
        {
            Finish(job, "failed", "placement_blocked");
            return;
        }
        int wallet = player.Money;
        int expected = blueprint.BuildCost;
        job.NavigationBefore = new { wallet, blueprint_id = id, game_day = Game1.Date.TotalDays, materials = counts };
        job.Invoked = true;
        if (!farm.buildStructure(id!, point.ToVector2(), player, out var building, false, false))
        {
            Finish(job, "failed", "placement_blocked");
            return;
        }
        if (building.isUnderConstruction())
            Game1.netWorldState.Value.MarkUnderConstruction(menu.Builder, building);
        menu.ConsumeResources();
        menu.returnToCarpentryMenuAfterSuccessfulBuild();
        var consumed = counts.ToDictionary(pair => pair.Key, pair => pair.Value - CountItem(player.Items, pair.Key));
        bool verified = farm.getBuildingAt(point.ToVector2()) == building && wallet - player.Money == expected
            && materials.All(pair => consumed[pair.Key] == pair.Value);
        Finish(job, verified ? "succeeded" : "unknown", verified ? "ordered" : "effect_unverified",
            new { blueprint_id = id, wallet = player.Money, cost = wallet - player.Money, consumed,
                remaining_days = building.daysOfConstructionLeft.Value, game_day = Game1.Date.TotalDays });
    }

    private void OrderToolUpgrade(Job job, Farmer player, JObject args)
    {
        if (Game1.activeClickableMenu is not ShopMenu { ShopId: "ClintUpgrade", readOnly: false } shop
            || shop.heldItem is not null)
        {
            Finish(job, "failed", "wrong_upgrade_menu");
            return;
        }
        if (player.toolBeingUpgraded.Value is not null)
        {
            Finish(job, "failed", "upgrade_in_progress");
            return;
        }
        var offer = Economy.Listings(shop).FirstOrDefault(row => row.Id == ReadId(args["offer_id"]));
        if (offer.Item is not Tool tool || offer.Stock.Stock <= 0)
        {
            Finish(job, "failed", "invalid_offer");
            return;
        }
        if (!ReadInt(args["expected_unit_price"], out int quote) || offer.Stock.Price != quote)
        {
            Finish(job, "failed", "price_changed");
            return;
        }

        int money = ShopMenu.getPlayerCurrencyAmount(player, shop.currency);
        if (money < quote)
        {
            Finish(job, "failed", "insufficient_funds");
            return;
        }
        if (!tool.CanBuyItem(player) || shop.canPurchaseCheck?.Invoke(shop.forSale.IndexOf(tool)) == false)
        {
            Finish(job, "failed", "offer_unavailable");
            return;
        }
        string id = tool.QualifiedItemId;
        string? material = offer.Stock.TradeItem is { } tradeId ? ItemRegistry.QualifyItemId(tradeId) : null;
        int required = offer.Stock.TradeItemCount ?? 0;
        int materialBefore = material is null ? 0 : CountItem(player.Items, material);
        if (materialBefore < required)
        {
            Finish(job, "failed", "missing_upgrade_material", new { material, missing = required - materialBefore });
            return;
        }
        job.NavigationBefore = new { wallet = player.Money, balance = money, item_id = id, material, material_quantity = materialBefore };
        job.Invoked = true;
        if (Economy.Purchase(shop, tool, 1))
        {
            shop.itemPriceAndStock.Remove(tool);
            shop.forSale.Remove(tool);
        }
        int after = ShopMenu.getPlayerCurrencyAmount(player, shop.currency);
        var order = player.toolBeingUpgraded.Value;
        int consumed = material is null ? 0 : materialBefore - CountItem(player.Items, material);
        bool ordered = order?.QualifiedItemId == id && player.daysLeftForToolUpgrade.Value > 0 && money - after == quote
            && consumed == required;
        Finish(job, ordered ? "succeeded" : order is null && money == after ? "failed" : "unknown",
            ordered ? "ordered" : order is null && money == after ? "purchase_rejected" : "effect_unverified",
            new { item_id = order?.QualifiedItemId, wallet = player.Money, balance = after, material, consumed,
                remaining_days = player.daysLeftForToolUpgrade.Value });
    }

    private void CollectToolUpgrade(Job job, GameLocation location, Farmer player, JObject args)
    {
        if (location.Name != "Blacksmith" || Game1.activeClickableMenu is not null || Game1.eventUp)
        {
            Finish(job, "failed", "blacksmith_required");
            return;
        }
        string? id = ReadId(args["item_id"]);
        if (id is null || player.toolBeingUpgraded.Value is not Tool tool || tool.QualifiedItemId != id)
        {
            Finish(job, "failed", "upgrade_mismatch");
            return;
        }
        if (player.daysLeftForToolUpgrade.Value > 0)
        {
            Finish(job, "failed", "upgrade_not_ready");
            return;
        }
        if (AvailableSpace(player.Items, player.maxItems.Value, tool) < 1)
        {
            Finish(job, "failed", "inventory_full");
            return;
        }
        var front = player.TilePoint + Directions[0];
        if (!InBounds(location, front) || location.doesTileHaveProperty(front.X, front.Y, "Action", "Buildings", false) != "Blacksmith")
        {
            Finish(job, "failed", "counter_required");
            return;
        }
        int before = CountItem(player.Items, id);
        job.NavigationBefore = new { item_id = id, quantity = before, remaining_days = 0 };
        job.Invoked = true;
        location.performAction(["Blacksmith"], player, new xTile.Dimensions.Location(front.X, front.Y));
        int after = CountItem(player.Items, id);
        bool received = player.toolBeingUpgraded.Value is null && after - before == 1;
        Finish(job, received ? "succeeded" : "unknown", received ? "collected" : "effect_unverified",
            new { item_id = id, quantity = after, pending = player.toolBeingUpgraded.Value is not null });
    }
}
