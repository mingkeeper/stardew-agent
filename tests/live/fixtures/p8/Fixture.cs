using System.Reflection;
using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewModdingAPI.Events;
using StardewValley;
using StardewValley.Menus;
using StardewValley.Network;
using StardewValley.Objects;

namespace P8Fixture;

public sealed class Fixture : Mod
{
    private volatile string? command;
    private readonly string? requestPath = Environment.GetEnvironmentVariable("STARDEW_P8_FIXTURE_REQUEST");
    private Point shore;
    private bool treasureNext;
    private Point potSite;

    public override void Entry(IModHelper helper)
    {
        helper.ConsoleCommands.Add("p8_fixture", "Prepare the disposable P8 save", (_, args) => command = args.FirstOrDefault());
        helper.Events.GameLoop.UpdateTicked += Tick;
    }

    private void Tick(object? sender, UpdateTickedEventArgs args)
    {
        if (command == "create" && Game1.activeClickableMenu is TitleMenu title)
        {
            command = null;
            Game1.player.Name = "P8Test";
            Game1.player.farmName.Value = "P8Test";
            Game1.player.favoriteThing.Value = "Testing";
            Game1.whichFarm = 0;
            title.createdNewCharacter(true);
            return;
        }
        if (!Context.IsWorldReady || Game1.player.Name != "P8Test" || Game1.isWarping)
            return;
        if (treasureNext && Game1.activeClickableMenu is BobberBar bar)
        {
            // The game still generates the chest contents and opens its own receiving menu.
            Helper.Reflection.GetField<bool>(bar, "treasureCaught").SetValue(true);
            treasureNext = false;
        }
        if (command is null && requestPath is not null && File.Exists(requestPath))
        {
            command = File.ReadAllText(requestPath).Trim();
            File.Delete(requestPath);
        }
        if (command is not { } action)
            return;
        command = null;
        var player = Game1.player;
        Game1.options.pauseWhenOutOfFocus = false;
        switch (action)
        {
            case "host":
                if (!Context.IsMultiplayer)
                {
                    Game1.multiplayerMode = Game1.multiplayerServer;
                    Game1.server = new GameServer(false);
                    Game1.server.startServer();
                    Game1.server.initializeHost();
                }
                if (!Context.IsMultiplayer || !Context.IsMainPlayer)
                    throw new InvalidOperationException("The test save did not start a co-op host session");
                break;
            case "farmhouse":
                Game1.warpFarmer("FarmHouse", 3, 8, false);
                break;
            case "shore":
                if (Game1.activeClickableMenu is ItemGrabMenu)
                    Game1.exitActiveMenu();
                var beach = Game1.getLocationFromName("Beach");
                shore = FindShore(beach);
                Game1.timeOfDay = 830;
                player.Stamina = player.MaxStamina;
                player.fishingLevel.Value = 8;
                player.experiencePoints[Farmer.fishingSkill] = 7500;
                player.Items[0] = ItemRegistry.Create("(T)TrainingRod");
                player.Items[1] = ItemRegistry.Create("(T)IridiumRod");
                player.Items[2] = ItemRegistry.Create("(O)685", 30);
                player.Items[3] = ItemRegistry.Create("(O)694", 2);
                player.Items[4] = ItemRegistry.Create("(O)710", 2);
                for (int slot = 5; slot < player.maxItems.Value; slot++)
                    player.Items[slot] = null!;
                Game1.warpFarmer("Beach", shore.X, shore.Y, false);
                break;
            case "treasure_next":
                treasureNext = true;
                break;
            case "dismiss_test_menu":
                Game1.exitActiveMenu();
                break;
            case "fill_bag":
                for (int slot = 5; slot < player.maxItems.Value; slot++)
                    player.Items[slot] = ItemRegistry.Create("(O)388");
                break;
            case "fill_bag_with_sap":
                for (int slot = 5; slot < player.maxItems.Value; slot++)
                    player.Items[slot] = ItemRegistry.Create("(O)96");
                player.Items[5] = ItemRegistry.Create("(O)92");
                player.Items[6] = ItemRegistry.Create("(O)388", 999);
                player.trashCanLevel = 4;
                break;
            case "pot_site":
                potSite = FindShore(Game1.getLocationFromName("Beach"), forPot: true);
                Game1.warpFarmer("Beach", potSite.X, potSite.Y, false);
                break;
            case "pot_day":
                var tile = (potSite + new Point(0, 1)).ToVector2();
                ((CrabPot)Game1.currentLocation.Objects[tile]).DayUpdate();
                break;
            case "takeover":
                // Dispatch the same SMAPI button event on the game thread without depending on OS focus.
                RaiseTakeover();
                break;
            case "ground_manual_step":
                player.setTileLocation(new Vector2(65, 17));
                break;
        }
        Monitor.Log($"fixture {action} completed shore={shore.X},{shore.Y}", LogLevel.Info);
    }

    private void RaiseTakeover()
    {
        const BindingFlags fields = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
        var inputEvents = Helper.Events.Input;
        var manager = inputEvents.GetType().BaseType!.GetField("EventManager", fields)!.GetValue(inputEvents)!;
        var pressed = manager.GetType().GetField("ButtonPressed", fields)!.GetValue(manager)!;
        var args = typeof(ButtonPressedEventArgs).GetConstructors(fields).Single()
            .Invoke([SButton.F8, Helper.Input.GetCursorPosition(), null]);
        pressed.GetType().GetMethod("Raise", fields, null, [typeof(ButtonPressedEventArgs)], null)!
            .Invoke(pressed, [args]);
    }

    private static Point FindShore(GameLocation beach, bool forPot = false)
    {
        var layer = beach.Map.Layers[0];
        for (int y = 20; y < layer.LayerHeight - 6; y++)
        {
            for (int x = 3; x < layer.LayerWidth - 3; x++)
            {
                var stand = new Vector2(x, y);
                if (!beach.isTilePassable(stand) || beach.Objects.ContainsKey(stand)
                    || !beach.isTilePassable(stand + Vector2.UnitX))
                    continue;
                if (forPot ? CrabPot.IsValidCrabPotLocationTile(beach, x, y + 1)
                    : Enumerable.Range(4, 3).All(dy => beach.isTileFishable(x, y + dy)))
                    return new Point(x, y);
            }
        }
        throw new InvalidOperationException($"No suitable Beach tile for {(forPot ? "crab pots" : "fishing")}");
    }
}
