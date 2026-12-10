using Microsoft.Xna.Framework;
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
    private void SpecialMenuAction(Job job, GameLocation location, Farmer player, JObject args)
    {
        var menu = Game1.activeClickableMenu;
        var current = Menus.Read(allowFestival: SpecialWorld.Festival(location) is not null);
        if (menu is null || current is null || current.id != ReadId(args["menu_id"]))
        {
            Finish(job, "failed", "stale_menu");
            return;
        }
        switch (job.Request.Command)
        {
            case "special_choose":
                ChooseSpecial(job, location, player, current, menu, ReadId(args["option_id"]));
                break;
            case "special_close":
                CloseSpecial(job, location, player, current, menu);
                break;
            case "museum_donate":
            case "museum_move":
                ChangeMuseum(job, location, player, args, menu);
                break;
            case "forge_apply":
                ApplyForge(job, player, args, menu);
                break;
            case "letter_page":
                ChangeLetterPage(job, player, menu, ReadId(args["direction"]));
                break;
        }
    }

    private void ChooseSpecial(Job job, GameLocation location, Farmer player, MenuState.Snapshot current,
        IClickableMenu menu, string? optionId)
    {
        string? source = current.object_id;
        var festival = SpecialWorld.Festival(location);
        if (festival is not null && menu is StrengthGame && optionId == "strike")
        {
            job.NavigationBefore = SpecialEvidence(location, player);
            menu.receiveLeftClick(0, 0);
            WaitForSpecial(job, 5000, (map, farmer) => Game1.activeClickableMenu is DialogueBox
                && CompleteSpecial(job, "festival_result", map, farmer));
            return;
        }
        bool exitFestival = festival is not null && menu is ConfirmationDialog && source?.StartsWith("festival_exit:") == true;
        var option = current.options.FirstOrDefault(value => value.id == optionId);
        if (exitFestival ? optionId is not ("confirm" or "cancel") : option is null)
        {
            Finish(job, "failed", "invalid_option");
            return;
        }
        if (!exitFestival && option?.available != true || Game1.eventUp && festival is null)
        {
            Finish(job, "failed", "menu_not_ready");
            return;
        }
        string? key = option?.key;
        bool fairGame = key == "Play" && (source?.StartsWith("festival_slingshot:") == true
            || source?.StartsWith("festival_fishing:") == true);
        string? destination = null;
        int price = 0;
        if (key == "Yes" && source?.StartsWith("bus:") == true && location is BusStop bus)
            (destination, price) = ("Desert", bus.TicketPrice);
        else if (key == "Yes" && source?.StartsWith("boat:") == true && location is BoatTunnel boat)
            (destination, price) = ("IslandSouth", boat.TicketPrice);
        else if (key is not (null or "cancel" or "nextPage" or "previousPage") && source?.StartsWith("minecart:") == true)
        {
            var entry = SpecialWorld.Entries(location, player).FirstOrDefault(value => value.Id == source);
            if (entry is not null && DataLoader.Minecarts(Game1.content).TryGetValue(SpecialWorld.MinecartNetwork(entry), out var network))
            {
                var stop = network.Destinations.FirstOrDefault(value => value.Id == key);
                if (stop is { Price: <= 0 })
                    destination = stop.TargetLocation;
            }
        }
        if (price > player.Money)
        {
            Finish(job, "failed", "insufficient_funds", new { price, money = player.Money });
            return;
        }
        if (destination is not null && player.mount is not null)
        {
            Finish(job, "failed", "already_mounted");
            return;
        }
        int money = player.Money;
        string? activity = festival?.playerControlSequenceID;
        int score = player.festivalScore;
        job.NavigationBefore = new { option = optionId, key, price, state = SpecialEvidence(location, player) };
        job.Invoked = true;
        if (exitFestival)
        {
            var confirmation = (ConfirmationDialog)menu;
            Click(menu, optionId == "confirm" ? confirmation.okButton : confirmation.cancelButton);
        }
        else if (!Menus.Choose(optionId!))
        {
            Finish(job, "failed", "menu_not_ready");
            return;
        }
        bool Verify(GameLocation map, Farmer farmer)
        {
            Special.BindArcade(source);
            var next = Menus.Read(source, festival is not null);
            if (destination is not null)
            {
                if (map.NameOrUniqueName == destination && Context.IsPlayerFree && farmer.CanMove && !SpecialWorld.Transitioning
                    && Game1.currentMinigame is null && Game1.activeClickableMenu is null)
                {
                    bool feeVerified = money - farmer.Money == price;
                    Finish(job, feeVerified ? "succeeded" : "unknown", feeVerified ? "arrived" : "fare_unverified",
                        new { fee = money - farmer.Money, expected_fee = price, position = SpecialWorld.Position(map, farmer) });
                    return true;
                }
                if (map == location && !Game1.eventUp && Game1.activeClickableMenu is DialogueBox { isQuestion: false }
                    && next?.id != current.id && money == farmer.Money)
                {
                    Finish(job, "failed", "boarding_rejected", SpecialEvidence(map, farmer));
                    return true;
                }
                return false;
            }
            if (exitFestival && optionId == "confirm")
                return SpecialWorld.Festival(map) is null && Context.IsPlayerFree && farmer.CanMove && !SpecialWorld.Transitioning
                    && CompleteSpecial(job, "festival_exited", map, farmer);
            if (key is "No" or "Exit" or "Leave" or "cancel" || optionId == "cancel")
                return next?.id != current.id && CompleteSpecial(job, "choice_cancelled", map, farmer);
            if (fairGame)
            {
                if (Game1.currentMinigame is FishingGame or TargetGame)
                    return CompleteSpecial(job, "minigame_started", map, farmer);
                if (next is not null && next.id != current.id && next.kind == "dialogue" && farmer.Money == money)
                {
                    Finish(job, "failed", "activity_rejected", SpecialEvidence(map, farmer));
                    return true;
                }
                return false;
            }
            if (Game1.currentMinigame is not null)
                return CompleteSpecial(job, "minigame_started", map, farmer);
            if (festival?.playerControlSequenceID != activity)
                return CompleteSpecial(job, "festival_activity_changed", map, farmer);
            if (farmer.festivalScore != score)
                return CompleteSpecial(job, "festival_score_changed", map, farmer);
            return next?.id != current.id && CompleteSpecial(job, "choice_applied", map, farmer);
        }
        if (!Verify(location, player))
            WaitForSpecial(job, destination is not null || exitFestival ? 55000 : fairGame ? 8000 : 3500, Verify);
    }

    private static void Click(IClickableMenu menu, ClickableComponent component)
    {
        var point = component.bounds.Center;
        menu.receiveLeftClick(point.X, point.Y);
    }

    private void CloseSpecial(Job job, GameLocation location, Farmer player, MenuState.Snapshot current, IClickableMenu menu)
    {
        var festival = SpecialWorld.Festival(location);
        if (menu is not (MuseumMenu or ForgeMenu or LetterViewerMenu or ShopMenu)
            || !menu.readyToClose() || menu is LetterViewerMenu letter && letter.itemsLeftToGrab()
            || Game1.eventUp && (festival is null || menu is not ShopMenu))
        {
            Finish(job, "failed", "menu_not_ready");
            return;
        }
        job.NavigationBefore = SpecialEvidence(location, player);
        if (menu is MuseumMenu museum)
        {
            if (museum.okButton is null)
            {
                Finish(job, "failed", "menu_not_ready");
                return;
            }
            Click(museum, museum.okButton);
            WaitForSpecial(job, 4000, (map, farmer) => Game1.activeClickableMenu != museum
                && CompleteSpecial(job, "menu_closed", map, farmer));
            return;
        }
        menu.exitThisMenu();
        if (Game1.activeClickableMenu != menu)
            CompleteSpecial(job, "menu_closed", location, player);
        else
            Finish(job, "unknown", "effect_unverified", current);
    }

    private void ChangeLetterPage(Job job, Farmer player, IClickableMenu menu, string? direction)
    {
        if (menu is not LetterViewerMenu letter || direction is not ("previous" or "next"))
        {
            Finish(job, "failed", "wrong_menu");
            return;
        }
        int after = letter.page + (direction == "next" ? 1 : -1);
        if (after < 0 || after >= letter.mailMessage.Count)
        {
            Finish(job, "failed", "no_more_pages");
            return;
        }
        job.NavigationBefore = SpecialWorld.LetterState(letter, player);
        Click(letter, direction == "next" ? letter.forwardButton : letter.backButton);
        bool verified = letter.page == after;
        Finish(job, verified ? "succeeded" : "failed", verified ? "letter_page_changed" : "menu_not_ready",
            SpecialWorld.LetterState(letter, player));
    }

    private void ChangeMuseum(Job job, GameLocation location, Farmer player, JObject args, IClickableMenu menu)
    {
        if (menu is not MuseumMenu { fadeTimer: <= 0 } museum || location is not LibraryMuseum library || museum.Museum != library
            || !museum.readyToClose() || museum.heldItem is not null)
        {
            Finish(job, "failed", "menu_not_ready");
            return;
        }
        var request = job.Request;
        var target = request.Target;
        if (request.Map != location.NameOrUniqueName || !InBounds(location, target)
            || !library.isTileSuitableForMuseumPiece(target.X, target.Y))
        {
            Finish(job, "failed", "display_blocked");
            return;
        }
        if (!SpecialWorld.TryMuseumPixel(museum, target, out var pixel))
        {
            Finish(job, "failed", "display_not_visible");
            return;
        }

        var id = ReadId(args["item_id"]);
        Item? original = null;
        int slot = -1;
        int amount = 0;
        Point source = default;
        bool donation = request.Command == "museum_donate";
        if (donation)
        {
            original = ItemInSlot(player, args["slot"], args["item_id"], out slot);
            if (original is null || !museum.inventory.highlightMethod(original) || !library.isItemSuitableForDonation(original))
            {
                Finish(job, "failed", id is not null && LibraryMuseum.HasDonatedArtifact(id) ? "already_registered" : "not_donatable");
                return;
            }
            amount = original.Stack;
            job.NavigationBefore = new { item_id = id, quantity = amount, displayed = false };
            var component = museum.inventory.inventory.FirstOrDefault(value => value.name == slot.ToString());
            if (component is null)
            {
                Finish(job, "failed", "slot_not_visible");
                return;
            }
            job.Invoked = true;
            Click(museum, component);
        }
        else
        {
            if (args["source"] is not JObject sourceArgs || ReadId(sourceArgs["map_id"]) != request.Map
                || !ReadInt(sourceArgs["x"], out int x) || !ReadInt(sourceArgs["y"], out int y)
                || !library.museumPieces.TryGetValue(new Vector2(x, y), out string? stored) || "(O)" + stored != id)
            {
                Finish(job, "failed", "display_changed");
                return;
            }
            source = new Point(x, y);
            if (!SpecialWorld.TryMuseumPixel(museum, source, out var sourcePixel))
            {
                Finish(job, "failed", "display_not_visible");
                return;
            }
            job.NavigationBefore = new { item_id = id, target = Navigation.Reference(request.Map!, source), displayed = true };
            job.Invoked = true;
            museum.receiveLeftClick(sourcePixel.X, sourcePixel.Y);
        }
        if (museum.heldItem?.QualifiedItemId == id && id is not null)
            museum.receiveLeftClick(pixel.X, pixel.Y);
        bool displayed = library.museumPieces.TryGetValue(target.ToVector2(), out string? placed) && "(O)" + placed == id;
        int quantity = donation ? player.Items[slot]?.Stack ?? 0 : 0;
        bool verified = displayed && museum.heldItem is null && (donation ? amount - quantity == 1
            : !library.museumPieces.ContainsKey(source.ToVector2()));
        if (!displayed && museum.heldItem?.QualifiedItemId == id && museum.heldItem is { } held)
        {
            if (donation && original is not null)
            {
                original.Stack = amount;
                player.Items[slot] = original;
                quantity = amount;
            }
            else
                library.museumPieces.Add(source.ToVector2(), held.ItemId);
            museum.heldItem = null;
            museum.ReturnToDonatableItems();
        }
        Finish(job, verified ? "succeeded" : displayed ? "unknown" : "failed",
            verified ? donation ? "artifact_registered" : "display_moved" : displayed ? "effect_unverified" : "display_rejected",
            new { item_id = id, quantity, displayed, target = Navigation.Reference(location.NameOrUniqueName, target) });
    }

    private void ApplyForge(Job job, Farmer player, JObject args, IClickableMenu menu)
    {
        if (menu is not ForgeMenu forge || forge.IsBusy() || forge.heldItem is not null
            || forge.leftIngredientSpot.item is not null || forge.rightIngredientSpot.item is not null)
        {
            Finish(job, "failed", "menu_not_ready");
            return;
        }
        var equipment = ItemInSlot(player, args["equipment_slot"], args["equipment_id"], out int left);
        var material = ItemInSlot(player, args["material_slot"], args["material_id"], out int right);
        if (equipment is not (Tool or Ring) || material is null || left == right || material.QualifiedItemId == "(O)848"
            || !forge.IsValidCraftIngredient(equipment) || !forge.IsValidCraftIngredient(material)
            || !forge.IsValidCraft(equipment, material))
        {
            Finish(job, "failed", "invalid_recipe");
            return;
        }
        int price = forge.GetForgeCost(equipment, material);
        int shards = player.Items.CountId("(O)848");
        int amount = material.Stack;
        job.NavigationBefore = new { equipment = SpecialWorld.ItemState(equipment), material = SpecialWorld.ItemState(material), shards, cost = price };
        if (shards < price)
        {
            Finish(job, "failed", "materials_insufficient", job.NavigationBefore);
            return;
        }

        job.Invoked = true;
        player.Items[left] = player.Items[right] = null;
        forge.leftIngredientSpot.item = equipment;
        forge.rightIngredientSpot.item = material;
        if (forge.CanFitCraftedItem())
            Click(forge, forge.startTailoringButton);
        if (!forge.IsBusy())
        {
            player.Items[left] = equipment;
            player.Items[right] = material;
            forge.leftIngredientSpot.item = forge.rightIngredientSpot.item = null;
            Finish(job, "failed", "forge_rejected", job.NavigationBefore);
            return;
        }
        WaitForSpecial(job, 6000, (_, farmer) =>
        {
            if (forge.IsBusy() || Game1.activeClickableMenu != forge)
                return false;
            var result = forge.heldItem;
            var remainder = forge.rightIngredientSpot.item;
            int afterShards = farmer.Items.CountId("(O)848");
            if (result is null || price != shards - afterShards || amount - (remainder?.Stack ?? 0) != 1
                || farmer.Items[left] is not null || farmer.Items[right] is not null)
                return false;
            farmer.Items[left] = result;
            farmer.Items[right] = remainder;
            forge.heldItem = forge.rightIngredientSpot.item = null;
            Finish(job, "succeeded", "forged", new { equipment = SpecialWorld.ItemState(result),
                material = SpecialWorld.ItemState(remainder), shards = afterShards, cost = price });
            return true;
        });
    }
}
