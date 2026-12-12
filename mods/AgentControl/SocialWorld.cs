using System.Reflection;
using Microsoft.Xna.Framework;
using Netcode;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Quests;

namespace AgentControl;

internal static class SocialWorld
{
    internal static readonly string[] Commands = ["talk_to", "give_gift", "quest_accept", "quest_deliver",
        "quest_claim", "event_choose", "bundle_donate", "joja_purchase", "island_depart"];
    internal static bool NeedsTarget(string command)
        => command is "talk_to" or "give_gift" or "quest_deliver" or "island_depart";

    internal static readonly string[] Projects = ["Vault", "BoilerRoom", "CraftsRoom", "Pantry", "FishTank"];
    private const string CenterIntroEvent = "611439";
    private const string JunimoScrollSeen = "seenJunimoNote";
    private const string WizardLetter = "wizardJunimoNote";
    private const string WizardIntroEvent = "112";
    private const string MineIntroEvent = "100162";
    private static readonly FieldInfo? MountainLandslide =
        typeof(Mountain).GetField("landslide", BindingFlags.Instance | BindingFlags.NonPublic);
    private const string WillyIntroMail = "spring_2_1";
    private const string WillyIntroEvent = "739330";
    internal static bool Joja => Game1.MasterPlayer.hasOrWillReceiveMail("JojaMember");
    internal static bool CenterDoorOpen => Game1.MasterPlayer.mailReceived.Contains("ccDoorUnlock")
        || Game1.MasterPlayer.mailReceived.Contains("JojaMember");
    internal static bool CenterComplete => Game1.MasterPlayer.hasOrWillReceiveMail("ccIsComplete");
    internal static bool BoatReady => Game1.MasterPlayer.hasOrWillReceiveMail("willyBoatFixed")
        && Game1.MasterPlayer.hasOrWillReceiveMail("willyBoatTicketMachine");
    internal static bool PlayerFree(Farmer player)
        => Context.IsPlayerFree && player.CanMove && !player.UsingTool && !Game1.isWarping
            && !Game1.eventUp && Game1.currentMinigame is null && Game1.activeClickableMenu is null;

    internal static bool IsPerson(NPC npc) => npc.IsVillager && !npc.IsInvisible && !npc.SimpleNonVillagerNPC;

    internal static bool CanInteract(NPC npc, Farmer player)
        => npc.canTalk() && !npc.isSleeping.Value && !player.isRidingHorse();

    internal static object NpcInfo(JObject request)
    {
        string? id = request["npc_id"]?.Type == JTokenType.String ? (string?)request["npc_id"] : null;
        if (id is not { Length: > 0 and <= 128 } || !NPC.TryGetData(id, out var data) || data is null)
            return new SampleFailure("npc_info_missing", "当前游戏数据中没有该 NPC");

        string scheduleAsset = $"Characters/schedules/{id}";
        var schedules = Game1.content.DoesAssetExist<Dictionary<string, string>>(scheduleAsset)
            ? Game1.content.Load<Dictionary<string, string>>(scheduleAsset) : null;
        var tastes = Game1.NPCGiftTastes.TryGetValue(id, out string? row) ? row.Split('/') : [];
        string[] labels = ["love", "like", "dislike", "hate", "neutral"];
        return new
        {
            schema = Protocol.SchemaVersion, ok = true, npc_id = id, game_version = Game1.version, source = "game_data",
            birthday = data.BirthSeason is { } season ? new { season = season.ToString().ToLowerInvariant(), day = data.BirthDay } : null,
            schedule_asset = scheduleAsset, schedule_rules = schedules,
            gift_rules = Enumerable.Range(0, Math.Min(labels.Length, tastes.Length / 2)).Select(index =>
            {
                var tokens = tastes[2 * index + 1].Split(' ', StringSplitOptions.RemoveEmptyEntries);
                return new
                {
                    preference = labels[index],
                    item_ids = tokens.Select(ItemRegistry.QualifyItemId).OfType<string>().ToArray(),
                    other_rules = tokens.Where(token => ItemRegistry.QualifyItemId(token) is null).ToArray(),
                };
            }).ToArray(),
            sources = new
            {
                birthday = "https://stardewvalleywiki.com/Modding:NPC_data",
                schedules = "https://stardewvalleywiki.com/Modding:Schedule_data",
                gifts = "https://stardewvalleywiki.com/Modding:Items",
            },
        };
    }

    internal static object Person(GameLocation location, NPC npc, Farmer player)
    {
        player.friendshipData.TryGetValue(npc.Name, out var friendship);
        var approach = location.Map is null ? null : Navigation.Approach(location, npc.TilePoint);
        return new
        {
            npc_id = npc.Name, name = npc.displayName,
            target = Navigation.Reference(location.NameOrUniqueName, npc.TilePoint),
            approach, in_current_map = ReferenceEquals(location, Game1.currentLocation),
            interactable = ReferenceEquals(location, Game1.currentLocation) && PlayerFree(player) && approach is not null && CanInteract(npc, player),
            sleeping = npc.isSleeping.Value, friendship_points = friendship?.Points ?? 0,
            talked_today = friendship?.TalkedToToday ?? false,
            gifts_today = friendship?.GiftsToday ?? 0, gifts_this_week = friendship?.GiftsThisWeek ?? 0,
            accepts_gifts = npc.CanReceiveGifts(), birthday_today = npc.isBirthday(),
        };
    }

