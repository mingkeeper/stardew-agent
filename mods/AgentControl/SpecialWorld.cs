using HarmonyLib;
using Microsoft.Xna.Framework;
using StardewValley;
using StardewValley.Characters;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Minigames;
using StardewValley.Objects;

namespace AgentControl;

internal sealed class SpecialWorld
{
    internal static readonly string[] Commands =
        ["furniture_place", "furniture_rotate", "furniture_pickup", "special_open", "special_choose",
         "special_close", "museum_donate", "museum_move", "arcade_input", "horse_dismount",
         "forge_apply", "letter_page", "collection_check", "festival_game_end"];

    internal static bool NeedsTarget(string command)
        => command is "furniture_place" or "furniture_rotate" or "furniture_pickup" or "special_open"
            or "museum_donate" or "museum_move";

    private IMinigame? arcade;
    private string? arcadeId;
    private string? machine;
    private IMinigame? festivalGame;
    private string? festivalGameId;
    private static readonly AccessTools.FieldRef<MineCart, int> KartScore =
        AccessTools.FieldRefAccess<MineCart, int>("score");
    private static readonly AccessTools.FieldRef<MineCart, MineCart.MineCartCharacter> KartPlayer =
        AccessTools.FieldRefAccess<MineCart, MineCart.MineCartCharacter>("player");
    private static readonly AccessTools.FieldRef<MineCart, float> KartDarkness =
        AccessTools.FieldRefAccess<MineCart, float>("screenDarkness");

    internal sealed record Entry(string Id, string Kind, Point Tile, string? Native = null, Horse? Horse = null,
        TV? Television = null);

    internal void Reset()
    {
        arcade = null;
        arcadeId = machine = null;
        festivalGame = null;
        festivalGameId = null;
        ArcadeInput.Release();
    }

    internal void BindArcade(string? source = null)
    {
        if (!ReferenceEquals(arcade, Game1.currentMinigame))
        {
            ArcadeInput.Release();
            arcade = Game1.currentMinigame;
            arcadeId = arcade is AbigailGame or MineCart ? Guid.NewGuid().ToString("N") : null;
            machine = arcadeId is null ? null : source;
        }
    }

    internal IMinigame? FindArcade(string? id)
    {
        BindArcade();
        return id is not null && arcadeId == id ? arcade : null;
    }

    internal IMinigame? FindFestivalGame(string? id)
    {
        ReadFestivalGame();
        return id is not null && id == festivalGameId ? festivalGame : null;
    }

    internal object? ReadFestivalGame()
    {
        var current = Game1.currentMinigame;
        if (!ReferenceEquals(festivalGame, current))
        {
            festivalGame = current is FishingGame or TargetGame ? current : null;
            festivalGameId = festivalGame is null ? null : Guid.NewGuid().ToString("N");
        }
        return festivalGame switch
        {
            FishingGame fishing => new { id = festivalGameId, kind = "fishing", fishing.score, tokens = fishing.starTokensWon },
            TargetGame => new { id = festivalGameId, kind = "slingshot", score = TargetGame.score, tokens = TargetGame.starTokensWon },
            _ => null,
        };
    }

    internal object? ArcadeSnapshot()
    {
        BindArcade();
        return arcade switch
        {
            AbigailGame prairie => new
            {
                id = arcadeId, machine, game = "prairie_king", prairie.score, wave = AbigailGame.whichWave,
                x = prairie.playerPosition.X, y = prairie.playerPosition.Y, paused = ArcadeInput.Paused(prairie),
                bullets = prairie.bullets.Count, state = AbigailGame.onStartMenu ? "title" : AbigailGame.gameOver ? "game_over" : "playing",
                input_ready = AbigailGame.startTimer <= 0 && !ArcadeInput.Paused(prairie),
            },
            MineCart kart => new
            {
                id = arcadeId, machine, game = "junimo_kart", score = KartScore(kart),
                x = KartPlayer(kart)?.position.X, y = KartPlayer(kart)?.position.Y,
                state = kart.gameState.ToString(), paused = ArcadeInput.Paused(kart),
                input_ready = KartInputReady(kart),
            },
            _ => null,
        };
    }

    internal static bool KartInputReady(MineCart kart)
        => !kart.gamePaused && KartDarkness(kart) <= 0 && kart.fadeDelta <= 0 && kart.pauseBeforeTitleFadeOutTimer <= 0;

    internal static Event? Festival(GameLocation location) => location.currentEvent is { isFestival: true } festival
        ? festival : null;

