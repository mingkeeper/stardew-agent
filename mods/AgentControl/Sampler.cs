using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.TerrainFeatures;
using StardewValley.Objects;
using StardewValley.Locations;
using StardewValley.Tools;

namespace AgentControl;

/// <summary>协议常量；Python 端按同名约定解析。</summary>
internal static class Protocol
{
    public const int SchemaVersion = 1;
}

/// <summary>
/// 一次游戏更新内的只读采样。
///
/// 采样只在 <c>UpdateTicked</c> 里执行，所有字段都读自同一帧，因此响应里不带任何
/// “补读”或跨请求拼接。这里只读 <see cref="Game1"/> 与当前地图对象，不调用任何会
/// 改变游戏状态的方法（不移动、不使用道具、不写存档）。
/// </summary>
internal static class Sampler
{
    private static readonly string[] FacingNames = ["up", "right", "down", "left"];

    private static List<object> SampleTiles(GameLocation location, Farmer player, Point origin, JObject request)
    {
        int radius = ClampRadius(request.Value<int?>("radius") ?? 2);
        int maxX = location.Map.Layers[0].LayerWidth;
        int maxY = location.Map.Layers[0].LayerHeight;

        var tiles = new List<object>();
        var seen = new HashSet<(int X, int Y)>();

        int px = origin.X;
        int py = origin.Y;
        for (int y = py - radius; y <= py + radius; y++)
        {
            for (int x = px - radius; x <= px + radius; x++)
            {
                if (x < 0 || y < 0 || x >= maxX || y >= maxY)
                    continue;
                seen.Add((x, y));
                tiles.Add(DescribeTile(location, player, x, y, source: "radius"));
            }
        }

        // 定点目标：与半径内同帧采样；已在半径内的格不重复。
        if (request["targets"] is JArray targets)
        {
            foreach (var entry in targets)
            {
                (int x, int y)? pair = ParseTarget(entry);
                if (pair is null || !seen.Add((pair.Value.x, pair.Value.y)))
                    continue;
                if (pair.Value.x < 0 || pair.Value.y < 0 || pair.Value.x >= maxX || pair.Value.y >= maxY)
                {
                    tiles.Add(new
                    {
                        map_id = location.NameOrUniqueName,
                        x = pair.Value.x,
                        y = pair.Value.y,
                        source = "target",
                        in_bounds = false,
                    });
                    continue;
                }
                tiles.Add(DescribeTile(location, player, pair.Value.x, pair.Value.y, source: "target"));
            }
        }

        return tiles;
    }

    public static object Sample(GameLocation location, Farmer player, JObject request, string bridgeBuild, string sessionId, int seq, int controlEpoch, MenuState menus, object? fishing, SpecialWorld special, object? mineSurvival, object[] isolatedNodeRoutes, object[] engagementNodeRoutes, object[] ladderRoutes, object[] targetRoutes, string[]? allowedActions)
    {
        Point origin = player.TilePoint;
        var tiles = SampleTiles(location, player, origin, request);

        var inventory = new List<object>();
        var items = player.Items;
        for (int slot = 0; slot < items.Count; slot++)
        {
            var item = items[slot];
            if (item is null)
                continue;
            inventory.Add(new
            {
                slot,
                item_id = SafeQualifiedId(item),
                qualified_item_id = SafeQualifiedId(item),
                name = SafeDisplayName(item),
                quantity = item.Stack,
                quality = item.Quality,
                max_stack = item.maximumStackSize(),
                category = Storage.Category(item),
                fishing_rod = item is FishingRod rod ? FishingController.DescribeRod(rod) : null,
            });
        }

