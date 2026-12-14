using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Menus;
using StardewValley.Objects;

namespace AgentControl;

internal sealed partial class Control
{
    private void TickEconomy(Job job, GameLocation location, Farmer player)
    {
        var request = job.Request;
        var args = JObject.Parse(request.ActionArgs!);
        if (request.Command == "inventory_use" && job.Invoked)
        {
            if (!player.isEating)
                Finish(job, "succeeded", "consumed", new { quantity = 1, stamina = player.Stamina, health = player.health });
            else if (job.Elapsed.ElapsedMilliseconds >= 10000)
                Finish(job, "unknown", "effect_unverified");
            return;
        }
        bool festivalTrade = request.Command is "shop_buy" or "shop_sell"
            && SpecialWorld.Festival(location) is not null && Game1.activeClickableMenu is ShopMenu;
        if (Game1.eventUp && !festivalTrade || player.UsingTool || player.isEating)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (request.Command is "shop_buy" or "shop_sell" or "chest_transfer")
        {
            if (request.MenuId is null || Menus.Read()?.id != request.MenuId)
            {
                Finish(job, "failed", "stale_menu");
                return;
            }
            if (request.Command == "chest_transfer")
                TransferChest(job, player, location, args);
            else if (Game1.activeClickableMenu is ShopMenu shop)
                Trade(job, player, shop, args);
            else
                Finish(job, "failed", "wrong_shop");
            return;
        }
        if (!Context.IsPlayerFree || player.controller is not null)
        {
            Finish(job, "failed", "player_busy");
            return;
        }

        if (!MatchSlot(player.Items, args, out int slot, out var item))
        {
            Finish(job, "failed", "slot_changed");
            return;
        }
        switch (request.Command)
        {
            case "inventory_move":
                MoveInventory(job, player, args, slot, item);
                break;
            case "inventory_equip":
                Equip(job, player, args, slot, item);
                break;
            case "inventory_use":
                if (item is not StardewValley.Object food || food.Edibility == StardewValley.Object.inedible)
                {
                    Finish(job, "failed", "not_consumable");
                    return;
                }
                job.NavigationBefore = Economy.ItemState(item);
                var serving = (StardewValley.Object)food.getOne();
                serving.Stack = 1;
                job.Invoked = true;
                player.eatObject(serving);
                if (!player.isEating)
                {
                    Finish(job, "failed", "consumption_rejected");
                    return;
                }
                DeductPlayer(player, slot, item, 1);
                break;
        }
    }

    private void MoveInventory(Job job, Farmer player, JObject args, int source, Item item)
    {
        if (!ReadInt(args["destination_slot"], out int destination) || destination < 0
            || destination == source || destination >= player.maxItems.Value)
        {
            Finish(job, "failed", "invalid_destination");
            return;
        }
        if (!Quantity(args, item.Stack, out int amount))
        {
            Finish(job, "failed", "quantity_unavailable");
            return;
        }
        var target = At(player.Items, destination);
        if (Space(target, item) < amount)
        {
            Finish(job, "failed", "slot_blocked");
            return;
        }
        job.NavigationBefore = new { source = Economy.ItemState(item), destination = Economy.ItemState(target) };
        job.Invoked = true;
        if (target is null && item.Stack == amount)
            SetSlot(player.Items, destination, item);
        else
            Put(player.Items, destination, item, amount);
        DeductPlayer(player, source, item, amount);
        if (target is null && destination == player.CurrentToolIndex)
            player.Items[destination].actionWhenBeingHeld(player);
        Finish(job, "succeeded", "completed", new
        {
            source_slot = source, destination_slot = destination, quantity = amount,
            source = Economy.ItemState(At(player.Items, source)), destination = Economy.ItemState(player.Items[destination]),
        });
    }

