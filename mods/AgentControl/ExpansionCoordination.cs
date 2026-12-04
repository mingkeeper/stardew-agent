using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewModdingAPI.Events;
using StardewValley;
using StardewValley.Objects;

namespace AgentControl;

/// <summary>Serializes expansion in the host's region until the placement is visible on the host.</summary>
internal static class ExpansionCoordination
{
    private const string RequestType = "RequestStorageExpansion";
    private const string TicketType = "StorageExpansionTicket";
    private const string ReleaseType = "FinishStorageExpansion";
    private static IMultiplayerHelper? network;
    private static string? modId;
    private static Lease? current;
    private static readonly Dictionary<string, Ticket?> tickets = new();

    public sealed record LayoutChest(int X, int Y, string? Category, string ItemId);
    public sealed record Ticket(string Id, bool Granted, LayoutChest[] Layout);
    public sealed record Request(string Id, Storage.Area Area);
    public sealed record Completion(string Id, LayoutChest? Placed, bool Unknown);
    private sealed record Lease(string Id, long Owner, Storage.Area Area, long Deadline, Completion? Completion = null);

    internal static void SetUp(IMultiplayerHelper helper, string id)
    {
        network = helper;
        modId = id;
    }

    internal static void Start(string id, Storage.Area area)
    {
        if (Context.IsMainPlayer)
            tickets[id] = Authorize(new Request(id, area), Game1.player.UniqueMultiplayerID);
        else
        {
            tickets[id] = null;
            Send(new Request(id, area), RequestType, Game1.MasterPlayer.UniqueMultiplayerID);
        }
    }

    internal static Ticket? Read(string id) => tickets.GetValueOrDefault(id);

    internal static bool LayoutMatches(Ticket ticket, GameLocation location, Storage.Area area)
        => ticket.Layout.SequenceEqual(ReadLayout(location, area));

    internal static void Finish(string id, LayoutChest? placed, bool unknown)
    {
        tickets.Remove(id);
        var completion = new Completion(id, placed, unknown);
        if (Context.IsMainPlayer)
            Release(completion, Game1.player.UniqueMultiplayerID);
        else
            Send(completion, ReleaseType, Game1.MasterPlayer.UniqueMultiplayerID);
    }

    internal static void Receive(ModMessageReceivedEventArgs message)
    {
        if (!Context.IsWorldReady || message.FromModID != modId)
            return;
        if (Context.IsMainPlayer && message.Type == RequestType)
        {
            var request = message.ReadAs<Request>();
            if (Game1.GetPlayer(message.FromPlayerID, true)?.currentLocation?.NameOrUniqueName != request.Area.map_id)
                return;
            Send(Authorize(request, message.FromPlayerID), TicketType, message.FromPlayerID);
        }
        else if (Context.IsMainPlayer && message.Type == ReleaseType)
            Release(message.ReadAs<Completion>(), message.FromPlayerID);
        else if (!Context.IsMainPlayer && message.Type == TicketType && message.FromPlayerID == Game1.MasterPlayer.UniqueMultiplayerID)
        {
            var ticket = message.ReadAs<Ticket>();
            if (tickets.ContainsKey(ticket.Id))
                tickets[ticket.Id] = ticket;
        }
    }

    private static void Send<T>(T message, string type, long player)
        => network?.SendMessage(message, type, modIDs: [modId!], playerIDs: [player]);

    private static Ticket Authorize(Request request, long owner)
    {
        Tick();
        if (!Guid.TryParseExact(request.Id, "N", out _) || current is not null || request.Area != Storage.CurrentArea
            || Game1.getLocationFromName(request.Area.map_id) is not { } location)
            return new Ticket(request.Id, false, []);
        current = new Lease(request.Id, owner, request.Area, Environment.TickCount64 + 7000);
        return new Ticket(request.Id, true, ReadLayout(location, request.Area));
    }

    private static LayoutChest[] ReadLayout(GameLocation location, Storage.Area area)
        => Storage.Chests(location, area).Select(entry =>
            new LayoutChest(entry.Tile.X, entry.Tile.Y, Storage.Label(entry.Chest), entry.Chest.QualifiedItemId)).ToArray();

    private static void Release(Completion completion, long owner)
    {
        if (current is not { } lease || lease.Id != completion.Id || lease.Owner != owner)
            return;
        if (completion.Unknown || completion.Placed is not null)
            current = lease with { Completion = completion };
        else
            current = null;
        Tick();
    }

    internal static void Tick()
    {
        if (current is not { } lease)
            return;
        if (Storage.CurrentArea != lease.Area)
        {
            current = null;
            return;
        }
        if (lease.Completion is { Placed: { } placed } && Game1.getLocationFromName(lease.Area.map_id) is { } location
            && location.Objects.TryGetValue(new Vector2(placed.X, placed.Y), out var obj)
            && obj is Chest chest && chest.QualifiedItemId == placed.ItemId && Storage.Label(chest) == placed.Category)
            current = null;
        else if (lease.Completion is null && Environment.TickCount64 >= lease.Deadline)
            current = null;
    }

    internal static void Reset()
    {
        current = null;
        tickets.Clear();
    }
}