    internal static bool CanMoveAtFestival(GameLocation location)
        => Festival(location) is { playerControlSequence: false }
            or { playerControlSequenceID: "fair" or "eggFestival" or "eggHunt" or "flowerFestival"
                or "luau" or "jellies" or "iceFestival" or "halloween" or "christmas" };

    internal static bool Transitioning => Game1.fadeToBlack || Game1.fadeToBlackAlpha > 0.01f
        || Game1.eventOver || Game1.isWarping;

    internal static object Position(GameLocation location, Farmer player) => new
    {
        target = Navigation.Reference(location.NameOrUniqueName, player.TilePoint),
        horse_id = player.mount?.HorseId.ToString("N"), money = player.Money,
        festival_id = Festival(location)?.id, score = player.festivalScore,
        ready = StardewModdingAPI.Context.IsPlayerFree && player.CanMove && Game1.currentMinigame is null && !Transitioning,
    };

    internal static object FurnitureState(GameLocation location, Furniture value) => new
    {
        id = location.furniture.GuidOf(value).ToString("N"), item_id = value.QualifiedItemId,
        target = Navigation.Reference(location.NameOrUniqueName, value.TileLocation.ToPoint()),
        rotation = value.currentRotation.Value, rotations = value.rotations.Value,
        width = value.getTilesWide(), height = value.getTilesHigh(), occupied = value.heldObject.Value is not null,
    };

    internal object Snapshot(GameLocation location, Farmer player, MenuState menus)
    {
        var festival = Festival(location);
        var menu = Game1.activeClickableMenu;
        var site = menus.Read(allowFestival: festival is not null);
        var specialMenu = site is null ? null : new
        {
            site.id, site.kind, site.object_id,
            options = menu is ConfirmationDialog && site.object_id?.StartsWith("festival_exit:") == true
                ? new MenuState.Option[] { new("confirm", "离开节日", true), new("cancel", "留在节日", true) }
                : menu is StrengthGame ? [new("strike", "击打", true)] : site.options,
            text = menu is DialogueBox dialogue ? dialogue.getCurrentString() : null,
            letter = menu is LetterViewerMenu letter ? LetterState(letter, player) : null,
            forge = menu is ForgeMenu forge ? ForgeState(forge) : null,
        };
        var museum = location is LibraryMuseum library ? new
        {
            pieces = library.museumPieces.Pairs.Select(pair => new
            {
                item_id = "(O)" + pair.Value, target = Navigation.Reference(location.NameOrUniqueName, pair.Key.ToPoint()),
            }).ToArray(),
            sites = menu is MuseumMenu { fadeTimer: <= 0 } museumMenu && museumMenu.readyToClose()
                ? MuseumSites(library).Where(tile => TryMuseumPixel(museumMenu, tile, out _))
                    .Select(tile => Navigation.Reference(location.NameOrUniqueName, tile)).ToArray()
                : [],
        } : null;
        return new
        {
            furniture = location.furniture.Select(value => FurnitureState(location, value)).ToArray(),
            entries = Entries(location, player).Select(entry =>
            {
                string? reason = Unavailable(entry, player);
                return new
                {
                    id = entry.Id, kind = entry.Kind, target = Navigation.Reference(location.NameOrUniqueName, entry.Tile),
                    available = reason is null, reason,
                };
            }).ToArray(),
            position = Position(location, player),
            decor = location is DecoratableLocation room ? new
            {
                walls = room.wallpaperTiles.Select(pair => new
                {
                    id = pair.Key, applied = room.appliedWallpaper.GetValueOrDefault(pair.Key),
                    targets = pair.Value.Where(tile => tile.Z == 0).Select(tile =>
                        Navigation.Reference(location.NameOrUniqueName, new Point((int)tile.X, (int)tile.Y))).ToArray(),
                }).ToArray(),
                floors = room.floorTiles.Select(pair => new
                {
                    id = pair.Key, applied = room.appliedFloor.GetValueOrDefault(pair.Key),
                    target = pair.Value.Count == 0 ? null : Navigation.Reference(location.NameOrUniqueName,
                        new Point((int)pair.Value[0].X, (int)pair.Value[0].Y)),
                }).ToArray(),
            } : null,
            menu = specialMenu, museum, arcade = ArcadeSnapshot(),
            festival = festival is null ? null : new
            {
                festival.id, name = festival.FestivalName, score = player.festivalScore,
                timer = festival.festivalTimer, activity = festival.playerControlSequence ? festival.playerControlSequenceID : null,
                minigame = Game1.currentMinigame?.minigameId(),
                game = ReadFestivalGame(),
            },
            horse_id = player.mount?.HorseId.ToString("N"),
            next_mail_id = Game1.mailbox.FirstOrDefault(),
        };
    }

