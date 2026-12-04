using System.Reflection;
using System.Runtime.CompilerServices;
using StardewValley;
using StardewValley.Menus;
using StardewValley.Objects;
using Microsoft.Xna.Framework;

namespace AgentControl;

internal static class Economy
{
    internal static readonly string[] Commands =
        ["inventory_move", "inventory_equip", "inventory_use", "chest_transfer", "shop_buy", "shop_sell"];

    private static Chest? chestOpenedByTool;

    internal static bool IsChest(Chest chest) => chest.playerChest.Value && !chest.giftbox.Value
        && chest.SpecialChestType is Chest.SpecialChestTypes.None or Chest.SpecialChestTypes.BigChest;

    internal static bool ShowChest(Chest chest, Func<bool>? canOpen = null, Action? onDenied = null)
    {
        var mutex = chest.GetMutex();
        if (mutex.IsLocked())
            return false;
        // The standard checkForAction gate expects a physical right-click. Use the native menu under its own lock.
        mutex.RequestLock(() =>
        {
            if (canOpen?.Invoke() == false)
            {
                mutex.ReleaseLock();
                return;
            }
            try
            {
                chest.ShowMenu();
                if (IsMenuForChest(Game1.activeClickableMenu, chest))
                    chestOpenedByTool = chest;
                else
                    mutex.ReleaseLock();
            }
            catch
            {
                mutex.ReleaseLock();
                throw;
            }
        }, onDenied);
        return true;
    }

    private static bool IsMenuForChest(IClickableMenu? activeMenu, Chest chest)
        => activeMenu is ItemGrabMenu grab && ReferenceEquals(grab.context as Chest ?? grab.sourceItem as Chest, chest);

    internal static void ReleaseClosedChest()
    {
        if (chestOpenedByTool is { } chest && !IsMenuForChest(Game1.activeClickableMenu, chest))
        {
            chestOpenedByTool = null;
            if (chest.GetMutex().IsLockHeld())
                chest.GetMutex().ReleaseLock();
        }
    }

    internal static (Chest Chest, Point Tile)? OpenChest(IClickableMenu? menu, GameLocation location)
    {
        if (menu is not ItemGrabMenu grab || (grab.context as Chest ?? grab.sourceItem as Chest) is not { } chest
            || !IsChest(chest) || !chest.GetMutex().IsLockHeld())
            return null;
        foreach (var pair in location.Objects.Pairs)
            if (ReferenceEquals(pair.Value, chest))
                return (chest, pair.Key.ToPoint());
        return null;
    }

    internal static object? ContainerState(IClickableMenu menu, Farmer player)
    {
        if (OpenChest(menu, Game1.currentLocation) is not { } opened)
            return null;
        return new
        {
            target = Navigation.Reference(Game1.currentLocation.NameOrUniqueName, opened.Tile),
            capacity = opened.Chest.GetActualCapacity(),
            category = Storage.Label(opened.Chest),
            items = opened.Chest.GetItemsForPlayer(player.UniqueMultiplayerID)
                .Select((item, slot) => item is null ? null : new
                {
                    slot, item_id = item.QualifiedItemId, name = item.DisplayName,
                    quantity = item.Stack, quality = item.Quality, max_stack = item.maximumStackSize(),
                    category = Storage.Category(item),
                }).Where(item => item is not null).ToArray(),
        };
    }

    private sealed class Offers
    {
        private readonly Dictionary<ISalable, string> ids = new(ReferenceEqualityComparer.Instance);

        public bool Knows(string? id) => id is not null && ids.ContainsValue(id);

        public string Id(ISalable item)
        {
            if (!ids.TryGetValue(item, out string? id))
                ids.Add(item, id = $"offer:{ids.Count}");
            return id;
        }
    }

    private static readonly ConditionalWeakTable<ShopMenu, Offers> ShopOffers = new();

