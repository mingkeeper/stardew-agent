using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Monsters;
using StardewValley.Tools;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    private sealed record EngagementNodeRoute(GameLocation Location, string Visit, int Epoch, long Expires,
        Point Start, Monster Monster, SObject Stone, Pickaxe Tool, int Durability, int HitDamage, int HitStamina, MineEngagementRoute.Plan Plan);

    private EngagementNodeRoute? offeredEngagement;

    internal object[] ObserveEngagementNodeRoutes(GameLocation location, Farmer player, string session)
    {
        if (active is not null)
            return [];
        offeredEngagement = CanReadIsolation(location, player, session) ? PlanEngagementNode(location, player) : null;
        return offeredEngagement is { } route ? [EngagementEvidence(route)] : [];
    }

    private object EngagementEvidence(EngagementNodeRoute route)
    {
        var plan = route.Plan;
        object Tile(Point point) => Navigation.Reference(route.Location.NameOrUniqueName, point);
        return new
        {
            visit_id = route.Visit, control_epoch = route.Epoch, start = Tile(route.Start),
            stand = Tile(plan.Path.Length == 0 ? route.Start : plan.Path[^1]),
            target = Tile(plan.Target), target_id = MineWorld.Id(route.Stone), path = plan.Path.Select(Tile).ToArray(),
            monster_id = MineWorld.Id(route.Monster), engagement_stand = Tile(plan.EngagementPath[^1]),
            engagement_path = plan.EngagementPath.Select(Tile).ToArray(),
            required_hits = plan.Hits, hit_stamina = route.HitStamina,
        };
    }

    private EngagementNodeRoute? PlanEngagementNode(GameLocation location, Farmer player)
    {
        if (MineWorld.Visit(location) is not { } visit || MineWorld.FirstPickaxe(player) is not { Tool: { } tool }
            || tool.GetType() != typeof(Pickaxe) || tool.UpgradeLevel is < 0 or > 4
            || !player.Items.Any(item => item is MeleeWeapon weapon && !weapon.isScythe()))
            return null;
        long damage = Math.Max(1L, tool.UpgradeLevel + 1L) + tool.additionalPower.Value;
        int stamina = tool.isEfficient.Value ? 0 : 2;
        if (damage is <= 0 or > int.MaxValue || player.Stamina < stamina)
            return null;

        var start = player.TilePoint;
        var body = player.GetBoundingBox();
        var actors = location.characters.OfType<Monster>().Where(monster => monster.Health > 0)
            .Select(monster => (Monster: monster, Threat: MineSurvivalSpacing.Predict(monster.GetBoundingBox(),
                survivalActors.TryGetValue(monster, out var previous) ? previous.Body : monster.GetBoundingBox(),
                Environment.TickCount64 - survivalSampleAt, monster.isGlider.Value))).ToArray();
        var threats = actors.Select(row => row.Threat).ToArray();
        var nearby = actors.Where(row => WithinEngagementRange(start, row.Monster.TilePoint)).ToArray();
        var bounds = new Dictionary<Point, Rectangle?>();
        Rectangle? Passable(Point tile)
        {
            if (!bounds.TryGetValue(tile, out var result))
                bounds[tile] = result = InBounds(location, tile) && RoutePassable(location, player, tile) ? RouteBounds(player, tile) : null;
            return result;
        }

        int steps = survivalPursuit.Remaining;
        if (steps <= 0 || nearby.Length == 0
            || actors.Any(row => MineSurvivalSpacing.Nearby(body, row.Threat, clearing: false) && row.Threat.Flying)
            || nearby.Any(row => MineSurvivalSpacing.LineOpen(body, row.Threat.Body, Passable)
                && (MineSurvivalSpacing.GapSquared(body, row.Threat.Sweep) <= 96 * 96
                    || row.Monster is ShadowShaman or SquidKid or Skeleton))
            || nearby.Any(row => survivalCombat.CanStrikeAt(row.Monster, start)
                && MineSurvivalSpacing.EngagementRoute(start, body, Directions, Passable,
                row.Threat.Body, threats, GroundBrute(row.Monster) ? steps : Math.Min(6, steps), survivalPursuit.Visited) is not null))
            return null;

        var stones = new Dictionary<Point, MineEngagementRoute.Stone>();
        foreach (var pair in location.Objects.Pairs)
        {
            var tile = pair.Key.ToPoint();
            var node = pair.Value;
            if (!WithinEngagementRange(start, tile) || !NativeIsolationObject(node) || !node.IsBreakableStone()
                || node.TileLocation != pair.Key || node.MinutesUntilReady <= 0 || node.isPassable())
                continue;
            var tileBounds = RouteBounds(player, tile);
            if (location.isCollidingWithWarpOrDoor(tileBounds, player) is not null
                || !location.isTilePassable(tileBounds, Game1.viewport) || location.terrainFeatures.ContainsKey(pair.Key)
                || location.resourceClumps.Any(clump => clump.getBoundingBox().Intersects(tileBounds))
                || location.largeTerrainFeatures.Any(feature => feature.getBoundingBox().Intersects(tileBounds))
                || location.characters.Any(actor => actor.GetBoundingBox().Intersects(tileBounds)))
                continue;
            long hits = (node.MinutesUntilReady + damage - 1) / damage;
            if (hits is >= 1 and <= 12)
                stones[tile] = new(tileBounds, (int)hits);
        }
        EngagementNodeRoute? best = null;
        foreach (var row in nearby.Where(row => IsolationEligible(row.Monster)))
        {
            var plan = MineEngagementRoute.Find(start, body, Directions, Passable, stones, row.Threat.Body, threats, steps);
            if (plan is not null && (best is null || plan.Cost < best.Plan.Cost)
                && MineWorld.Node(location, plan.Target) is { } stone)
                best = new(location, visit, Epoch, Environment.TickCount64 + 3000, start, row.Monster, stone, tool,
                    stone.MinutesUntilReady, (int)damage, stamina, plan);
        }
        return best;
    }

    private bool VerifyEngagementNodeRoute(Job job, MiningJob action, GameLocation location, Farmer player, JToken submitted)
    {
        var route = action.EngagementRoute ?? offeredEngagement;
        if (route is null || !CanReadIsolation(location, player, job.Request.Session)
            || mineSurvival.Owner != job.Request.Owner || route.Epoch != Epoch || job.Request.Epoch != Epoch
            || !ReferenceEquals(location, route.Location) || action.Visit != route.Visit
            || Environment.TickCount64 >= route.Expires || !ReferenceEquals(action.Node, route.Stone)
            || job.Request.Target != route.Plan.Target
            || action.EngagementRoute is null && !JToken.DeepEquals(submitted, JObject.FromObject(EngagementEvidence(route))))
            return false;
        int arrived = player.TilePoint == route.Start ? -1 : Array.IndexOf(route.Plan.Path, player.TilePoint);
        if (arrived < 0 && player.TilePoint != route.Start)
            return false;
        var remaining = route.Plan.Path.Skip(arrived + 1);
        var actual = job.Route?.pathToEndPoint?.SkipWhile(tile => tile == player.TilePoint);
        if (actual is not null && !actual.SequenceEqual(remaining))
            return false;
        if (PlanEngagementNode(location, player) is not { } fresh || !ReferenceEquals(fresh.Monster, route.Monster)
            || !ReferenceEquals(fresh.Stone, route.Stone) || !ReferenceEquals(fresh.Tool, route.Tool)
            || fresh.Durability != route.Durability || fresh.HitDamage != route.HitDamage
            || fresh.Plan.Hits != route.Plan.Hits || fresh.HitStamina != route.HitStamina
            || !fresh.Plan.Path.SequenceEqual(remaining)
            || !fresh.Plan.EngagementPath.SequenceEqual(route.Plan.EngagementPath.Skip(arrived + 1)))
            return false;
        action.EngagementRoute = route;
        return true;
    }
}
