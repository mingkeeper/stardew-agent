using Microsoft.Xna.Framework;
using Microsoft.Xna.Framework.Input;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Minigames;
using StardewValley.Objects;

namespace AgentControl;

internal sealed partial class Control
{
    internal SpecialWorld Special { get; } = new();

    private void TickSpecial(Job job, GameLocation location, Farmer player)
    {
        var request = job.Request;
        if (job.VerifySpecial is { } verify)
        {
            if (verify(location, player))
                return;
            if (Environment.TickCount64 >= job.WaitUntil)
                Finish(job, "unknown", "effect_unverified", SpecialEvidence(location, player));
            return;
        }
        if (job.Elapsed.ElapsedMilliseconds >= 25000)
        {
            Finish(job, "failed", "movement_timeout");
            return;
        }

        var args = JObject.Parse(request.ActionArgs!);
        if (request.Command is "special_choose" or "special_close" or "museum_donate" or "museum_move" or "forge_apply" or "letter_page")
        {
            SpecialMenuAction(job, location, player, args);
            return;
        }
        if (request.Command == "arcade_input")
        {
            SpecialArcadeAction(job, location, player, args);
            return;
        }
        if (request.Command == "festival_game_end")
        {
            EndFestivalGame(job, location, player, args);
            return;
        }
        if (request.Command == "collection_check")
        {
            CheckCollection(job, player, ReadId(args["item_id"]));
            return;
        }
        if (request.Map is not null && (request.Map != location.NameOrUniqueName || !InBounds(location, request.Target)))
        {
            Finish(job, "failed", request.Map != location.NameOrUniqueName ? "map_changed" : "out_of_bounds");
            return;
        }

        var festival = SpecialWorld.Festival(location);
        if (Game1.activeClickableMenu is not null || Game1.currentMinigame is not null || Game1.dialogueUp
            || !player.CanMove || !Context.IsPlayerFree && (festival is null || request.Command != "special_open")
            || player.isAnimatingMount || player.controller is not null
            || festival is not null && !SpecialWorld.CanMoveAtFestival(location))
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (festival?.playerControlSequenceID == "eggHunt" && request.Command != "special_open")
        {
            Finish(job, "failed", "festival_activity_active");
            return;
        }
        if (request.Command == "horse_dismount")
        {
            var horse = player.mount;
            if (horse is null || horse.HorseId.ToString("N") != ReadId(args["horse_id"]))
            {
                Finish(job, "failed", "horse_changed");
                return;
            }
            job.NavigationBefore = SpecialWorld.Position(location, player);
            player.mount!.checkAction(player, location);
            WaitForSpecial(job, 3500, (map, farmer) => farmer.mount is null && !farmer.isAnimatingMount
                && CompleteSpecial(job, "dismounted", map, farmer));
            return;
        }
        if (request.Command == "special_open")
        {
            OpenSpecial(job, location, player, args, festival is not null);
            return;
        }
        if (player.mount is not null)
        {
            Finish(job, "failed", "already_mounted");
            return;
        }
        Furnish(job, location, player, args);
    }

    private object SpecialEvidence(GameLocation location, Farmer player) => new
    {
        position = SpecialWorld.Position(location, player),
        menu = Menus.Read(allowFestival: SpecialWorld.Festival(location) is not null),
        arcade = Special.ArcadeSnapshot(),
        minigame = Game1.currentMinigame?.minigameId(),
        festival_game = Special.ReadFestivalGame(),
        forge = Game1.activeClickableMenu is ForgeMenu forge ? SpecialWorld.ForgeState(forge) : null,
    };

    private void WaitForSpecial(Job job, int milliseconds, Func<GameLocation, Farmer, bool> verify)
    {
        job.Invoked = true;
        job.WaitUntil = Environment.TickCount64 + milliseconds;
        job.VerifySpecial = verify;
    }