    private void Equip(Job job, Farmer player, JObject args, int slot, Item item)
    {
        string? destination = ReadId(args["equipment_slot"]);
        bool compatible = (destination, item) switch
        {
            ("hat", Hat) or ("boots", Boots) or ("left_ring" or "right_ring", Ring) => true,
            ("shirt", Clothing clothes) => clothes.clothesType.Value == Clothing.ClothesType.SHIRT,
            ("pants", Clothing clothes) => clothes.clothesType.Value == Clothing.ClothesType.PANTS,
            _ => false,
        };
        if (!compatible)
        {
            Finish(job, "failed", "equipment_mismatch");
            return;
        }
        job.NavigationBefore = new { source = Economy.ItemState(item), equipment = Economy.Equipment(player) };
        job.Invoked = true;
        player.Items[slot] = destination switch
        {
            "hat" => player.Equip((Hat)item, player.hat),
            "boots" => player.Equip((Boots)item, player.boots),
            "left_ring" => player.Equip((Ring)item, player.leftRing),
            "right_ring" => player.Equip((Ring)item, player.rightRing),
            "shirt" => player.Equip((Clothing)item, player.shirtItem),
            _ => player.Equip((Clothing)item, player.pantsItem),
        };
        Finish(job, "succeeded", "equipped", new
        {
            source_slot = slot, equipment_slot = destination, quantity = 1,
            source = Economy.ItemState(At(player.Items, slot)), equipment = Economy.Equipment(player),
        });
    }

    private void TransferChest(Job job, Farmer player, GameLocation location, JObject args)
    {
        if (job.Request.Map != location.NameOrUniqueName
            || Economy.OpenChest(Game1.activeClickableMenu, location) is not { } opened
            || opened.Tile != job.Request.Target
            || Game1.activeClickableMenu is not ItemGrabMenu menu || menu.heldItem is not null)
        {
            Finish(job, "failed", "wrong_container");
            return;
        }
        var chest = opened.Chest.GetItemsForPlayer(player.UniqueMultiplayerID);
        TransferStacks(job, player, args, chest, opened.Chest.GetActualCapacity());
    }

    private void TransferStacks(Job job, Farmer player, JObject args, IList<Item> chest, int chestCapacity)
    {
        string? direction = ReadId(args["direction"]);
        if (direction is not ("deposit" or "withdraw"))
        {
            Finish(job, "failed", "invalid_direction");
            return;
        }
        bool deposit = direction == "deposit";
        IList<Item> source = deposit ? player.Items : chest;
        IList<Item> destination = deposit ? chest : player.Items;
        int capacity = deposit ? chestCapacity : player.maxItems.Value;
        if (!MatchSlot(source, args, out int slot, out var item))
        {
            Finish(job, "failed", "slot_changed");
            return;
        }
        if (!Quantity(args, item.Stack, out int requested))
        {
            Finish(job, "failed", "quantity_unavailable");
            return;
        }
        int available = AvailableSpace(destination, capacity, item);
        int allowedEmpty = capacity;
        if (!deposit && args["reserve_empty"] is { } reserveToken)
        {
            if (!ReadInt(reserveToken, out int reserve) || reserve is < 0 or > 48)
            {
                Finish(job, "failed", "invalid_empty_slots");
                return;
            }
            int empty = Enumerable.Range(0, capacity).Count(index => At(destination, index) is null);
            allowedEmpty = Math.Max(0, empty - reserve);
            available = Enumerable.Range(0, capacity).Where(index => At(destination, index) is not null)
                .Sum(index => Space(At(destination, index), item)) + allowedEmpty * item.maximumStackSize();
        }
        int amount = Math.Min(requested, available);
        if (amount == 0)
        {
            Finish(job, "failed", "inventory_full");
            return;
        }
        string itemId = item.QualifiedItemId;
        int quality = item.Quality;
        int fromBefore = Total(source, itemId, quality);
        int toBefore = Total(destination, itemId, quality);
        job.NavigationBefore = new { source = fromBefore, destination = toBefore };
        job.Invoked = true;
        int remaining = amount;
        for (int pass = 0; pass < 2 && remaining > 0; pass++)
            for (int index = 0; index < capacity && remaining > 0; index++)
            {
                var existing = At(destination, index);
                if ((existing is null) != (pass == 1) || existing is null && allowedEmpty <= 0)
                    continue;
                int added = Math.Min(remaining, Space(existing, item));
                if (added > 0)
                {
                    if (existing is null)
                        allowedEmpty--;
                    if (existing is null && remaining == amount && added == item.Stack)
                        SetSlot(destination, index, item);
                    else
                        Put(destination, index, item, added);
                }
                remaining -= added;
            }
        if (deposit)
            DeductPlayer(player, slot, item, amount);
        else
            Deduct(source, slot, item, amount);
        int fromAfter = Total(source, itemId, quality);
        int toAfter = Total(destination, itemId, quality);
        bool verified = remaining == 0 && fromBefore - fromAfter == amount && toAfter - toBefore == amount;
        Finish(job, verified ? "succeeded" : "unknown",
            !verified ? "effect_unverified" : amount < requested ? "partial" : "completed",
            new { source_slot = slot, quantity = amount, source = fromAfter, destination = toAfter });
    }