        return new
        {
            schema = Protocol.SchemaVersion,
            op = "observe",
            ok = true,
            bridge = bridgeBuild,
            session_id = sessionId,
            control_epoch = controlEpoch,
            action_protocol = 1,
            allowed_actions = allowedActions,
            extra_actions = Context.IsMultiplayer ? Array.Empty<string>() : Navigation.Commands.Concat(Economy.Commands).Concat(Homestead.Commands).Concat(FishingController.Commands).Concat(Control.StorageActions).Concat(MineWorld.Commands).Concat(SocialWorld.Commands).Concat(SpecialWorld.Commands).Append(MineSurvival.Command).Append(FarmOperations.Command).Append(IslandWalnuts.ActionCommand).ToArray(),
            mine_survival = mineSurvival,
            special = Context.IsMultiplayer ? null : special.Snapshot(location, player, menus),
            seq,
            save_key = Game1.uniqueIDForThisGame.ToString(),
            sampled_utc = DateTime.UtcNow.ToString("O"),
            world_ready = Context.IsWorldReady,
            player = new
            {
                farmer_id = player.Name,
                unique_multiplayer_id = player.UniqueMultiplayerID.ToString(),
                map_id = location.NameOrUniqueName,
                location_name = location.Name,
                x = origin.X,
                y = origin.Y,
                pixel_x = (int)player.Position.X,
                pixel_y = (int)player.Position.Y,
                facing = player.FacingDirection is >= 0 and < 4 ? FacingNames[player.FacingDirection] : null,
                energy = (double)player.Stamina,
                max_energy = player.MaxStamina,
                health = player.health,
                max_health = player.maxHealth,
                current_tool_slot = player.CurrentToolIndex,
                watering_can_water = (player.CurrentTool as WateringCan)?.WaterLeft
                    ?? player.Items.OfType<WateringCan>().FirstOrDefault()?.WaterLeft,
            },
            game_date = Game1.Date is null ? null : new
            {
                season = Game1.currentSeason,
                day = Game1.dayOfMonth,
                year = Game1.year,
                text = $"{Game1.currentSeason} {Game1.dayOfMonth}, Year {Game1.year}",
            },
            game_time = Game1.timeOfDay,
            menu = Game1.activeClickableMenu?.GetType().Name,
            menu_state = menus.Read(),
            social = SocialWorld.Snapshot(location, player, menus.Read(eventOptions: true)),
            fishing,
            storage = Storage.Observe(location, player),
            mining = MineWorld.Snapshot(location, player, isolatedNodeRoutes, engagementNodeRoutes, ladderRoutes, targetRoutes),
            pickups = BackpackPickup.Observe(location, player.StandingPixel, includeWoodSource: !Context.IsMultiplayer).ToArray(),
            wood_pickups = Context.IsMultiplayer ? null : WoodProvenance.Observation(),
            exits = Navigation.Exits(location).Select(exit => exit.Snapshot()).ToArray(),
            interactions = Navigation.Interactions(location).Select(interaction => interaction.Snapshot(location)).ToArray(),
            inventory,
            inventory_capacity = player.maxItems.Value,
            wallet = player.Money,
            equipment = Economy.Equipment(player),
            tiles,
        };
    }

    private static int ClampRadius(int radius) => Math.Clamp(radius, 1, 16);

    private static (int x, int y)? ParseTarget(JToken entry)
    {
        if (entry is JArray pair && pair.Count == 2)
            return ((int)pair[0]!, (int)pair[1]!);
        if (entry is JObject obj && obj["x"] is not null && obj["y"] is not null)
            return ((int)obj["x"]!, (int)obj["y"]!);
        return null;
    }

    private static object DescribeTile(GameLocation location, Farmer player, int x, int y, string source)
    {
        Vector2 tile = new(x, y);
        var terrain = location.terrainFeatures.TryGetValue(tile, out var feature) ? feature : null;
        var hoeDirt = terrain as HoeDirt;
        bool water = IsWater(location, x, y);
        bool? walkable = SafePassable(location, tile);
        var objects = new List<object>();
        if (location.Objects.TryGetValue(tile, out var obj) && obj is not null)
            objects.Add(new { item_id = SafeQualifiedId(obj), name = SafeDisplayName(obj), quantity = obj.Stack });
        bool hasBigBuilding = location.getBuildingAt(tile) is not null;
        bool hasLargeTerrain = location.largeTerrainFeatures.Any(f => f.Tile == tile);
        bool hasGrass = terrain is Grass;
        bool hasObject = objects.Count > 0;