    internal static IEnumerable<Entry> Entries(GameLocation location, Farmer player)
    {
        var festival = Festival(location);
        var layer = location.Map?.GetLayer("Buildings");
        if (festival is not null)
        {
            string eventKey = $"{festival.id}:{Game1.year}";
            foreach (var npc in festival.actors)
                yield return new Entry($"festival_actor:{eventKey}:{npc.Name}", "festival_actor", npc.TilePoint);
            if (layer is not null)
                foreach (var tile in location.warps.Where(warp => !warp.npcOnly.Value).Select(warp =>
                    new Point(Math.Clamp(warp.X, 0, layer.LayerWidth - 1), Math.Clamp(warp.Y, 0, layer.LayerHeight - 1))).Distinct())
                    yield return new Entry($"festival_exit:{eventKey}:{tile.X}:{tile.Y}", "festival_exit", tile);
            if (festival.playerControlSequenceID == "eggHunt" && location.Map?.GetLayer("Paths") is { } paths)
                for (int y = 0; y < paths.LayerHeight; y++)
                for (int x = 0; x < paths.LayerWidth; x++)
                    if (paths.Tiles[x, y]?.TileSheet.Id.StartsWith("fest", StringComparison.Ordinal) == true
                        && festival.festivalProps.Any(prop => prop.isColliding(new Rectangle(x * 64, y * 64, 64, 64))))
                        yield return new Entry($"festival_egg:{eventKey}:{x}:{y}", "festival_egg", new Point(x, y));
        }
        else
        {
            foreach (var horse in location.characters.OfType<Horse>())
                if (horse.rider is null)
                    yield return new Entry($"horse:{horse.HorseId:N}", "horse", horse.TilePoint, Horse: horse);
            foreach (var tv in location.furniture.OfType<TV>())
            {
                var box = tv.GetBoundingBox();
                var front = new Point(box.Left / 64, (box.Bottom - 1) / 64);
                for (int x = front.X; x < box.Right / 64; x++)
                    yield return new Entry($"tv:{location.furniture.GuidOf(tv):N}:{x}", "tv",
                        new Point(x, front.Y), Television: tv);
            }
            if (location is Farm farm)
                yield return TileEntry("mail", farm.GetMainMailboxPosition());
        }

        if (layer is null)
            yield break;
        for (int y = 0; y < layer.LayerHeight; y++)
        for (int x = 0; x < layer.LayerWidth; x++)
        {
            if (layer.Tiles[x, y] is not { } tile)
                continue;
            var point = new Point(x, y);
            string? action = location.doesTileHaveProperty(x, y, "Action", "Buildings");
            string? kind = festival is not null
                ? FestivalEntry(festival, tile, action)
                : action?.Split(' ', 2)[0] switch
                {
                    "Arcade_Prairie" => "prairie_king",
                    "Arcade_Minecart" => "junimo_kart",
                    "MinecartTransport" => "minecart",
                    "BoatTicket" when location is BoatTunnel => "boat",
                    "Gunther" when location is LibraryMuseum => "museum",
                    "Rearrange" when location is LibraryMuseum => "museum_rearrange",
                    "Mailbox" when location is not Farm => "mail",
                    "Forge" => "forge",
                    _ when location is Caldera && y == 21 && x is 22 or 23 => "forge",
                    _ => location is BusStop && tile.TileSheet.Id == "outdoors"
                        ? tile.TileIndex switch { 1057 => "bus", 958 or 1080 or 1081 => "minecart", _ => null }
                        : null,
                };
            if (kind is not null)
                yield return festival is null ? TileEntry(kind, point, action)
                    : new Entry($"{kind}:{festival.id}:{Game1.year}:{x}:{y}", kind, point, action);
        }
    }

    private static string? FestivalEntry(Event festival, xTile.Tiles.Tile tile, string? action)
    {
        if (action?.Split(' ', 2)[0] is "Shop" or "OpenShop")
            return "festival_shop";
        if (festival.id != "festival_fall16" || tile.TileSheet.Id != "untitled tile sheet")
            return null;
        return tile.TileIndex switch
        {
            501 or 502 => "festival_slingshot", 503 or 504 => "festival_fishing",
            540 => "festival_strength", 510 or 511 => "festival_shop",
            _ => null,
        };
    }

    private static Entry TileEntry(string kind, Point tile, string? action = null)
        => new($"{kind}:{tile.X}:{tile.Y}", kind, tile, action);