    private bool CompleteSpecial(Job job, string reason, GameLocation location, Farmer player)
    {
        Finish(job, "succeeded", reason, SpecialEvidence(location, player));
        return true;
    }

    private void OpenSpecial(Job job, GameLocation location, Farmer player, JObject args, bool festival)
    {
        var request = job.Request;
        var id = ReadId(args["entry_id"]);
        var entry = SpecialWorld.Entries(location, player).FirstOrDefault(value => value.Id == id && value.Tile == request.Target);
        if (entry is null)
        {
            Finish(job, "failed", "entry_changed");
            return;
        }
        if (SpecialWorld.Unavailable(entry, player) is { } failure)
        {
            Finish(job, "failed", failure);
            return;
        }
        if (SpecialWorld.Festival(location)?.playerControlSequenceID == "eggHunt" && entry.Kind != "festival_egg")
        {
            Finish(job, "failed", "festival_activity_active");
            return;
        }
        if (FollowRoute(job, player))
            return;
        var offset = entry.Tile - player.TilePoint;
        int direction = Array.IndexOf(Directions, offset);
        if (direction < 0 && offset != Point.Zero)
        {
            // Festival maps drive their own player and event controllers.
            if (festival || ++job.RouteAttempts > 3 || FindRoute(location, player, entry.Tile, adjacent: true) is not { } path)
                Finish(job, "failed", festival ? "not_adjacent" : "unreachable");
            else
                StartRoute(job, location, player, path);
            return;
        }
        if (direction >= 0)
            player.faceDirection(direction);
        job.NavigationBefore = SpecialEvidence(location, player);
        int festivalScore = player.festivalScore;
        string? mail = entry.Kind == "mail" ? Game1.mailbox.FirstOrDefault() : null;
        job.Invoked = true;
        bool accepted = SpecialWorld.Open(entry, location, player);
        bool Verify(GameLocation map, Farmer farmer)
        {
            var menu = Menus.Read(entry.Id, festival);
            Special.BindArcade(entry.Id);
            if (entry.Horse is { } horse)
                return ReferenceEquals(farmer.mount, horse) && !farmer.isAnimatingMount
                    && CompleteSpecial(job, "mounted", map, farmer);
            if (mail is not null && Game1.activeClickableMenu is LetterViewerMenu letter && letter.mailTitle == mail)
            {
                Finish(job, "succeeded", "letter_opened", SpecialWorld.LetterState(letter, farmer));
                return true;
            }
            if (entry.Kind == "festival_egg" && farmer.festivalScore == festivalScore + 1
                && !SpecialWorld.Entries(map, farmer).Any(current => current.Id == entry.Id))
                return CompleteSpecial(job, "festival_egg_collected", map, farmer);
            if (menu is not null || Game1.currentMinigame is not null)
                return CompleteSpecial(job, menu is null ? "minigame_started" : "menu_opened", map, farmer);
            return false;
        }
        if (!Verify(location, player))
        {
            if (!accepted && !festival)
                Finish(job, "failed", "interaction_rejected");
            else
                WaitForSpecial(job, 4000, Verify);
        }
    }

