using System.Reflection;
using Microsoft.Xna.Framework;
using Microsoft.Xna.Framework.Graphics;
using StardewModdingAPI;
using StardewModdingAPI.Events;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Quests;
using StardewValley.Characters;
using StardewValley.SpecialOrders;
using StardewValley.SpecialOrders.Objectives;

namespace P7Fixture;

public sealed class Fixture : Mod
{
    private readonly string? request = Environment.GetEnvironmentVariable("STARDEW_P7_FIXTURE_REQUEST");
    private bool create;
    private string? load;
    private string? pending;
    private SpecialOrder? specialOrder;

    public override void Entry(IModHelper helper)
    {
        helper.ConsoleCommands.Add("p7_fixture_create", "Create the isolated P7 test save", (_, _) => create = true);
        helper.ConsoleCommands.Add("p7_fixture_load", "Load a named isolated P7Test save folder", (_, args) =>
        {
            if (args is [var name] && name.StartsWith("P7Test_", StringComparison.Ordinal) && name.Length > 7 && name[7..].All(char.IsDigit))
                load = name;
        });
        helper.Events.GameLoop.UpdateTicked += (_, _) => Tick();
    }

    private void Tick()
    {
        if (load is { } save && Game1.activeClickableMenu is TitleMenu)
        {
            load = null;
            SaveGame.Load(save);
            Game1.exitActiveMenu();
            return;
        }
        if (create && Game1.activeClickableMenu is TitleMenu title)
        {
            create = false;
            Game1.player.Name = "P7Test";
            Game1.player.farmName.Value = "P7Test";
            Game1.player.favoriteThing.Value = "Testing";
            Game1.whichFarm = 0;
            title.createdNewCharacter(true);
            return;
        }
        if (!Context.IsWorldReady || Game1.player.Name != "P7Test" || Game1.isWarping
            || request is null || !File.Exists(request))
            return;
        var player = Game1.player;
        Game1.options.pauseWhenOutOfFocus = false;
        string action = File.ReadAllText(request).Trim();
        if (pending == action)
        {
            pending = null;
            switch (action)
            {
                case "social":
                    if (Game1.currentLocation.NameOrUniqueName != "Town")
                    {
                        pending = action;
                        return;
                    }
                    PrepareAbigail();
                    break;
                case "board":
                    Game1.activeClickableMenu = new Billboard(true);
                    break;
                case "joja":
                    Game1.activeClickableMenu = new JojaCDMenu(Game1.content.Load<Texture2D>("LooseSprites\\JojaCDForm"));
                    break;
            }
            File.Delete(request);
            return;
        }
        if (action is "ticket_takeover_before" or "ticket_takeover_after")
        {
            if (Game1.currentLocation is not BoatTunnel || (action == "ticket_takeover_before"
                ? Game1.activeClickableMenu is not DialogueBox || player.Money != 2500
                : !Game1.eventUp || player.Money != 1500))
                return;
            RaiseTakeover();
            File.Delete(request);
            return;
        }
        if (action != "takeover" && Game1.activeClickableMenu is not null)
            Game1.exitActiveMenu();
        if (action is "social" or "bundle" or "joja" or "boat")
        {
            player.forceCanMove();
            switch (action)
            {
                case "social":
                    Game1.timeOfDay = 1000;
                    Game1.warpFarmer("Town", 42, 57, false);
                    break;
                case "bundle":
                    player.eventsSeen.Add("191393");
                    player.mailReceived.Add("canReadJunimoText");
                    player.mailReceived.Remove("JojaMember");
                    player.mailReceived.Remove("ccDoorUnlock");
                    player.Items[4] = ItemRegistry.Create("(O)24", 3);
                    player.Items[5] = ItemRegistry.Create("(O)188", 3);
                    var bundles = Game1.netWorldState.Value.Bundles.FieldDict;
                    for (int i = 0; i < bundles[13].Count; i++)
                        bundles[13][i] = true;
                    for (int i = 0; i < bundles[0].Count; i++)
                        bundles[0][i] = false;
                    Game1.warpFarmer("Town", 42, 57, false);
                    break;
                case "joja":
                    player.mailReceived.Add("JojaMember");
                    player.Money = 50000;
                    Game1.warpFarmer("JojaMart", 10, 14, false);
                    break;
                case "boat":
                    player.mailReceived.Add("willyBackRoomInvitation");
                    player.mailReceived.Add("willyBoatFixed");
                    player.mailReceived.Add("willyBoatTicketMachine");
                    player.mailReceived.Add("seenBoatJourney");
                    player.Money = 2500;
                    Game1.warpFarmer("BoatTunnel", 6, 12, false);
                    break;
            }
            pending = action;
            return;
        }
        switch (action)
        {
            case "bundle_unlock":
                player.mailReceived.Add("ccDoorUnlock");
                break;
            case "board":
                foreach (var quest in player.questLog.Where(quest => quest.dailyQuest.Value).ToArray())
                    player.questLog.Remove(quest);
                player.acceptedDailyQuest.Value = false;
                var delivery = new ItemDeliveryQuest("Abigail", "(O)24", "P7 delivery", "Deliver two parsnips.",
                    "Strings\\UI:AcceptQuest", "Thanks for the parsnips.");
                delivery.number.Value = 2;
                delivery.moneyReward.Value = 105;
                delivery.parts.Add(new DescriptionElement("Strings\\UI:AcceptQuest"));
                delivery.dialogueparts.Add(new DescriptionElement("Strings\\UI:AcceptQuest"));
                Game1.netWorldState.Value.SetQuestOfTheDay(delivery);
                pending = action;
                return;
            case "locked":
                player.mailReceived.Remove("willyBoatFixed");
                player.mailReceived.Remove("willyBoatTicketMachine");
                player.mailReceived.Remove("willyBackRoomInvitation");
                break;
            case "letter":
                player.removeQuest("26");
                Game1.activeClickableMenu = new LetterViewerMenu("Test letter.^%item quest 26 %%", "p7-test");
                break;
            case "takeover":
                RaiseTakeover();
                break;
            case "distant_npc":
                PrepareAbigail(6);
                break;
            case "npc_warp":
                Game1.warpCharacter(Game1.getCharacterFromName("Abigail"), "SeedShop", new Vector2(6, 17));
                break;
            case "player_warp":
                Game1.warpFarmer("Farm", 64, 15, false);
                break;
            case "sleeping":
                Game1.getCharacterFromName("Abigail").isSleeping.Value = true;
                break;
            case "mounted":
                Game1.getCharacterFromName("Abigail").isSleeping.Value = false;
                var horse = new Horse(Guid.NewGuid(), player.TilePoint.X, player.TilePoint.Y);
                Game1.currentLocation.characters.Add(horse);
                horse.rider = player;
                player.mount = horse;
                break;
            case "dismount":
                var mount = player.mount;
                player.mount = null;
                if (mount is not null)
                    Game1.currentLocation.characters.Remove(mount);
                break;
            case "special_other":
            case "special_abigail":
                foreach (var quest in player.questLog.Where(quest => quest.dailyQuest.Value).ToArray())
                    player.questLog.Remove(quest);
                if (specialOrder is not null)
                    player.team.specialOrders.Remove(specialOrder);
                specialOrder = new SpecialOrder();
                specialOrder.questKey.Value = "P7GiftProbe";
                specialOrder.dueDate.Value = Game1.Date.TotalDays + 7;
                var objective = new DeliverObjective();
                objective.targetName.Value = action == "special_other" ? "Lewis" : "Abigail";
                objective.acceptableContextTagSets.Add("item_wood");
                objective.maxCount.Value = 2;
                specialOrder.objectives.Add(objective);
                player.team.specialOrders.Add(specialOrder);
                objective.Register(specialOrder);
                player.Items[5] = ItemRegistry.Create("(O)388", 2);
                break;
            case "special_clear":
                if (specialOrder is not null)
                    player.team.specialOrders.Remove(specialOrder);
                specialOrder = null;
                break;
            case "npc_moved":
                Game1.getCharacterFromName("Abigail").Position += new Vector2(64, 0);
                break;
            case "weekly_limit":
                player.friendshipData["Abigail"].GiftsToday = 0;
                player.friendshipData["Abigail"].GiftsThisWeek = 2;
                break;
            case "event":
                var tile = player.TilePoint;
                var script = $"none/0 0/farmer {tile.X} {tile.Y} 2/quickQuestion Select a branch#First#Second(break)message P7-first(break)message P7-second/end";
                Game1.currentLocation.startEvent(new Event(script, null, "984007", player));
                break;
        }
        File.Delete(request);
    }

