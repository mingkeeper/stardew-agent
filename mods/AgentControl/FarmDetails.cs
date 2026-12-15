using System.Reflection;
using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.GameData.Crops;
using StardewValley.Locations;
using StardewValley.Menus;

namespace AgentControl;

internal static class FarmDetails
{
    private static FieldInfo? ShippingField(string name)
        => typeof(ShippingMenu).GetField(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);

    private static readonly FieldInfo? ShippingTotals = ShippingField("categoryTotals");
    private static readonly FieldInfo? ShippingCategories = ShippingField("categoryItems");
    private static readonly FieldInfo? ShippingValues = ShippingField("itemValues");
    private static readonly FieldInfo? ShippingIntro = ShippingField("introTimer");
    private static readonly FieldInfo? ShippingPage = ShippingField("currentPage");
    private static readonly FieldInfo? ShippingOutro = ShippingField("outro");

    internal static bool ShippingReady(ShippingMenu menu)
        => ShippingIntro?.GetValue(menu) is int and <= 0
            && ShippingPage?.GetValue(menu) is -1 && ShippingOutro?.GetValue(menu) is false;

    internal static bool ShippingAccepted(ShippingMenu menu)
        => ShippingOutro?.GetValue(menu) is true;

    private static object? SettlementItems(ShippingMenu menu, Farmer farmer)
    {
        // The last category is the complete list, including overnight mini-bin additions.
        // itemValues holds the amounts actually used by the native itemized menu.
        if (Context.IsMultiplayer || Game1.multiplayerMode != Game1.singlePlayer
            || !ReferenceEquals(farmer, Game1.player) || !farmer.IsMainPlayer || !ShippingReady(menu)
            || ShippingCategories?.GetValue(menu) is not List<List<Item>> { Count: 6 } categories
            || ShippingTotals?.GetValue(menu) is not List<int> { Count: 6 } totals
            || ShippingValues?.GetValue(menu) is not Dictionary<Item, int> values
            || categories[5].Count == 0 || categories[5].Count != values.Count)
            return null;

        var rows = new List<object>(values.Count);
        var seen = new HashSet<Item>();
        long sum = 0;
        foreach (var item in categories[5])
        {
            if (item is not StardewValley.Object obj || string.IsNullOrEmpty(obj.QualifiedItemId)
                || obj.Stack <= 0 || obj.Quality is < 0 or > 4 || !seen.Add(item)
                || !values.TryGetValue(item, out int amount) || amount < 0)
                return null;
            sum += amount;
            rows.Add(new { item_id = obj.QualifiedItemId, quality = obj.Quality, quantity = obj.Stack, amount });
        }
        return sum == totals[5] ? rows : null;
    }

    public static string? SeedKey(string? seed)
        => seed?.StartsWith("(O)", StringComparison.Ordinal) == true ? seed[3..] : seed;

    public static bool TryCrop(string? seed, out CropData data)
    {
        if (SeedKey(seed) is { } id && StardewValley.Crop.TryGetData(id, out data) && data is not null)
            return true;
        data = null!;
        return false;
    }

    public static object Crop(JObject request)
    {
        if (request["seed_id"]?.Type != JTokenType.String || !TryCrop((string?)request["seed_id"], out var crop))
            return new SampleFailure("unknown_seed", "当前游戏数据中没有该作物");
        return new
        {
            schema = Protocol.SchemaVersion, ok = true, source = "Data/Crops", game_version = Game1.version,
            seed_id = $"(O){SeedKey((string?)request["seed_id"])}", seasons = crop.Seasons.Select(s => s.ToString().ToLowerInvariant()).ToArray(),
            days_to_maturity = crop.DaysInPhase.Sum(), days_in_phase = crop.DaysInPhase, regrow_days = crop.RegrowDays,
            harvest_item_id = ItemRegistry.QualifyItemId(crop.HarvestItemId), harvest_method = crop.HarvestMethod.ToString(),
        };
    }

