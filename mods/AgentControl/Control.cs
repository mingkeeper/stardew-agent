using System.Diagnostics;
using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Pathfinding;
using StardewValley.TerrainFeatures;
using StardewValley.Tools;

namespace AgentControl;

/// <summary>Game-thread ownership, movement, and single-tile vanilla farming actions.</summary>
internal sealed class Control
{
    private const int MaxReceipts = 4096;
    private static readonly Point[] Directions = [new(0, -1), new(1, 0), new(0, 1), new(-1, 0)];
    private readonly Dictionary<(string Owner, string Id), (Request Request, Receipt Receipt)> receipts = new();
    private Job? active;
    public int Epoch { get; private set; }

    internal static bool Supports(string? command)
        => command is "move_to" or "stop" or "farm_till" or "farm_plant" or "farm_water";

    public void Reset()
    {
        Cancel("save_changed");
        receipts.Clear();
        Epoch = 0;
    }

    public void Cancel(string reason, bool invalidateIdle = false)
    {
        if (active is null && !invalidateIdle)
            return;
        Epoch++;
        if (active is not null)
            Finish(active, active.Invoked ? "unknown" : "cancelled", reason);
    }

    public object Handle(JObject raw, string session)
    {
        string command = (string)raw["op"]!;
        string? owner = ReadId(raw["owner"]);
        string? id = ReadId(raw["operation_id"]);
        string? requestedSession = ReadId(raw["session_id"]);
        if (owner is null || id is null || requestedSession is null
            || !ReadInt(raw["control_epoch"], out int epoch) || epoch < 0
            || raw["poll"]?.Type != JTokenType.Boolean)
            return new SampleFailure("invalid_request", "缺少有效的操作编号、所有者、会话或控制代次");

        string? map = null;
        Point target = default;
        if (command != "stop")
        {
            if (raw["target"] is not JObject tile || ReadId(tile["map_id"]) is not { } mapId
                || !ReadInt(tile["x"], out int x) || !ReadInt(tile["y"], out int y))
                return new SampleFailure("invalid_request", "缺少有效的目标格");
            map = mapId;
            target = new Point(x, y);
        }

        string? seed = command == "farm_plant" ? ReadId(raw["seed_id"]) : null;
        var request = new Request(owner, id, session, epoch, command, map, target, seed);
        bool poll = (bool)raw["poll"]!;
        if (requestedSession != session)
            return Result(request, "failed", "stale_session");
        if (receipts.TryGetValue(request.Key, out var cached))
            return cached.Request == request ? cached.Receipt : Result(request, "failed", "operation_conflict");
        if (active is not null && active.Request.Key == request.Key)
        {
            if (active.Request != request)
                return Result(request, "failed", "operation_conflict");
            active.Lease = Environment.TickCount64 + 2500;
            return Result(request, "running", "in_progress");
        }
        if (request.Epoch != Epoch)
            return Result(request, "failed", "stale_control");
        if (poll)
            return Result(request, "unknown", "operation_missing");

        if (active is not null && (command != "stop" || active.Request.Owner != owner))
            return Result(request, "failed", "control_busy");
        if (command == "stop")
        {
            Cancel("stopped", invalidateIdle: true);
            var stopped = Result(request, "succeeded", "stopped");
            if (receipts.Count < MaxReceipts)
                receipts.Add(request.Key, (request, stopped));
            return stopped;
        }
        if (receipts.Count >= MaxReceipts)
            return Result(request, "failed", "receipt_limit");
        if (request.Map != Game1.currentLocation.NameOrUniqueName)
            return Result(request, "failed", "wrong_map");
        active = new Job(request);
        return Result(request, "running", "in_progress");
    }

    public void ExpireLease()
    {
        if (active is not null && Environment.TickCount64 >= active.Lease)
            Cancel("control_expired");
    }

