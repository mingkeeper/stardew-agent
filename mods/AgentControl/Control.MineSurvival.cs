using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Monsters;
using StardewValley.Tools;

namespace AgentControl;

internal sealed partial class Control
{
    private readonly MineSurvival mineSurvival = new();
    private Job? survivalJob;
    private GameLocation? survivalLocation;
    private long survivalRetryAt;
    private MeleeWeapon? survivalWeapon;
    private long survivalRetrySwingAt;
    private readonly MineSurvivalCombat survivalCombat = new();
    private long survivalSampleAt;
    private Dictionary<Monster, Rectangle> survivalPreviousBodies = new();
    private MineSurvivalSpacing.Threat[] survivalThreats = [];
    private string? survivalRejectedExit;

    internal object MineSurvivalActivity => mineSurvival.Snapshot(Environment.TickCount64, survivalCombat.Snapshot());

    private Receipt HandleMineSurvival(Request request, Farmer player, GameLocation location)
    {
        var args = request.ActionArgs is { } json ? JObject.Parse(json) : new JObject();
        string? mode = ReadId(args["mode"]);
        bool current = mineSurvival.Owns(request.Owner, request.Session, player.UniqueMultiplayerID);
        long now = Environment.TickCount64;
        if (mode == "disable")
        {
            if (!current)
                return Result(request, "failed", "mine_survival_not_enabled");
            Cancel("mine_survival_disabled", invalidateIdle: true);
        }
        else
        {
            if (mode is not ("enable" or "renew") || !ReadInt(args["lease_seconds"], out int seconds)
                || seconds is < 1 or > 120)
                return Result(request, "failed", "invalid_mine_survival_limits");
            if (MineWorld.Floor(location) is not > 0 || player.health <= 0)
                return Result(request, "failed", "mine_survival_floor_required");
            if (mode == "renew")
            {
                if (!current)
                    return Result(request, "failed", "mine_survival_not_enabled");
                mineSurvival.Renew(seconds, now);
            }
            else
            {
                if (mineSurvival.Active || active is not null)
                    return Result(request, "failed", "control_busy");
                if (!ReadInt(args["min_health"], out int minHealth) || minHealth is < 1 or > 999 || minHealth >= player.maxHealth)
                    return Result(request, "failed", "invalid_mine_survival_limits");
                mineSurvival.Enable(request.Owner, request.Session, player.UniqueMultiplayerID, minHealth, seconds, now);
                survivalRetryAt = 0;
                survivalCombat.Reset(player.health);
            }
        }
        string reason = mode switch { "enable" => "mine_survival_enabled", "renew" => "mine_survival_renewed", _ => "mine_survival_disabled" };
        var receipt = Result(request, "succeeded", reason, after: MineSurvivalActivity)
            with { control_epoch = request.Epoch };
        receipts.Add(request.Key, (request, receipt));
        return receipt;
    }

    private void StopMineSurvival(string reason)
    {
        if (survivalJob is { } response)
            Finish(response, response.Invoked ? "unknown" : "cancelled", reason);
        if (mineSurvival.Active)
            mineSurvival.Disable(reason);
        ResetSurvivalSpacing();
        survivalLocation = null;
        survivalRetryAt = 0;
        survivalRejectedExit = null;
    }

    internal void MineSurvivalWarped(GameLocation newLocation)
    {
        if (!mineSurvival.Active || MineWorld.Floor(newLocation) is > 0)
            return;
        StopMineSurvival(survivalJob is { Request.Command: "mine_transition", Mining.DestinationLevel: 0 }
            && MineWorld.Floor(newLocation) == 0 ? "mine_survival_retreated" : "left_mine");
        // An explicit non-emergency exit still needs to write its own arrival receipt.
        if (active is null)
            Epoch++;
    }

    private void ReleaseSurvivalWeapon()
    {
        if (survivalWeapon is { } weapon && Game1.player is { UsingTool: true } player
            && player.UniqueMultiplayerID == mineSurvival.Farmer && ReferenceEquals(player.CurrentTool, weapon)
            && ReferenceEquals(survivalLocation, Game1.currentLocation))
            player.completelyStopAnimatingOrDoingAction();
        survivalWeapon = null;
        survivalCombat.End("interrupted");
    }

    private void ResetSurvivalSpacing()
    {
        ReleaseSurvivalWeapon();
        survivalRetrySwingAt = 0;
        survivalSampleAt = 0;
        survivalPreviousBodies.Clear();
        survivalThreats = [];
    }

    private void SampleSurvivalThreats(GameLocation location, long now)
    {
        var current = new Dictionary<Monster, Rectangle>();
        var threats = new List<MineSurvivalSpacing.Threat>();
        foreach (var monster in location.characters.OfType<Monster>())
        {
            if (monster.Health <= 0)
                continue;
            var body = monster.GetBoundingBox();
            current.Add(monster, body);
            threats.Add(MineSurvivalSpacing.Predict(body, survivalPreviousBodies.GetValueOrDefault(monster, body),
                now - survivalSampleAt, monster.isGlider.Value));
        }
        survivalPreviousBodies = current;
        survivalThreats = threats.ToArray();
        survivalSampleAt = now;
    }

