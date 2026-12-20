using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Quests;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    private sealed class SocialJob
    {
        public NPC? Person { get; set; }
        public Event? Event { get; set; }
        public int Price { get; set; }
        public int Money { get; set; }
        public string? TicketPage { get; set; }
        public string? TicketChoice { get; set; }
        public bool TicketPaid { get; set; }
    }

    private void TickSocial(Job job, GameLocation location, Farmer player)
    {
        var command = job.Request.Command;
        var args = JObject.Parse(job.Request.ActionArgs!);
        if (job.Request.Map is { } map
            && (!ReferenceEquals(location, job.SocialOrigin) || map != location.NameOrUniqueName || Game1.isWarping)
            && !(command == "island_depart" && job.Social?.TicketPaid == true
                && (ReferenceEquals(location, job.SocialOrigin) || location.NameOrUniqueName == "IslandSouth")))
        {
            Finish(job, job.Invoked ? "unknown" : "failed", "map_changed");
            return;
        }
        if (command == "event_choose")
        {
            ChooseEvent(job, player, args);
            return;
        }
        if (command == "island_depart")
        {
            DepartIsland(job, location, player, args);
            return;
        }
        var page = Menus.Read();
        switch (command)
        {
            case "quest_accept":
            case "bundle_donate":
            case "joja_purchase":
                if (Game1.eventUp || page is null || page.id != ReadId(args["page_id"]))
                {
                    Finish(job, "failed", "stale_menu");
                    return;
                }
                if (command == "quest_accept")
                    AcceptQuest(job, player, args);
                else if (command == "bundle_donate")
                    DonateBundle(job, location, player, args);
                else
                    PurchaseJoja(job, location, player, args);
                return;
        }
        if (command != "quest_claim" && player.isRidingHorse())
        {
            Finish(job, "failed", "player_mounted");
            return;
        }
        if (!SocialWorld.PlayerFree(player) || player.controller is not null)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (command == "quest_claim")
        {
            ClaimQuest(job, player, args);
            return;
        }

        string? npcId = ReadId(args["npc_id"]);
        var npc = location.characters.FirstOrDefault(person => person.Name == npcId && ReferenceEquals(person.currentLocation, location) && SocialWorld.IsPerson(person));
        if (npc is null || npc.TilePoint != job.Request.Target || job.Social?.Person is { } observed && !ReferenceEquals(npc, observed))
        {
            Finish(job, "failed", "npc_moved");
            return;
        }
        if (!SocialWorld.CanInteract(npc, player))
        {
            Finish(job, "failed", player.isRidingHorse() ? "player_mounted" : "npc_unavailable",
                SocialWorld.Person(location, npc, player));
            return;
        }
        job.Social ??= new SocialJob { Person = npc };
        if (!SocialApproach(job, location, player))
            return;

        player.faceDirection(Array.IndexOf(Directions, npc.TilePoint - player.TilePoint));
        player.friendshipData.TryGetValue(npc.Name, out var friendship);
        var before = SocialWorld.Person(location, npc, player);
        if (command == "talk_to")
        {
            job.NavigationBefore = before;
            if (player.TemporaryItem is not null)
            {
                Finish(job, "failed", "player_busy");
                return;
            }
            job.Invoked = true;
            bool stowed = player.netItemStowed.Value;
            try
            {
                player.netItemStowed.Value = true;
                player.UpdateItemStow();
                npc.checkAction(player, location);
            }
            finally
            {
                player.netItemStowed.Value = stowed;
                player.UpdateItemStow();
            }
            var reply = Menus.Read($"npc:{npc.Name}");
            bool talked = player.hasPlayerTalkedToNPC(npc.Name);
            bool dialogue = Game1.activeClickableMenu is DialogueBox box && ReferenceEquals(box.characterDialogue?.speaker, npc);
            Finish(job, talked && dialogue ? "succeeded" : "unknown",
                talked && dialogue ? "talked" : "conversation_unverified",
                new { npc = SocialWorld.Person(location, npc, player), menu = reply });
            return;
        }

        if (!SocialItem(player, args, out int slot, out var item) || item is not SObject || player.TemporaryItem is not null)
        {
            Finish(job, "failed", "slot_changed");
            return;
        }
        int quantity = item.Stack;
        var originalSlot = SlotState(player, slot);
        if (command == "give_gift")
        {
            int daily = friendship?.GiftsToday ?? 0, weekly = friendship?.GiftsThisWeek ?? 0;
            job.NavigationBefore = new { npc = before, slot = originalSlot };
            if (daily >= 1 || weekly >= 2 && player.spouse != npc.Name && !npc.isBirthday() && npc is not StardewValley.Characters.Child)
            {
                Finish(job, "failed", daily >= 1 ? "daily_gift_limit" : "weekly_gift_limit");
                return;
            }

            // Active-object interaction also handles quests, proposals and special NPC requests.
            // Refuse those paths before invoking the vanilla gift interaction.
            if (!npc.CanReceiveGifts() || friendship?.IsDivorced() == true || !item.canBeGivenAsGift()
                || ((SObject)item).questItem.Value || item.QualifiedItemId is "(O)809" or "(O)458" or "(O)460"
                    or "(O)277" or "(O)897" or "(O)StardropTea" or "(O)233"
                || npc.Name is "Henchman" or "Birdie"
                || item.HasContextTag(ItemContextTagManager.SanitizeContextTag("propose_roommate_" + npc.Name)))
            {
                Finish(job, "failed", "gift_unavailable");
                return;
            }
            if (player.team.specialOrders.Any(order => order.onItemDelivered?.GetInvocationList()
                    .Cast<Func<Farmer, NPC, Item, bool, int>>()
                    .Any(probe => probe(player, npc, item, true) > 0) == true)
                || player.questLog.Any(quest => !quest.completed.Value && !quest.destroy.Value
                    && (quest is ItemDeliveryQuest deliveryQuest && deliveryQuest.target.Value == npc.Name
                        && deliveryQuest.ItemId.Value == item.QualifiedItemId
                        || quest.OnItemOfferedToNpc(npc, item, true))))
            {
                Finish(job, "failed", "quest_intercepts_gift");
                return;
            }

            WithSocialSlot(job, player, slot, () => npc.tryToReceiveActiveObject(player));
            player.friendshipData.TryGetValue(npc.Name, out friendship);
            bool gifted = SlotDeducted(player, slot, item, quantity - 1)
                && friendship?.GiftsToday == daily + 1 && friendship.GiftsThisWeek == weekly + 1;
            Finish(job, gifted ? "succeeded" : "unknown", gifted ? "gift_given" : "gift_unverified",
                new { npc = SocialWorld.Person(location, npc, player), slot = SlotState(player, slot) });
            return;
        }

        var delivery = FindQuest(player, args) as ItemDeliveryQuest;
        if (delivery is null || delivery.completed.Value || delivery.destroy.Value
            || delivery.IsTimedQuest() && delivery.GetDaysLeft() <= 0
            || delivery.target.Value != npc.Name || delivery.ItemId.Value != item.QualifiedItemId
            || delivery.number.Value < 1 || quantity < delivery.number.Value)
        {
            Finish(job, "failed", "delivery_requirements_changed");
            return;
        }
        job.NavigationBefore = new { quest = SocialWorld.QuestState(delivery, "journal"), slot = originalSlot };
        WithSocialSlot(job, player, slot, () => delivery.OnItemOfferedToNpc(npc, item, false));
        bool delivered = delivery.completed.Value && SlotDeducted(player, slot, item, quantity - delivery.number.Value);
        Finish(job, delivered ? "succeeded" : "unknown", delivered ? "quest_delivered" : "delivery_unverified",
            new { quest = SocialWorld.QuestState(delivery, "journal"), slot = SlotState(player, slot) });
    }

    private bool SocialApproach(Job job, GameLocation location, Farmer player)
    {
        if (job.Elapsed.Elapsed.TotalSeconds >= 20)
        {
            Finish(job, "failed", "movement_timeout");
            return false;
        }
        if (FollowRoute(job, player))
            return false;
        if (Array.IndexOf(Directions, job.Request.Target - player.TilePoint) >= 0)
            return true;
        if (++job.RouteAttempts <= 3 && FindRoute(location, player, job.Request.Target, adjacent: true) is { Count: > 0 } path)
            StartRoute(job, location, player, path);
        else
            Finish(job, "failed", "unreachable");
        return false;
    }

    private static bool SocialItem(Farmer player, JObject args, out int slot, out Item item)
    {
        item = null!;
        if (!ReadInt(args["slot"], out slot) || At(player.Items, slot) is not { Stack: > 0 } found
            || found.QualifiedItemId != ReadId(args["item_id"])
            || !ReadInt(args["quality"], out int quality) || found.Quality != quality)
            return false;
        item = found;
        return true;
    }

    private static object SlotState(Farmer player, int slot)
    {
        var item = At(player.Items, slot);
        return new { slot, item_id = item?.QualifiedItemId, quality = item?.Quality, quantity = item?.Stack ?? 0 };
    }

    private static bool SlotDeducted(Farmer player, int slot, Item item, int remaining)
        => remaining == 0 ? At(player.Items, slot) is null
            : ReferenceEquals(At(player.Items, slot), item) && item.Stack == remaining;

    private static void WithSocialSlot(Job job, Farmer player, int slot, Action action)
    {
        int selected = player.CurrentToolIndex;
        bool stowed = player.netItemStowed.Value;
        try
        {
            player.CurrentToolIndex = slot;
            player.UpdateItemStow();
            job.Invoked = true;
            action();
        }
        finally
        {
            player.CurrentToolIndex = selected;
            player.netItemStowed.Value = stowed;
            player.UpdateItemStow();
        }
    }

    private static Quest? FindQuest(Farmer player, JObject args)
        => player.questLog.FirstOrDefault(quest => !quest.destroy.Value && SocialWorld.QuestId(quest) == ReadId(args["quest_id"]));

    private void AcceptQuest(Job job, Farmer player, JObject args)
    {
        if (FindQuest(player, args) is { } existing && !existing.destroy.Value)
        {
            Finish(job, "succeeded", "already_accepted", SocialWorld.QuestState(existing, "journal"));
            return;
        }
        var id = ReadId(args["quest_id"]);
        switch (Game1.activeClickableMenu)
        {
            case Billboard board when board.acceptQuestButton.visible && Game1.CanAcceptDailyQuest()
                && Game1.questOfTheDay is { accepted.Value: false } offered && id == SocialWorld.QuestId(offered, board: true):
                job.NavigationBefore = SocialWorld.QuestState(offered, "board", board: true);
                job.Invoked = true;
                Click(board, board.acceptQuestButton);
                break;
            case LetterViewerMenu { questID: { } letterId } letter when $"quest:{letterId}" == id
                && letter.ShouldShowInteractable() && Quest.getQuestFromId(letterId) is { } attached:
                job.NavigationBefore = SocialWorld.QuestState(attached, "letter");
                job.Invoked = true;
                letter.AcceptQuest();
                break;
            default:
                Finish(job, "failed", "quest_offer_changed");
                return;
        }
        var accepted = FindQuest(player, args);
        Finish(job, accepted is null ? "unknown" : "succeeded", accepted is null ? "quest_accept_unverified" : "quest_accepted",
            accepted is null ? null : SocialWorld.QuestState(accepted, "journal"));
    }

    private void ClaimQuest(Job job, Farmer player, JObject args)
    {
        string? id = ReadId(args["quest_id"]);
        string key = SocialWorld.ClaimedPrefix + id;
        if (id is not null && player.modData.ContainsKey(key))
        {
            Finish(job, "succeeded", "already_claimed", new { quest_id = id, gold_gained = 0, wallet = player.Money });
            return;
        }
        var quest = FindQuest(player, args);
        if (id is null || quest is null || !quest.HasMoneyReward() || quest.destroy.Value)
        {
            Finish(job, "failed", "reward_unavailable");
            return;
        }
        int before = player.Money;
        int reward = quest.GetMoneyReward();
        job.NavigationBefore = new { quest = SocialWorld.QuestState(quest, "journal"), wallet = before };
        job.Invoked = true;
        // Same wallet credit and native claim hook as QuestLog's reward button.
        player.Money += reward;
        quest.OnMoneyRewardClaimed();
        bool claimed = quest.destroy.Value && !quest.HasMoneyReward() && player.Money - before == reward;
        if (quest.destroy.Value && !quest.HasMoneyReward())
            player.modData[key] = "1";
        Finish(job, claimed ? "succeeded" : "unknown", claimed ? "reward_claimed" : "reward_unverified",
            new { quest_id = id, gold_gained = player.Money - before, wallet = player.Money, claimed });
    }

    private void ChooseEvent(Job job, Farmer player, JObject args)
    {
        var page = Menus.Read(eventOptions: true);
        var current = Game1.CurrentEvent;
        if (job.Invoked)
        {
            var after = SocialWorld.EventState(player, page);
            if (SocialWorld.PlayerFree(player))
                Finish(job, "succeeded", "event_finished", after);
            else if (ReferenceEquals(job.Social!.Event, current) && page?.kind == "dialogue"
                && page.id != ReadId(args["page_id"]) && page.options.Any(option => option.available))
                Finish(job, "succeeded", "event_page_changed", after);
            else if (job.Elapsed.Elapsed.TotalSeconds >= 28)
                Finish(job, "unknown", "event_effect_unverified", after);
            return;
        }
        if (!Game1.eventUp || current is null || page?.kind != "dialogue" || page.id != ReadId(args["page_id"]))
        {
            Finish(job, "failed", "stale_event_page");
            return;
        }
        if (!page.options.Any(option => option.id == ReadId(args["choice_id"]) && option.available))
        {
            Finish(job, "failed", "invalid_event_choice");
            return;
        }
        job.Social = new SocialJob { Event = current };
        job.NavigationBefore = SocialWorld.EventState(player, page);
        job.Invoked = true;
        if (!Menus.Choose((string)args["choice_id"]!))
            Finish(job, "failed", "menu_not_ready");
    }

    private static void Click(IClickableMenu menu, ClickableComponent button)
        => menu.receiveLeftClick(button.bounds.Center.X, button.bounds.Center.Y);

    private void DonateBundle(Job job, GameLocation location, Farmer player, JObject args)
    {
        if (SocialWorld.Joja || location is not CommunityCenter center
            || Game1.activeClickableMenu is not JunimoNoteMenu { fromGameMenu: false, scrambledText: false,
                heldItem: null, partialDonationItem: null } menu || !JunimoNoteMenu.canClick
            || !ReadInt(args["bundle_id"], out int id) || !ReadInt(args["ingredient_index"], out int index)
            || !SocialItem(player, args, out int slot, out var item))
        {
            Finish(job, "failed", "bundle_unavailable");
            return;
        }
        var bundle = menu.bundles.FirstOrDefault(candidate => candidate.bundleIndex == id);
        if (bundle is null || bundle.complete || !bundle.depositsAllowed || index < 0 || index >= bundle.ingredients.Count
            || menu.specificBundlePage && !ReferenceEquals(menu.currentPageBundle, bundle)
            || bundle.GetBundleIngredientDescriptionIndexForItem(item) != index
            || !center.bundles.TryGetValue(id, out var flags) || index >= flags.Length || flags[index]
            || item.Stack < bundle.ingredients[index].stack)
        {
            Finish(job, "failed", "bundle_requirements_changed");
            return;
        }
        if (!menu.specificBundlePage)
            Click(menu, bundle);
        var ingredientSlot = menu.ingredientSlots.FirstOrDefault(target => target.item is null);
        if (!ReferenceEquals(bundle, menu.currentPageBundle) || ingredientSlot is null
            || !bundle.canAcceptThisItem(item, ingredientSlot))
        {
            Finish(job, "failed", "bundle_not_ready");
            return;
        }
        int before = item.Stack;
        int expected = bundle.ingredients[index].stack;
        job.NavigationBefore = new { bundle_id = id, ingredient_index = index, complete = false, slot = SlotState(player, slot) };
        job.Invoked = true;
        // The menu consumes from its held stack. Keep ownership of the original slot and restore
        // any remainder there, regardless of stacking rules or other inventory slots.
        player.Items[slot] = null!;
        menu.heldItem = item;
        try
        {
            Click(menu, ingredientSlot);
        }
        finally
        {
            player.Items[slot] = menu.heldItem!;
            menu.heldItem = null!;
        }
        bool completed = center.bundles.TryGetValue(id, out var updated) && index < updated.Length && updated[index];
        bool donated = completed && SlotDeducted(player, slot, item, before - expected);
        Finish(job, donated ? "succeeded" : "unknown", donated ? "bundle_donated" : "donation_unverified",
            new { bundle_id = id, ingredient_index = index, complete = completed, slot = SlotState(player, slot) });
    }

    private void PurchaseJoja(Job job, GameLocation location, Farmer player, JObject args)
    {
        string? id = ReadId(args["project_id"]);
        int index = Array.IndexOf(SocialWorld.Projects, id);
        if (!SocialWorld.Joja || SocialWorld.CenterComplete || location is not JojaMart
            || Game1.activeClickableMenu is not JojaCDMenu menu || index < 0 || index >= menu.checkboxes.Count)
        {
            Finish(job, "failed", "joja_unavailable");
            return;
        }
        if (Game1.MasterPlayer.hasOrWillReceiveMail($"cc{id}"))
        {
            Finish(job, "failed", "project_complete");
            return;
        }
        var button = menu.checkboxes[index];
        int before = player.Money;
        if (!ReadInt(args["price"], out int price) || price != menu.getPriceFromButtonNumber(index)
            || button.name != index.ToString())
        {
            Finish(job, "failed", "project_quote_changed");
            return;
        }
        if (before < price)
        {
            Finish(job, "failed", "insufficient_funds");
            return;
        }
        job.NavigationBefore = new { project_id = id, purchased = false, wallet = before, price };
        job.Invoked = true;
        Click(menu, button);
        bool purchased = Game1.MasterPlayer.hasOrWillReceiveMail($"joja{id}")
            && Game1.MasterPlayer.hasOrWillReceiveMail($"cc{id}") && before - player.Money == price;
        Finish(job, purchased ? "succeeded" : "unknown", purchased ? "project_purchased" : "purchase_unverified",
            new { project_id = id, purchased, wallet = player.Money, gold_spent = before - player.Money });
    }

    private object TicketEvidence(Job job, SocialJob trip, GameLocation location, Farmer player, bool arrived = false)
    {
        var page = location is BoatTunnel { lastQuestionKey: "Boat" } ? Menus.Read() : null;
        return SocialWorld.IslandState(location, player,
            arrived ? "arrived" : trip.TicketPaid ? "voyage_in_progress" : job.Invoked ? "submitted" : "awaiting_confirmation",
            page?.id == trip.TicketPage ? page : null, trip.Money - player.Money);
    }

    private void DepartIsland(Job job, GameLocation location, Farmer player, JObject args)
    {
        if (Game1.IsClient && !IslandWalnuts.IsHostAvailable())
        {
            Finish(job, "failed", "multiplayer_host_unavailable");
            return;
        }
        bool sharedWallet = Context.IsMultiplayer && !Game1.player.team.useSeparateWallets.Value;
        if (job.Social is { } trip)
        {
            if (!job.Invoked)
            {
                var ticket = Menus.Read();
                bool walletOk = sharedWallet ? player.Money >= trip.Price : player.Money == trip.Money;
                if (ticket is null || ticket.id != trip.TicketPage
                    || location is not BoatTunnel { lastQuestionKey: "Boat" } currentBoat
                    || currentBoat.TicketPrice != trip.Price || !walletOk || !SocialWorld.BoatReady)
                    Finish(job, "failed", "ticket_prompt_changed");
                else if (job.Elapsed.Elapsed.TotalSeconds >= 25)
                    Finish(job, "failed", "ticket_prompt_timeout");
                else if (ticket.options.Any(option => option.id == trip.TicketChoice && option.available))
                {
                    int moneyBefore = player.Money;
                    if (Menus.Choose(trip.TicketChoice!))
                    {
                        job.Invoked = true;
                        trip.Money = moneyBefore;
                        trip.TicketPaid = moneyBefore - player.Money == trip.Price
                            || (sharedWallet && (Game1.eventUp || currentBoat.currentEvent is not null));
                        if (!trip.TicketPaid)
                            Finish(job, "unknown", "ticket_unverified");
                    }
                }
                return;
            }
            if (location.NameOrUniqueName == "IslandSouth" && !Game1.isWarping
                && InBounds(location, player.TilePoint) && SocialWorld.PlayerFree(player))
            {
                bool paid = sharedWallet ? trip.TicketPaid : trip.Money - player.Money == trip.Price;
                Finish(job, paid ? "succeeded" : "unknown", paid ? "island_arrived" : "ticket_unverified",
                    TicketEvidence(job, trip, location, player, arrived: true));
            }
            else if (job.Elapsed.Elapsed.TotalSeconds >= 115)
                Finish(job, "unknown", "island_arrival_unverified");
            return;
        }

        job.NavigationBefore = SocialWorld.IslandState(location, player);
        if (!SocialWorld.BoatReady || (location is not BoatTunnel && !player.mailReceived.Contains("willyBackRoomInvitation")))
        {
            Finish(job, "failed", "island_locked", job.NavigationBefore);
            return;
        }
        if (location is not BoatTunnel boat || SocialWorld.TicketTile(location) != job.Request.Target
            || !ReadInt(args["price"], out int price) || price != boat.TicketPrice || price <= 0)
        {
            Finish(job, "failed", "ticket_quote_changed");
            return;
        }
        if (player.Money < price || player.isRidingHorse() || !SocialWorld.PlayerFree(player) || player.controller is not null)
        {
            Finish(job, "failed", player.Money < price ? "insufficient_funds" : "player_busy");
            return;
        }
        if (!SocialApproach(job, location, player))
            return;

        player.faceDirection(Array.IndexOf(Directions, job.Request.Target - player.TilePoint));
        var target = new xTile.Dimensions.Location(job.Request.Target.X, job.Request.Target.Y);
        job.Social = new SocialJob { Money = player.Money, Price = price };
        boat.checkAction(target, Game1.viewport, player);
        var page = Menus.Read();
        if (boat.lastQuestionKey != "Boat" || page?.kind != "dialogue"
            || page.options.FirstOrDefault(option => option.key == "Yes") is not { } yes)
        {
            Finish(job, "failed", "ticket_prompt_unverified");
            return;
        }
        // The native menu needs time to become interactive. Submit only this verified prompt.
        job.Social.TicketPage = page.id;
        job.Social.TicketChoice = yes.id;
    }
}