    internal static string QuestId(Quest quest, bool board = false)
        => board || quest.dailyQuest.Value
            ? $"board:{(board ? Game1.Date.TotalDays : quest.dayQuestAccepted.Value)}"
            : $"quest:{quest.id.Value}";
    internal const string ClaimedPrefix = "stardewagent.AgentControl/claimed/";

    internal static object QuestState(Quest quest, string source, bool board = false)
        => new
        {
            quest_id = QuestId(quest, board), source, type = quest.questType.Value,
            title = quest.questTitle, description = quest.questDescription, objective = quest.currentObjective,
            status = board || source == "letter" ? "offered" : quest.destroy.Value ? "closed"
                : quest.completed.Value ? "completed" : "active",
            days_left = board ? 2 : quest.IsTimedQuest() ? quest.GetDaysLeft() : (int?)null,
            reward = quest.GetMoneyReward(),
            delivery = quest is ItemDeliveryQuest delivery ? new
            {
                npc_id = delivery.target.Value, item_id = delivery.ItemId.Value, quantity = delivery.number.Value,
            } : null,
        };

    internal static Point? TicketTile(GameLocation location)
    {
        if (location is not BoatTunnel || location.Map.GetLayer("Buildings") is not { } layer)
            return null;
        for (int y = 0; y < layer.LayerHeight; y++)
        for (int x = 0; x < layer.LayerWidth; x++)
            if (layer.Tiles[x, y] is not null && location.doesTileHaveProperty(x, y, "Action", "Buildings") == "BoatTicket")
                return new Point(x, y);
        return null;
    }

    internal static object EventState(Farmer player, MenuState.Snapshot? menu) => new
    {
        active = Game1.eventUp, event_id = Game1.CurrentEvent?.id, command = Game1.CurrentEvent?.CurrentCommand,
        controllable = PlayerFree(player), page_id = Game1.eventUp && menu?.kind == "dialogue" ? menu.id : null,
        options = Game1.eventUp && menu?.kind == "dialogue" ? menu.options : [],
        text = Game1.eventUp && Game1.activeClickableMenu is DialogueBox dialogue ? dialogue.getCurrentString() : null,
    };

    internal static string PageSignature(IClickableMenu menu) => menu switch
    {
        Billboard board => $"board:{Game1.Date.TotalDays}:{board.acceptQuestButton.visible}",
        LetterViewerMenu letter => $"letter:{letter.mailTitle}:{letter.questID}:{letter.page}:{letter.ShouldShowInteractable()}",
        JunimoNoteMenu note => $"bundle:{note.currentPageBundle?.bundleIndex}:{note.specificBundlePage}",
        JojaCDMenu => "joja",
        _ => "",
    };

    internal static string? WizardLetterStatus(IEnumerable<string> received, IEnumerable<string> mailbox,
        IEnumerable<string> pending)
    {
        if (received.Contains(WizardLetter))
            return "read";
        if (mailbox.Contains(WizardLetter))
            return "mailbox";
        if (pending.Contains(WizardLetter))
            return "scheduled";
        // A no-letter marker is not the invitation scheduled by the original scroll.
        return pending.Contains(WizardLetter + "%&NL&%") ? null : "none";
    }

    private static bool? MineEntranceOpen()
        => Game1.getLocationFromName("Mountain") is Mountain mountain
            && MountainLandslide?.GetValue(mountain) is NetBool landslide
            ? !landslide.Value : null;

    internal static object Snapshot(GameLocation location, Farmer player, MenuState.Snapshot? menu)
    {
        // Read the same weather state as the native sunny precondition, without initializing a missing context.
        var town = Game1.getLocationFromName("Town");
        bool? townRaining = town is not null
            && Game1.netWorldState.Value.LocationWeather.TryGetValue(town.GetLocationContextId(), out var weather)
            ? weather?.IsRaining : null;
        var people = new Dictionary<string, object>(StringComparer.Ordinal);
        void ReadPeople(GameLocation map)
        {
            foreach (var npc in map.characters.Where(IsPerson))
                people.TryAdd(npc.Name, Person(map, npc, player));
        }
        ReadPeople(location);
        Utility.ForEachLocation(map =>
        {
            if (!ReferenceEquals(location, map))
                ReadPeople(map);
            return true;
        });

