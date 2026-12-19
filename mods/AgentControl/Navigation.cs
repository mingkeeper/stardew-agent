using System.Reflection;
using Microsoft.Xna.Framework;
using Newtonsoft.Json;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Menus;
using StardewValley.Buildings;
using StardewValley.Locations;
using StardewValley.Objects;

namespace AgentControl;

/// <summary>Reads vanilla map exits and dispatches location interactions on the game thread.</summary>
internal static class Navigation
{
    internal static readonly string[] Commands = ["travel_to", "interact", "menu_choose", "menu_close"];
    internal static readonly Point[] Directions = [new(0, -1), new(1, 0), new(0, 1), new(-1, 0)];
    internal const string StarterGift = "starter_gift";

    internal sealed record Exit(GameLocation Location, Point Tile, string Destination, Point Entry, string? Action,
        int? Opens = null, int? Closes = null, string? Resident = null, int MinimumFriendship = 0, Building? Building = null)
    {
        public bool IsDoor => Action is not null || Building is not null;
        public string Id => $"exit:{Tile.X}:{Tile.Y}";
        public bool Available
        {
            get
            {
                if (Building is { } building)
                    return !building.isUnderConstruction() && (building.buildingType.Value != "Greenhouse"
                        || Location is Farm { greenhouseUnlocked.Value: true });
                if (Action is null)
                {
                    var area = new Rectangle(Tile.X * Game1.tileSize + 16, Tile.Y * Game1.tileSize + 16, 32, 32);
                    return Location.isCollidingWithWarp(area, Game1.player) is { } warp && warp.TargetName == Destination;
                }
                if (Action == "WarpCommunityCenter")
                    return SocialWorld.CenterDoorOpen;
                if (Action == "WarpBoatTunnel")
                    return Game1.player.mailReceived.Contains("willyBackRoomInvitation");
                if (Opens is null)
                    return true;

                bool valley = Location.InValleyContext();
                if (valley && GameLocation.AreStoresClosedForFestival())
                    return false;
                bool townKey = Game1.player.HasTownKey;
                if (Destination == "SeedShop" && Game1.shortDayNameFromDayOfSeason(Game1.dayOfMonth) == "Wed"
                    && !Utility.HasAnyPlayerSeenEvent("191393") && !townKey)
                    return false;
                if (Location.IsGreenRainingHere() && Game1.year == 1
                    && Location is not (StardewValley.Locations.Beach or StardewValley.Locations.Forest)
                    && Destination != "AdventureGuild")
                    return true;

                int opens = Destination == "FishShop" && Game1.player.mailReceived.Contains("willyHours") ? 800 : Opens.Value;
                bool accessible = townKey && valley
                    && (Location is not StardewValley.Locations.BeachNightMarket || Destination == "FishShop");
                if (!accessible && (Game1.timeOfDay < opens || Game1.timeOfDay >= Closes))
                    return false;
                return MinimumFriendship <= 0 || Location.IsWinterHere()
                    || (Resident is not null && Game1.player.friendshipData.TryGetValue(Resident, out var friendship)
                        && friendship.Points >= MinimumFriendship);
            }
        }

        public object Snapshot() => new
        {
            id = Id, target = Reference(Location.NameOrUniqueName, Tile), destination = Reference(Destination, Entry),
            available = Available, kind = IsDoor ? "door" : "warp",
            approach = Approach(Location, Tile),
        };
    }

    internal sealed record Interaction(string Id, string Kind, Point Tile, NPC? Npc = null,
        bool Available = true, string? NativeAction = null, string? Destination = null, Chest? Chest = null, Building? Building = null)
    {
        public object Snapshot(GameLocation location)
        {
            var approach = Approach(location, Tile);
            return new
            {
                id = Id, kind = Kind, target = Reference(location.NameOrUniqueName, Tile),
                name = Npc?.displayName, available = Available && approach is not null, approach,
            };
        }
    }

    internal static object Reference(string map, Point tile) => new { map_id = map, x = tile.X, y = tile.Y };

