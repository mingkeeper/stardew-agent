using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed class BackpackPickup(Farmer farmer, GameLocation location, JObject? args)
{
    internal enum Acquisition { Rejected, Acquired, Unverified }
    private const int CommonStackValueLimit = 25;
    private static readonly HashSet<string> Common = ["(O)92", "(O)388", "(O)390"];
    private readonly HashSet<string> keep = Storage.Keep(farmer)
        .Concat((args?["keep"] as JArray ?? []).Select(value => (string?)value).OfType<string>())
        .ToHashSet(StringComparer.Ordinal);
    private readonly Dictionary<(string, int), int> carry = ReadCarry(args);
    private readonly List<object> changes = [];
    private readonly Dictionary<string, object> pending = new();
    private readonly Dictionary<Guid, (long First, long Last, string Nonce)> requested = new();

    internal bool Unknown { get; private set; }
    internal object Evidence => new { replacements = changes.ToArray(), pending_items = pending.Values.ToArray() };

    internal static bool Valid(JToken? args)
    {
        if (args is null)
            return true;
        return args is JObject options && options["keep"] is JArray keep && keep.Count <= 48
            && keep.All(entry => entry.Type == JTokenType.String && ((string?)entry)?.Length is > 0 and <= 128)
            && options["carry"] is JArray carry && carry.Count <= 48 && carry.All(entry =>
                entry is JObject item && item["item_id"]?.Type == JTokenType.String && ((string?)item["item_id"])?.Length is > 0 and <= 128
                && item["quality"]?.Type == JTokenType.Integer && (long)item["quality"]! is >= 0 and <= 999
                && item["quantity"]?.Type == JTokenType.Integer && (long)item["quantity"]! is > 0 and <= 999);
    }

    private static Dictionary<(string, int), int> ReadCarry(JObject? args)
        => (args?["carry"] as JArray ?? []).GroupBy(entry => ((string)entry["item_id"]!, (int)entry["quality"]!))
            .ToDictionary(group => group.Key, group => group.Sum(entry => (int)entry["quantity"]!));

    private int Quantity(Item item) => farmer.Items.Where(entry => entry?.QualifiedItemId == item.QualifiedItemId
        && entry.Quality == item.Quality).Sum(entry => entry.Stack);

    private static long SaleValue(Item item) => (long)item.sellToStorePrice(-1) * item.Stack;

    private static bool Ordinary(Item item) => item is SObject { Location: null } obj && !obj.bigCraftable.Value
        && !obj.questItem.Value && !item.IsRecipe && !item.isLostItem;

    private int Capacity(Item incoming, int releasedSlot = -1)
    {
        int total = 0;
        for (int slot = 0; slot < farmer.maxItems.Value; slot++)
        {
            Item? item = slot == releasedSlot || slot >= farmer.Items.Count ? null : farmer.Items[slot];
            if (item is null)
                total += incoming.maximumStackSize();
            else if (item.canStackWith(incoming))
                total += Math.Max(0, item.maximumStackSize() - item.Stack);
        }
        return total;
    }

    internal bool Replace(Item incoming, Func<Acquisition> acquire, string source, string id)
    {
        if (Unknown || !ReferenceEquals(Game1.currentLocation, location) || !Ordinary(incoming)
            || incoming.Stack <= 0 || Capacity(incoming) >= incoming.Stack)
            return false;
        int slot = ReplacementSlot(incoming);
        if (slot < 0)
        {
            ObservePending(source, id, incoming);
            return false;
        }

        Item old = farmer.Items[slot];
        var dropped = Economy.ItemState(old);
        int count = Quantity(incoming);
        int expected = incoming.Stack;
        int refund = Utility.getTrashReclamationPrice(old, farmer);
        int money = farmer.Money;
        bool sentToTrash = false;
        farmer.Items[slot] = null;
        try
        {
            Acquisition outcome = acquire();
            int received = Quantity(incoming) - count;
            if (outcome == Acquisition.Acquired && received == expected)
            {
                sentToTrash = true;
                Utility.trashItem(old);
                int actualRefund = farmer.Money - money;
                pending.Remove(id);
                changes.Add(new { source, id, slot, obtained = new { item_id = incoming.QualifiedItemId, quality = incoming.Quality, quantity = received },
                    discarded = dropped, refund = actualRefund });
                Unknown = actualRefund != refund;
                return !Unknown;
            }
            Unknown = received != 0 || outcome != Acquisition.Rejected;
            return false;
        }
        catch
        {
            Unknown = true;
            throw;
        }
        finally
        {
            // In the native rejection path the selected slot is still empty.
            if (!sentToTrash && farmer.Items[slot] is null)
                farmer.Items[slot] = old;
            else if (!sentToTrash)
            {
                // Preserve the original stack for recovery if a native source reports an ambiguous transfer.
                Game1.createItemDebris(old, farmer.Position, -1, location);
                ObservePending("retained_on_ground", id, old);
                Unknown = true;
            }
        }
    }

    internal bool Wants(Item item) => carry.GetValueOrDefault((item.QualifiedItemId, item.Quality)) > Quantity(item);

    private int ReplacementSlot(Item incoming)
    {
        var key = (incoming.QualifiedItemId, incoming.Quality);
        bool wanted = Wants(incoming);
        long incomingValue = SaleValue(incoming);
        int slot = -1;
        long best = long.MaxValue;
        for (int i = 0; i < farmer.Items.Count && i < farmer.maxItems.Value; i++)
        {
            if (farmer.Items[i] is not { } item || !Common.Contains(item.QualifiedItemId)
                || !Ordinary(item) || !item.canBeTrashed() || keep.Contains(item.QualifiedItemId)
                || (item.QualifiedItemId, item.Quality) == key
                || Quantity(item) - item.Stack < carry.GetValueOrDefault((item.QualifiedItemId, item.Quality))
                || Capacity(incoming, i) < incoming.Stack)
                continue;
            long value = SaleValue(item);
            if (value < 0 || value > CommonStackValueLimit || !wanted && incomingValue <= value || value >= best)
                continue;
            slot = i;
            best = value;
        }
        return slot;
    }

    internal bool Ground()
    {
        if (Unknown || Game1.activeClickableMenu is not null || !ReferenceEquals(Game1.currentLocation, location))
            return false;
        foreach (string id in pending.Keys.ToArray())
            if (Guid.TryParseExact(id, "N", out Guid dropId) && !location.debris.ContainsGuid(dropId))
                pending.Remove(id);
        bool waiting = false;
        var nearby = new List<(Debris Drop, Item Item)>();
        foreach (var drop in location.debris)
        {
            if (drop.Chunks.Count != 1 || drop.isSinking.Value || !drop.chunksMoveTowardPlayer
                || drop.player.Value is { } recipient && recipient != farmer
                || drop.DroppedByPlayerID.Value == farmer.UniqueMultiplayerID
                || !InPickupRange(farmer, drop)
                || Identify(drop) is not { } item)
                continue;
            nearby.Add((drop, item));
        }
        foreach (var (drop, item) in nearby.OrderByDescending(entry => Wants(entry.Item)))
        {
            var chunk = drop.Chunks[0];
            Guid dropId = location.debris.GuidOf(drop);
            string id = dropId.ToString("N");
            bool hasRequest = requested.TryGetValue(dropId, out var request);
            if (Context.IsMultiplayer && !drop.shouldControlThis(location)
                && (!hasRequest || !PickupCoordination.IsGranted(request.Nonce)))
            {
                if (Capacity(item) < item.Stack)
                {
                    ObservePending("ground", id, item);
                    long now = Environment.TickCount64;
                    if (!hasRequest)
                        request = (now, now - 250, Guid.NewGuid().ToString("N"));
                    if (now - request.First < 1000 && now - request.Last >= 250 && ReplacementSlot(item) >= 0)
                    {
                        requested[dropId] = (request.First, now, request.Nonce);
                        PickupCoordination.Request(request.Nonce, location, dropId, item);
                    }
                    waiting |= requested.ContainsKey(dropId) && now - request.First < 1000;
                }
                continue;
            }
            if (hasRequest && Environment.TickCount64 - request.Last >= 1000)
                continue;
            if (Replace(item, () =>
            {
                if (!location.debris.TryGetValue(dropId, out var current) || !ReferenceEquals(current, drop)
                    || drop.Chunks.Count != 1 || !ReferenceEquals(drop.Chunks[0], chunk)
                    || !drop.collect(farmer, chunk))
                    return Acquisition.Rejected;
                drop.Chunks.RemoveAt(0);
                location.debris.Remove(drop);
                return Acquisition.Acquired;
            }, "ground", id) || Unknown)
                return false;
        }
        return waiting;
    }

    internal static Vector2 GroundPosition(Debris drop) => GroundPosition(drop.Chunks[0]);

    internal static Vector2 GroundPosition(Chunk chunk) => chunk.position.Value + new Vector2(32);

    internal static bool InPickupRange(Farmer player, Debris drop)
    {
        Vector2 offset = player.StandingPixel.ToVector2() - GroundPosition(drop);
        return Math.Abs(offset.X) <= 64 && Math.Abs(offset.Y) <= 64;
    }

    private void ObservePending(string source, string id, Item item)
        => pending[id] = new { source, id, item_id = item.QualifiedItemId, quality = item.Quality, quantity = item.Stack };

    internal static Item? Identify(Debris drop)
    {
        if (drop.debrisType.Value is not (Debris.DebrisType.OBJECT or Debris.DebrisType.RESOURCE))
            return null;
        if (drop.item is { } item)
            return Ordinary(item) ? item : null;
        string? id = drop.itemId.Value;
        if (string.IsNullOrEmpty(id) || !ItemRegistry.Exists(id))
            return null;
        var result = ItemRegistry.Create(id, 1, drop.itemQuality);
        return Ordinary(result) ? result : null;
    }

    internal sealed record DropObservation(Guid DropId, Point Tile, string ItemId, int Quality, int Quantity, int ChunkCount,
        WoodProvenance.Source? Source)
    {
        internal object Snapshot(GameLocation location) => new
        {
            id = DropId.ToString("N"), target = Navigation.Reference(location.NameOrUniqueName, Tile),
            mine_level = (location as MineShaft)?.mineLevel, item_id = ItemId, quality = Quality, quantity = Quantity,
            chunk_count = ChunkCount, source_operation_id = Source?.OperationId,
            source_target = Source?.Target, origin = Source?.Origin,
        };
    }

    internal static IEnumerable<object> Observe(GameLocation location, Point origin, bool includeWoodSource)
        => ObserveDrops(location, origin.ToVector2(), includeResourceBatches: true, includeWoodSource)
            .Select(drop => drop.Snapshot(location));

    internal static IEnumerable<DropObservation> ObserveDrops(GameLocation location, Farmer player)
        => ObserveDrops(location, player.StandingPixel.ToVector2(), includeResourceBatches: true);

    private static IEnumerable<DropObservation> ObserveDrops(GameLocation location, Vector2 origin, bool includeResourceBatches,
        bool includeWoodSource = false)
    {
        foreach (var drop in location.debris)
        {
            int chunks = drop.Chunks.Count;
            // Native resource debris represents one item per chunk only when it has no separate item stack.
            if (chunks == 0 || chunks > 1 && (!includeResourceBatches || drop.debrisType.Value != Debris.DebrisType.RESOURCE
                                                || drop.item is not null))
                continue;

            var position = Vector2.Zero;
            float distance = float.PositiveInfinity;
            foreach (var chunk in drop.Chunks)
            {
                var candidate = GroundPosition(chunk);
                float candidateDistance = Vector2.DistanceSquared(origin, candidate);
                if (candidateDistance < distance)
                {
                    position = candidate;
                    distance = candidateDistance;
                }
            }
            if (distance > 16 * 16 * 64 * 64 || Identify(drop) is not { } item)
                continue;

            var tile = (position / 64).ToPoint();
            yield return new DropObservation(location.debris.GuidOf(drop), tile, item.QualifiedItemId, item.Quality,
                chunks == 1 ? item.Stack : chunks, chunks, includeWoodSource ? WoodProvenance.FindSource(location, drop) : null);
        }
    }
}