        var active = Game1.activeClickableMenu;
        var quests = player.questLog.Where(quest => !quest.IsHidden()).Select(quest => QuestState(quest, "journal")).ToList();
        if (Game1.CanAcceptDailyQuest() && Game1.questOfTheDay is { accepted.Value: false } board)
            quests.Add(QuestState(board, "board", board: true));
        if (active is LetterViewerMenu { questID: { } letterId } && Quest.getQuestFromId(letterId) is { } letter)
            quests.Add(QuestState(letter, "letter"));

        return new
        {
            source = "game",
            npcs = people.Values.ToArray(), quests,
            claimed_quests = player.modData.Keys.Where(key => key.StartsWith(ClaimedPrefix, StringComparison.Ordinal))
                .Select(key => key[ClaimedPrefix.Length..]).ToArray(),
            quest_offer = active switch
            {
                Billboard billboard when billboard.acceptQuestButton.visible && Game1.CanAcceptDailyQuest()
                    => new { page_id = menu?.id, quest_id = $"board:{Game1.Date.TotalDays}", available = true },
                LetterViewerMenu { questID: { } id } letterMenu
                    => new { page_id = menu?.id, quest_id = $"quest:{id}", available = letterMenu.ShouldShowInteractable() },
                _ => null,
            },
            event_state = EventState(player, menu),
            progression = new
            {
                route = Joja ? "joja" : CenterComplete ? "community_center" : "undecided",
                community_center_available = CenterDoorOpen && !Joja,
                community_center_complete = CenterComplete, joja_member = Joja,
                community_center_intro_seen = player.eventsSeen.Contains(CenterIntroEvent),
                community_center_town_raining = townRaining,
                community_center_scroll_seen = player.mailReceived.Contains(JunimoScrollSeen),
                community_center_wizard_letter = WizardLetterStatus(player.mailReceived, player.mailbox, player.mailForTomorrow),
                community_center_wizard_intro_seen = player.eventsSeen.Contains(WizardIntroEvent),
                community_center_scroll_deciphered = player.hasOrWillReceiveMail("canReadJunimoText"),
                mine_entrance_open = MineEntranceOpen(),
                mine_intro_seen = player.eventsSeen.Contains(MineIntroEvent),
                willy_intro_mail_received = Game1.MasterPlayer.mailReceived.Contains(WillyIntroMail)
                    || player.mailReceived.Contains(WillyIntroMail),
                willy_intro_seen = player.eventsSeen.Contains(WillyIntroEvent)
                    || Game1.eventsSeenSinceLastLocationChange.Contains(WillyIntroEvent),
                projects = Projects.Select((id, index) => new
                {
                    project_id = id, complete = Game1.MasterPlayer.hasOrWillReceiveMail($"cc{id}"),
                    purchased = Game1.MasterPlayer.hasOrWillReceiveMail($"joja{id}"),
                    price = active is JojaCDMenu joja ? joja.getPriceFromButtonNumber(index) : (int?)null,
                }).ToArray(),
                bundle_progress = Game1.getLocationFromName("CommunityCenter") is CommunityCenter center && !Joja
                    ? center.bundlesDict() : null,
                bundle_page = active is JunimoNoteMenu note ? new
                {
                    page_id = menu?.id, bundle_id = note.specificBundlePage ? note.currentPageBundle?.bundleIndex : null,
                    can_donate = !Joja && !note.fromGameMenu && !note.scrambledText && JunimoNoteMenu.canClick
                        && note.heldItem is null && note.partialDonationItem is null,
                    bundles = note.bundles.Select(bundle => new
                    {
                        bundle_id = bundle.bundleIndex, name = bundle.label ?? bundle.name, complete = bundle.complete,
                        ingredients = bundle.ingredients.Select((ingredient, index) => new
                        {
                            ingredient_index = index, item_id = ingredient.category is null ? ItemRegistry.QualifyItemId(ingredient.id) : null,
                            category = ingredient.category,
                            quantity = ingredient.stack, quality = ingredient.quality, complete = ingredient.completed,
                            preserves_id = ingredient.preservesId,
                        }).ToArray(),
                    }).ToArray(),
                } : null,
                joja_page_id = active is JojaCDMenu ? menu?.id : null,
                island = IslandState(location, player),
            },
        };
    }

    internal static object IslandState(GameLocation location, Farmer player, string? ticketPhase = null,
        MenuState.Snapshot? ticketPrompt = null, int? goldSpent = null) => new
    {
        back_room_open = player.mailReceived.Contains("willyBackRoomInvitation"), boat_repaired = BoatReady,
        ticket_price = (Game1.getLocationFromName("BoatTunnel") as BoatTunnel)?.TicketPrice,
        ticket_target = TicketTile(location) is { } tile ? Navigation.Reference(location.NameOrUniqueName, tile) : null,
        ticket_approach = TicketTile(location) is { } target ? Navigation.Approach(location, target) : null,
        destination = "IslandSouth", map_id = location.NameOrUniqueName,
        controllable = PlayerFree(player), wallet = player.Money,
        ticket_phase = ticketPhase, ticket_prompt = ticketPrompt, gold_spent = goldSpent,
    };
}
