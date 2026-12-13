using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Monsters;
using StardewValley.Objects;
using StardewValley.Tools;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    private sealed record IsolationRoute(Point Start, Point[] Path, string[] Monsters)
    {
        internal (Monster Actor, Vector2 Position)? Shell { get; init; }
    }
    private readonly Dictionary<Monster, (Vector2 Position, long Since, long Last)> isolationSamples
        = new(ReferenceEqualityComparer.Instance);
    private int isolationEpoch = -1;

    private static bool NativeIsolationObject(SObject item)
        => item.GetType() == typeof(SObject) || item.GetType() == typeof(ColoredObject);

    private static bool OrdinaryGroundCollision(Monster monster)
        => !monster.isGlider.Value && !monster.isCharging && monster.controller is null
            && !monster.willDestroyObjectsUnderfoot && monster.xVelocity == 0 && monster.yVelocity == 0
            && monster.blockedInterval < 3500 && monster.speed + monster.addedSpeed is >= 0 and <= 12
            && monster.shouldCollideWithBuildingLayer(Game1.currentLocation);

    private static bool QuietSlime(Monster monster) => monster.GetType() == typeof(GreenSlime)
        && monster is GreenSlime { Name: "Sludge", stackedSlimes.Value: 0, readyToJump: -1 }
        && OrdinaryGroundCollision(monster);

    // Exact vanilla type inherits Monster's collision-respecting movement and contact damage.
    // Neither display name nor a stationary sample can prove that a type respects the barrier.
    private static bool GroundBrute(Monster monster)
        => monster.GetType() == typeof(ShadowBrute) && OrdinaryGroundCollision(monster);

    private static bool IsolationEligible(Monster monster) => QuietSlime(monster) || GroundBrute(monster);

    private static bool QuietShelledCrab(Monster monster)
        // Vanilla RockCrab returns before movement AI only in the intact waiter branch.
        => MineShellPickaxe.IsShelledLavaCrab(monster) && monster is RockCrab { waiter: true, shellHealth.Value: > 4 }
            && !monster.IsInvisible && !monster.isGlider.Value && !monster.isCharging
            && monster.controller is null && !monster.isMoving() && monster.xVelocity == 0 && monster.yVelocity == 0;

    private static Point ThreatTile(Monster monster)
        // The native TilePoint is derived from the sprite bounds. A missing
        // crab sprite must not hide the actor from diagnostics or route fences.
        => MineShellPickaxe.NativeLavaCrab(monster) is { Sprite: null }
            ? ((monster.Position + new Vector2(32)) / 64).ToPoint() : monster.TilePoint;

    private bool StationarySample(Monster monster, long now)
        => isolationSamples.TryGetValue(monster, out var sample) && sample.Position == monster.Position
            && now - sample.Since >= 500 && now - sample.Last <= 250;

    private bool VerifiedShelledCrab(Monster monster, long now)
        => QuietShelledCrab(monster) && StationarySample(monster, now)
            && monster.GetBoundingBox() is { Width: > 0 and <= 64, Height: > 0 and <= 64 } box
            && new Point(box.Center.X / 64, box.Center.Y / 64) == monster.TilePoint;

    private void SampleIsolationMonsters(IEnumerable<Monster> monsters, long now)
    {
        if (isolationEpoch != Epoch)
        {
            isolationSamples.Clear();
            isolationEpoch = Epoch;
        }
        foreach (var monster in isolationSamples.Keys.Where(monster => !survivalActors.ContainsKey(monster)).ToArray())
            isolationSamples.Remove(monster);
        foreach (var monster in monsters)
        {
            if (!IsolationEligible(monster) && !QuietShelledCrab(monster))
                isolationSamples.Remove(monster);
            else
            {
                var position = monster.Position;
                long since = isolationSamples.TryGetValue(monster, out var old) && old.Position == position
                    && now - old.Last <= 250 ? old.Since : now;
                isolationSamples[monster] = (position, since, now);
            }
        }
    }

    private bool CanReadIsolation(GameLocation location, Farmer player, string session)
        => !Context.IsMultiplayer && location is MineShaft && MineWorld.Floor(location) is > 0
            && ReferenceEquals(location, survivalLocation) && ReferenceEquals(player.currentLocation, location)
            && mineSurvival.Active && mineSurvival.State == "watching" && mineSurvival.Session == session
            && mineSurvival.Farmer == player.UniqueMultiplayerID && player.health > mineSurvival.MinHealth
            && !mineSurvival.Expired(Environment.TickCount64) && isolationEpoch == Epoch
            && !SpecialWorld.Transitioning && !Game1.eventUp && Game1.activeClickableMenu is null && player.controller is null
            && location.projectiles.Count == 0
            && !player.isRidingHorse() && player.GetBoundingBox() is { Width: > 0 and <= 64, Height: > 0 and <= 64 }
            && location.Map.GetLayer("Back") is { } back
            && location.Map.GetLayer("Buildings") is { } buildings
            && back.LayerSize == location.Map.Layers[0].LayerSize && buildings.LayerSize == back.LayerSize;

    private static Point[]? FindIsolationPath(GameLocation location, Farmer player, Point target)
        => FindRoute(location, player, target, adjacent: true, blockedByThreat: tile =>
            Math.Abs(tile.X - player.TilePoint.X) + Math.Abs(tile.Y - player.TilePoint.Y) > 8)?.ToArray();

    internal object[] ObserveIsolatedNodeRoutes(GameLocation location, Farmer player, string session)
    {
        if (!CanReadIsolation(location, player, session) || active is not null || isolationSamples.Count == 0
            || MineWorld.Visit(location) is not { } visit || MineWorld.FirstPickaxe(player)?.Tool.GetType() != typeof(Pickaxe))
            return [];
        var start = player.TilePoint;
        return location.Objects.Pairs.Where(row => Math.Abs(row.Key.X - start.X) + Math.Abs(row.Key.Y - start.Y) <= 8
                && row.Value.IsBreakableStone() && NativeIsolationObject(row.Value))
            .OrderBy(row => Vector2.DistanceSquared(row.Key, start.ToVector2())).Take(24)
            .Select(row => (Tile: row.Key.ToPoint(), Node: row.Value))
            .Select(row =>
            {
                var path = FindIsolationPath(location, player, row.Tile);
                if (path is not { Length: <= 8 } || ProveIsolation(location, player, row.Tile, path) is not { Length: > 0 } monsters)
                    return null;
                return IsolationEvidence(location, visit, MineWorld.Id(row.Node), row.Tile, new(start, path, monsters));
            }).OfType<object>().ToArray();
    }

    private object IsolationEvidence(GameLocation location, string visit, string targetId, Point tile, IsolationRoute proof)
    {
        object Tile(Point point) => Navigation.Reference(location.NameOrUniqueName, point);
        return new
        {
            target_id = targetId,
            target = Tile(tile),
            start = Tile(proof.Start),
            stand = Tile(proof.Path.Length == 0 ? proof.Start : proof.Path[^1]),
            path = proof.Path.Select(Tile).ToArray(),
            monster_ids = proof.Monsters,
            visit_id = visit,
            control_epoch = Epoch,
        };
    }

    private bool VerifyIsolatedNodeRoute(Job job, MiningJob action, GameLocation location, Farmer player, JToken submitted)
    {
        if (!CanReadIsolation(location, player, job.Request.Session) || job.Request.Epoch != Epoch
            || mineSurvival.Owner != job.Request.Owner)
            return false;
        var target = job.Request.Target;
        var start = player.TilePoint;
        if (action.IsolatedRoute is null)
        {
            if (FindIsolationPath(location, player, target) is not { Length: <= 8 } path
                || ProveIsolation(location, player, target, path) is not { Length: > 0 } monsters)
                return false;
            var proof = new IsolationRoute(start, path, monsters);
            if (!JToken.DeepEquals(submitted, JObject.FromObject(IsolationEvidence(location, action.Visit, action.TargetId, target, proof))))
                return false;
            var shell = location.characters.OfType<Monster>()
                .FirstOrDefault(monster => QuietShelledCrab(monster) && monsters.Contains(MineWorld.Id(monster)));
            if (shell is not null)
                proof = proof with { Shell = (shell, shell.Position) };
            action.IsolatedRoute = proof;
            return true;
        }

        var accepted = action.IsolatedRoute;
        int arrived = start == accepted.Start ? -1 : Array.IndexOf(accepted.Path, start);
        if (arrived < 0 && start != accepted.Start)
            return false;
        var remaining = accepted.Path.Skip(arrived + 1).ToArray();
        var actual = job.Route?.pathToEndPoint?.SkipWhile(tile => tile == start).ToArray()
            ?? FindIsolationPath(location, player, target);
        return actual is not null && actual.SequenceEqual(remaining)
            && remaining.All(tile => RoutePassable(location, player, tile))
            && ProveIsolation(location, player, target, remaining, accepted) is { } fresh
            && fresh.SequenceEqual(accepted.Monsters);
    }

    private string[]? ProveIsolation(GameLocation location, Farmer player, Point target, Point[] path, IsolationRoute? accepted = null)
    {
        var now = Environment.TickCount64;
        var start = player.TilePoint;
        var ids = new List<string>();
        bool crabProof = false;
        if (accepted?.Shell is { } shell
            && (!location.characters.Contains(shell.Actor) || shell.Actor.Position != shell.Position || !VerifiedShelledCrab(shell.Actor, now)))
            return null;
        foreach (var monster in location.characters.OfType<Monster>().Where(monster => monster.Health > 0))
        {
            var id = MineWorld.Id(monster);
            var threatTile = ThreatTile(monster);
            if (accepted?.Monsters.Contains(id) != true && !WithinEngagementRange(start, threatTile)
                && !WithinEngagementRange(target, threatTile)
                && !path.Any(tile => WithinEngagementRange(tile, threatTile)))
                continue;
            var origin = accepted?.Start ?? start;
            bool sheltered = QuietShelledCrab(monster);
            if (sheltered)
            {
                if (ids.Count > 0 || !VerifiedShelledCrab(monster, now)
                    || path.Any(tile => !EngagementTerrainKnown(location, tile) || !RoutePassable(location, player, tile))
                    || !MineIsolation.MovesAway(monster.TilePoint, origin, start, target, path))
                    return null;
                crabProof = true;
            }
            else if (crabProof || !IsolatedGroundMonster(location, player, monster, origin, target, path, now))
                return null;
            ids.Add(id);
        }
        return ids.OrderBy(id => id, StringComparer.Ordinal).ToArray();
    }

    private bool IsolatedGroundMonster(GameLocation location, Farmer player, Monster monster, Point origin, Point target, Point[] path, long now)
    {
        var box = monster.GetBoundingBox();
        var cell = new Point(box.Center.X / 64, box.Center.Y / 64);
        return cell == monster.TilePoint && box.Width is > 0 and <= 64 && box.Height is > 0 and <= 64
            && IsolationEligible(monster) && StationarySample(monster, now)
            && MineIsolation.Separated(cell, origin, player.TilePoint, target, path,
                tile => InBounds(location, tile), tile => FullMineBarrier(location, monster, tile));
    }

    private static bool FullMineBarrier(GameLocation location, Monster monster, Point tile)
    {
        var back = location.Map.GetLayer("Back").Tiles[tile.X, tile.Y];
        var wall = location.Map.GetLayer("Buildings").Tiles[tile.X, tile.Y];
        bool solid = back is not null && (back.Properties.ContainsKey("NPCBarrier")
            || back.Properties.ContainsKey("Passable") || back.TileIndexProperties.ContainsKey("Passable"))
            || wall is not null && !wall.Properties.ContainsKey("Passable") && !wall.TileIndexProperties.ContainsKey("Passable")
                && !wall.Properties.ContainsKey("NPCPassable") && !wall.TileIndexProperties.ContainsKey("NPCPassable")
                && !wall.TileIndexProperties.ContainsKey("Shadow") && !wall.Properties.ContainsKey("Action")
                && !wall.TileIndexProperties.ContainsKey("Action");
        var cell = new Rectangle(tile.X * 64, tile.Y * 64, 64, 64);
        if (!solid && location.Objects.TryGetValue(tile.ToVector2(), out var obstacle))
            solid = NativeIsolationObject(obstacle)
                && (obstacle.IsBreakableStone() || ReferenceEquals(MineWorld.Weed(location, tile), obstacle)) && !obstacle.isPassable()
                && obstacle.TileLocation == tile.ToVector2() && obstacle.boundingBox.Value.Contains(cell) && monster.collideWith(obstacle);
        // A full tile classification is required before the native point probe;
        // partial objects and movable actors can never certify a boundary.
        var point = new Rectangle(cell.Center.X, cell.Center.Y, 1, 1);
        return solid
            && location.isCollidingPosition(point, Game1.viewport, false, monster.DamageToFarmer, false, monster,
                pathfinding: true, skipCollisionEffects: true)
            && (monster.GetType() != typeof(ShadowBrute)
                || location.isCollidingPosition(point, Game1.viewport, false, monster.DamageToFarmer, false, monster,
                    pathfinding: false, skipCollisionEffects: true));
    }
}
