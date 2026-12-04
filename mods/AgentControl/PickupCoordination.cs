using StardewModdingAPI;
using StardewModdingAPI.Events;
using StardewValley;

namespace AgentControl;

/// <summary>Assigns a shared drop through vanilla debris ownership before a farmhand collects it.</summary>
internal static class PickupCoordination
{
    private const string Message = "AssignPickup";
    private const string Granted = "PickupAssigned";
    private const int GrantMilliseconds = 2000;
    private static readonly Dictionary<Debris, (Farmer Player, string Id, long Until)> Grants = new();
    private static readonly Dictionary<string, long> GuestGrants = new();
    private static IMultiplayerHelper? network;
    private static IMonitor? monitor;
    private static string? modId;

    public sealed record PickupRequest(string Nonce, string Map, Guid Drop, string ItemId, int Quality, int Quantity);

    internal static void SetUp(IMultiplayerHelper helper, IMonitor log, string id)
    {
        network = helper;
        monitor = log;
        modId = id;
    }

    internal static void Request(string nonce, GameLocation location, Guid drop, Item item)
    {
        var request = new PickupRequest(nonce, location.NameOrUniqueName, drop,
            item.QualifiedItemId, item.Quality, item.Stack);
        network?.SendMessage(request, Message, modIDs: [modId!], playerIDs: [Game1.MasterPlayer.UniqueMultiplayerID]);
    }

    internal static void Receive(ModMessageReceivedEventArgs message)
    {
        if (!Context.IsWorldReady || message.FromModID != modId)
            return;
        if (!Context.IsMainPlayer && message.Type == Granted && message.FromPlayerID == Game1.MasterPlayer.UniqueMultiplayerID)
        {
            string id = message.ReadAs<string>();
            if (Guid.TryParseExact(id, "N", out _))
                GuestGrants[id] = Environment.TickCount64 + 1000;
            return;
        }
        if (!Context.IsMainPlayer || message.Type != Message
            || Game1.GetPlayer(message.FromPlayerID, true) is not { } farmer || farmer == Game1.player
            || farmer.currentLocation is not { } location)
            return;
        var request = message.ReadAs<PickupRequest>();
        if (!Guid.TryParseExact(request.Nonce, "N", out _) || request.Map != location.NameOrUniqueName)
        {
            monitor?.Log("Farmhand pickup request is for a location the farmhand has left.", LogLevel.Trace);
            return;
        }
        if (!location.debris.TryGetValue(request.Drop, out var drop) || drop.Chunks.Count != 1 || !drop.chunksMoveTowardPlayer
            || drop.isSinking.Value || drop.player.Value is { } owner && owner != farmer
            || Grants.TryGetValue(drop, out var grant) && (grant.Player != farmer || grant.Id != request.Nonce)
            || drop.DroppedByPlayerID.Value == farmer.UniqueMultiplayerID || !BackpackPickup.InPickupRange(farmer, drop)
            || BackpackPickup.Identify(drop) is not { } item || item.QualifiedItemId != request.ItemId
            || item.Quality != request.Quality || item.Stack != request.Quantity)
        {
            monitor?.Log($"Farmhand pickup request for {request.ItemId} could not verify the specified drop.", LogLevel.Trace);
            return;
        }
        drop.player.Value = farmer;
        Grants[drop] = (farmer, request.Nonce, Environment.TickCount64 + GrantMilliseconds);
        network?.SendMessage(request.Nonce, Granted, modIDs: [modId!], playerIDs: [farmer.UniqueMultiplayerID]);
        monitor?.Log($"Assigned farmhand pickup for {request.ItemId}.", LogLevel.Trace);
    }

    internal static bool IsGranted(string id) => GuestGrants.GetValueOrDefault(id) > Environment.TickCount64;

    internal static void Expire()
    {
        long now = Environment.TickCount64;
        foreach (var (drop, grant) in Grants.ToArray())
        {
            if (now < grant.Until && drop.Chunks.Count > 0)
            {
                // Vanilla clears the target on an inventory-full tick. Keep it reserved while the farmhand verifies the swap.
                if (drop.player.Value is null)
                    drop.player.Value = grant.Player;
                continue;
            }
            if (drop.player.Value == grant.Player)
                drop.player.Value = null;
            Grants.Remove(drop);
        }
        foreach (string id in GuestGrants.Where(entry => entry.Value <= now).Select(entry => entry.Key).ToArray())
            GuestGrants.Remove(id);
    }

    internal static void Reset()
    {
        Grants.Clear();
        GuestGrants.Clear();
    }
}