    private void Furnish(Job job, GameLocation location, Farmer player, JObject args)
    {
        var request = job.Request;
        Point target = request.Target;
        if (!location.CanFreePlaceFurniture() && !Utility.withinRadiusOfPlayer(target.X * 64 + 32, target.Y * 64 + 32, 1, player))
        {
            Finish(job, "failed", "not_adjacent");
            return;
        }
        if (request.Command == "furniture_place")
        {
            PlaceFurniture(job, location, player, args);
            return;
        }
        var id = ReadId(args["furniture_id"]);
        var item = location.furniture.FirstOrDefault(value => value.TileLocation.ToPoint() == target
            && location.furniture.GuidOf(value).ToString("N") == id);
        if (item is null)
        {
            Finish(job, "failed", "furniture_changed");
            return;
        }
        job.NavigationBefore = SpecialWorld.FurnitureState(location, item);
        if (!item.canBeRemoved(player) || item.heldObject.Value is not null || item.HasSittingFarmers())
        {
            Finish(job, "failed", "furniture_in_use");
            return;
        }
        if (request.Command == "furniture_rotate")
        {
            if (item.rotations.Value <= 1)
            {
                Finish(job, "failed", "not_rotatable");
                return;
            }
            var preview = (Furniture)item.getOne();
            preview.rotate();
            if (preview.currentRotation.Value == item.currentRotation.Value
                || !FurnitureFits(location, preview, target, item))
            {
                Finish(job, "failed", "placement_blocked");
                return;
            }
            item.rotate();
            Finish(job, "succeeded", "furniture_rotated", SpecialWorld.FurnitureState(location, item));
            return;
        }
        if (!player.couldInventoryAcceptThisItem(item))
        {
            Finish(job, "failed", "inventory_full");
            return;
        }
        int x = target.X * 64 + 32;
        int y = target.Y * 64 + 32;
        // Native left click removes the topmost eligible furniture on this tile.
        if (location.furniture.Any(value => !ReferenceEquals(value, item) && value.GetBoundingBox().Contains(x, y)))
        {
            Finish(job, "failed", "furniture_overlapped");
            return;
        }
        job.Invoked = true;
        if (!location.LowPriorityLeftClick(x, y, player))
        {
            Finish(job, "failed", "pickup_rejected");
            return;
        }
        WaitForSpecial(job, 1800, (_, farmer) =>
        {
            if (location.furniture.Contains(item) || !farmer.Items.Contains(item))
                return false;
            Finish(job, "succeeded", "furniture_picked_up", SpecialWorld.ItemState(item));
            return true;
        });
    }

    private static bool FurnitureFits(GameLocation location, Furniture item, Point tile, Furniture? excluded = null)
    {
        var footprint = new Rectangle(tile.X * 64, tile.Y * 64, item.getTilesWide() * 64, item.getTilesHigh() * 64);
        if (location.furniture.Any(other => !ReferenceEquals(other, excluded)
                && !(other.furniture_type.Value == 12 && item.furniture_type.Value != 12)
                && other.GetBoundingBox().Intersects(footprint)))
            return false;
        for (int x = tile.X; x < tile.X + item.getTilesWide(); x++)
        for (int y = tile.Y; y < tile.Y + item.getTilesHigh(); y++)
        {
            var point = new Point(x, y);
            if (!InBounds(location, point) || location.Objects.ContainsKey(point.ToVector2()))
                return false;
        }
        return item.GetAdditionalFurniturePlacementStatus(location, footprint.X, footprint.Y) == 0;
    }

    private static Item? ItemInSlot(Farmer player, JToken? slotArg, JToken? idArg, out int slot)
        => ReadInt(slotArg, out slot) && slot >= 0 && slot < player.Items.Count && slot < player.MaxItems
            && player.Items[slot] is { } item && item.QualifiedItemId == ReadId(idArg) ? item : null;