    private void Trade(Job job, Farmer player, ShopMenu shop, JObject args)
    {
        if (shop.readOnly || shop.heldItem is not null)
        {
            Finish(job, "failed", "shop_busy");
            return;
        }
        if (!ReadInt(args["expected_unit_price"], out int quote) || quote < 0)
        {
            Finish(job, "failed", "invalid_price");
            return;
        }
        if (job.Request.Command == "shop_buy")
            Buy(job, player, shop, args, quote);
        else
            Sell(job, player, shop, args, quote);
    }

    private void Buy(Job job, Farmer player, ShopMenu shop, JObject args, int quote)
    {
        string? offerId = ReadId(args["offer_id"]);
        var offer = Economy.Listings(shop).FirstOrDefault(entry => entry.Id == offerId);
        if (offer.Item is not Item item)
        {
            Finish(job, "failed", Economy.KnowsOffer(shop, offerId) ? "sold_out" : "invalid_offer");
            return;
        }
        if (offer.Stock.Price != quote)
        {
            Finish(job, "failed", "price_changed");
            return;
        }
        if (!Economy.CanPurchaseToInventory(shop, item, offer.Stock)
            || !Quantity(args, Math.Min(999, Math.Max(1, item.maximumStackSize())), out int amount))
        {
            Finish(job, "failed", "unsupported_offer");
            return;
        }
        int stockBefore = offer.Stock.Stock;
        if (stockBefore < amount)
        {
            Finish(job, "failed", "sold_out");
            return;
        }
        if (!item.CanBuyItem(player) || shop.canPurchaseCheck?.Invoke(shop.forSale.IndexOf(item)) == false)
        {
            Finish(job, "failed", "offer_unavailable");
            return;
        }
        int money = ShopMenu.getPlayerCurrencyAmount(player, shop.currency);
        int wallet = player.Money;
        long cost = (long)quote * amount;
        if (cost > money)
        {
            Finish(job, "failed", "insufficient_funds");
            return;
        }
        if (AvailableSpace(player.Items, player.maxItems.Value, item) < amount)
        {
            Finish(job, "failed", "inventory_full");
            return;
        }
        string itemId = item.QualifiedItemId;
        int quality = item.Quality;
        int beforeCount = Total(player.Items, itemId, quality);
        job.NavigationBefore = new { wallet, balance = money, inventory = beforeCount, stock = stockBefore };
        job.Invoked = true;
        if (Economy.Purchase(shop, item, amount))
        {
            shop.itemPriceAndStock.Remove(item);
            shop.forSale.Remove(item);
        }
        if (shop.heldItem is Item purchased && player.addItemToInventoryBool(purchased))
            shop.heldItem = null;
        if (stockBefore != int.MaxValue)
        {
            player.team.synchronizedShopStock.UpdateLocalStockWithSyncedQuanitities(shop.ShopId, shop.itemPriceAndStock);
            if (!shop.itemPriceAndStock.ContainsKey(item))
                shop.forSale.Remove(item);
        }
        int afterCount = Total(player.Items, itemId, quality);
        int balance = ShopMenu.getPlayerCurrencyAmount(player, shop.currency);
        int stock = shop.itemPriceAndStock.TryGetValue(item, out var remaining) ? remaining.Stock : 0;
        bool verified = beforeCount + amount == afterCount && money - balance == cost
            && (stockBefore == int.MaxValue || stockBefore - stock == amount);
        Finish(job, verified ? "succeeded" : "unknown", verified ? "purchased" : "effect_unverified",
            new { quantity = verified ? (int?)amount : null, requested_quantity = amount, unit_price = quote,
                total = money - balance, wallet = player.Money, balance, inventory = afterCount, stock });
    }

