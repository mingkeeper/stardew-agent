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
        var candidates = rewards.Where(target => Far(target.Tile) && InRange(target.Tile))
            .OrderBy(target => MineLadderRoutes.Distance(start, target.Tile)).Take(2)
            .Select(target => RewardRouteTarget(mine, target))
            .Concat(nodes.Where(row => Far(row.Key.ToPoint()) && ValuableMineNodes.Contains(row.Value.ItemId))
                .OrderBy(row => MineLadderRoutes.Distance(start, row.Key.ToPoint())).Take(2)
                .Select(row => new MineRouteTarget(MineWorld.Id(row.Value), row.Key.ToPoint(), "node", row.Value, null)));
        Func<MineRouteTarget, MineTargetRoute?>? planner = null;
        MineTargetRoute? Plan(MineRouteTarget target) => (planner ??= MineTargetPlanner(location, player, visit))(target);
        var routes = candidates.Select(Plan).OfType<MineTargetRoute>().ToList();
        if (!rewards.Any(target => !Far(target.Tile)) && !nodes.Any(row => !Far(row.Key.ToPoint()))
            && !MineWorld.Transitions(location).Any(target => target.Kind == "ladder_down"))
        {
            // Only offer an ordinary exploratory stone when local targets and a known ladder are absent.
            var stone = nodes.Where(row => Far(row.Key.ToPoint()) && ExploratoryMineStones.Contains(row.Value.ItemId))
                .OrderBy(row => MineLadderRoutes.Distance(start, row.Key.ToPoint())).Take(2)
                .Select(row => new MineRouteTarget(MineWorld.Id(row.Value), row.Key.ToPoint(), "node", row.Value, null))
                .Select(Plan).OfType<MineTargetRoute>().FirstOrDefault();
            if (stone is not null)
                routes.Add(stone);
        }
        return routes.Select(MineTargetEvidence).ToArray();
    }

    // Reuse the far-ladder bounds, native obstacle pricing and threat margin.
    // Cache cell probes across the small candidate set from this game update.
    private Func<MineRouteTarget, MineTargetRoute?> MineTargetPlanner(GameLocation location, Farmer player, string visit)
    {
        if (HasUnplacedMineActor(location))
            return _ => null;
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
        int Cost(Point tile)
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

        return target =>
        {
            if (MineLadderRoutes.Distance(start, target.Tile) > MineLadderRoutes.MaxSteps + 1
                || !EngagementTerrainKnown(location, target.Tile) || !Safe(start, start) || !Safe(target.Tile, target.Tile)
                || MineLadderRoutes.Find(start, target.Tile, Cost, Safe) is not { } path)
                return null;
            int index = Array.FindIndex(path, tile => terrain[tile].Obstacle is not null);
            if (index > MineLadderRoutes.MaxPrefix)
            {
                // The cheaper route is not actionable if its first obstacle is too far.
                if (MineLadderRoutes.Find(start, target.Tile, tile => Cost(tile) == 1 ? 1 : 0, Safe) is not { } detour)
                    return null;
                path = detour;
                index = -1;
            }
            var first = index < 0 ? null : terrain[path[index]].Obstacle! with { Path = path[..index] };
            return new(location, visit, Epoch, target, start, path, path.Sum(Cost), first);
        };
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
                || MineTargetPlanner(location, player, action.Visit)(root) is not { } fresh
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