    internal static object? Approach(GameLocation location, Point target)
    {
        foreach (var offset in Directions)
        {
            var point = target - offset;
            if (location.Map is not { Layers.Count: > 0 } map
                || point.X < 0 || point.Y < 0 || point.X >= map.Layers[0].LayerWidth || point.Y >= map.Layers[0].LayerHeight)
                continue;
            if (location.isTilePassable(new xTile.Dimensions.Location(point.X, point.Y), Game1.viewport))
                return Reference(location.NameOrUniqueName, point);
        }
        return null;
    }

    private static IEnumerable<(Point Tile, string[] Action)> Actions(GameLocation location)
    {
        var layer = location.Map?.GetLayer("Buildings");
        if (layer is null)
            yield break;
        for (int y = 0; y < layer.LayerHeight; y++)
        {
            for (int x = 0; x < layer.LayerWidth; x++)
            {
                string? action = layer.Tiles[x, y] is null ? null
                    : location.doesTileHaveProperty(x, y, "Action", "Buildings");
                if (!string.IsNullOrWhiteSpace(action))
                    yield return (new Point(x, y), action.Split(' ', StringSplitOptions.RemoveEmptyEntries));
            }
        }
    }

    internal static IEnumerable<Exit> Exits(GameLocation location)
    {
        foreach (var warp in location.warps)
        {
            if (warp.npcOnly.Value)
                continue;
            yield return new Exit(location, new Point(warp.X, warp.Y), warp.TargetName,
                new Point(warp.TargetX, warp.TargetY), null);
        }

        foreach (var building in location.buildings)
        {
            if (building.humanDoor.X < 0 || building.humanDoor.Y < 0
                || building.GetIndoors() is not { } indoors || indoors.warps.Count == 0)
                continue;
            var entry = indoors.warps[0];
            yield return new Exit(location, building.getPointForHumanDoor(), indoors.NameOrUniqueName,
                new Point(entry.X, entry.Y - 1), null, Building: building);
        }

        foreach (var (point, action) in Actions(location))
        {
            if (action[0] == "WarpCommunityCenter")
            {
                yield return new Exit(location, point, "CommunityCenter", new Point(32, 23), "WarpCommunityCenter");
                continue;
            }
            if (action[0] == "WarpBoatTunnel" && location is StardewValley.Locations.FishShop)
            {
                yield return new Exit(location, point, "BoatTunnel", new Point(6, 12), "WarpBoatTunnel");
                continue;
            }
            if (action.Length < 4 || action[0] is not ("Warp" or "LockedDoorWarp")
                || !int.TryParse(action[1], out int x) || !int.TryParse(action[2], out int y))
                continue;
            if (action[0] == "Warp")
                yield return new Exit(location, point, action[3], new Point(x, y), string.Join(' ', action));
            else if (action.Length >= 6 && int.TryParse(action[4], out int opens) && int.TryParse(action[5], out int closes))
                yield return new Exit(location, point, action[3], new Point(x, y), string.Join(' ', action), opens, closes,
                    action.Length >= 8 ? action[6] : null,
                    action.Length >= 8 && int.TryParse(action[7], out int friendship) ? friendship : 0);
        }
    }