    private void RaiseTakeover()
    {
        const BindingFlags flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
        var input = Helper.Events.Input;
        var manager = input.GetType().BaseType!.GetField("EventManager", flags)!.GetValue(input)!;
        var pressed = manager.GetType().GetField("ButtonPressed", flags)!.GetValue(manager)!;
        var arguments = typeof(ButtonPressedEventArgs).GetConstructors(flags).Single()
            .Invoke([SButton.F8, Helper.Input.GetCursorPosition(), null]);
        pressed.GetType().GetMethod("Raise", flags, null, [typeof(ButtonPressedEventArgs)], null)!.Invoke(pressed, [arguments]);
    }

    private static void PrepareAbigail(int distance = 1)
    {
        var player = Game1.player;
        var npc = Game1.getCharacterFromName("Abigail");
        var town = Game1.currentLocation;
        var site = (from y in Enumerable.Range(52, 12)
                    from x in Enumerable.Range(37, 14)
                    let tile = new Vector2(x, y)
                    where town.isTilePassable(tile) && Enumerable.Range(0, distance + 2).All(offset => town.isTilePassable(tile + new Vector2(offset, 0)))
                    select tile).First();
        player.setTileLocation(site);
        Game1.warpCharacter(npc, "Town", site + new Vector2(distance, 0));
        npc.isSleeping.Value = false;
        npc.controller = null;
        npc.Halt();
        npc.ignoreScheduleToday = true;
        player.friendshipData["Abigail"] = new Friendship();
        player.Items[3] = ItemRegistry.Create("(O)24", 3);
        player.Items[4] = ItemRegistry.Create("(O)24", 4, 2);
        player.CurrentToolIndex = 3;
    }
}