    private bool SurvivalTileOccupied(Farmer player, Point tile)
    {
        var bounds = RouteBounds(player, tile);
        return survivalThreats.Any(threat => bounds.Intersects(threat.Sweep));
    }

    private bool TickMineSurvival()
    {
        if (!mineSurvival.Active)
            return false;
        if (mineSurvival.Expired(Environment.TickCount64))
        {
            Cancel("mine_survival_lease_expired", invalidateIdle: true);
            return true;
        }
        if (!Context.IsWorldReady || Game1.currentLocation is not { } location || Game1.player is not { } player
            || player.UniqueMultiplayerID != mineSurvival.Farmer || Context.IsMultiplayer)
        {
            Cancel("mine_survival_context_changed", invalidateIdle: true);
            return true;
        }
        if (MineWorld.Floor(location) is not > 0)
        {
            MineSurvivalWarped(location);
            return false;
        }
        survivalCombat.ObserveHealth(player.health);
        if (player.health <= 0)
        {
            Cancel("mine_survival_incapacitated", invalidateIdle: true);
            return true;
        }
        if (Game1.isWarping || !InBounds(location, player.TilePoint))
            return false;
        long now = Environment.TickCount64;
        if (!ReferenceEquals(survivalLocation, location))
        {
            if (survivalJob is { } old)
                Finish(old, old.Invoked ? "unknown" : "cancelled", "stale_mine_visit");
            ResetSurvivalSpacing();
            survivalLocation = location;
            survivalRetryAt = 0;
            survivalRejectedExit = null;
        }

        SampleSurvivalThreats(location, now);
        var body = player.GetBoundingBox();
        int slot = Enumerable.Range(0, player.Items.Count).FirstOrDefault(
            i => At(player.Items, i) is MeleeWeapon weapon && !weapon.isScythe(), -1);
        var response = mineSurvival.Select(player.health,
            survivalThreats.Any(threat => MineSurvivalSpacing.Nearby(body, threat, clearing: false)),
            !survivalThreats.Any(threat => MineSurvivalSpacing.Nearby(body, threat, clearing: true)),
            slot >= 0, now);
        if (survivalWeapon is not null)
        {
            if (response == MineSurvival.Response.Retreat)
                ReleaseSurvivalWeapon();
            else if (player.UsingTool)
                return true; // Let vanilla finish its subsequent damage frames before moving again.
            else
            {
                survivalWeapon = null;
                survivalCombat.End("finished");
            }
        }

        bool playerFree = !Game1.eventUp && Game1.activeClickableMenu is null && player.controller is null
            && !player.UsingTool && player.CanMove && Context.IsPlayerFree;
        var strike = response == MineSurvival.Response.Fight && playerFree && now >= survivalRetrySwingAt
            ? survivalPreviousBodies.OrderBy(row => MineSurvivalSpacing.GapSquared(body, row.Value))
                .Select(row => (Target: row.Key, Body: row.Value, Facing: MineSurvivalSpacing.StrikeFacing(body, row.Value)))
                .FirstOrDefault(row => row.Facing is not null)
            : default;

        if (survivalJob is { } current)
        {
            bool unavailable = current.Request.Command == "move_to"
                && (Game1.eventUp || Game1.activeClickableMenu is not null || player.controller is not null
                    || current.IsSurvivalClearance && (response == MineSurvival.Response.Retreat || current.Elapsed.ElapsedMilliseconds >= 4000));
            bool blocked = false;
            if (!unavailable && current.Route?.pathToEndPoint is { Count: > 0 } path)
            {
                var next = path.Peek();
                var nextBounds = RouteBounds(player, next);
                blocked = current.IsSurvivalClearance
                    ? !RoutePassable(location, player, next) || !MineSurvivalSpacing.SafeClearanceStep(body, nextBounds, survivalThreats)
                    : !MineSurvivalSpacing.SafeStep(body, nextBounds, survivalThreats);
            }
            if (current.Request.Command == "move_to" && strike.Facing is not null)
                Finish(current, "cancelled", "dodge_yielded_to_strike");
            else if (unavailable || blocked)
                Finish(current, current.Invoked ? "unknown" : "cancelled", "mine_survival_route_changed");
            else if (current.Request.Command == "move_to")
            {
                FollowRoute(current, player);
                if (current.Route is not null)
                    return true;
                Finish(current, player.TilePoint == current.Request.Target ? "succeeded" : "failed", "dodge_finished");
            }
            else
            {
                TickMining(current, location, player);
                return true;
            }
        }
        if (response == MineSurvival.Response.Watch && (!mineSurvival.Intervening || !player.UsingTool))
        {
            survivalWeapon = null;
            if (mineSurvival.Calm(Epoch + 1))
            {
                Epoch++;
                survivalRejectedExit = null;
            }
            return false;
        }

        // A confirmed, already-requested exit is also a survival action. Let it settle.
        if (active is { Request.Command: "mine_transition", Mining.DestinationLevel: 0 })
            return false;
        if (mineSurvival.Interrupt(active?.Request.Id))
        {
            if (active is { } interrupted)
                Finish(interrupted, MayHaveEffect(interrupted) || interrupted.RouteAttempts != 0
                    ? "unknown" : "cancelled", "mine_survival_interrupted");
            Epoch++;
        }

        if (response is MineSurvival.Response.Watch or MineSurvival.Response.Hold)
        {
            mineSurvival.Set("rechecking", "waiting_for_clearance");
            return true;
        }
        if (!playerFree)
        {
            mineSurvival.Set("blocked", "player_busy");
            return true;
        }

        if (response == MineSurvival.Response.Retreat && now >= survivalRetryAt && MineWorld.Visit(location) is { } visit)
        {
            var exit = MineWorld.Transitions(location)
                .Where(entry => entry.Kind == "exit" && entry.Destination == 0 && entry.Id != survivalRejectedExit)
                .Select(entry => (Entry: entry, Path: FindRoute(location, player, entry.Tile, adjacent: true,
                    blockedByThreat: tile => SurvivalTileOccupied(player, tile))))
                .Where(candidate => candidate.Path is not null).OrderBy(candidate => candidate.Path!.Count).FirstOrDefault();
            if (exit.Entry is { } portal)
            {
                StartSurvivalRetreat(location, player, visit, portal);
                return true;
            }
            survivalRetryAt = now + 150;
        }

        if (strike is { Target: { } target, Facing: int facing } && At(player.Items, slot) is MeleeWeapon blade)
        {
            mineSurvival.Set("defending", "native_swing_requested");
            survivalWeapon = blade;
            player.faceDirection(facing);
            player.CurrentToolIndex = slot;
            player.lastClick = strike.Body.Center.ToVector2();
            survivalCombat.Start(location, player, blade, target, now);
            player.BeginUsingTool();
            // Normal local BeginUsingTool invokes the native start synchronously.
            // Back off only if a request fails to start an animation.
            if (!player.UsingTool)
                survivalRetrySwingAt = now + 150;
            return true;
        }
        var close = survivalThreats.Any(threat => MineSurvivalSpacing.GapSquared(body, threat.Sweep) <= 24 * 24);
        bool evade = close || response is MineSurvival.Response.Dodge or MineSurvival.Response.Retreat;
        Point? dodge = evade ? MineSurvivalSpacing.BestStep(body, Directions.Select(direction => player.TilePoint + direction)
            .Where(tile => InBounds(location, tile) && RoutePassable(location, player, tile))
            .Select(tile => (tile, RouteBounds(player, tile))), survivalThreats) : null;
        if (dodge is { } destination)
        {
            StartSurvivalMove(location, player, new Stack<Point>([destination]), clearance: false);
            return true;
        }
        if (!evade && response == MineSurvival.Response.Fight)
        {
            if (mineSurvival.ClearanceDue(now))
            {
                var route = MineSurvivalSpacing.ClearanceRoute(player.TilePoint, body, Directions,
                    tile => InBounds(location, tile) && RoutePassable(location, player, tile) ? RouteBounds(player, tile) : null,
                    survivalThreats);
                if (route is { Count: > 0 })
                {
                    StartSurvivalMove(location, player, route, clearance: true);
                    return true;
                }
                mineSurvival.Set("blocked", "clearance_unreachable");
            }
            else if (mineSurvival.Reason != "clearance_unreachable")
                mineSurvival.Set("defending", "holding_range");
            return true;
        }
        mineSurvival.Set("blocked", response == MineSurvival.Response.Retreat ? "mine_exit_unreachable" : "dodge_unreachable");
        return true;
    }

    private void StartSurvivalMove(GameLocation location, Farmer player, Stack<Point> path, bool clearance)
    {
        var move = new Job(SurvivalRequest(location, path.Last(), "move_to", null))
            { IsSurvival = true, IsSurvivalClearance = clearance };
        survivalJob = move;
        mineSurvival.Set("evading", clearance ? "making_space" : null);
        survivalCombat.Evade();
        StartRoute(move, location, player, path);
    }

    private Request SurvivalRequest(GameLocation location, Point target, string command, string? args)
        => new(mineSurvival.Owner!, Guid.NewGuid().ToString("N"), mineSurvival.Session!, Epoch,
            command, location.NameOrUniqueName, target, null, null, null, null, args);

    private void StartSurvivalRetreat(GameLocation location, Farmer player, string visit, MineWorld.Transition portal)
    {
        var args = new JObject { ["destination_level"] = 0, ["visit_id"] = visit, ["target_id"] = portal.Id };
        var job = new Job(SurvivalRequest(location, portal.Tile, "mine_transition", args.ToString(Newtonsoft.Json.Formatting.None)))
            { IsSurvival = true };
        survivalJob = job;
        mineSurvival.Set("retreating", null);
        TickMining(job, location, player);
    }
}