    internal static IEnumerable<Interaction> Interactions(GameLocation location)
    {
        bool ownsFarmhouse = !Context.IsMultiplayer && location is FarmHouse { IsOwnedByCurrentPlayer: true };
        foreach (var pair in location.Objects.Pairs)
        {
            if (pair.Value is not Chest chest)
                continue;
            var tile = pair.Key.ToPoint();
            if (ownsFarmhouse && chest.giftbox.Value && chest.giftboxIsStarterGift.Value)
                yield return new Interaction($"{StarterGift}:{tile.X}:{tile.Y}", StarterGift, tile, Chest: chest);
            else if (Economy.IsChest(chest))
                yield return new Interaction($"chest:{tile.X}:{tile.Y}", "chest", tile, Chest: chest);
        }

        foreach (var npc in location.characters)
            if (!npc.IsInvisible)
                yield return new Interaction($"npc:{npc.Name}", "npc", npc.TilePoint, npc);

        foreach (var exit in Exits(location))
            if (exit.Action == "WarpBoatTunnel")
                yield return new Interaction($"site:{exit.Tile.X}:{exit.Tile.Y}", "WarpBoatTunnel", exit.Tile,
                    Available: exit.Available, NativeAction: exit.Action, Destination: exit.Destination);
            else if (exit.IsDoor)
                yield return new Interaction(exit.Id, "door", exit.Tile, Available: exit.Available,
                    NativeAction: exit.Action, Destination: exit.Destination, Building: exit.Building);

        if (location is StardewValley.Locations.CommunityCenter && !SocialWorld.Joja
            && location.Map.GetLayer("Buildings") is { } buildingLayer)
        {
            for (int y = 0; y < buildingLayer.LayerHeight; y++)
            for (int x = 0; x < buildingLayer.LayerWidth; x++)
                if (buildingLayer.Tiles[x, y]?.TileIndex is 1799 or >= 1824 and <= 1833)
                    yield return new Interaction($"bundle_note:{x}:{y}", "bundle_note", new Point(x, y));
        }

        foreach (var (point, action) in Actions(location))
        {
            if (action[0] is "Buy" or "Shop" or "OpenShop")
                yield return new Interaction($"counter:{point.X}:{point.Y}", "counter", point,
                    NativeAction: string.Join(' ', action));
            if (action[0] is "Billboard" or "Mailbox" or "JoinJoja")
                yield return new Interaction($"site:{point.X}:{point.Y}", action[0], point,
                    NativeAction: string.Join(' ', action));
            if (action[0] == "BuyBackpack")
                yield return new Interaction($"prompt:{point.X}:{point.Y}", "prompt", point,
                    NativeAction: string.Join(' ', action));
        }
    }

    internal static Exit[]? Route(GameLocation start, string destination, bool onlyAvailable)
    {
        var frontier = new Queue<(GameLocation Location, Exit[] Path)>();
        var visited = new HashSet<string>(StringComparer.Ordinal) { start.NameOrUniqueName };
        frontier.Enqueue((start, []));
        while (frontier.TryDequeue(out var next))
        {
            if (next.Location.NameOrUniqueName == destination)
                return next.Path;

            foreach (var exit in Exits(next.Location))
            {
                if (onlyAvailable && !exit.Available || visited.Contains(exit.Destination))
                    continue;
                var target = Game1.getLocationFromName(exit.Destination);
                if (target is not null && visited.Add(target.NameOrUniqueName))
                    frontier.Enqueue((target, [.. next.Path, exit]));
            }
        }
        return null;
    }

    internal static bool Interact(GameLocation location, Farmer player, Interaction interaction)
    {
        int direction = Array.IndexOf(Directions, interaction.Tile - player.TilePoint);
        if (direction < 0)
            return false;
        player.faceDirection(direction);
        if (interaction.Building is { } building)
            return building.doAction(interaction.Tile.ToVector2(), player);
        if (interaction.Chest is { } chest)
            return Economy.ShowChest(chest);
        if (interaction.Npc is { } npc)
            return npc.checkAction(player, location);
        if (interaction.Kind is "bundle_note" or "JoinJoja")
            return location.checkAction(new xTile.Dimensions.Location(interaction.Tile.X, interaction.Tile.Y), Game1.viewport, player);
        if (interaction.Kind is "Billboard" or "Mailbox" or "WarpBoatTunnel" || interaction.NativeAction == "WarpCommunityCenter")
        {
            PerformAction(location, player, interaction.Tile, interaction.NativeAction!);
            return true;
        }
        return PerformAction(location, player, interaction.Tile, interaction.NativeAction!);
    }