        string kind;
        if (hoeDirt is not null)
            kind = "soil";
        else if (water)
            kind = "water";
        else if (hasObject || hasBigBuilding || hasLargeTerrain || terrain is Tree or FruitTree or Bush)
            kind = "obstacle";
        else if (hasGrass || string.Equals(location.doesTileHaveProperty(x, y, "Type", "Back"), "Grass", StringComparison.OrdinalIgnoreCase))
            kind = "grass";
        else
            kind = "unknown";

        bool? tillable;
        switch (kind)
        {
            case "soil":
                // 已耕格不再“可耕”，但仍是农田，明确为 false 而不是未知。
                tillable = false;
                break;
            case "obstacle":
            case "water":
                tillable = false;
                break;
            case "grass":
                // 有草的地块要先割草才能锄；这里既不能保证也不否认，保持未知。
                tillable = null;
                break;
            default:
                bool diggable = location.doesTileHaveProperty(x, y, "Diggable", "Back", false) is not null;
                bool occupied = hasObject || hasLargeTerrain || hasBigBuilding || terrain is not null;
                tillable = diggable && !occupied;
                break;
        }

        Crop? crop = hoeDirt?.crop;
        object? cropInfo = null;
        bool? watered = null;
        if (hoeDirt is not null)
        {
            watered = hoeDirt.isWatered();
            if (crop is not null)
            {
                cropInfo = new
                {
                    seed_id = crop.netSeedIndex?.Value,
                    harvest_id = crop.indexOfHarvest?.Value,
                    growth_stage = crop.currentPhase?.Value,
                    dead = crop.dead?.Value,
                    forage = crop.forageCrop?.Value,
                    forage_crop_id = crop.forageCrop?.Value == true ? crop.whichForageCrop.Value : null,
                    fully_grown = hoeDirt?.readyForHarvest(),
                };
            }
        }

        var clump = location.resourceClumps.FirstOrDefault(candidate => candidate.occupiesTile(x, y));
        Point point = new(x, y);
        bool? routePassable = location is Farm or MineShaft
            ? Control.ObserveRoutePassable(location, player, point, obj) : null;
        return new
        {
            map_id = location.NameOrUniqueName,
            x,
            y,
            source,
            in_bounds = true,
            kind,
            tillable,
            walkable,
            fishable = location.isTileFishable(x, y),
            crab_pot = obj is CrabPot pot ? FishingController.DescribePot(pot) : null,
            watered,
            has_hoe_dirt = hoeDirt is not null,
            crop = cropInfo,
            objects,
            building = hasBigBuilding,
            large_terrain = hasLargeTerrain,
            terrain_type = terrain?.GetType().Name,
            obstacle = Homestead.ClearKind(obj, terrain, clump),
            route_passable = routePassable,
            route_clearance = routePassable == false && kind == "obstacle"
                ? Homestead.RouteClearance(location, player, point, obj, terrain, clump, routePassable) : null,
            water_source = location.CanRefillWateringCanOnTile(x, y),
        };
    }

    private static bool IsWater(GameLocation location, int x, int y)
    {
        string? water = location.doesTileHaveProperty(x, y, "Water", "Back", false);
        return water is not null && water != "F";
    }

    private static bool? SafePassable(GameLocation location, Vector2 tile)
    {
        try
        {
            return location.isTilePassable(tile);
        }
        catch (Exception)
        {
            return null;
        }
    }

    private static string? SafeQualifiedId(Item? item)
    {
        try
        {
            return item?.QualifiedItemId;
        }
        catch (Exception)
        {
            return null;
        }
    }

    private static string? SafeDisplayName(Item? item)
    {
        try
        {
            return item?.DisplayName;
        }
        catch (Exception)
        {
            return null;
        }
    }
}
