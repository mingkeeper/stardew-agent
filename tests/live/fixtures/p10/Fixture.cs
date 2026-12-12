using System.Reflection;
using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewModdingAPI.Events;
using StardewValley;
using StardewValley.Characters;
using StardewValley.Menus;

namespace P10Fixture;

public sealed class Fixture : Mod
{
    private const string PlayerName = "P10Test";
    private readonly string? request = Environment.GetEnvironmentVariable("STARDEW_P10_FIXTURE_REQUEST");

    public override void Entry(IModHelper helper)
    {
        helper.Events.GameLoop.UpdateTicked += (_, _) => Tick();
        helper.Events.Content.AssetRequested += (_, e) =>
        {
            if (e.NameWithoutLocale.IsEquivalentTo("Data/Mail"))
                e.Edit(asset => asset.AsDictionary<string, string>().Data["stardew_agent_p10_pages"] =
                    string.Join("^", Enumerable.Repeat("This is a line from the P10 pagination fixture.", 60)));
        };
    }

    private void Tick()
    {
        if (request is null || !File.Exists(request) || Game1.isWarping)
            return;
        string action = File.ReadAllText(request).Trim();
        if (!Context.IsWorldReady)
        {
            if (action == "create" && Game1.activeClickableMenu is TitleMenu title)
            {
                File.Delete(request);
                Game1.player.Name = PlayerName;
                Game1.player.farmName.Value = PlayerName;
                Game1.player.favoriteThing.Value = "Testing";
                Game1.whichFarm = 0;
                title.createdNewCharacter(true);
                Game1.options.pauseWhenOutOfFocus = false;
            }
            return;
        }
        if (Game1.player.Name != PlayerName)
            return;
        File.Delete(request);
        Game1.options.pauseWhenOutOfFocus = false;
        var player = Game1.player;
        if (action is "house" or "farm" or "saloon" or "museum" or "forge" or "bus" or "boat" or "fair" or "egg_festival")
        {
            if (Game1.currentMinigame is { } minigame && minigame.forceQuit())
                Game1.currentMinigame = null;
            if (Game1.currentLocation.currentEvent is { isFestival: false } previous)
                previous.skipEvent();
            Game1.exitActiveMenu();
            Game1.dialogueUp = false;
            Game1.afterDialogues = null;
            Game1.currentObjectDialogue.Clear();
            player.forceCanMove();
            foreach (string map in new[] { "Farm", "FarmHouse", "Town", "Saloon", "ArchaeologyHouse", "BusStop", "Caldera", "BoatTunnel", "IslandSouth", "Desert" })
            {
                string asset = $"Data/Events/{map}";
                if (Helper.GameContent.DoesAssetExist<Dictionary<string, string>>(Helper.GameContent.ParseAssetName(asset)))
                    foreach (string key in Game1.content.Load<Dictionary<string, string>>(asset).Keys)
                        player.eventsSeen.Add(key.Split('/')[0]);
            }
        }
        switch (action)
        {
            case "house":
                Game1.exitActiveMenu();
                player.Items[0] = ItemRegistry.Create("(F)0");
                player.Items[1] = ItemRegistry.Create("(F)0");
                player.Items[2] = ItemRegistry.Create("(FL)77");
                player.Items[3] = ItemRegistry.Create("(WP)20");
                player.Items[4] = ItemRegistry.Create("(F)1602");
                Game1.warpFarmer("FarmHouse", 5, 8, false);
                break;
            case "farm":
                Game1.warpFarmer("Farm", 64, 15, false);
                break;
            case "horse":
                var tile = player.TilePoint + new Point(1, 0);
                var horse = new Horse(Guid.NewGuid(), tile.X, tile.Y) { Name = "P10Horse", currentLocation = Game1.currentLocation };
                Game1.currentLocation.characters.Add(horse);
                break;
            case "mail":
                player.mailbox.Clear();
                player.mailbox.Add("spring_2_1");
                break;
            case "mail_pages":
                player.mailbox.Clear();
                player.mailbox.Add("stardew_agent_p10_pages");
                break;
            case "saloon":
                player.hasSkullKey = false;
                player.jotpkProgress.Value = null;
                Game1.warpFarmer("Saloon", 18, 13, false);
                break;
            case "skull_key":
                player.hasSkullKey = true;
                break;
            case "museum":
                player.Items[0] = ItemRegistry.Create("(O)60", 2);
                player.Items[1] = ItemRegistry.Create("(O)62", 2);
                Game1.warpFarmer("ArchaeologyHouse", 3, 9, false);
                break;
            case "forge":
                Game1.exitActiveMenu();
                player.Items[0] = ItemRegistry.Create("(W)4");
                player.Items[1] = ItemRegistry.Create("(O)64", 2);
                player.Items[2] = null!;
                Game1.warpFarmer("Caldera", 22, 22, false);
                break;
            case "shards":
                player.Items[2] = ItemRegistry.Create("(O)848", 30);
                break;
            case "bus":
                player.Money = 2000;
                Game1.timeOfDay = 1100;
                player.mailReceived.Remove("ccVault");
                Game1.warpFarmer("BusStop", 10, 10, false);
                break;
            case "bus_unlocked":
                player.mailReceived.Add("ccVault");
                var pam = Game1.getCharacterFromName("Pam");
                if (pam is not null)
                    Game1.warpCharacter(pam, "BusStop", new Vector2(21, 10));
                break;
            case "bus_no_driver":
                Game1.netWorldState.Value.canDriveYourselfToday.Value = false;
                if (Game1.getCharacterFromName("Pam") is { } driver)
                    Game1.warpCharacter(driver, "Town", new Vector2(44, 57));
                break;
            case "minecart_unlocked":
                player.mailReceived.Add("ccBoilerRoom");
                break;
            case "boat":
                player.Money = 2000;
                player.mailReceived.Add("willyBoatTicketMachine");
                player.mailReceived.Add("willyBoatHull");
                player.mailReceived.Add("willyBoatAnchor");
                player.mailReceived.Add("willyBoatFixed");
                player.mailReceived.Add("seenBoatJourney");
                Game1.warpFarmer("BoatTunnel", 7, 9, false);
                break;
            case "fair":
                Game1.season = Season.Fall;
                Game1.dayOfMonth = 16;
                Game1.timeOfDay = 1000;
                player.Money = 2000;
                Game1.warpFarmer("Town", 9, 56, false);
                break;
            case "egg_festival":
                Game1.season = Season.Spring;
                Game1.dayOfMonth = 13;
                Game1.timeOfDay = 1000;
                Game1.warpFarmer("Town", 9, 56, false);
                break;
            case "spring13_farm":
                Game1.season = Season.Spring;
                Game1.dayOfMonth = 13;
                Game1.timeOfDay = 1000;
                var farm = Game1.getFarm();
                foreach (var plot in new[] { new Vector2(63, 18), new Vector2(64, 18) })
                {
                    farm.Objects.Remove(plot);
                    farm.terrainFeatures.Remove(plot);
                }
                Game1.warpFarmer("Farm", 64, 15, false);
                break;
            case "fair_start" or "egg_start":
                if (Game1.currentLocation.Name == "Town" && !Game1.isFestival()
                    && Event.tryToLoadFestival(action == "fair_start" ? "fall16" : "spring13", out var festival))
                    Game1.currentLocation.startEvent(festival);
                break;
            case "fair_tokens" when Game1.currentLocation.currentEvent?.id == "festival_fall16":
                player.festivalScore = 200;
                break;
            case "takeover":
                RaiseTakeover();
                break;
            default:
                if (!action.StartsWith("stand ", StringComparison.Ordinal))
                    throw new InvalidOperationException($"Unsupported P10 fixture action {action}");
                var coordinates = action.Split(' ');
                player.setTileLocation(new Vector2(int.Parse(coordinates[1]), int.Parse(coordinates[2])));
                break;
        }
        Monitor.Log($"P10 fixture ready: {action}", LogLevel.Info);
    }

    private void RaiseTakeover()
    {
        const BindingFlags fields = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
        var input = Helper.Events.Input;
        var manager = input.GetType().BaseType!.GetField("EventManager", fields)!.GetValue(input)!;
        var pressed = manager.GetType().GetField("ButtonPressed", fields)!.GetValue(manager)!;
        var args = typeof(ButtonPressedEventArgs).GetConstructors(fields).Single()
            .Invoke([SButton.F8, Helper.Input.GetCursorPosition(), null]);
        pressed.GetType().GetMethod("Raise", fields, null, [typeof(ButtonPressedEventArgs)], null)!.Invoke(pressed, [args]);
    }
}
