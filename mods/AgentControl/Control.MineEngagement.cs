using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Monsters;
using StardewValley.Tools;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    private sealed record EngagementStone(SObject Node, int Durability);
    private sealed record EngagementNodeRoute(GameLocation Location, string Visit, int Epoch, long Expires,
        Point Start, Monster Monster, EngagementStone[] Stones, Pickaxe Tool, int HitDamage, int HitStamina, MineEngagementRoute.Plan Plan)
    {
        internal Point[] GuardedApproach { get; init; } = [];
        internal Rectangle MonsterBounds { get; init; }
        internal Vector2 MonsterPosition { get; init; }
        internal Point MonsterTile { get; init; }
        internal bool UsesRangeDetour => Plan.Path.Any(tile => !WithinEngagementRange(tile, MonsterTile));
    }

    private EngagementNodeRoute? offeredEngagement;
    private object? engagementProbe;

    private static bool EngagementTerrainKnown(GameLocation location, Point tile)
        => InBounds(location, tile) && location.Map.GetLayer("Back")?.Tiles[tile.X, tile.Y] is not null
            && (!location.Objects.TryGetValue(tile.ToVector2(), out var obstacle)
                || obstacle.TileLocation == tile.ToVector2()
                    && obstacle.boundingBox.Value.Location == new Point(tile.X * 64, tile.Y * 64));

    // A grounded shaman can be approached through a barrier, but its
    // ranged attack must never qualify it for unattended isolation.
    private static bool BarrierActor(Monster target)
        => IsolationEligible(target) || (target.GetType() == typeof(ShadowShaman) || target.GetType() == typeof(MetalHead))
            && OrdinaryGroundCollision(target);

    private static bool EngagementGround(Monster target)
        => BarrierActor(target) || MineShellPickaxe.IsExposedLavaCrab(target) && OrdinaryGroundCollision(target);

    // A direct move or strike still wins. If neither is available, the
    // controller and planner must agree on when a single step can replace
    // waiting for a stationary actor. Never treat it as isolated.
    private bool CanStageAgainst(GameLocation location, Monster target, MineSurvivalSpacing.Threat threat,
        Rectangle body, Func<Point, Rectangle?> passable, long now)
        => !target.isCharging && !target.IsInvisible && location.projectiles is { Count: 0 }
            && survivalActors.TryGetValue(target, out var sampled) && sampled.Flying == threat.Flying && sampled.Body == threat.Body
            && now - survivalSampleAt is >= 0 and <= 120 && survivalSampleAt - sampled.StillSince >= 250
            && threat.Projected == threat.Body && MineSurvivalSpacing.GapSquared(body, threat.Sweep) > 128 * 128
            && (!threat.Flying || !MineSurvivalSpacing.LineOpen(body, threat.Body, passable));

    private static int EngagementLookahead(Point start, Monster target, int remaining, bool ladder = false)
        => ladder || WithinEngagementRange(start, target.TilePoint) && EngagementGround(target)
            ? remaining : Math.Min(6, remaining);

    internal object[] ObserveEngagementNodeRoutes(GameLocation location, Farmer player, string session)
    {
        engagementProbe = null;
        if (active is not null)
            return [];
        if (!CanReadIsolation(location, player, session))
        {
            offeredEngagement = null;
            if (mineSurvival.Active && mineSurvival.State == "watching" && mineSurvival.Session == session)
                engagementProbe = new { reason = "context_unverified", control_epoch = Epoch, projectiles = location.projectiles.Count };
            return [];
        }
        offeredEngagement = PlanEngagementNodeCore(location, player, observe: true);
        return offeredEngagement is { } route ? [EngagementEvidence(route)] : [];
    }

    private JObject EngagementEvidence(EngagementNodeRoute route)
    {
        var plan = route.Plan;
        object Tile(Point point) => Navigation.Reference(route.Location.NameOrUniqueName, point);
        var evidence = JObject.FromObject(new
        {
            visit_id = route.Visit, control_epoch = route.Epoch, start = Tile(route.Start),
            stand = Tile(plan.Path.Length == 0 ? route.Start : plan.Path[^1]),
            target = Tile(plan.Target), target_id = MineWorld.Id(route.Stones[0].Node), path = plan.Path.Select(Tile).ToArray(),
            monster_id = MineWorld.Id(route.Monster), engagement_stand = Tile(plan.EngagementPath[^1]),
            engagement_path = plan.EngagementPath.Select(Tile).ToArray(),
            required_hits = plan.Hits, hit_stamina = route.HitStamina,
            blockers = plan.Blockers.Select((blocker, i) => new
            {
                target_id = MineWorld.Id(route.Stones[i].Node), target = Tile(blocker.Target),
                required_hits = blocker.Hits, hit_stamina = route.HitStamina,
            }).ToArray(),
        });
        if (route.GuardedApproach.Length != 0)
            evidence["guarded_approach"] = JArray.FromObject(route.GuardedApproach.Select(Tile).ToArray());
        return evidence;
    }

    private EngagementNodeRoute? PlanEngagementNode(GameLocation location, Farmer player)
        => PlanEngagementNodeCore(location, player, observe: false);

    private EngagementNodeRoute? PlanEngagementNodeCore(GameLocation location, Farmer player, bool observe, Monster? retained = null)
    {
        void Record(string reason, Monster? monster = null, int? freeSteps = null, int? stones = null, object[]? opening = null)
        {
            if (!observe)
                return;
            static object Box(Rectangle bounds) => new { x = bounds.X, y = bounds.Y, width = bounds.Width, height = bounds.Height };
            engagementProbe = new
            {
                reason, control_epoch = Epoch, visit_id = MineWorld.Visit(location),
                opening = opening?.FirstOrDefault(), alternatives = opening?.Skip(1).ToArray(),
                farmer_bounds = Box(player.GetBoundingBox()), free_steps = freeSteps, clearable_stones = stones,
                target = monster is null ? null : new
                {
                    id = MineWorld.Id(monster), bounds = Box(monster.GetBoundingBox()),
                    ground_eligible = EngagementGround(monster), charging = monster.isCharging, flying = monster.isGlider.Value,
                    ready_to_jump = monster is GreenSlime slime ? (int?)slime.readyToJump : null,
                    lookahead = EngagementLookahead(player.TilePoint, monster, survivalPursuit.Remaining),
                    shell_health = MineShellPickaxe.NativeLavaCrab(monster)?.shellHealth.Value,
                    shell_waiter = MineShellPickaxe.NativeLavaCrab(monster)?.waiter,
                    shell_state = MineShellPickaxe.NativeLavaCrab(monster) is null ? null
                        : VerifiedShelledCrab(monster, Environment.TickCount64) ? "stationary_guarded"
                        : MineShellPickaxe.IsShelledLavaCrab(monster) ? "guarded"
                        : MineShellPickaxe.IsExposedLavaCrab(monster) ? "exposed" : "unverified",
                },
            };
        }
        if (MineWorld.Visit(location) is not { } visit || MineWorld.FirstPickaxe(player) is not { Tool: { } tool }
            || tool.GetType() != typeof(Pickaxe) || tool.UpgradeLevel is < 0 or > 4
            || !player.Items.Any(item => item is MeleeWeapon weapon && !weapon.isScythe()))
        {
            Record("equipment_unavailable");
            return null;
        }
        long damage = Math.Max(1L, tool.UpgradeLevel + 1L) + tool.additionalPower.Value;
        int stamina = tool.isEfficient.Value ? 0 : 2;
        if (damage is <= 0 or > int.MaxValue || player.Stamina < stamina)
        {
            Record("pickaxe_cost_unavailable");
            return null;
        }

        var start = player.TilePoint;
        var body = player.GetBoundingBox();
        var actors = location.characters.OfType<Monster>().Where(monster => monster.Health > 0)
            .Select(monster => (Monster: monster, Threat: MineSurvivalSpacing.Predict(monster.GetBoundingBox(),
                survivalActors.TryGetValue(monster, out var previous) ? previous.Body : monster.GetBoundingBox(),
                Environment.TickCount64 - survivalSampleAt, monster.isGlider.Value))).ToArray();
        var threats = actors.Select(row => row.Threat).ToArray();
        var nearby = actors.Where(row => ReferenceEquals(row.Monster, retained)
                || WithinEngagementRange(start, ThreatTile(row.Monster)))
            .OrderBy(row => MineSurvivalSpacing.GapSquared(body, row.Threat.Sweep)).ToArray();
        var bounds = new Dictionary<Point, Rectangle?>();
        Rectangle? Passable(Point tile)
        {
            if (!bounds.TryGetValue(tile, out var result))
                bounds[tile] = result = EngagementTerrainKnown(location, tile) && RoutePassable(location, player, tile) ? RouteBounds(player, tile) : null;
            return result;
        }

        int steps = survivalPursuit.Remaining;
        if (steps <= 0 || nearby.Length == 0)
        {
            Record(steps <= 0 ? "step_budget" : "no_nearby_monster", nearby.FirstOrDefault().Monster);
            return null;
        }
        var staged = nearby.Where(row => row.Threat.Flying || row.Monster is ShadowShaman or SquidKid or Skeleton
            && MineSurvivalSpacing.LineOpen(body, row.Threat.Body, Passable)).ToArray();
        long now = Environment.TickCount64;
        var priority = actors.FirstOrDefault(row => row.Threat.Flying
            && (WithinEngagementRange(start, ThreatTile(row.Monster)) || MineSurvivalSpacing.Nearby(body, row.Threat, clearing: false))
            && !CanStageAgainst(location, row.Monster, row.Threat, body, Passable, now));
        if (priority.Monster is null)
            priority = nearby.FirstOrDefault(row => MineSurvivalSpacing.LineOpen(body, row.Threat.Body, Passable)
                && (MineSurvivalSpacing.GapSquared(body, row.Threat.Sweep) <= 96 * 96
                    || row.Monster is ShadowShaman or SquidKid or Skeleton
                        && !CanStageAgainst(location, row.Monster, row.Threat, body, Passable, now)));
        if (priority.Monster is not null)
        {
            Record("threat_has_priority", priority.Monster);
            return null;
        }
        if (staged.Length > 0)
        {
            var opening = observe ? MineOpening(location, player, staged.Select(row => row.Monster), threats, Passable, steps) : null;
            Record("no_clearance_route", staged[0].Monster, opening: opening);
            return null;
        }
        bool ordinarySword = OrdinaryMineSword(player.Items.OfType<MeleeWeapon>().FirstOrDefault(item => !item.isScythe()));
        foreach (var row in nearby)
        {
            if (survivalCombat.CanStrikeAt(row.Monster, start)
                && MineSurvivalSpacing.EngagementRoute(start, body, Directions, Passable, row.Threat.Body, threats,
                    EngagementLookahead(start, row.Monster, steps), survivalPursuit.Visited, EngagementGround(row.Monster), ordinarySword) is { } direct)
            {
                Record("free_route", row.Monster, freeSteps: direct.Count);
                return null;
            }
        }
        bool CanShell(Monster monster) => survivalShellAuthorized && !survivalUnreachedShells.Contains(monster)
            && survivalShellPickaxe.CanApproach(location, player, monster);
        foreach (var row in nearby.Where(row => CanShell(row.Monster)))
            if (MineShellPickaxe.Adjacent(player, row.Monster)
                || MineSurvivalSpacing.ShellApproach(start, body, Directions, Passable, row.Monster.TilePoint, threats,
                    steps, survivalPursuit.Visited) is not null)
            {
                Record("shell_approach_ready", row.Monster);
                return null;
            }
        var eligible = nearby.Where(row => EngagementGround(row.Monster) || CanShell(row.Monster)).ToArray();
        if (eligible.Length == 0)
        {
            var first = nearby[0].Monster;
            // A slime can repeatedly start jumps on the other side of a
            // wall. We don't claim it stays there or grant a long route.
            var opening = observe && first is GreenSlime && !first.isCharging && !first.IsInvisible
                && !nearby.Any(row => row.Threat.Flying)
                && !MineSurvivalSpacing.LineOpen(body, nearby[0].Threat.Body, Passable)
                ? MineOpening(location, player, [first], threats, Passable, steps) : null;
            Record(nearby.Length == 1 && VerifiedShelledCrab(first, Environment.TickCount64)
                ? "stationary_shell" : "ground_state_unverified", first, opening: opening);
            return null;
        }

        var stones = new Dictionary<Point, MineEngagementRoute.Stone>();
        foreach (var pair in location.Objects.Pairs)
        {
            var tile = pair.Key.ToPoint();
            var node = pair.Value;
            if (!EngagementTerrainKnown(location, tile) || Math.Abs(start.X - tile.X) + Math.Abs(start.Y - tile.Y) > steps
                || !NativeIsolationObject(node) || !node.IsBreakableStone() || node.MinutesUntilReady <= 0 || node.isPassable())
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
        int hitLimit = stamina == 0 ? 24 : (int)Math.Min(24, player.Stamina / stamina);
        EngagementNodeRoute? best = null;
        foreach (var row in eligible)
        {
            var monster = row.Monster;
            Point monsterTile = ThreatTile(monster);
            var otherTiles = actors.Where(other => !ReferenceEquals(other.Monster, monster))
                .Select(other => ThreatTile(other.Monster)).ToArray();
            int Distance(Point tile) => MineLadderRoutes.Distance(tile, monsterTile);
            bool AllowedStep(Point tile) => tile != monsterTile && otherTiles.All(other => !WithinEngagementRange(tile, other));
            bool AllowedPrefix(Point tile, Point? stone) => Distance(tile) > 2 || Distance(tile) == 2
                && stone is Point blocker && GuardedEngagementStand(location, player, monster, row.Threat, tile, blocker, body, threats);
            var plan = MineEngagementRoute.Find(start, body, Directions, Passable, stones, row.Threat.Body, threats,
                steps, hitLimit, CanShell(monster) ? monsterTile : null, AllowedStep, AllowedPrefix);
            if (plan is null || best is not null && best.Plan.Cost <= plan.Cost)
                continue;
            var ordered = plan.Blockers.Select(blocker => MineWorld.Node(location, blocker.Target)).OfType<SObject>()
                .Select(node => new EngagementStone(node, node.MinutesUntilReady)).ToArray();
            if (ordered.Length == plan.Blockers.Length)
                best = new(location, visit, Epoch, Environment.TickCount64 + 3000, start, row.Monster, ordered,
                    tool, (int)damage, stamina, plan)
                {
                    GuardedApproach = plan.Path.Prepend(start).Where(tile => Distance(tile) == 2).ToArray(),
                    MonsterBounds = row.Threat.Body,
                    MonsterPosition = monster.Position,
                    MonsterTile = monsterTile,
                };
        }
        bool stationaryShell = best is null && nearby.Length == 1
            && VerifiedShelledCrab(nearby[0].Monster, Environment.TickCount64);
        Record(best is not null ? "clearance_route" : stationaryShell ? "stationary_shell"
            : stones.Count == 0 ? "no_verified_stone" : "no_clearance_route",
            best?.Monster ?? eligible[0].Monster, stones: stones.Count,
            opening: observe && best is null && !stationaryShell && !nearby.Any(row => row.Threat.Flying)
                ? MineOpening(location, player, eligible.Select(row => row.Monster), threats, Passable, steps)
                : null);
        return best;
    }

    // A full single-actor strike route cannot cover a crowd or a mixed
    // weed/rock corridor. Search to a stand but expose only the next cell.
    private static object[]? MineOpening(GameLocation location, Farmer player, IEnumerable<Monster> actors,
        MineSurvivalSpacing.Threat[] threats, Func<Point, Rectangle?> passable, int steps)
    {
        var start = player.TilePoint;
        var body = player.GetBoundingBox();
        var targets = actors.GroupBy(ThreatTile).ToDictionary(group => group.Key, group => group.First());
        var obstructions = new Dictionary<Point, LadderClearance?>();
        int Cost(Point tile)
        {
            if (MineLadderRoutes.Distance(start, tile) > steps || !InBounds(location, tile) || targets.ContainsKey(tile))
                return 0;
            if (passable(tile) is not null)
                return 1;
            if (!obstructions.TryGetValue(tile, out var obstacle))
                obstructions[tile] = obstacle = LadderObstacle(location, player, tile);
            return obstacle?.Cost ?? 0;
        }
        bool Safe(Point from, Point to)
        {
            if (!InBounds(location, to))
                return false;
            var next = RouteBounds(player, to);
            if (from == start && Cost(to) == 1)
            {
                foreach (var threat in threats)
                {
                    int nextGap = MineSurvivalSpacing.GapSquared(next, threat.Sweep);
                    if (nextGap >= 64 * 64)
                        continue;
                    // A sheltered pocket may need several steps to restore
                    // spacing. Each one must improve the gap behind cover.
                    if (threat.Flying || threat.Projected != threat.Body
                        || nextGap <= MineSurvivalSpacing.GapSquared(body, threat.Sweep)
                        || MineSurvivalSpacing.LineOpen(body, threat.Body, passable)
                        || MineSurvivalSpacing.LineOpen(next, threat.Body, passable))
                        return false;
                }
            }
            return MineSurvivalSpacing.SafeStep(from == start ? body : RouteBounds(player, from), next, threats);
        }
        if (!MineSurvivalSpacing.SafeStep(body, body, threats))
            return null;
        // A tool swing holds the current position. Walking uses the
        // swept body and destination checks above.
        bool canSwing = threats.All(t => MineSurvivalSpacing.GapSquared(body, t.Sweep) >= 48 * 48);
        // Keep the cheapest route per first edge. A downstream obstacle
        // may rule out the cheapest edge when it comes into immediate range.
        var options = new List<(int Cost, object Step)>();
        foreach (var direction in Directions)
        {
            var next = start + direction;
            int cost = Cost(next);
            var obstacle = obstructions.GetValueOrDefault(next);
            if (cost == 0 || (obstacle is not null && !canSwing) || !Safe(start, next))
                continue;
            var candidate = MineLadderRoutes.FindTargets(next, targets.Keys, Cost,
                (from, to) => to != start && Safe(from, to)).FirstOrDefault();
            if (candidate.Path is null || candidate.Path.Length >= steps)
                continue;
            options.Add((cost + candidate.Cost, new
            {
                start = Navigation.Reference(location.NameOrUniqueName, start),
                monster_id = MineWorld.Id(targets[candidate.Target]),
                monster_tile = Navigation.Reference(location.NameOrUniqueName, candidate.Target),
                kind = obstacle?.Kind ?? "walk",
                target = Navigation.Reference(location.NameOrUniqueName, next),
                target_id = obstacle is null ? null : MineWorld.Id(obstacle.Obstacle),
            }));
        }
        return options.OrderBy(option => option.Cost).Select(option => option.Step).ToArray();
    }

    private bool GuardedEngagementStand(GameLocation location, Farmer player, Monster monster,
        MineSurvivalSpacing.Threat threat, Point stand, Point stone, Rectangle body, MineSurvivalSpacing.Threat[] threats)
    {
        var tile = ThreatTile(monster);
        var standBounds = stand == player.TilePoint ? body : RouteBounds(player, stand);
        if (stand + tile != stone + stone || MineLadderRoutes.Distance(stand, stone) != 1
            || !BarrierActor(monster) || monster.IsInvisible || threat.Flying || threat.Projected != threat.Body
            || !survivalActors.TryGetValue(monster, out var sampled) || sampled.Body != threat.Body || sampled.Projected != sampled.Body
            || Environment.TickCount64 - survivalSampleAt > 120
            || !isolationSamples.TryGetValue(monster, out var stable) || stable.Position != monster.Position
            || stable.Last <= stable.Since
            || new Point(threat.Body.Center.X / 64, threat.Body.Center.Y / 64) != tile
            || !new Rectangle(tile.X * 64, tile.Y * 64, 64, 64).Contains(threat.Body)
            || !MineSurvivalSpacing.SafeStep(standBounds, standBounds, threats)
            || !FullMineBarrier(location, monster, stone))
            return false;

        // Exclude contact around either end of the stone. Repeated live checks
        // fence longer detours before the next original movement or strike.
        var nearby = new HashSet<Point> { tile };
        var frontier = new Queue<(Point Tile, int Steps)>();
        frontier.Enqueue((tile, 0));
        while (frontier.TryDequeue(out var current))
        {
            if (Math.Abs(current.Tile.X - stand.X) <= 1 && Math.Abs(current.Tile.Y - stand.Y) <= 1)
                return false;
            if (current.Steps == 2)
                continue;
            foreach (Point direction in Directions)
            {
                Point next = current.Tile + direction;
                if (!InBounds(location, next))
                    return false;
                if (nearby.Add(next) && !FullMineBarrier(location, monster, next))
                    frontier.Enqueue((next, current.Steps + 1));
            }
        }
        return true;
    }

    private bool VerifyEngagementNodeRoute(Job job, MiningJob action, GameLocation location, Farmer player, JToken submitted)
    {
        var route = action.EngagementRoute ?? offeredEngagement;
        if (route is null || !CanReadIsolation(location, player, job.Request.Session)
            || mineSurvival.Owner != job.Request.Owner || route.Epoch != Epoch || job.Request.Epoch != Epoch
            || !ReferenceEquals(location, route.Location) || action.Visit != route.Visit || MineWorld.Visit(location) != route.Visit
            || Environment.TickCount64 >= route.Expires || !ReferenceEquals(action.Node, route.Stones[0].Node)
            || job.Request.Target != route.Plan.Target
            || action.EngagementRoute is null && !JToken.DeepEquals(submitted, EngagementEvidence(route)))
            return false;
        int arrived = player.TilePoint == route.Start ? -1 : Array.IndexOf(route.Plan.Path, player.TilePoint);
        if (arrived < 0 && player.TilePoint != route.Start)
            return false;
        var remaining = route.Plan.Path.Skip(arrived + 1);
        var actual = job.Route?.pathToEndPoint?.SkipWhile(tile => tile == player.TilePoint);
        if (actual is not null && !actual.SequenceEqual(remaining))
            return false;
        bool outside = !WithinEngagementRange(player.TilePoint, route.MonsterTile);
        // The exception belongs only to a started route and never an offer.
        // Keep its original deadline and require the native controller's suffix.
        if ((outside || route.UsesRangeDetour) && (route.Monster.Position != route.MonsterPosition
                || route.Monster.GetBoundingBox() != route.MonsterBounds || ThreatTile(route.Monster) != route.MonsterTile)
            || outside && (action.EngagementRoute is null || arrived < 0 || actual is null || !remaining.Any()))
            return false;
        var fresh = outside
            ? PlanEngagementNodeCore(location, player, observe: false, retained: route.Monster)
            : PlanEngagementNode(location, player);
        if (fresh is null || !ReferenceEquals(fresh.Monster, route.Monster)
            || !ReferenceEquals(fresh.Tool, route.Tool) || fresh.HitDamage != route.HitDamage
            || fresh.HitStamina != route.HitStamina || !fresh.Plan.Blockers.SequenceEqual(route.Plan.Blockers)
            || !fresh.Stones.Zip(route.Stones).All(pair => ReferenceEquals(pair.First.Node, pair.Second.Node)
                && pair.First.Durability == pair.Second.Durability)
            || !fresh.Plan.Path.SequenceEqual(remaining)
            || !fresh.GuardedApproach.SequenceEqual(remaining.Prepend(player.TilePoint).Where(route.GuardedApproach.Contains))
            || route.GuardedApproach.Length != 0 && fresh.MonsterBounds != route.MonsterBounds
            // We authorize one strike, not the walk after breaking the stone.
            // The verified approach is fixed. A fresh suffix may cost less.
            || fresh.Plan.EngagementPath.Length > route.Plan.EngagementPath.Length - (arrived + 1))
            return false;
        action.EngagementRoute = route;
        return true;
    }
}