    internal static bool EnterWarp(GameLocation location, Farmer player, Exit exit, int direction)
    {
        var offset = (exit.Tile - player.TilePoint);
        var position = player.GetBoundingBox();
        position.Offset(offset.X * Game1.tileSize, offset.Y * Game1.tileSize);
        var warp = location.isCollidingWithWarp(position, player);
        if (warp is null || warp.X != exit.Tile.X || warp.Y != exit.Tile.Y || warp.TargetName != exit.Destination)
            return false;
        player.faceDirection(direction);
        player.warpFarmer(warp, direction);
        return true;
    }

    internal static bool PerformAction(GameLocation location, Farmer player, Point tile, string action)
        => location.performAction(action, player, new xTile.Dimensions.Location(tile.X, tile.Y));
}

/// <summary>Binds menu choices to the current instance and to its current page.</summary>
internal sealed class MenuState
{
    private IClickableMenu? menu;
    private string? signature;
    private string? id;
    private string? objectId;

    internal sealed record Option(string id, string label, bool available, string? key = null);
    internal sealed record Snapshot(string id, string kind, string? object_id, Option[] options, bool closable, object? shop = null, object? container = null);

    public void Reset() => (menu, signature, id, objectId) = (null, null, null, null);

    public Snapshot? Read(string? source = null, bool eventOptions = false)
    {
        var current = Game1.activeClickableMenu;
        if (current is null)
        {
            Reset();
            return null;
        }

        if (!ReferenceEquals(current, menu))
        {
            menu = current;
            signature = null;
            objectId = source;
        }
        else
            objectId ??= source;

        var options = current switch
        {
            DialogueBox dialogue => ReadOptions(dialogue, eventOptions),
            LevelUpMenu levelUp => ReadLevelUpOptions(levelUp),
            LetterViewerMenu letter when letter.page < letter.mailMessage.Count - 1
                => [new Option("continue", "下一页", !Game1.eventUp && letter.scale >= 1f)],
            _ => [],
        };
        string content = current is DialogueBox box
            ? JsonConvert.SerializeObject(new
            {
                text = box.getCurrentString(), box.isQuestion, page = box.characterDialogue?.currentDialogueIndex,
                event_id = Game1.CurrentEvent?.id, event_command = Game1.CurrentEvent?.CurrentCommand,
                remaining = box.characterDialoguesBrokenUp?.Count, standalone = box.dialogues?.Count,
                responses = box.responses?.Select(response => new { response.responseKey, response.responseText }),
            })
            : SocialWorld.PageSignature(current);
        if (signature != content)
        {
            signature = content;
            id = Guid.NewGuid().ToString("N");
        }

        var sourceFromGame = current switch
        {
            DialogueBox dialogueBox when dialogueBox.characterDialogue?.speaker is { } npc => $"npc:{npc.Name}",
            ShopMenu shop when !string.IsNullOrEmpty(shop.ShopId) => $"shop:{shop.ShopId}",
            _ => null,
        };
        return new Snapshot(id!, current switch
        {
            DialogueBox => "dialogue",
            ShopMenu => "shop",
            ItemGrabMenu => "container",
            _ => current.GetType().Name,
        }, objectId ?? sourceFromGame, options, CanClose(current),
            current is ShopMenu store ? Economy.ShopState(store, Game1.player) : null,
            Economy.ContainerState(current, Game1.player));
    }

