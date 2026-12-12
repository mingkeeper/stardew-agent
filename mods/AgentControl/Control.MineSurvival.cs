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
    private bool survivalDodgeNext;
    private string? survivalRejectedExit;

    internal object MineSurvivalActivity => mineSurvival.Snapshot(Environment.TickCount64);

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
        survivalLocation = null;
        survivalRetryAt = 0;
        survivalDodgeNext = false;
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

    private static int TileDistance(Point first, Point second)
        => Math.Abs(first.X - second.X) + Math.Abs(first.Y - second.Y);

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
        if (player.health <= 0)
        {
            Cancel("mine_survival_incapacitated", invalidateIdle: true);
            return true;
        }
        if (Game1.isWarping || !InBounds(location, player.TilePoint))
            return false;
        if (!ReferenceEquals(survivalLocation, location))
        {
            if (survivalJob is { } old)
                Finish(old, old.Invoked ? "unknown" : "cancelled", "stale_mine_visit");
            survivalLocation = location;
            survivalRetryAt = 0;
            survivalDodgeNext = false;
            survivalRejectedExit = null;
        }

        Monster[] monsters = location.characters.OfType<Monster>().Where(monster => monster.Health > 0).ToArray();
        Monster? nearest = monsters.MinBy(monster => TileDistance(monster.TilePoint, player.TilePoint));
        int distance = nearest is null ? int.MaxValue : TileDistance(nearest.TilePoint, player.TilePoint);
        var response = mineSurvival.Select(player.health, distance,
            player.Items.Any(item => item is MeleeWeapon weapon && !weapon.isScythe()));
        if (survivalJob is { } current)
        {
            if (current.Request.Command == "mine_engage" && (response != MineSurvival.Response.Fight
                || current.Mining?.Monster is { } target && TileDistance(target.TilePoint, player.TilePoint) > MineSurvival.ThreatDistance))
                Finish(current, current.Invoked ? "unknown" : "cancelled", "mine_survival_recheck");
            else if (current.Request.Command == "move_to")
            {
                if (!FollowRoute(current, player))
                    Finish(current, player.TilePoint == current.Request.Target ? "succeeded" : "failed", "dodge_finished");
                return true;
            }
            else
            {
                TickMining(current, location, player);
                return true;
            }
        }
        if (response == MineSurvival.Response.Watch)
        {
            if (mineSurvival.Calm(Epoch + 1))
            {
                Epoch++;
                survivalDodgeNext = false;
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
        if (Game1.eventUp || Game1.activeClickableMenu is not null || player.controller is not null
            || player.UsingTool || !player.CanMove || !Context.IsPlayerFree)
        {
            mineSurvival.Set("blocked", "player_busy");
            return true;
        }
        if (Environment.TickCount64 < survivalRetryAt)
            return true;
        string? visit = MineWorld.Visit(location);
        if (visit is null)
            return true;

        if (response == MineSurvival.Response.Retreat)
        {
            var exit = MineWorld.Transitions(location)
                .Where(entry => entry.Kind == "exit" && entry.Destination == 0 && entry.Id != survivalRejectedExit)
                .Select(entry => (Entry: entry, Path: FindRoute(location, player, entry.Tile, adjacent: true)))
                .Where(candidate => candidate.Path is not null).OrderBy(candidate => candidate.Path!.Count).FirstOrDefault();
            if (exit.Entry is { } portal)
            {
                StartSurvivalMining(location, player, visit, portal.Id, portal.Tile, "mine_transition",
                    new JObject { ["destination_level"] = 0 }, "retreating");
                return true;
            }
        }
        else if (response == MineSurvival.Response.Fight && nearest is not null && !survivalDodgeNext)
        {
            StartSurvivalMining(location, player, visit, MineWorld.Id(nearest), nearest.TilePoint, "mine_engage",
                new JObject { ["min_health"] = mineSurvival.MinHealth, ["timeout_seconds"] = 2 }, "defending");
            return true;
        }

        survivalDodgeNext = false;
        foreach (Point direction in Directions)
        {
            Point target = player.TilePoint + direction;
            if (distance == int.MaxValue || monsters.Min(monster => TileDistance(monster.TilePoint, target)) <= distance
                || !InBounds(location, target) || !RoutePassable(location, player, target))
                continue;
            var dodge = new Job(SurvivalRequest(location, target, "move_to", null)) { IsSurvival = true };
            survivalJob = dodge;
            mineSurvival.Set("evading", null);
            StartRoute(dodge, location, player, new Stack<Point>([target]));
            return true;
        }
        mineSurvival.Set("blocked", response == MineSurvival.Response.Retreat ? "mine_exit_unreachable" : "dodge_unreachable");
        survivalRetryAt = Environment.TickCount64 + 650;
        return true;
    }

    private Request SurvivalRequest(GameLocation location, Point target, string command, string? args)
        => new(mineSurvival.Owner!, Guid.NewGuid().ToString("N"), mineSurvival.Session!, Epoch,
            command, location.NameOrUniqueName, target, null, null, null, null, args);

    private void StartSurvivalMining(GameLocation location, Farmer player, string visit, string targetId, Point target,
        string command, JObject args, string state)
    {
        args["visit_id"] = visit;
        args["target_id"] = targetId;
        var job = new Job(SurvivalRequest(location, target, command, args.ToString(Newtonsoft.Json.Formatting.None)))
            { IsSurvival = true };
        survivalJob = job;
        mineSurvival.Set(state, null);
        TickMining(job, location, player);
    }
}