    public void Tick()
    {
        if (active is not { } job)
            return;
        var player = Game1.player;
        var location = Game1.currentLocation;
        var request = job.Request;
        if (!Context.IsWorldReady || location is null || location.NameOrUniqueName != request.Map)
        {
            Cancel("map_changed");
            return;
        }
        if (Context.IsMultiplayer)
        {
            Finish(job, "failed", "multiplayer_unsupported");
            return;
        }
        if (job.Invoked)
        {
            VerifyFarming(job, location, player);
            return;
        }
        if (Game1.activeClickableMenu is not null || Game1.eventUp || !Context.IsPlayerFree && !player.UsingTool)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (job.Elapsed.ElapsedMilliseconds >= 25000)
        {
            Finish(job, "failed", player.UsingTool ? "tool_busy" : "movement_timeout");
            return;
        }
        if (player.UsingTool || !player.CanMove)
            return;
        if (player.controller is not null)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (!InBounds(location, request.Target))
        {
            Finish(job, "failed", "out_of_bounds");
            return;
        }
        bool farming = request.Command != "move_to";
        if (farming && !CheckFarming(job, location, player, out _))
            return;

        if (job.Route is not null)
        {
            if (job.Route.update(Game1.currentGameTime))
                ReleaseRoute(job);
            else if (player.Position != job.LastPosition)
            {
                job.LastPosition = player.Position;
                job.LastProgress = Environment.TickCount64;
            }
            else if (Environment.TickCount64 - job.LastProgress >= 650)
                ReleaseRoute(job);
            return;
        }

        if (!farming && player.TilePoint == request.Target)
        {
            Finish(job, "succeeded", "arrived");
            return;
        }
        if (farming && Array.IndexOf(Directions, request.Target - player.TilePoint) >= 0)
        {
            InvokeFarming(job, location, player);
            return;
        }
        if (++job.RouteAttempts > 3 || FindRoute(location, player, request.Target, farming) is not { } path)
        {
            Finish(job, "failed", "unreachable");
            return;
        }
        job.Route = new PathFindController(path, location, player, path.Last());
        job.LastPosition = player.Position;
        job.LastProgress = Environment.TickCount64;
    }

    private static Stack<Point>? FindRoute(GameLocation location, Farmer player, Point target, bool adjacent)
    {
        var start = player.TilePoint;
        var visited = new Dictionary<Point, Point> { [start] = start };
        var frontier = new Queue<Point>();
        frontier.Enqueue(start);
        while (frontier.TryDequeue(out Point point) && visited.Count <= 16384)
        {
            if (adjacent ? Array.IndexOf(Directions, target - point) >= 0 : point == target)
            {
                var path = new Stack<Point>();
                for (Point step = point; step != start; step = visited[step])
                    path.Push(step);
                return path;
            }
            foreach (Point offset in Directions)
            {
                Point next = point + offset;
                if (visited.ContainsKey(next) || adjacent && next == target || !InBounds(location, next))
                    continue;
                var bounds = player.GetBoundingBox();
                bounds.Offset(next.X * 64 + 32 - bounds.Center.X, next.Y * 64 + 40 - bounds.Center.Y);
                if (location.isCollidingWithWarpOrDoor(bounds, player) is not null
                    || location.isCollidingPosition(bounds, Game1.viewport, true, 0, false, player,
                        pathfinding: false, projectile: false, ignoreCharacterRequirement: false, skipCollisionEffects: true))
                    continue;
                visited.Add(next, point);
                frontier.Enqueue(next);
            }
        }
        return null;
    }

    private bool CheckFarming(Job job, GameLocation location, Farmer player, out int slot)
    {
        slot = -1;
        var request = job.Request;
        if (location is not Farm)
        {
            Finish(job, "failed", "farm_only");
            return false;
        }
        var target = request.Target.ToVector2();
        var state = FarmingState.Read(location, player, request.Target);
        var terrain = location.terrainFeatures.TryGetValue(target, out var feature) ? feature : null;
        string? reason = null;
        if (request.Command == "farm_plant" && request.Seed is not ("472" or "(O)472"))
            reason = "unsupported_seed";
        else if (request.Command == "farm_till" && state.has_hoe_dirt || request.Command == "farm_water" && state.watered == true)
        {
            job.Before = state;
            Finish(job, "succeeded", "already_satisfied", state);
            return false;
        }
        else if (location.Objects.ContainsKey(target) || location.getBuildingAt(target) is not null
            || location.largeTerrainFeatures.Any(f => f.Tile == target)
            || location.IsTileOccupiedBy(target, CollisionMask.Characters, CollisionMask.None, true))
            reason = "occupied";
        else if (request.Command == "farm_till" && (terrain is not null
            || location.doesTileHaveProperty(request.Target.X, request.Target.Y, "Diggable", "Back", false) is null))
            reason = "not_tillable";
        else if (request.Command != "farm_till" && !state.has_hoe_dirt)
            reason = "not_tilled";
        else if (request.Command == "farm_plant" && terrain is HoeDirt { crop: not null })
            reason = "occupied";
        else if (request.Command == "farm_plant" && Game1.currentSeason != "spring")
            reason = "wrong_season";
        else if (request.Command != "farm_plant" && player.Stamina < Math.Max(0, 2 - player.FarmingLevel * 0.1f))
            reason = "energy_low";
        if (reason is null)
        {
            for (int index = 0; index < player.Items.Count; index++)
            {
                Item? item = player.Items[index];
                if (request.Command == "farm_till" && item is Hoe { UpgradeLevel: 0 }
                    || request.Command == "farm_water" && item is WateringCan { UpgradeLevel: 0 }
                    || request.Command == "farm_plant" && item?.QualifiedItemId == "(O)472" && item.Stack > 0)
                {
                    slot = index;
                    if (item is WateringCan { WaterLeft: 0 })
                    {
                        reason = "water_empty";
                        continue;
                    }
                    return true;
                }
            }
            reason ??= request.Command == "farm_plant" ? "seed_missing" : "tool_missing";
        }
        job.Before = state;
        Finish(job, "failed", reason, state);
        return false;
    }