    public static object Sample(GameLocation location, Farmer farmer, JObject request, MenuState menus)
    {
        var section = request["section"]?.Type == JTokenType.String ? (string?)request["section"] : null;
        var farm = Game1.getFarm();
        object? data = section switch
        {
            "production" => location.Objects.Pairs.Where(pair => pair.Value.GetMachineData() is not null)
                .Select(pair => new
                {
                    target = Tile(location, pair.Key.ToPoint()), item_id = pair.Value.QualifiedItemId,
                    state = Homestead.MachineState(pair.Value), minutes = pair.Value.MinutesUntilReady,
                    output_id = pair.Value.readyForHarvest.Value ? pair.Value.heldObject.Value?.QualifiedItemId : null,
                }).ToArray(),
            "animals" => new
            {
                animals = location.Animals.Values.Select(animal => new
                {
                    id = animal.myID.Value.ToString(), name = animal.displayName,
                    target = Tile(location, animal.TilePoint), house = animal.homeInterior?.NameOrUniqueName,
                    petted = animal.wasPet.Value, fed = animal.fullness.Value >= 200,
                    fullness = animal.fullness.Value, produce = animal.currentProduce.Value,
                    harvest_type = animal.GetHarvestType()?.ToString(),
                }).ToArray(),
                troughs = Troughs(location),
            },
            "recipes" => new
            {
                crafting = Recipes(farmer.craftingRecipes.Keys, false),
                cooking = Recipes(farmer.cookingRecipes.Keys, true),
                sources = location is FarmHouse { upgradeLevel: >= 1 } ? new[] { "inventory", "kitchen_fridge" } : ["inventory"],
                kitchen = location is FarmHouse { upgradeLevel: >= 1 } house ? Tile(location, house.getKitchenStandingSpot()) : null,
            },
            "orders" => new
            {
                blueprints = Game1.activeClickableMenu is CarpenterMenu carpenter ? carpenter.Blueprints
                    .Select(entry => new { id = entry.Id, cost = entry.BuildCost, materials = entry.BuildMaterials }).ToArray() : null,
                buildings = farm.buildings.Select(building => new
                {
                    id = building.buildingType.Value,
                    target = Tile(farm, new Point(building.tileX.Value, building.tileY.Value)),
                    construction_days = building.daysOfConstructionLeft.Value,
                    upgrade_days = building.daysUntilUpgrade.Value,
                    completed = !building.isUnderConstruction(),
                }).ToArray(),
                tool_upgrade = farmer.toolBeingUpgraded.Value is { } tool ? new
                {
                    item_id = tool.QualifiedItemId, remaining_days = farmer.daysLeftForToolUpgrade.Value,
                } : null,
            },
            "shipping" => new
            {
                shipping_bin = Tile(farm, farm.GetStarterShippingBinLocation().ToPoint()),
                bed = location is FarmHouse home && home.GetPlayerBed() is not null ? Tile(home, home.GetPlayerBedSpot()) : null,
                items = farm.getShippingBin(farmer).Where(item => item is not null)
                    .GroupBy(item => (item.QualifiedItemId, item.Quality))
                    .Select(group => new { item_id = group.Key.QualifiedItemId, quality = group.Key.Quality, quantity = group.Sum(item => item.Stack) }).ToArray(),
                pending_settlement = Game1.activeClickableMenu is ShippingMenu,
                settlement_ready = Game1.activeClickableMenu is ShippingMenu settlement && ShippingReady(settlement),
                shipping_income = Game1.activeClickableMenu is ShippingMenu shipping ? (ShippingTotals?.GetValue(shipping) as List<int>)?.LastOrDefault() : (int?)null,
                settlement_items = Game1.activeClickableMenu is ShippingMenu itemized ? SettlementItems(itemized, farmer) : null,
                wallet = farmer.Money,
            },
            _ => (object?)null,
        };
        if (data is null)
            return new SampleFailure("invalid_request", "未知的农场详情类别");
        return new
        {
            schema = Protocol.SchemaVersion, ok = true, section,
            day = Game1.Date.TotalDays, map_id = location.NameOrUniqueName, menu_id = menus.Read()?.id, data,
        };
    }

    internal static object[] Troughs(GameLocation location)
    {
        if (location is not AnimalHouse)
            return [];
        var result = new List<object>();
        var layer = location.Map.Layers[0];
        for (int y = 0; y < layer.LayerHeight; y++)
        {
            for (int x = 0; x < layer.LayerWidth; x++)
            {
                if (location.doesTileHaveProperty(x, y, "Trough", "Back", false) is null)
                    continue;
                var point = new Point(x, y);
                result.Add(new { target = Tile(location, point),
                    stocked = location.Objects.TryGetValue(point.ToVector2(), out var item) && item.QualifiedItemId == "(O)178" });
            }
        }
        return result.ToArray();
    }

    private static object[] Recipes(IEnumerable<string> learned, bool cooking)
    {
        var data = cooking ? CraftingRecipe.cookingRecipes : CraftingRecipe.craftingRecipes;
        return learned.Where(data.ContainsKey).OrderBy(name => name).Select(name =>
        {
            var recipe = new CraftingRecipe(name, cooking);
            return (object)new { recipe = name, name = recipe.DisplayName, ingredients = recipe.recipeList,
                quantity = recipe.numberProducedPerCraft };
        }).ToArray();
    }

    private static object Tile(GameLocation location, Point point)
        => new { map_id = location.NameOrUniqueName, x = point.X, y = point.Y };
}
