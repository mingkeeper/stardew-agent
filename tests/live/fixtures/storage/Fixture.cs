using Microsoft.Xna.Framework;
using HarmonyLib;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Objects;

namespace StorageFixture;

public sealed class Fixture : Mod
{
    private static bool blockAfterCraft;
    private static readonly List<Vector2> blockedTiles = [];

    public override void Entry(IModHelper helper)
    {
        new Harmony(ModManifest.UniqueID).Patch(AccessTools.DeclaredMethod(typeof(CraftingRecipe), nameof(CraftingRecipe.consumeIngredients)),
            postfix: new HarmonyMethod(typeof(Fixture), nameof(BlockAfterCraft)));
        string? scenario = null;
        IEnumerator<int>? save = null;
        string? reload = null;
        string? requestPath = Environment.GetEnvironmentVariable("STARDEW_STORAGE_FIXTURE_REQUEST");
        bool warpRequested = false;
        helper.ConsoleCommands.Add("storage_fixture", "Prepare sort, expand or pickup on a disposable farm", (_, args) =>
        {
            scenario = args.FirstOrDefault();
            warpRequested = false;
        });
        helper.Events.GameLoop.UpdateTicked += (_, _) =>
        {
            if (save is not null)
            {
                if (save.MoveNext())
                    return;
                save.Dispose();
                save = null;
                string name = reload!;
                reload = null;
                Game1.ExitToTitle(() =>
                {
                    SaveGame.Load(name);
                    Game1.exitActiveMenu();
                });
                return;
            }
            if (!Context.IsWorldReady || Game1.player.Name is not ("P4Test" or "P8Test" or "P8Guest"))
                return;
            if (scenario is null && requestPath is not null && File.Exists(requestPath))
            {
                scenario = File.ReadAllText(requestPath).Trim();
                File.Delete(requestPath);
                warpRequested = false;
            }
            if (scenario is null)
                return;
            if (scenario == "save_reload" && Context.IsMainPlayer && Constants.SaveFolderName is { } saveName)
            {
                scenario = null;
                reload = saveName;
                save = SaveGame.Save();
                return;
            }
            if (scenario == "peer_leave" && !Context.IsMainPlayer)
            {
                scenario = null;
                Game1.ExitToTitle(null);
                Monitor.Log("Storage fixture ready: peer_leave", LogLevel.Info);
                return;
            }
            bool mine = scenario == "mine_pickup";
            if (mine ? Game1.currentLocation is not MineShaft { mineLevel: 10 } : Game1.currentLocation is not Farm)
            {
                if (!warpRequested)
                {
                    Game1.exitActiveMenu();
                    Game1.options.pauseWhenOutOfFocus = false;
                    if (mine)
                        Game1.enterMine(10);
                    else
                        Game1.warpFarmer("Farm", 64, 17, false);
                    warpRequested = true;
                }
                return;
            }
            string action = scenario;
            scenario = null;
            Prepare(action);
            Monitor.Log($"Storage fixture ready: {action}", LogLevel.Info);
        };
    }