    internal static string? Unavailable(Entry entry, Farmer player)
        => entry.Kind switch
        {
            "junimo_kart" when !player.hasSkullKey => "not_unlocked",
            "bus" when !Game1.MasterPlayer.mailReceived.Contains("ccVault") => "not_unlocked",
            "boat" when !Game1.MasterPlayer.mailReceived.Contains("willyBoatFixed") => "not_unlocked",
            "minecart" when DataLoader.Minecarts(Game1.content).TryGetValue(MinecartNetwork(entry), out var network)
                && !GameStateQuery.CheckConditions(network.UnlockCondition, Game1.currentLocation) => "not_unlocked",
            "bus" or "boat" or "minecart" or "horse" when player.mount is not null => "already_mounted",
            "mail" when Game1.mailbox.Count == 0 => "no_unread_mail",
            _ => null,
        };

    internal static string MinecartNetwork(Entry entry) => entry.Native?.Split(' ').ElementAtOrDefault(1) ?? "Default";

    internal static bool Open(Entry entry, GameLocation location, Farmer player)
    {
        var tile = new xTile.Dimensions.Location(entry.Tile.X, entry.Tile.Y);
        return entry.Kind switch
        {
            "tv" => entry.Television!.checkForAction(player),
            "horse" => entry.Horse!.checkAction(player, location),
            "festival_exit" => Festival(location)?.TryStartEndFestivalDialogue(player) == true,
            "festival_actor" or "festival_shop" or "festival_slingshot" or "festival_fishing" or "festival_strength" or "festival_egg" =>
                Festival(location)?.checkAction(tile, Game1.viewport, player) == true,
            "bus" or "boat" => location.checkAction(tile, Game1.viewport, player),
            "forge" when location is Caldera && entry.Native != "Forge" => location.checkAction(tile, Game1.viewport, player),
            "mail" when location is Farm => OpenMailbox(location),
            "minecart" when entry.Native?.StartsWith("MinecartTransport") != true =>
                location.checkAction(tile, Game1.viewport, player),
            _ => entry.Native is not null && Navigation.PerformAction(location, player, entry.Tile, entry.Native),
        };
    }

    private static bool OpenMailbox(GameLocation location)
    {
        location.mailbox();
        return true;
    }

    internal static object LetterState(LetterViewerMenu letter, Farmer player) => new
    {
        mail_id = letter.mailTitle, page = letter.page, total_pages = letter.mailMessage.Count,
        text = letter.mailMessage.ElementAtOrDefault(letter.page), attachments = letter.itemsLeftToGrab(),
        ready = letter.scale >= 1f,
        registered = letter.mailTitle is not null && player.mailReceived.Contains(letter.mailTitle),
    };

    internal static object ForgeState(ForgeMenu forge) => new
    {
        busy = forge.IsBusy(), equipment = ItemState(forge.leftIngredientSpot.item),
        material = ItemState(forge.rightIngredientSpot.item), held = ItemState(forge.heldItem),
    };

    internal static object? ItemState(Item? item) => item is null ? null : new
    {
        item_id = item.QualifiedItemId, quantity = item.Stack, quality = item.Quality,
        enchantments = item is Tool tool ? tool.enchantments.Select(value => new
        {
            type = value.GetType().Name, level = value.GetLevel(),
        }).ToArray() : null,
        combined_rings = item is CombinedRing combined ? combined.combinedRings.Select(value => value.QualifiedItemId).ToArray() : null,
        weapon = item is StardewValley.Tools.MeleeWeapon weapon ? new
        {
            min_damage = weapon.minDamage.Value, max_damage = weapon.maxDamage.Value, speed = weapon.speed.Value,
            knockback = weapon.knockback.Value, crit_chance = weapon.critChance.Value, crit_multiplier = weapon.critMultiplier.Value,
        } : null,
    };

    private static IEnumerable<Point> MuseumSites(LibraryMuseum museum)
    {
        var bounds = museum.getMuseumDonationBounds();
        for (int y = bounds.Top; y < bounds.Bottom; y++)
        for (int x = bounds.Left; x < bounds.Right; x++)
            if (museum.isTileSuitableForMuseumPiece(x, y))
                yield return new Point(x, y);
    }

    internal static bool TryMuseumPixel(MuseumMenu menu, Point tile, out Point pixel)
    {
        pixel = new Point(
            (int)Utility.ModifyCoordinateForUIScale(tile.X * 64 + 32 - Game1.viewport.X),
            (int)Utility.ModifyCoordinateForUIScale(tile.Y * 64 + 32 - Game1.viewport.Y));
        return pixel.X >= 0 && pixel.X < Game1.uiViewport.Width && pixel.Y >= 0
            && pixel.Y < Game1.uiViewport.Height && !menu.inventory.isWithinBounds(pixel.X, pixel.Y)
            && menu.okButton?.containsPoint(pixel.X, pixel.Y) != true;
    }
}