    private static readonly FieldInfo? LevelUpTimer = typeof(LevelUpMenu).GetField(
        "timerBeforeStart", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
    private static readonly FieldInfo? LevelUpProfessions = typeof(LevelUpMenu).GetField(
        "professionsToChoose", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);

    private static bool LevelUpReady(LevelUpMenu levelUp)
        => !Game1.eventUp && levelUp.informationUp && levelUp.isActive
            && (LevelUpTimer?.GetValue(levelUp) is not int timer || timer <= 0);

    private static bool CanClose(IClickableMenu current)
        => !Game1.eventUp && current switch
        {
            DialogueBox dialogue => !dialogue.isQuestion && !dialogue.transitioning
                && dialogue.safetyTimer <= 0 && Game1.afterDialogues is null,
            LevelUpMenu levelUp => !levelUp.isProfessionChooser && LevelUpReady(levelUp) && levelUp.okButton is not null,
            LetterViewerMenu letter => !letter.HasQuestOrSpecialOrder && current.readyToClose(),
            JunimoNoteMenu note => note.isReadyToCloseMenuOrBundle(),
            ShopMenu or ItemGrabMenu or GameMenu or Billboard or JojaCDMenu => current.readyToClose(),
            _ => false,
        };

    private static Option[] ReadOptions(DialogueBox dialogue, bool eventOptions)
    {
        var responses = dialogue.responses;
        bool ready = (!Game1.eventUp || eventOptions) && !dialogue.transitioning && dialogue.safetyTimer <= 0;
        if (dialogue.isQuestion)
            return responses?.Select((response, index) =>
                new Option($"response:{index}", response.responseText, ready, response.responseKey)).ToArray() ?? [];
        return [new Option("continue", "继续", ready)];
    }

    private static Option[] ReadLevelUpOptions(LevelUpMenu levelUp)
    {
        bool ready = LevelUpReady(levelUp);
        if (levelUp.isProfessionChooser)
        {
            if (LevelUpProfessions?.GetValue(levelUp) is not List<int> { Count: >= 2 } choices)
                return [];
            return
            [
                new Option("profession:0", LevelUpMenu.getProfessionTitleFromNumber(choices[0]),
                    ready && levelUp.getComponentWithID(LevelUpMenu.region_leftProfession) is not null),
                new Option("profession:1", LevelUpMenu.getProfessionTitleFromNumber(choices[1]),
                    ready && levelUp.getComponentWithID(LevelUpMenu.region_rightProfession) is not null),
            ];
        }
        return [new Option("continue", "OK", ready && levelUp.okButton is not null)];
    }

    public bool Choose(string optionId, bool useSelectedResponse = false)
    {
        if (menu is LevelUpMenu levelUp)
        {
            if (optionId == "continue" && !levelUp.isProfessionChooser && LevelUpReady(levelUp))
            {
                levelUp.okButtonClicked();
                return true;
            }
            if (optionId is "profession:0" or "profession:1" && levelUp.isProfessionChooser && LevelUpReady(levelUp))
            {
                int region = optionId == "profession:0" ? LevelUpMenu.region_leftProfession : LevelUpMenu.region_rightProfession;
                if (levelUp.getComponentWithID(region) is not { } choice)
                    return false;
                var center = choice.bounds.Center;
                levelUp.receiveLeftClick(center.X, center.Y);
                return true;
            }
            return false;
        }
        if (menu is LetterViewerMenu letter && optionId == "continue")
        {
            var next = letter.forwardButton.bounds.Center;
            letter.receiveLeftClick(next.X, next.Y);
            return true;
        }
        if (menu is not DialogueBox dialogue)
            return false;
        if (optionId == "continue")
        {
            dialogue.finishTyping();
            dialogue.receiveLeftClick(dialogue.x + 16, dialogue.y + 16);
            return true;
        }
        if (!optionId.StartsWith("response:", StringComparison.Ordinal)
            || !int.TryParse(optionId.AsSpan("response:".Length), out int index)
            || dialogue.responses is not { } responses || index < 0 || index >= responses.Length)
            return false;
        var point = new Point(dialogue.x + 16, dialogue.y + 16);
        if (!useSelectedResponse)
        {
            if (dialogue.responseCC is not { } components || index >= components.Count)
                return false;
            point = components[index].bounds.Center;
        }
        // Special menus can consume selectedResponse before the clickable layout is populated.
        dialogue.finishTyping();
        dialogue.selectedResponse = index;
        dialogue.receiveLeftClick(point.X, point.Y);
        return true;
    }

    public void Close()
    {
        if (menu is DialogueBox dialogue)
            dialogue.closeDialogue();
        else if (menu is LevelUpMenu { isProfessionChooser: false } levelUp)
            levelUp.okButtonClicked();
        else if (menu is JunimoNoteMenu note && note.specificBundlePage)
            note.takeDownBundleSpecificPage();
        else
            menu?.exitThisMenu();
    }
}