    private void InvokeFarming(Job job, GameLocation location, Farmer player)
    {
        if (!CheckFarming(job, location, player, out int slot))
            return;
        var target = job.Request.Target;
        player.faceDirection(Array.IndexOf(Directions, target - player.TilePoint));
        player.CurrentToolIndex = slot;
        job.Before = FarmingState.Read(location, player, target);
        job.Invoked = true;
        int x = target.X * 64 + 32;
        int y = target.Y * 64 + 32;
        if (job.Request.Command == "farm_plant")
            job.NativeAccepted = Utility.tryToPlaceItem(location, (StardewValley.Object)player.Items[slot], x, y);
        else
        {
            player.toolPower.Value = 0;
            ((Tool)player.Items[slot]).DoFunction(location, x, y, 1, player);
            job.NativeAccepted = true;
        }
    }

    private void VerifyFarming(Job job, GameLocation location, Farmer player)
    {
        var before = job.Before!;
        var after = FarmingState.Read(location, player, job.Request.Target);
        bool success = job.Request.Command switch
        {
            "farm_till" => after.has_hoe_dirt,
            "farm_plant" => after.crop_id is "472" or "(O)472" && before.seeds - after.seeds == 1,
            _ => after.watered == true && before.water - after.water == 1,
        };
        Finish(job, success ? "succeeded" : job.NativeAccepted ? "unknown" : "failed",
            success ? "completed" : job.NativeAccepted ? "effect_unverified" : "placement_rejected", after);
    }

    private void Finish(Job job, string status, string reason, FarmingState? after = null)
    {
        ReleaseRoute(job);
        receipts.Add(job.Request.Key, (job.Request, Result(job.Request, status, reason, job.Before, after)));
        active = null;
    }

    private static void ReleaseRoute(Job job)
    {
        if (job.Route is null)
            return;
        Game1.player?.Halt();
        job.Route = null;
    }

    private Receipt Result(Request request, string status, string reason, FarmingState? before = null, FarmingState? after = null)
    {
        var point = Game1.player?.TilePoint;
        return new Receipt(Protocol.SchemaVersion, request.Id, request.Session, Epoch,
            status, reason, request.Map is null ? null : new { map_id = request.Map, x = request.Target.X, y = request.Target.Y },
            point is null ? null : new { map_id = Game1.currentLocation?.NameOrUniqueName, x = point.Value.X, y = point.Value.Y },
            before, after);
    }

    private static bool InBounds(GameLocation location, Point point)
        => point.X >= 0 && point.Y >= 0 && point.X < location.Map.Layers[0].LayerWidth && point.Y < location.Map.Layers[0].LayerHeight;

    private static bool ReadInt(JToken? token, out int value)
    {
        value = 0;
        return token?.Type == JTokenType.Integer && int.TryParse(token.ToString(), out value);
    }

    private static string? ReadId(JToken? token)
        => token?.Type == JTokenType.String && (string?)token is { Length: > 0 and <= 128 } value ? value : null;

    private sealed record Request(string Owner, string Id, string Session, int Epoch, string Command, string? Map, Point Target, string? Seed)
    {
        public (string, string) Key => (Owner, Id);
    }

    private sealed class Job(Request request)
    {
        public Request Request { get; } = request;
        public long Lease { get; set; } = Environment.TickCount64 + 2500;
        public Stopwatch Elapsed { get; } = Stopwatch.StartNew();
        public PathFindController? Route { get; set; }
        public int RouteAttempts { get; set; }
        public Vector2 LastPosition { get; set; }
        public long LastProgress { get; set; }
        public FarmingState? Before { get; set; }
        public bool Invoked { get; set; }
        public bool NativeAccepted { get; set; }
    }

    private sealed record Receipt(int schema, string operation_id, string session_id, int control_epoch,
        string status, string reason, object? target, object? position, FarmingState? before, FarmingState? after);

    private sealed record FarmingState(bool has_hoe_dirt, bool? watered, string? crop_id, int seeds, int? water, int slot)
    {
        public static FarmingState Read(GameLocation location, Farmer player, Point point)
        {
            var dirt = location.terrainFeatures.TryGetValue(point.ToVector2(), out var feature) ? feature as HoeDirt : null;
            return new FarmingState(dirt is not null, dirt?.isWatered(), dirt?.crop?.netSeedIndex.Value,
                player.Items.Where(item => item?.QualifiedItemId == "(O)472").Sum(item => item.Stack),
                (player.CurrentTool as WateringCan)?.WaterLeft
                    ?? player.Items.OfType<WateringCan>().FirstOrDefault(can => can.UpgradeLevel == 0)?.WaterLeft,
                player.CurrentToolIndex);
        }
    }
}
