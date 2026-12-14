using System.Reflection;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Network;

namespace AgentControl;

// Read the replicated map names. Resolving another farmer's currentLocation
// can load their generated mine on a client which isn't visiting that floor.
internal sealed record CoopMineAccess(string? Block, int[] Occupied)
{
    private static readonly FieldInfo? LocationField = typeof(Character).GetField("currentLocationRef",
        BindingFlags.Instance | BindingFlags.NonPublic);

    internal static CoopMineAccess Read(GameLocation location)
    {
        int? floor = MineWorld.Floor(location);
        if (floor is null)
            return new("multiplayer_unsupported", []);
        if (Game1.IsClient && (Game1.serverHost?.Value is not { } host
                || !Game1.otherFarmers.ContainsKey(host.UniqueMultiplayerID)
                || Game1.client is not { readyToPlay: true, timedOut: false } || Game1.Multiplayer.isDisconnecting(host)))
            return new("mine_coop_host_unavailable", []);
        return Inspect(floor, Context.IsSplitScreen, PeerLocations());
    }

    private static IEnumerable<string?> PeerLocations()
    {
        foreach (var farmer in Game1.getOnlineFarmers())
        {
            if (ReferenceEquals(farmer, Game1.player))
                continue;
            if (LocationField?.GetValue(farmer) is not NetLocationRef location)
            {
                yield return null;
                continue;
            }
            yield return location.LocationName;
            if (location.IsChanging())
                yield return location.locationName.TargetValue;
        }
    }

    internal static CoopMineAccess Inspect(int? floor, bool split, IEnumerable<string?> peers)
    {
        if (floor is null || split)
            return new("multiplayer_unsupported", []);
        var occupied = new SortedSet<int>();
        foreach (string? map in peers)
        {
            if (string.IsNullOrWhiteSpace(map))
                return new("mine_coop_peer_unknown", []);
            if (MineShaft.IsGeneratedLevel(map, out int level) && level is >= 1 and <= 120)
                occupied.Add(level);
        }
        return new(occupied.Contains(floor.Value) ? "mine_coop_floor_occupied" : null, occupied.ToArray());
    }
}

internal sealed partial class Control
{
    private CoopMineAccess? coopMine;
    internal string[]? AllowedActions => coopMine is null ? null
        : coopMine.Block is null ? MultiplayerMineActions : MultiplayerActions;

    private static bool MineCommand(string command) => command == MineSurvival.Command || MineWorld.Commands.Contains(command);

    internal void ApplyMineAccess(CoopMineAccess? next)
    {
        bool modeChanged = (coopMine is null) != (next is null);
        coopMine = next;
        if ((modeChanged || next?.Block is not null)
            && (mineSurvival.Active || active is { } job && MineCommand(job.Request.Command)))
            Cancel(next?.Block ?? "mine_coop_mode_changed");
    }

    // The farmhand can spend a few ticks with no current map while the host
    // answers a warp. No command is admitted or advanced during this gap.
    internal bool AwaitingMineMap()
    {
        var job = survivalJob ?? active;
        return Game1.IsClient && Game1.currentLocation is null && Game1.locationRequest is { } request
            && job is { Invoked: true, Request.Command: "mine_transition", Mining.DestinationLevel: int level }
            && ReferenceEquals(request, job.Mining.PendingWarp)
            && request.Name == (level == 0 ? "Mine" : MineShaft.GetLevelName(level));
    }
}