    internal static object? ItemState(Item? item) => item is null ? null : new
    {
        item_id = item.QualifiedItemId, quantity = item.Stack, quality = item.Quality,
        max_stack = item.maximumStackSize(),
    };

    internal static object Equipment(Farmer player) => new
    {
        hat = ItemState(player.hat.Value), boots = ItemState(player.boots.Value),
        left_ring = ItemState(player.leftRing.Value), right_ring = ItemState(player.rightRing.Value),
        shirt = ItemState(player.shirtItem.Value), pants = ItemState(player.pantsItem.Value),
    };

    internal static bool KnowsOffer(ShopMenu shop, string? id) => ShopOffers.GetValue(shop, static _ => new Offers()).Knows(id);

    internal static IEnumerable<(string Id, ISalable Item, ItemStockInformation Stock)> Listings(ShopMenu shop)
    {
        var ids = ShopOffers.GetValue(shop, static _ => new Offers());
        foreach (var item in shop.forSale)
            if (shop.itemPriceAndStock.TryGetValue(item, out var stock))
                yield return (ids.Id(item), item, stock);
    }

    // ShopMenu does not expose the exact quantity purchase and sale multiplier publicly.
    private static readonly MethodInfo? NativePurchase = typeof(ShopMenu).GetMethod("tryToPurchaseItem",
        BindingFlags.Instance | BindingFlags.NonPublic, null,
        [typeof(ISalable), typeof(ISalable), typeof(int), typeof(int), typeof(int)], null);
    private static readonly FieldInfo? NativeSellPercentage = typeof(ShopMenu)
        .GetField("sellPercentage", BindingFlags.Instance | BindingFlags.NonPublic);

    private static readonly FieldInfo? NativeStorageShop = typeof(ShopMenu)
        .GetField("_isStorageShop", BindingFlags.Instance | BindingFlags.NonPublic);

    internal static bool CanPurchaseToInventory(ShopMenu shop, Item item, ItemStockInformation listing)
        => NativePurchase is not null && NativeStorageShop?.GetValue(shop) is not true
            && listing.TradeItem is null && listing.ActionsOnPurchase is not { Count: > 0 }
            && shop.onPurchase is null && !item.IsRecipe && !item.isLostItem && item.Stack == 1
            && item.QualifiedItemId is not ("(O)434" or "(O)858");

    internal static bool Purchase(ShopMenu shop, Item item, int amount)
        => NativePurchase!.Invoke(shop, [item, null, amount, shop.xPositionOnScreen, shop.yPositionOnScreen]) is true;

    internal static int? SellPrice(ShopMenu shop, Item item)
        => NativeSellPercentage?.GetValue(shop) is float rate ? (int)(item.sellToStorePrice(-1) * rate) : null;

    internal static object ShopState(ShopMenu shop, Farmer player) => new
    {
        shop_id = shop.ShopId, currency = shop.currency,
        balance = ShopMenu.getPlayerCurrencyAmount(player, shop.currency),
        sell_entries = player.Items.Select((item, slot) => item is not null && shop.highlightItemToSell(item)
            ? new { slot, item_id = item.QualifiedItemId, quality = item.Quality, price = SellPrice(shop, item) }
            : null).Where(entry => entry is not null).ToArray(),
        entries = Listings(shop).Select(offer => new
        {
            id = offer.Id, item_id = offer.Item.QualifiedItemId, name = offer.Item.DisplayName,
            quality = offer.Item.Quality, price = offer.Stock.Price,
            stock = offer.Stock.Stock == int.MaxValue ? (int?)null : offer.Stock.Stock,
            infinite = offer.Stock.Stock == int.MaxValue,
            trade_item = offer.Stock.TradeItem, trade_count = offer.Stock.TradeItemCount,
            available = offer.Stock.Stock > 0 && offer.Item.CanBuyItem(player),
            supported = offer.Item is Item item && CanPurchaseToInventory(shop, item, offer.Stock),
        }).ToArray(),
    };
}