    private void PlaceFurniture(Job job, GameLocation location, Farmer player, JObject args)
    {
        var item = ItemInSlot(player, args["slot"], args["item_id"], out int slot);
        if (item is not (Furniture or Wallpaper) || !ReadInt(args["rotation"], out int rotation) || rotation is < 0 or > 3)
        {
            Finish(job, "failed", "invalid_furnishing");
            return;
        }
        Point target = job.Request.Target;
        int x = target.X * 64 + 32;
        int y = target.Y * 64 + 32;
        var candidate = (StardewValley.Object)item.getOne();
        if (candidate is Furniture furniture)
        {
            if (furniture.rotations.Value < 2)
                furniture.currentRotation.Value = 0;
            if (!furniture.isGroundFurniture())
                target.Y = furniture.GetModifiedWallTilePosition(location, target.X, target.Y);
            for (int i = 0; i < 4 && furniture.currentRotation.Value != rotation; i++)
                furniture.rotate();
            if (furniture.currentRotation.Value != rotation)
            {
                Finish(job, "failed", "invalid_rotation");
                return;
            }
            if (!FurnitureFits(location, furniture, target) || !furniture.canBePlacedHere(location, target.ToVector2()))
            {
                Finish(job, "failed", "placement_blocked");
                return;
            }
        }
        var wallpaper = candidate as Wallpaper;
        var decor = location as DecoratableLocation;
        string? area = wallpaper?.isFloor.Value == true ? decor?.GetFloorID(target.X, target.Y)
            : decor?.GetWallpaperID(target.X, target.Y);
        string? Applied() => wallpaper is not null && area is not null && decor is not null
            ? (wallpaper.isFloor.Value ? decor.appliedFloor : decor.appliedWallpaper).GetValueOrDefault(area) : null;
        if (wallpaper is not null && (rotation != 0 || area is null || !wallpaper.canBePlacedHere(location, target.ToVector2())))
        {
            Finish(job, "failed", "placement_blocked");
            return;
        }
        int before = item.Stack;
        job.NavigationBefore = new { item_id = item.QualifiedItemId, quantity = before, area, applied = Applied() };
        if (wallpaper is not null && Applied() == wallpaper.ItemId)
        {
            Finish(job, "succeeded", "already_applied", job.NavigationBefore);
            return;
        }
        job.Invoked = true;
        if (!candidate.placementAction(location, x, y, player))
        {
            Finish(job, "failed", "placement_rejected");
            return;
        }
        bool verified = candidate is Furniture placed ? location.furniture.Contains(placed) && placed.TileLocation.ToPoint() == target
            : Applied() == wallpaper!.ItemId;
        // The native placement transaction was accepted. Debit even if the readback can't prove the intended tile.
        player.Items[slot] = item.ConsumeStack(1);
        Finish(job, verified ? "succeeded" : "unknown", verified ? "furnishing_applied" : "effect_unverified",
            new { item_id = item.QualifiedItemId, quantity = player.Items[slot]?.Stack ?? 0, area, applied = Applied(),
                furniture = candidate is Furniture placedItem && location.furniture.Contains(placedItem)
                    ? SpecialWorld.FurnitureState(location, placedItem) : null });
    }

    private void SpecialArcadeAction(Job job, GameLocation location, Farmer player, JObject args)
    {
        var current = Special.FindArcade(ReadId(args["arcade_id"]));
        if (current is null)
        {
            Finish(job, "failed", "stale_arcade");
            return;
        }
        string? action = ReadId(args["action"]);
        if (action is null || !ReadInt(args["milliseconds"], out int duration) || duration is < 0 or > 3000)
        {
            Finish(job, "failed", "invalid_arcade_input");
            return;
        }
        job.NavigationBefore = SpecialEvidence(location, player);
        if (action is "release" or "pause" or "resume" or "exit" || action == "start" && current is AbigailGame)
        {
            if (duration != 0)
            {
                Finish(job, "failed", "invalid_arcade_input");
                return;
            }
            switch (action)
            {
                case "release":
                    ArcadeInput.ReleaseKey();
                    CompleteSpecial(job, "input_released", location, player);
                    return;
                case "pause":
                case "resume":
                    if (ArcadeInput.SetPaused(current, action == "pause"))
                        CompleteSpecial(job, action == "pause" ? "paused" : "resumed", location, player);
                    else
                        Finish(job, "failed", "pause_unavailable");
                    return;
                case "exit":
                    if (!current.forceQuit())
                    {
                        Finish(job, "failed", "exit_unavailable");
                        return;
                    }
                    ArcadeInput.Release();
                    Game1.currentMinigame = null;
                    WaitForSpecial(job, 2000, (map, farmer) => Context.IsPlayerFree && farmer.CanMove
                        && CompleteSpecial(job, "arcade_exited", map, farmer));
                    return;
                default:
                    if (!AbigailGame.onStartMenu || ArcadeInput.Paused(current))
                    {
                        Finish(job, "failed", "start_unavailable");
                        return;
                    }
                    current.receiveKeyPress(Keys.Enter);
                    WaitForSpecial(job, 3000, (map, farmer) => !AbigailGame.onStartMenu
                        && CompleteSpecial(job, "arcade_started", map, farmer));
                    return;
            }
        }
        Keys key = ArcadeInput.Key(current, action);
        if (current is MineCart kart && !SpecialWorld.KartInputReady(kart))
        {
            Finish(job, "failed", "arcade_not_ready", SpecialEvidence(location, player));
            return;
        }
        if (duration == 0 || key == Keys.None || ArcadeInput.Paused(current))
        {
            Finish(job, "failed", "invalid_arcade_input");
            return;
        }
        long end = Environment.TickCount64 + duration;
        job.SpecialArcade = current;
        ArcadeInput.Hold(current, key, end);
        // Holding is bounded by time and by the operation's existing control lease.
        job.WaitUntil = end + 1000;
        job.VerifySpecial = (map, farmer) =>
        {
            if (Environment.TickCount64 < end && ReferenceEquals(current, Game1.currentMinigame))
                return false;
            ArcadeInput.ReleaseKey();
            bool applied = ArcadeInput.AppliedFrames > 0;
            Finish(job, applied ? "succeeded" : "unknown", applied ? "input_released" : "input_unverified",
                SpecialEvidence(map, farmer));
            return true;
        };
    }

