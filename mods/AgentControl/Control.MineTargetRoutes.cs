using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Monsters;
using StardewValley.Tools;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    // Match the host's ordinary ore, coal, geode and gem node list.
    private static readonly HashSet<string> ValuableMineNodes = new(StringComparer.Ordinal)
    {
        "2", "4", "6", "8", "10", "12", "14", "44", "46", "75", "76", "77", "95",
        "290", "751", "764", "765", "849", "BasicCoalNode0", "BasicCoalNode1",
    };
    private static readonly HashSet<string> ExploratoryMineStones = new(StringComparer.Ordinal)
    {
        "32", "34", "36", "38", "40", "42", "48", "50", "52", "54", "56", "58", "668", "670", "760", "762",
    };

    private sealed record MineRouteTarget(string Id, Point Tile, string Kind, SObject? Node, MineRewards.Target? Reward)
    {
        internal int? Durability { get; set; } = Node?.MinutesUntilReady;
        internal string? ItemId { get; } = Node?.QualifiedItemId;
        internal (xTile.Tiles.Tile Lower, xTile.Tiles.Tile Upper)? CoalTiles { get; init; }
    }

    private sealed record MineTargetRoute(GameLocation Location, string Visit, int Epoch, MineRouteTarget Target,
        Point Start, Point[] Path, int Cost, LadderClearance? Clearance)
    {
        internal Item? Tool { get; set; }
        internal Point[] Walk => Clearance?.Path ?? Path;
    }

    internal object[] ObserveMineTargetRoutes(GameLocation location, Farmer player, string session, int radius)
    {
        if (active is not null || ladderDefense?.Pending == true || location is not MineShaft mine
            || !CanReadIsolation(location, player, session) || MineWorld.Visit(location) is not { } visit)
            return [];

        var start = player.TilePoint;
        radius = Math.Clamp(radius, 1, 16);
        bool Far(Point tile) => Math.Max(Math.Abs(tile.X - start.X), Math.Abs(tile.Y - start.Y)) > radius;
        bool InRange(Point tile) => MineLadderRoutes.Distance(start, tile) <= MineLadderRoutes.MaxSteps + 1;
        var rewards = MineRewards.Targets(mine, visit).Where(target => target.State(mine, player) == "available").ToArray();
        var nodes = mine.Objects.Pairs.Where(row => row.Value.IsBreakableStone() && NativeIsolationObject(row.Value)
            && row.Value.MinutesUntilReady > 0 && InRange(row.Key.ToPoint())).ToArray();
        MineRouteTarget Node(KeyValuePair<Vector2, SObject> row)
            => new(MineWorld.Id(row.Value), row.Key.ToPoint(), "node", row.Value, null);
        var farRewards = rewards.Where(target => Far(target.Tile) && InRange(target.Tile))
            .Select(target => RewardRouteTarget(mine, target)).ToArray();
        var ore = nodes.Where(row => Far(row.Key.ToPoint()) && ValuableMineNodes.Contains(row.Value.ItemId)).Select(Node).ToArray();
        var exploration = nodes.Where(row => Far(row.Key.ToPoint()) && ExploratoryMineStones.Contains(row.Value.ItemId)).Select(Node).ToArray();
        if (exploration.Length != 0 && MineWorld.Transitions(location).Any(target => target.Kind == "ladder_down"))
            exploration = [];
        var local = exploration.Length == 0 ? [] : rewards.Where(target => !Far(target.Tile))
            .Select(target => RewardRouteTarget(mine, target)).Concat(nodes.Where(row => !Far(row.Key.ToPoint())).Select(Node)).ToArray();
        if (farRewards.Length == 0 && ore.Length == 0 && exploration.Length == 0)
            return [];

        var routes = new List<MineTargetRoute>();
        MineTargetRoute? ordinary = null;
        bool reachableLocal = false;
        int rewardsLeft = Math.Min(2, farRewards.Length), oreLeft = Math.Min(2, ore.Length);
        foreach (var route in PlanMineTargets(location, player, visit, farRewards.Concat(ore).Concat(exploration).Concat(local)))
        {
            if (!Far(route.Target.Tile))
                reachableLocal = true;
            else if (route.Target.Reward is not null && rewardsLeft > 0)
            {
                routes.Add(route);
                rewardsLeft--;
            }
            else if (route.Target.Node is { } node)
            {
                if (ValuableMineNodes.Contains(node.ItemId) && oreLeft > 0)
                {
                    routes.Add(route);
                    oreLeft--;
                }
                else if (ExploratoryMineStones.Contains(node.ItemId))
                    ordinary ??= route;
            }
            if (rewardsLeft == 0 && oreLeft == 0
                && (exploration.Length == 0 || reachableLocal || ordinary is not null && local.Length == 0))
                break;
        }
        if (!reachableLocal && ordinary is not null)
            routes.Add(ordinary);
        return routes.Select(MineTargetEvidence).ToArray();
    }

    private static int MineRouteCost(GameLocation location, Farmer player, Point tile,
        Dictionary<Point, (int Cost, LadderClearance? Obstacle)> terrain)
    {
        if (!terrain.TryGetValue(tile, out var entry))
        {
            if (EngagementTerrainKnown(location, tile) && location.overlayObjects?.ContainsKey(tile.ToVector2()) != true)
            {
                if (RoutePassable(location, player, tile))
                    entry = (1, null);
                else if (LadderObstacle(location, player, tile) is { } first)
                    entry = (first.Cost, first);
            }
            terrain[tile] = entry;
        }
        return entry.Cost;
    }

    // This read-only hint is never accepted as a route by a tool. It can
    // only nominate an adjacent tile for the normal movement or tool checks.
    private object[] MineGoalSteps(GameLocation location, Farmer player)
    {
        if (location is not MineShaft mine || MineWorld.Visit(location) is not { } visit || HasUnplacedMineActor(location))
            return [];
        var goals = MineWorld.Transitions(location).Where(t => t.Kind == "ladder_down")
            .Select(t => (t.Tile, t.Id, t.Kind)).ToList();
        bool seekingLadder = goals.Count == 0;
        goals.AddRange(MineRewards.Targets(mine, visit).Where(t => t.State(mine, player) == "available")
            .Select(t => (t.Tile, t.Id, t.Kind)));
        var reserved = goals.Select(t => t.Tile).ToHashSet();
        if (seekingLadder)
        {
            // A visible rock can still lie on the far side of a long bend.
            // It is also a potential obstacle on the way to a different goal.
            goals.AddRange(mine.Objects.Pairs.Where(row => row.Value.MinutesUntilReady > 0
                    && row.Value.IsBreakableStone() && NativeIsolationObject(row.Value)
                    && (ExploratoryMineStones.Contains(row.Value.ItemId) || ValuableMineNodes.Contains(row.Value.ItemId)))
                .Select(row => (row.Key.ToPoint(), MineWorld.Id(row.Value), "node")));
            goals.AddRange(mine.characters.OfType<Monster>().Where(m => m.Health > 0 && InBounds(location, m.TilePoint))
                .Select(m => (m.TilePoint, MineWorld.Id(m), "monster")));
        }
        var byTile = goals.ToLookup(goal => goal.Tile);
        var terrain = new Dictionary<Point, (int Cost, LadderClearance? Obstacle)>();
        int Cost(Point tile) => reserved.Contains(tile) ? 0 : MineRouteCost(location, player, tile, terrain);
        object Tile(Point cell) => Navigation.Reference(location.NameOrUniqueName, cell);
        // Preserve a separate choice per goal kind and direction so a dense
        // cluster of rocks cannot hide a reward or the only way to an actor.
        return MineLadderRoutes.FirstSteps(player.TilePoint, byTile.Select(group => group.Key), Cost)
            .SelectMany(route => byTile[route.Target].Select(goal => (route, goal)))
            .DistinctBy(pair => (pair.goal.Kind, pair.route.Next))
            .Select(pair => new
            {
                start = Tile(player.TilePoint), goal_id = pair.goal.Id, goal = Tile(pair.route.Target),
                next = Tile(pair.route.Next), cost = pair.route.Cost,
                obstacle_id = terrain[pair.route.Next].Obstacle is { } block ? MineWorld.Id(block.Obstacle) : null,
            }).ToArray();
    }

    // One bounded search proves paths for the whole candidate set, in native
    // cost order. The single-target write preflight uses the same search.
    private IEnumerable<MineTargetRoute> PlanMineTargets(GameLocation location, Farmer player, string visit,
        IEnumerable<MineRouteTarget> targets)
    {
        if (HasUnplacedMineActor(location))
            yield break;
        var start = player.TilePoint;
        var body = player.GetBoundingBox();
        var actors = LadderThreats(location);
        var terrain = new Dictionary<Point, (int Cost, LadderClearance? Obstacle)>();
        var poses = new Dictionary<Point, Rectangle> { [start] = body };
        Rectangle Pose(Point tile)
        {
            if (!poses.TryGetValue(tile, out var pose))
                poses[tile] = pose = RouteBounds(player, tile);
            return pose;
        }
        bool Safe(Point from, Point to) => !actors.Any(row => BlocksLadderStep(row.Actor, row.Threat, to, Pose(from), Pose(to)));
        int Cost(Point tile) => MineRouteCost(location, player, tile, terrain);

        if (!Safe(start, start))
            yield break;
        var byTile = targets.Where(target => MineLadderRoutes.Distance(start, target.Tile) <= MineLadderRoutes.MaxSteps + 1
                && EngagementTerrainKnown(location, target.Tile))
            .ToLookup(target => target.Tile);
        foreach (var match in MineLadderRoutes.FindTargets(start, byTile.Select(group => group.Key), Cost, Safe))
        {
            if (!Safe(match.Target, match.Target))
                continue;
            var path = match.Path;
            int index = Array.FindIndex(path, tile => terrain[tile].Obstacle is not null);
            var first = index < 0 ? null : terrain[path[index]].Obstacle! with { Path = path[..index] };
            foreach (var target in byTile[match.Target])
                yield return new(location, visit, Epoch, target, start, path, match.Cost, first);
        }
    }

    private static bool HasUnplacedMineActor(GameLocation location)
        => location.characters.OfType<Monster>().Any(monster => monster.Health > 0 && monster.Sprite is null);

    private static object MineTargetEvidence(MineTargetRoute route)
    {
        object Tile(Point point) => Navigation.Reference(route.Location.NameOrUniqueName, point);
        object Stand(Point[] path) => Tile(path.Length == 0 ? route.Start : path[^1]);
        var target = route.Target;
        return new
        {
            visit_id = route.Visit, control_epoch = route.Epoch, start = Tile(route.Start),
            target_id = target.Id, target = Tile(target.Tile), target_kind = target.Kind,
            item_id = target.ItemId, remaining_durability = target.Durability,
            stand = Stand(route.Path), status = route.Clearance is null ? "clear" : "clearance",
            path = route.Path.Select(Tile).ToArray(), cost = route.Cost,
            clearance = route.Clearance is not { } first ? null : new
            {
                kind = first.Kind, target_id = MineWorld.Id(first.Obstacle), target = Tile(first.Target),
                stand = Stand(first.Path), path = first.Path.Select(Tile).ToArray(),
                item_id = first.Obstacle.QualifiedItemId, remaining_durability = first.Durability,
            },
        };
    }

    private static MineRouteTarget? ReadMineRouteTarget(MineShaft mine, Farmer player, string visit, Point tile, string id, string? kind)
    {
        if (kind == "node" && MineWorld.Node(mine, tile) is { } stone && NativeIsolationObject(stone)
            && MineWorld.Id(stone) == id && stone.MinutesUntilReady > 0)
            return new(id, tile, kind, stone, null);
        if (kind is "chest" or "coal_bag" && MineRewards.Find(mine, visit, id, tile) is { } reward
            && reward.Kind == kind && reward.State(mine, player) == "available")
            return RewardRouteTarget(mine, reward);
        return null;
    }

    private static MineRouteTarget RewardRouteTarget(MineShaft mine, MineRewards.Target reward)
    {
        var tile = reward.Tile;
        return new(reward.Id, tile, reward.Kind, null, reward)
        {
            CoalTiles = reward.Chest is null
                ? (mine.Map.GetLayer("Buildings").Tiles[tile.X, tile.Y], mine.Map.GetLayer("Front").Tiles[tile.X, tile.Y - 1])
                : null,
        };
    }

    private bool ApproachTargetRoute(Job job, MiningJob action, GameLocation location, Farmer player, JToken submitted,
        Item? tool, int hitLimit = 1)
    {
        bool Reject()
        {
            Finish(job, job.Invoked ? "unknown" : "failed", "mine_target_route_unverified");
            return false;
        }
        if (location is not MineShaft mine || !CanReadIsolation(location, player, job.Request.Session) || HasUnplacedMineActor(location)
            || mineSurvival.Owner != job.Request.Owner || job.Request.Epoch != Epoch || MineWorld.Visit(location) != action.Visit)
            return Reject();
        var route = action.TargetRoute;
        if (route is null)
        {
            if (submitted is not JObject evidence || evidence["target"] is not JObject target
                || ReadId(target["map_id"]) != location.NameOrUniqueName
                || !ReadInt(target["x"], out int x) || !ReadInt(target["y"], out int y)
                || !InBounds(location, new Point(x, y)) || ReadId(evidence["target_id"]) is not { } id
                || ReadMineRouteTarget(mine, player, action.Visit, new(x, y), id, ReadId(evidence["target_kind"])) is not { } root
                || PlanMineTargets(location, player, action.Visit, [root]).FirstOrDefault() is not { } fresh
                || !JToken.DeepEquals(evidence, JObject.FromObject(MineTargetEvidence(fresh))))
                return Reject();
            route = action.TargetRoute = fresh;
            route.Tool = tool;
        }
        var original = route.Target;
        if (!ReferenceEquals(route.Location, location) || route.Visit != action.Visit || route.Epoch != Epoch
            || !ReferenceEquals(route.Tool, tool)
            || ReadMineRouteTarget(mine, player, route.Visit, original.Tile, original.Id, original.Kind) is not { } current
            || original.Reward != current.Reward || original.CoalTiles != current.CoalTiles
            || !ReferenceEquals(original.Node, current.Node) || original.ItemId != current.ItemId || original.Durability != current.Durability)
            return Reject();
        Point aimed = job.Request.Target;
        if (route.Clearance is { } first)
        {
            if (aimed != first.Target || MineWorld.Id(first.Obstacle) != action.TargetId || !ReferenceEquals(first.Tool, tool)
                || job.Request.Command != (first.Kind == "stone" ? "mine_node" : "mine_scythe") || hitLimit != 1
                || LadderObstacle(location, player, aimed) is not { } obstacle
                || !ReferenceEquals(first.Obstacle, obstacle.Obstacle) || first.Durability != obstacle.Durability)
                return Reject();
        }
        else if (aimed != original.Tile || action.TargetId != original.Id
            || job.Request.Command != (original.Node is not null ? "mine_node" : "mine_reward")
            || original.Node is not null && (tool is not Pickaxe || tool.GetType() != typeof(Pickaxe)))
            return Reject();
        return FollowCertifiedMineApproach(job, location, player, route.Start, route.Walk, "mine_target_route_unverified");
    }
}