    private void Sell(Job job, Farmer player, ShopMenu shop, JObject args, int quote)
    {
        if (!MatchSlot(player.Items, args, out int slot, out var item))
        {
            Finish(job, "failed", "slot_changed");
            return;
        }
        if (!Quantity(args, item.Stack, out int amount))
        {
            Finish(job, "failed", "quantity_unavailable");
            return;
        }
        if (shop.onSell is not null || !shop.highlightItemToSell(item) || slot >= shop.inventory.inventory.Count)
        {
            Finish(job, "failed", "item_not_sellable");
            return;
        }
        if (Economy.SellPrice(shop, item) != quote)
        {
            Finish(job, "failed", "price_changed");
            return;
        }
        int wallet = player.Money;
        int money = ShopMenu.getPlayerCurrencyAmount(player, shop.currency);
        long total = (long)quote * amount;
        if (total > int.MaxValue - money)
        {
            Finish(job, "failed", "amount_overflow");
            return;
        }
        int beforeCount = Total(player.Items, item.QualifiedItemId, item.Quality);
        int original = item.Stack;
        job.NavigationBefore = new { wallet, balance = money, inventory = beforeCount };
        job.Invoked = true;
        item.Stack = amount;
        try
        {
            var point = shop.inventory.inventory[slot].bounds.Center;
            shop.receiveLeftClick(point.X, point.Y);
        }
        finally
        {
            if (ReferenceEquals(At(player.Items, slot), item))
                item.Stack = original;
            else if (At(player.Items, slot) is null && original > amount)
                Put(player.Items, slot, item, original - amount);
        }
        int afterCount = Total(player.Items, item.QualifiedItemId, item.Quality);
        int balance = ShopMenu.getPlayerCurrencyAmount(player, shop.currency);
        bool verified = beforeCount - amount == afterCount && balance - money == total;
        Finish(job, verified ? "succeeded" : "unknown", verified ? "sold" : "effect_unverified",
            new { source_slot = slot, quantity = verified ? (int?)amount : null, requested_quantity = amount,
                unit_price = quote, total = balance - money, wallet = player.Money, balance, inventory = afterCount });
    }

    private static bool Quantity(JObject args, int limit, out int quantity)
        => ReadInt(args["quantity"], out quantity) && quantity > 0 && quantity <= limit && quantity <= 999;

    private static bool MatchSlot(IList<Item> inventory, JObject args, out int slot, out Item item)
    {
        item = null!;
        if (!ReadInt(args["source_slot"], out slot) || At(inventory, slot) is not { } found
            || found.QualifiedItemId != ReadId(args["item_id"]) || !ReadInt(args["quality"], out int quality)
            || found.Quality != quality || found.Stack <= 0)
            return false;
        item = found;
        return true;
    }

    private static Item? At(IList<Item> inventory, int index)
        => index >= 0 && index < inventory.Count ? inventory[index] : null;

    private static int Total(IEnumerable<Item> inventory, string id, int quality)
        => inventory.Where(item => item is not null && item.QualifiedItemId == id && item.Quality == quality).Sum(item => item.Stack);

    private static int Space(Item? existing, Item exemplar)
        => existing is null ? Math.Max(1, exemplar.maximumStackSize())
            : existing.canStackWith(exemplar) ? Math.Max(0, existing.maximumStackSize() - existing.Stack) : 0;

    private static int AvailableSpace(IList<Item> inventory, int capacity, Item exemplar)
        => Enumerable.Range(0, capacity).Sum(slot => Space(At(inventory, slot), exemplar));

    private static void Put(IList<Item> inventory, int slot, Item exemplar, int amount)
    {
        if (At(inventory, slot) is { } existing)
            existing.Stack += amount;
        else
        {
            var item = exemplar.getOne();
            item.Stack = amount;
            SetSlot(inventory, slot, item);
        }
    }

    private static void SetSlot(IList<Item> inventory, int slot, Item item)
    {
        while (inventory.Count <= slot)
            inventory.Add(null!);
        inventory[slot] = item;
    }

    private static void DeductPlayer(Farmer player, int slot, Item item, int amount)
    {
        if (slot == player.CurrentToolIndex && item.Stack == amount)
            item.actionWhenStopBeingHeld(player);
        Deduct(player.Items, slot, item, amount);
    }

    private static void Deduct(IList<Item> inventory, int slot, Item item, int amount)
    {
        if (item.Stack == amount)
            inventory[slot] = null!;
        else
            item.Stack -= amount;
    }
}