    private void CheckCollection(Job job, Farmer player, string? id)
    {
        var data = id is null ? null : ItemRegistry.GetData(id);
        if (data is null || !id!.StartsWith("(O)", StringComparison.Ordinal))
        {
            Finish(job, "failed", "invalid_item");
            return;
        }
        string item = data.ItemId;
        int shipped = player.basicShipped.GetValueOrDefault(item);
        int fish = player.fishCaught.TryGetValue(item, out int[]? catches) ? catches[0] : 0;
        int artifacts = player.archaeologyFound.TryGetValue(item, out int[]? finds) ? finds[0] : 0;
        int minerals = player.mineralsFound.GetValueOrDefault(item);
        int cooked = player.recipesCooked.GetValueOrDefault(item);
        bool museum = LibraryMuseum.HasDonatedArtifact(id);
        bool registered = shipped > 0 || fish > 0 || artifacts > 0 || minerals > 0 || cooked > 0 || museum;
        Finish(job, "succeeded", registered ? "registered" : "not_registered",
            new { item_id = id, shipped, fish, artifacts, minerals, cooked, museum, registered });
    }

    private void EndFestivalGame(Job job, GameLocation location, Farmer player, JObject args)
    {
        var game = Special.FindFestivalGame(ReadId(args["activity_id"]));
        if (SpecialWorld.Festival(location) is null || game is null)
        {
            Finish(job, "failed", "stale_festival_activity");
            return;
        }
        int tokens = player.festivalScore;
        job.NavigationBefore = SpecialEvidence(location, player);
        Keys key = game is TargetGame
            ? Game1.options.menuButton.Select(button => button.key).FirstOrDefault(value => value != Keys.None)
            : Keys.Escape;
        if (key == Keys.None)
        {
            Finish(job, "failed", "input_not_bound");
            return;
        }
        game.receiveKeyPress(key);
        WaitForSpecial(job, 18000, (map, farmer) =>
        {
            if (ReferenceEquals(game, Game1.currentMinigame) || !farmer.CanMove || SpecialWorld.Transitioning)
                return false;
            int score = game is FishingGame fishing ? fishing.score : TargetGame.score;
            Finish(job, "succeeded", "festival_game_ended", new
            {
                score, tokens_awarded = farmer.festivalScore - tokens, position = SpecialWorld.Position(map, farmer),
            });
            return true;
        });
    }
}
