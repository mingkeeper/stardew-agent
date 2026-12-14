using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Monsters;
using StardewValley.Tools;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    private sealed record LadderClearance(Point Target, string Kind, SObject Obstacle, Item Tool, int Durability, int Cost, Point[] Path);
    private sealed record LadderRoute(GameLocation Location, string Visit, int Epoch, MineWorld.Transition Ladder, Point Start,
        string Status, Point[] Path, string[] Blockers, LadderClearance? Clearance = null)
    {
        internal Point[] Walk => Clearance?.Path ?? Path;
        internal Point[] DefensePrefix { get; init; } = [];
        internal string[] LeadBlockers { get; init; } = [];
        internal int? Cost { get; init; }
    }

    internal object[] ObserveLadderRoutes(GameLocation location, Farmer player, string session, int radius)
    {
        if (active is not null || ladderDefense?.Pending == true || !CanReadIsolation(location, player, session))
            return [];
        var start = player.TilePoint;
        radius = Math.Clamp(radius, 1, 16);
        // The old two candidates each allowed four searches. Share that
        // existing expansion ceiling across a small set of alternatives.
        var budget = new MineLadderRoutes.ExpansionBudget(8 * MineLadderRoutes.MaxCells);
        return MineWorld.Transitions(location)
            .Where(ladder => ladder.Kind == "ladder_down"
                && Math.Max(Math.Abs(ladder.Tile.X - start.X), Math.Abs(ladder.Tile.Y - start.Y)) > radius
                && MineLadderRoutes.Distance(start, ladder.Tile) <= MineLadderRoutes.MaxSteps + 1)
            .OrderBy(ladder => MineLadderRoutes.Distance(start, ladder.Tile)).Take(6)
            .TakeWhile(_ => budget.Remaining > 0)
            .Select(ladder => PlanLadderRouteCore(location, player, ladder, budget)).OfType<LadderRoute>()
            .OrderBy(route => route.Status == "clear" ? 0 : route.Status == "clearance" ? 1 : 2)
            .ThenBy(route => route.Cost ?? route.Path.Length).Take(2)
            .Select(LadderRouteEvidence).ToArray();
    }

    private object LadderRouteEvidence(LadderRoute route)
    {
        object Tile(Point point) => Navigation.Reference(route.Location.NameOrUniqueName, point);
        return new
        {
            visit_id = route.Visit, control_epoch = route.Epoch, start = Tile(route.Start),
            target_id = route.Ladder.Id, target = Tile(route.Ladder.Tile), destination_level = route.Ladder.Destination,
            status = route.Status, path = route.Path.Select(Tile).ToArray(), blocker_ids = route.Blockers,
            clearance = route.Clearance is not { } first ? null : new
            {
                kind = first.Kind, target_id = MineWorld.Id(first.Obstacle), target = Tile(first.Target),
                stand = Tile(first.Path.Length == 0 ? route.Start : first.Path[^1]), path = first.Path.Select(Tile).ToArray(),
            },
        };
    }

    private (Monster Actor, MineSurvivalSpacing.Threat Threat)[] LadderThreats(GameLocation location)
    {
        long elapsed = Environment.TickCount64 - survivalSampleAt;
        return location.characters.OfType<Monster>().Where(monster => monster.Health > 0)
            .Select(monster =>
            {
                var bounds = monster.GetBoundingBox();
                var previous = survivalActors.TryGetValue(monster, out var sample) ? sample.Body : bounds;
                return (monster, MineSurvivalSpacing.Predict(bounds, previous, elapsed, monster.isGlider.Value));
            }).ToArray();
    }

    private static bool BlocksLadderStep(Monster actor, MineSurvivalSpacing.Threat threat, Point tile, Rectangle from, Rectangle to)
        => MineLadderRoutes.Distance(ThreatTile(actor), tile) <= 2
            || !MineSurvivalSpacing.SafeStep(from, to, [threat]);

    private bool SafeLadderApproachStep(GameLocation location, Farmer player, Point tile)
        => location.projectiles.Count == 0 && EngagementTerrainKnown(location, tile) && RoutePassable(location, player, tile)
            && !LadderThreats(location).Any(row => BlocksLadderStep(row.Actor, row.Threat, tile,
                player.GetBoundingBox(), RouteBounds(player, tile)));

    private LadderRoute? PlanLadderRoute(GameLocation location, Farmer player, MineWorld.Transition ladder)
        => PlanLadderRouteCore(location, player, ladder, budget: null);

    private LadderRoute? PlanLadderRouteCore(GameLocation location, Farmer player, MineWorld.Transition ladder,
        MineLadderRoutes.ExpansionBudget? budget)
    {
        if (MineWorld.Visit(location) is not { } visit)
            return null;
        var start = player.TilePoint;
        var actors = LadderThreats(location);
        var walkable = new Dictionary<Point, bool>();
        bool Walkable(Point tile)
        {
            if (!walkable.TryGetValue(tile, out bool passable))
                walkable[tile] = passable = EngagementTerrainKnown(location, tile) && RoutePassable(location, player, tile);
            return passable;
        }
        Rectangle Pose(Point tile) => tile == start ? player.GetBoundingBox() : RouteBounds(player, tile);
        bool Safe(Point from, Point to) => !actors.Any(row => BlocksLadderStep(row.Actor, row.Threat, to, Pose(from), Pose(to)));
        LadderRoute? ThreatRoute(Point[] path, int firstObstacle = int.MaxValue)
        {
            var trace = path.Append(ladder.Tile).Prepend(start).ToArray();
            string[] OnStep(int i) => actors.Where(row => BlocksLadderStep(row.Actor, row.Threat, trace[i],
                    Pose(trace[Math.Max(0, i - 1)]), Pose(trace[i])))
                .Select(row => MineWorld.Id(row.Actor)).ToArray();
            var blockers = Enumerable.Range(0, trace.Length).Select(OnStep).ToArray();
            int first = Array.FindIndex(blockers, ids => ids.Length > 0);
            if (first < 0 || first > firstObstacle + 1L)
                return null;
            return new(location, visit, Epoch, ladder, start, "threat_blocked", path,
                blockers.SelectMany(ids => ids).Distinct().OrderBy(id => id, StringComparer.Ordinal).ToArray())
            {
                DefensePrefix = path.Take(Math.Max(0, first - 1)).ToArray(),
                LeadBlockers = blockers[first],
            };
        }
        bool safeLadder = Safe(ladder.Tile, ladder.Tile);
        if (safeLadder && Safe(start, start)
            && MineLadderRoutes.Find(start, ladder.Tile, tile => Walkable(tile) ? 1 : 0, Safe, budget: budget) is { } clear)
            return new(location, visit, Epoch, ladder, start, "clear", clear, []);

        if (actors.Length > 0)
        {
            // Use native terrain collision, allowing only monster occupancy to be
            // ignored for this diagnostic path. It is never usable for movement.
            int Terrain(Point tile)
            {
                if (Walkable(tile))
                    return 1;
                if (!EngagementTerrainKnown(location, tile))
                    return 0;
                var bounds = Pose(tile);
                return actors.Any(row => row.Threat.Body.Intersects(bounds))
                    && !location.characters.Any(actor => actor is not Monster && actor.GetBoundingBox().Intersects(bounds))
                    && location.isCollidingWithWarpOrDoor(bounds, player) is null
                    && !location.isCollidingPosition(bounds, Game1.viewport, true, 0, false, player, pathfinding: true,
                        skipCollisionEffects: true) ? 1 : 0;
            }
            if (MineLadderRoutes.Find(start, ladder.Tile, Terrain, (_, _) => true, budget: budget) is { } terrain
                && ThreatRoute(terrain) is { } blocked)
                return blocked;
        }

        var obstacles = new Dictionary<Point, LadderClearance?>();
        int Prospect(Point tile)
        {
            if (Walkable(tile))
                return 1;
            if (!obstacles.TryGetValue(tile, out var obstacle))
                obstacles[tile] = obstacle = LadderObstacle(location, player, tile);
            return obstacle?.Cost ?? 0;
        }
        var clearance = safeLadder && Safe(start, start) ? MineLadderRoutes.Find(start, ladder.Tile, Prospect, Safe, actionable: true, budget: budget) : null;
        clearance ??= MineLadderRoutes.Find(start, ladder.Tile, Prospect, (_, _) => true, budget: budget);
        if (clearance is null)
            return null;
        int first = Array.FindIndex(clearance, tile => obstacles.ContainsKey(tile));
        if (first < 0)
            return null;
        return ThreatRoute(clearance, first) ?? (first <= MineLadderRoutes.MaxPrefix && obstacles[clearance[first]] is { } action
            ? new LadderRoute(location, visit, Epoch, ladder, start, "clearance", clearance, [], action with { Path = clearance[..first] })
                { Cost = clearance.Sum(Prospect) } : null);
    }

    private static LadderClearance? LadderObstacle(GameLocation location, Farmer player, Point tile)
    {
        if (!EngagementTerrainKnown(location, tile)
            || !location.Objects.TryGetValue(tile.ToVector2(), out var obstacle) || !NativeIsolationObject(obstacle) || obstacle.isPassable())
            return null;
        var bounds = RouteBounds(player, tile);
        if (!location.isTilePassable(bounds, Game1.viewport) || location.isCollidingWithWarpOrDoor(bounds, player) is not null
            || location.terrainFeatures.ContainsKey(tile.ToVector2())
            || location.resourceClumps.Any(clump => clump.getBoundingBox().Intersects(bounds))
            || location.largeTerrainFeatures.Any(feature => feature.getBoundingBox().Intersects(bounds))
            || location.furniture.Any(item => item.GetBoundingBox().Intersects(bounds))
            || location.characters.Any(actor => actor.GetBoundingBox().Intersects(bounds)))
            return null;
        if (obstacle.IsBreakableStone() && obstacle.MinutesUntilReady > 0
            && MineWorld.FirstPickaxe(player) is { Tool: { } pickaxe } && pickaxe.GetType() == typeof(Pickaxe)
            && pickaxe.UpgradeLevel is >= 0 and <= 4)
        {
            long damage = pickaxe.UpgradeLevel + 1L + pickaxe.additionalPower.Value;
            if (damage > 0)
            {
                long hits = (obstacle.MinutesUntilReady + damage - 1) / damage;
                if (hits is >= 1 and <= 12)
                    return new(tile, "stone", obstacle, pickaxe, obstacle.MinutesUntilReady, 1 + (int)hits * 5, []);
            }
        }
        if (ReferenceEquals(obstacle, MineWorld.Weed(location, tile))
            && player.Items.OfType<MeleeWeapon>().FirstOrDefault(MineWorld.IsNativeScythe) is { } scythe)
        {
            int hits = Math.Clamp(obstacle.MinutesUntilReady, 1, 12);
            return new(tile, "weed", obstacle, scythe, obstacle.MinutesUntilReady, 1 + hits * 5, []);
        }
        return null;
    }

    private bool ApproachLadderRoute(Job job, MiningJob action, GameLocation location, Farmer player, JToken submitted,
        MineWorld.Transition? transition, Item? tool = null)
    {
        var route = action.LadderRoute;
        if (route is null && CanReadIsolation(location, player, job.Request.Session) && submitted is JObject evidence)
        {
            var ladder = transition ?? MineWorld.Transitions(location)
                .FirstOrDefault(candidate => candidate.Kind == "ladder_down" && candidate.Id == ReadId(evidence["target_id"]));
            if (ladder is { Kind: "ladder_down" } && PlanLadderRoute(location, player, ladder) is { } fresh
                && (transition is not null ? fresh.Status == "clear" : fresh.Status == "clearance")
                && JToken.DeepEquals(submitted, JObject.FromObject(LadderRouteEvidence(fresh))))
                route = action.LadderRoute = fresh;
        }
        if (route is null || !CanReadIsolation(location, player, job.Request.Session) || mineSurvival.Owner != job.Request.Owner
            || route.Visit != action.Visit || route.Epoch != Epoch || job.Request.Epoch != Epoch
            || !ReferenceEquals(route.Location, location) || !MineWorld.SameDownLadder(location, route.Ladder)
            || (route.Clearance is not { } first ? transition != route.Ladder || tool is not null
                : transition is not null || first.Target != job.Request.Target || action.TargetId != MineWorld.Id(first.Obstacle)
                    || !ReferenceEquals(first.Tool, tool) || LadderObstacle(location, player, first.Target) is not { } current
                    || !ReferenceEquals(current.Obstacle, first.Obstacle) || current.Durability != first.Durability))
        {
            Finish(job, job.Invoked ? "unknown" : "failed", "mine_ladder_route_unverified");
            return false;
        }

        return FollowCertifiedMineApproach(job, location, player, route.Start, route.Walk, "mine_ladder_route_unverified");
    }

    private bool FollowCertifiedMineApproach(Job job, GameLocation location, Farmer player, Point start, Point[] path,
        string reason)
    {
        var tile = player.TilePoint;
        int index = tile == start ? -1 : Array.IndexOf(path, tile);
        var next = index + 1 < path.Length ? path[index + 1] : job.Request.Target;
        // A path controller may still be centering the farmer in the already
        // entered waypoint. Safeguard the actual next movement, not its index.
        bool wrongWaypoint = false;
        if (job.Route?.pathToEndPoint is { Count: > 0 } pending)
        {
            wrongWaypoint = pending.Peek() != tile && pending.Peek() != next;
            next = pending.Peek();
        }
        var actors = LadderThreats(location);
        var body = player.GetBoundingBox();
        bool destination = next == job.Request.Target && index + 1 == path.Length;
        if (tile != start && index < 0 || wrongWaypoint
            || !destination && (!EngagementTerrainKnown(location, next) || !RoutePassable(location, player, next))
            || actors.Any(row => BlocksLadderStep(row.Actor, row.Threat, tile, body, body)
                || BlocksLadderStep(row.Actor, row.Threat, next, body, RouteBounds(player, next))))
        {
            Finish(job, job.Invoked ? "unknown" : "failed", reason);
            return false;
        }
        if (FollowRoute(job, player))
            return false;
        bool atStand = destination && MineLadderRoutes.Distance(tile, job.Request.Target) == 1;
        if (!atStand)
        {
            if (job.RouteAttempts++ == 0 && path.Length > 0 && tile == start)
                StartRoute(job, location, player, new Stack<Point>(path.AsEnumerable().Reverse()));
            else
            {
                Finish(job, job.Invoked ? "unknown" : "failed", reason);
                return false;
            }
        }
        if (job.Request.Command == "mine_node" && job.Mining is { } mine)
            mine.NodeApproachVerified = true;
        return atStand;
    }
}
