using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewModdingAPI.Events;
using StardewValley;
using StardewValley.Menus;
using StardewValley.TerrainFeatures;

namespace P6Fixture;

public sealed class Fixture : Mod
{
    private string? command;

    public override void Entry(IModHelper helper)
    {
        helper.ConsoleCommands.Add("p6_fixture", "Prepare isolated test data", (_, args) => command = args.FirstOrDefault());
        helper.Events.GameLoop.UpdateTicked += Tick;
    }

    private void Tick(object? sender, UpdateTickedEventArgs args)
    {
        if (command == "create" && Game1.activeClickableMenu is TitleMenu title)
        {
            command = null;
            Game1.player.Name = "P6Test";
            Game1.player.farmName.Value = "P6Test";
            Game1.player.favoriteThing.Value = "Testing";
            Game1.whichFarm = 0;
            title.createdNewCharacter(true);
            return;
        }
        if (command is null || !Context.IsWorldReady || Game1.player.Name != "P6Test")
            return;
        if (command == "farm_ready" && (Game1.isWarping || Game1.currentLocation.Name != "Farm"))
            return;
        if (command == "carpenter_menu" && (Game1.isWarping || Game1.currentLocation.Name != "ScienceHouse")
            || command == "blacksmith_menu" && (Game1.isWarping || Game1.currentLocation.Name != "Blacksmith"))
            return;
        string action = command;
        command = null;
        var farm = Game1.getFarm();
        var player = Game1.player;
        Game1.options.pauseWhenOutOfFocus = false;
        switch (action)
        {
            case "setup":
                Game1.exitActiveMenu();
                Game1.options.pauseWhenOutOfFocus = false;
                Game1.timeOfDay = 630;
                Game1.warpFarmer("Farm", 64, 15, false);
                var crop = new Crop("472", 64, 16, farm);
                crop.growCompletely();
                var plot = new Vector2(64, 16);
                var machineTile = new Vector2(65, 15);
                farm.Objects.Remove(plot);
                farm.terrainFeatures[plot] = new HoeDirt(1, crop);
                farm.terrainFeatures.Remove(machineTile);
                farm.Objects[machineTile] = (StardewValley.Object)ItemRegistry.Create("(BC)15");
                farm.Objects[machineTile].TileLocation = machineTile;
                player.Items[6] = ItemRegistry.Create("(O)388", 50);
                player.Items[7] = ItemRegistry.Create("(O)368", 5);
                player.Items[8] = ItemRegistry.Create("(O)472", 15);
                player.Money = 500;
                break;
            case "scythe":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 64, 15, false);
                var wheat = new Crop("483", 64, 16, farm);
                wheat.growCompletely();
                farm.terrainFeatures[new Vector2(64, 16)] = new HoeDirt(1, wheat);
                break;
            case "ship_reconnect":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 64, 15, false);
                player.Items[10] = ItemRegistry.Create("(O)342", 2);
                break;
            case "regions":
                farm.greenhouseUnlocked.Value = true;
                if (Game1.getLocationFromName("IslandSouth") is StardewValley.Locations.IslandSouth island)
                    island.westernTurtleMoved.Value = true;
                break;
            case "batch":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 64, 15, false);
                foreach (int x in new[] { 64, 65 })
                {
                    var plotTile = new Vector2(x, 18);
                    farm.terrainFeatures[plotTile] = new HoeDirt(0, farm);
                    farm.Objects.Remove(plotTile);
                }
                player.Stamina = 2;
                break;
            case "clump":
                player.Stamina = player.MaxStamina;
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 64, 15, false);
                var stump = new Vector2(62, 15);
                farm.Objects.Remove(stump);
                farm.terrainFeatures.Remove(stump);
                farm.resourceClumps.Add(new ResourceClump(600, 2, 2, stump));
                break;
            case "machine_full":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 64, 15, false);
                var jarTile = new Vector2(65, 15);
                var jar = (StardewValley.Object)ItemRegistry.Create("(BC)15");
                jar.TileLocation = jarTile;
                jar.heldObject.Value = (StardewValley.Object)ItemRegistry.Create("(O)342");
                jar.readyForHarvest.Value = true;
                farm.Objects[jarTile] = jar;
                for (int index = 0; index < player.maxItems.Value; index++)
                    player.Items[index] = ItemRegistry.Create("(O)388");
                break;
            case "water":
                Game1.exitActiveMenu();
                var can = player.Items.OfType<StardewValley.Tools.WateringCan>().First();
                can.WaterLeft = 0;
                var layer = farm.Map.Layers[0];
                Point? approach = null;
                for (int y = 1; y < layer.LayerHeight - 1 && approach is null; y++)
                    for (int x = 1; x < layer.LayerWidth - 1 && approach is null; x++)
                        if (farm.CanRefillWateringCanOnTile(x, y))
                            foreach (var offset in new[] { new Point(0, 1), new Point(1, 0), new Point(0, -1), new Point(-1, 0) })
                            {
                                var at = new Point(x, y) + offset;
                                if (farm.isTilePassable(new xTile.Dimensions.Location(at.X, at.Y), Game1.viewport)
                                    && !farm.IsTileOccupiedBy(at.ToVector2(), CollisionMask.All, CollisionMask.None, true))
                                {
                                    approach = at;
                                    break;
                                }
                            }
                if (approach is not { } shore)
                    throw new InvalidOperationException("No usable water source in this farm layout.");
                Game1.warpFarmer("Farm", shore.X, shore.Y, false);
                break;
            case "forage":
            case "forage_full":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 64, 15, false);
                var forageTile = new Vector2(63, 15);
                farm.terrainFeatures.Remove(forageTile);
                var forage = (StardewValley.Object)ItemRegistry.Create("(O)16");
                forage.IsSpawnedObject = true;
                forage.TileLocation = forageTile;
                farm.Objects[forageTile] = forage;
                if (action == "forage_full")
                    for (int index = 0; index < player.maxItems.Value; index++)
                        if (player.Items[index] is null || player.Items[index].QualifiedItemId == "(O)16")
                            player.Items[index] = ItemRegistry.Create("(O)388");
                break;
            case "house":
                Game1.warpFarmer("FarmHouse", 5, 7, false);
                break;
            case "farm":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 64, 15, false);
                command = "farm_ready";
                return;
            case "farm_ready":
                Game1.dialogueUp = false;
                player.completelyStopAnimatingOrDoingAction();
                player.forceCanMove();
                Game1.viewportFreeze = false;
                Game1.displayFarmer = true;
                action = "farm";
                break;
            case "kitchen":
                player.HouseUpgradeLevel = 1;
                player.cookingRecipes.TryAdd("Fried Egg", 0);
                player.Items[9] = null!;
                if (Game1.getLocationFromName("FarmHouse") is StardewValley.Locations.FarmHouse house)
                {
                    house.setMapForUpgradeLevel(1);
                    var fridge = house.fridge.Value.Items;
                    fridge.Clear();
                    fridge.Add(ItemRegistry.Create("(O)176", 2));
                    var tile = house.getKitchenStandingSpot();
                    Game1.warpFarmer("FarmHouse", tile.X, tile.Y, false);
                }
                break;
            case "animals":
                var barn = farm.buildings.FirstOrDefault(b => b.buildingType.Value == "Barn");
                if (barn is null)
                {
                    if (!farm.buildStructure("Barn", new Vector2(46, 22), player, out barn, false, true))
                        throw new InvalidOperationException("Could not prepare the test barn.");
                    barn.daysOfConstructionLeft.Value = 0;
                }
                if (barn.GetIndoors() is not AnimalHouse interior)
                    throw new InvalidOperationException("Fixture barn did not expose an animal interior.");
                var cow = new FarmAnimal("White Cow", Game1.player.UniqueMultiplayerID + 1000, player.UniqueMultiplayerID);
                cow.home = barn;
                cow.age.Value = 10;
                cow.currentProduce.Value = "184";
                cow.Position = new Vector2(6 * 64, 6 * 64);
                cow.wasPet.Value = false;
                cow.pauseTimer = 45000;
                interior.Animals.Add(cow.myID.Value, cow);
                interior.animalsThatLiveHere.Add(cow.myID.Value);
                player.Items[6] = ItemRegistry.Create("(O)178", 5);
                player.Items[7] = new StardewValley.Tools.MilkPail();
                Game1.warpFarmer(interior.NameOrUniqueName, 6, 7, false);
                break;
            case "building":
                Game1.exitActiveMenu();
                Game1.warpFarmer("ScienceHouse", 6, 18, false);
                for (int y = 22; y <= 28; y++)
                    for (int x = 58; x <= 65; x++)
                    {
                        var point = new Vector2(x, y);
                        farm.Objects.Remove(point);
                        farm.terrainFeatures.Remove(point);
                    }
                player.Money = 25000;
                player.Items[6] = ItemRegistry.Create("(O)388", 600);
                player.Items[7] = ItemRegistry.Create("(O)390", 300);
                break;
            case "carpenter_menu":
                if (Game1.currentLocation.Name == "ScienceHouse")
                    Game1.activeClickableMenu = new CarpenterMenu("Robin", farm);
                break;
            case "blacksmith":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Blacksmith", 3, 14, false);
                Game1.timeOfDay = 900;
                player.Money = 10000;
                player.Items[6] = ItemRegistry.Create("(O)334", 5);
                break;
            case "blacksmith_collect":
                Game1.exitActiveMenu();
                Game1.timeOfDay = 900;
                var shop = Game1.getLocationFromName("Blacksmith");
                var actionLayer = shop.Map.GetLayer("Buildings");
                var counter = Enumerable.Range(0, actionLayer.LayerWidth)
                    .SelectMany(x => Enumerable.Range(0, actionLayer.LayerHeight).Select(y => new Point(x, y)))
                    .First(point => shop.doesTileHaveProperty(point.X, point.Y, "Action", "Buildings", false) == "Blacksmith");
                Game1.warpFarmer("Blacksmith", counter.X, counter.Y + 1, false);
                break;
            case "blacksmith_menu":
                if (Game1.currentLocation.Name == "Blacksmith")
                    Utility.TryOpenShopMenu("ClintUpgrade", "Clint", false);
                break;
            case "clear":
                Game1.warpFarmer("Farm", 64, 15, false);
                var twig = new Vector2(63, 15);
                farm.terrainFeatures.Remove(twig);
                farm.Objects[twig] = (StardewValley.Object)ItemRegistry.Create("(O)294");
                farm.Objects[twig].TileLocation = twig;
                break;
            case "chest_place":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 43, 24, false);
                farm.removeObjectsAndSpawned(42, 23, 33, 5);
                foreach (int x in new[] { 44, 50, 56, 62, 68 })
                    farm.terrainFeatures[new Vector2(x, 24)] = new Tree("1", Tree.treeStage);
                var occupied = new Vector2(55, 26);
                var chestObstacle = (StardewValley.Object)ItemRegistry.Create("(BC)15");
                chestObstacle.TileLocation = occupied;
                farm.Objects[occupied] = chestObstacle;
                player.Stamina = player.MaxStamina;
                break;
            case "fertilizer_retry":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 64, 15, false);
                foreach (var tile in new[] { new Vector2(64, 16), new Vector2(63, 15) })
                {
                    farm.Objects.Remove(tile);
                    farm.terrainFeatures[tile] = new HoeDirt(0, farm);
                }
                player.Items[7] = ItemRegistry.Create("(O)368");
                break;
            case "weeds":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 64, 15, false);
                player.Items[4] = ItemRegistry.Create("(W)47");
                foreach (var tile in new[] { new Vector2(63, 15), new Vector2(63, 16), new Vector2(64, 16) })
                {
                    farm.Objects.Remove(tile);
                    farm.terrainFeatures.Remove(tile);
                }
                foreach (var tile in new[] { new Vector2(63, 15), new Vector2(63, 16) })
                    farm.Objects[tile] = new StardewValley.Object("674", 1) { TileLocation = tile };
                farm.terrainFeatures[new Vector2(64, 16)] = new Grass(1, 1);
                break;
            case "scythe_sweep":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 64, 15, false);
                player.Items[4] = ItemRegistry.Create("(W)47");
                foreach (var tile in new[] { new Vector2(63, 16), new Vector2(64, 16),
                             new Vector2(65, 16), new Vector2(70, 20) })
                {
                    farm.terrainFeatures.Remove(tile);
                    farm.Objects[tile] = new StardewValley.Object("674", 1) { TileLocation = tile };
                }
                break;
        }
        Monitor.Log($"P6 fixture {action} completed", LogLevel.Info);
    }
}
