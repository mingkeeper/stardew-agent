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
        string action = command;
        command = null;
        var farm = Game1.getFarm();
        var player = Game1.player;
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
            case "house":
                Game1.warpFarmer("FarmHouse", 5, 7, false);
                break;
            case "farm":
                Game1.exitActiveMenu();
                Game1.warpFarmer("Farm", 64, 15, false);
                break;
            case "kitchen":
                player.HouseUpgradeLevel = 1;
                player.cookingRecipes.TryAdd("Fried Egg", 0);
                player.Items[9] = ItemRegistry.Create("(O)176", 2);
                if (Game1.getLocationFromName("FarmHouse") is StardewValley.Locations.FarmHouse house)
                {
                    house.setMapForUpgradeLevel(1);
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
        }
        Monitor.Log($"P6 fixture {action} completed", LogLevel.Info);
    }
}