    private static void Prepare(string scenario)
    {
        Game1.exitActiveMenu();
        Game1.options.pauseWhenOutOfFocus = false;
        var player = Game1.player;
        var location = Game1.currentLocation;
        if (scenario == "clear_placement")
        {
            foreach (Vector2 tile in blockedTiles)
                location.Objects.Remove(tile);
            blockedTiles.Clear();
            return;
        }
        if (scenario == "mine_pickup" && location is MineShaft mine)
        {
            var start = mine.tileBeneathLadder;
            var destination = new[] { new Vector2(0, 1), new Vector2(1, 0), new Vector2(-1, 0), new Vector2(0, -1) }
                .Select(offset => start + offset).First(tile => mine.isTilePassable(tile) && !mine.Objects.ContainsKey(tile));
            player.setTileLocation(start);
            FillPickupBag(player);
            SpawnDiamond(mine, destination);
            return;
        }
        if (scenario == "peer_drop")
        {
            player.setTileLocation(new Vector2(64, 23));
            SpawnDiamond(location, new Vector2(65, 17));
            return;
        }
        player.setTileLocation(new Vector2(64, 17));
        while (player.Items.Count < player.maxItems.Value)
            player.Items.Add(null!);
        for (int slot = 0; slot < player.Items.Count; slot++)
            player.Items[slot] = null!;
        var farm = Game1.currentLocation;
        player.Items[0] = ItemRegistry.Create("(T)IridiumRod");
        if (scenario is "peer_pickup_bag" or "peer_far_bag")
        {
            FillPickupBag(player);
            if (scenario == "peer_far_bag")
                player.setTileLocation(new Vector2(52, 17));
            return;
        }
        if (scenario == "peer_bag")
            return;
        if (scenario is "peer_expand_bag" or "peer_ore_bag")
        {
            player.Items[1] = ItemRegistry.Create(scenario == "peer_ore_bag" ? "(O)378" : "(O)145", 6);
            player.Items[2] = ItemRegistry.Create("(O)388", 120);
            player.Items[3] = ItemRegistry.Create("(O)334", 2);
            player.craftingRecipes.TryAdd("Big Chest", 0);
            return;
        }
        for (int x = 62; x <= 64; x++)
            for (int y = 18; y <= 19; y++)
                farm.Objects.Remove(new Vector2(x, y));
        if (scenario == "peer_take")
            Fill(Box(farm, 63), player, ("(O)685", 5, 0));
        if (scenario == "sort")
        {
            var left = Box(farm, 62);
            var right = Box(farm, 63);
            Fill(left, player, ("(O)145", 8, 0), ("(O)378", 3, 2));
            Fill(Box(farm, 64), player, ("(O)685", 22, 0));
            Fill(right, player, ("(O)145", 2, 2), ("(O)378", 9, 0));
            player.Items[1] = ItemRegistry.Create("(O)685", 7);
        }
        if (scenario is "expand" or "blocked")
        {
            var chest = Box(farm, 63);
            chest.modData["mingkeeper.AgentControl/StorageCategory"] = "fish";
            var slots = chest.GetItemsForPlayer(player.UniqueMultiplayerID);
            for (int i = 0; i < chest.GetActualCapacity(); i++)
                slots.Add(ItemRegistry.Create("(O)145", 999));
            player.Items[1] = ItemRegistry.Create("(O)145", 6);
            player.Items[2] = ItemRegistry.Create("(O)388", 120);
            player.Items[3] = ItemRegistry.Create("(O)334", 2);
            player.craftingRecipes.TryAdd("Big Chest", 0);
            blockAfterCraft = scenario == "blocked";
        }
        if (scenario is "pickup" or "protected" or "takeover" or "expiry")
        {
            FillPickupBag(player);
            if (scenario == "takeover")
                player.setTileLocation(new Vector2(56, 17));
            else if (scenario == "expiry")
                player.setTileLocation(new Vector2(50, 17));
            SpawnDiamond(farm, new Vector2(65, 17));
        }
    }

    private static void BlockAfterCraft()
    {
        if (!blockAfterCraft || Game1.currentLocation is not Farm farm)
            return;
        blockAfterCraft = false;
        for (int x = 62; x <= 64; x++)
            for (int y = 18; y <= 19; y++)
            {
                var tile = new Vector2(x, y);
                if (farm.Objects.TryAdd(tile, new Chest(true, tile, "130")))
                    blockedTiles.Add(tile);
            }
    }

    private static void FillPickupBag(Farmer player)
    {
        player.Items[0] = ItemRegistry.Create("(T)IridiumRod");
        for (int i = 1; i < player.maxItems.Value; i++)
            player.Items[i] = ItemRegistry.Create("(O)74");
        player.Items[1] = ItemRegistry.Create("(O)92");
        player.Items[2] = ItemRegistry.Create("(O)388", 999);
        player.Items[3] = ItemRegistry.Create("(O)96");
        player.Money = 500;
        player.trashCanLevel = 4;
    }

    private static void SpawnDiamond(GameLocation location, Vector2 tile)
    {
        foreach (var old in location.debris.Where(drop => drop.item?.QualifiedItemId == "(O)72").ToArray())
            location.debris.Remove(old);
        var drop = Game1.createItemDebris(ItemRegistry.Create("(O)72"), tile * 64, 1, location);
        var chunk = drop.Chunks[0];
        chunk.position.X = tile.X * 64;
        chunk.position.Y = tile.Y * 64;
        chunk.xVelocity.Value = 0;
        chunk.yVelocity.Value = 0;
        chunk.bounces = 3;
        chunk.hasPassedRestingLineOnce.Value = true;
        drop.chunkFinalYLevel = (int)tile.Y * 64;
        drop.chunkFinalYTarget = drop.chunkFinalYLevel;
        drop.movingFinalYLevel = false;
        drop.chunksMoveTowardPlayer = true;
    }

    private static Chest Box(GameLocation farm, int x)
    {
        var tile = new Vector2(x, 18);
        var box = new Chest(true, tile, "130");
        farm.Objects[tile] = box;
        return box;
    }

    private static void Fill(Chest chest, Farmer farmer, params (string Id, int Stack, int Quality)[] items)
    {
        foreach (var item in items)
            chest.GetItemsForPlayer(farmer.UniqueMultiplayerID).Add(ItemRegistry.Create(item.Id, item.Stack, item.Quality));
    }
}
