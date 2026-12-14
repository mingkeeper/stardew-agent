using Microsoft.Xna.Framework;

namespace AgentControl;

/// <summary>Conservative, read-only geometry for local mine defense.</summary>
internal static class MineSurvivalSpacing
{
    internal readonly record struct Threat(Rectangle Body, Rectangle Projected, Rectangle Sweep, bool Flying)
    {
        internal long StillSince { get; init; }
    }

    internal static Threat Predict(Rectangle body, Rectangle previous, long elapsedMs, bool flying)
    {
        Rectangle projected = body;
        if (elapsedMs is > 0 and <= 120)
        {
            int limit = flying ? 48 : 32;
            var delta = body.Center - previous.Center;
            projected.Offset((int)Math.Clamp(delta.X * 80L / elapsedMs, -limit, limit),
                (int)Math.Clamp(delta.Y * 80L / elapsedMs, -limit, limit));
        }
        var sweep = Rectangle.Union(body, projected);
        sweep.Inflate(4, 4);
        return new Threat(body, projected, sweep, flying);
    }

    internal static int GapSquared(Rectangle a, Rectangle b)
    {
        int x = Math.Max(0, Math.Max(a.Left - b.Right, b.Left - a.Right));
        int y = Math.Max(0, Math.Max(a.Top - b.Bottom, b.Top - a.Bottom));
        return x * x + y * y;
    }

    internal static bool Nearby(Rectangle player, Threat threat, bool clearing)
    {
        int range = (threat.Flying ? 320 : 256) + (clearing ? 64 : 0);
        return GapSquared(player, threat.Sweep) <= range * range;
    }

    internal static int ContactUrgency(Rectangle player, Threat threat, bool lineOpen, int jumpCountdown)
    {
        if (!lineOpen && !threat.Flying)
            return 2;
        int gap = GapSquared(player, threat.Sweep);
        // The final native windup frame can lead to contact before the next
        // planned step. An earlier windup or a wall is not imminent contact.
        if (gap <= 24 * 24 || jumpCountdown is >= 0 and <= 200 && gap <= 64 * 64)
            return 0;
        return gap <= 64 * 64 ? 1 : 2;
    }

    internal static bool MovingAway(Rectangle player, Threat threat)
    {
        int projected = GapSquared(player, threat.Projected);
        int current = GapSquared(player, threat.Body);
        return projected > 64 * 64 && Math.Sqrt(projected) - Math.Sqrt(current) >= 16;
    }

    internal static bool SafeStep(Rectangle from, Rectangle to, IReadOnlyList<Threat> threats)
    {
        var movement = Rectangle.Union(from, to);
        foreach (var threat in threats)
        {
            if (to.Intersects(threat.Sweep))
                return false;
            if (!from.Intersects(threat.Sweep))
            {
                if (movement.Intersects(threat.Sweep))
                    return false;
            }
            else
            {
                // An already-overlapping farmer can move out, but never through that actor.
                var offset = to.Center - from.Center;
                var away = from.Center - threat.Body.Center;
                if (offset.X * away.X + offset.Y * away.Y < 0)
                    return false;
            }
        }
        return true;
    }

    internal static Point? BestStep(Rectangle from, IEnumerable<(Point Tile, Rectangle Bounds)> steps, IReadOnlyList<Threat> threats)
    {
        if (threats.Count == 0)
            return null;
        Point? best = null;
        int clearance = threats.Min(threat => GapSquared(from, threat.Sweep));
        foreach (var (tile, bounds) in steps)
        {
            int candidate = threats.Min(threat => GapSquared(bounds, threat.Sweep));
            if (candidate <= clearance || !SafeStep(from, bounds, threats))
                continue;
            best = tile;
            clearance = candidate;
        }
        return best;
    }

    internal static bool SafeClearanceStep(Rectangle from, Rectangle to, IReadOnlyList<Threat> threats)
        => SafeStep(from, to, threats) && threats.All(threat =>
        {
            if (!Nearby(to, threat, clearing: true))
                return true;
            if (!Nearby(from, threat, clearing: true))
                return false;
            int gap = GapSquared(to, threat.Sweep);
            // Allow small turns around an obstruction, but keep well outside contact range.
            return gap >= 96 * 96 && Math.Sqrt(gap) + 32 >= Math.Sqrt(GapSquared(from, threat.Sweep));
        });

    internal static Stack<Point>? ClearanceRoute(Point origin, Rectangle body, IReadOnlyList<Point> directions,
        Func<Point, Rectangle?> passableBounds, IReadOnlyList<Threat> threats)
    {
        var parents = new Dictionary<Point, Point> { [origin] = origin };
        var frontier = new Queue<(Point Tile, Rectangle Bounds, int Steps)>();
        frontier.Enqueue((origin, body, 0));
        while (frontier.TryDequeue(out var current))
        {
            if (current.Steps > 0 && !threats.Any(threat => Nearby(current.Bounds, threat, clearing: true)))
            {
                var path = new Stack<Point>();
                for (var tile = current.Tile; tile != origin; tile = parents[tile])
                    path.Push(tile);
                return path;
            }
            if (current.Steps == 8)
                continue;
            foreach (var direction in directions)
            {
                var next = current.Tile + direction;
                if (parents.ContainsKey(next) || passableBounds(next) is not { } bounds
                    || !SafeClearanceStep(current.Bounds, bounds, threats))
                    continue;
                parents.Add(next, current.Tile);
                frontier.Enqueue((next, bounds, current.Steps + 1));
            }
        }
        return null;
    }

    internal static int? StrikeFacing(Rectangle player, Rectangle target)
    {
        if (GapSquared(player, target) > 48 * 48)
            return null;
        var delta = target.Center - player.Center;
        // Rectangle proximity only permits an attempt, including diagonal approaches.
        // Vanilla animation frames decide the actual arc, contact and damage.
        bool horizontal = Math.Abs(delta.X) > Math.Abs(delta.Y);
        return horizontal ? delta.X > 0 ? 1 : 3 : delta.Y > 0 ? 2 : 0;
    }

    internal static int? CurrentStrikeFacing(Rectangle player, Rectangle target, Func<Point, Rectangle?> passable,
        bool ordinarySword)
    {
        var facing = StrikeFacing(player, target);
        if (facing is null && ordinarySword)
        {
            var delta = new Point(target.Center.X / 64 - player.Center.X / 64, target.Center.Y / 64 - player.Center.Y / 64);
            // One deterministic damage frame of the ordinary sword for each facing.
            // The native area helper also draws randomness for tile effects.
            var (direction, area) = (delta.X, delta.Y) switch
            {
                (0, -1) => (0, new Rectangle(player.Center.X - 44, player.Top - 132, 64, 112)), // frame 2
                (1, 0) => (1, new Rectangle(player.Right + 12, player.Center.Y - 68, 64, 64)), // frame 2
                (0, 1) => (2, new Rectangle(player.Center.X - 44, player.Bottom - 8, 64, 96)),  // frame 3
                (-1, 0) => (3, new Rectangle(player.Left - 80, player.Center.Y - 68, 64, 64)),  // frame 2
                _ => (-1, Rectangle.Empty),
            };
            if (direction >= 0 && area.Intersects(target))
                facing = direction;
        }
        return facing is not null && LineOpen(player, target, passable) ? facing : null;
    }

    internal static bool LineOpen(Rectangle source, Rectangle target, Func<Point, Rectangle?> passable)
    {
        var delta = target.Center - source.Center;
        int steps = Math.Max(1, (Math.Max(Math.Abs(delta.X), Math.Abs(delta.Y)) + 15) / 16);
        Point Cell(Point position) => new(position.X / 64, position.Y / 64);
        var last = Cell(source.Center);
        var end = Cell(target.Center);
        for (int step = 1; step <= steps; step++)
        {
            var cell = Cell(source.Center + new Point(delta.X * step / steps, delta.Y * step / steps));
            if (cell == last)
                continue;
            if (cell.X != last.X && cell.Y != last.Y
                && passable(new Point(cell.X, last.Y)) is null && passable(new Point(last.X, cell.Y)) is null)
                return false;
            if (cell != end && passable(cell) is null)
                return false;
            last = cell;
        }
        return true;
    }

    // Null means the terrain route is unknown or outside this short engagement.
    // An empty result means a route exists with the same two-tile margin as the host.
    internal static int[]? LadderBlockers(Point start, Point ladder, IReadOnlyList<Point> directions,
        Func<Point, bool> passable, IReadOnlyList<Point> monsters, int stepLimit)
    {
        static bool Near(Point a, Point b) => Math.Abs(a.X - b.X) + Math.Abs(a.Y - b.Y) <= 2;
        Stack<Point>? Route(Func<Point, bool> allowed)
        {
            var parent = new Dictionary<Point, Point> { [start] = start };
            var frontier = new Queue<(Point Tile, int Distance)>();
            frontier.Enqueue((start, 0));
            while (frontier.TryDequeue(out var next))
            {
                if (directions.Contains(ladder - next.Tile) && allowed(next.Tile))
                {
                    var route = new Stack<Point>();
                    for (var tile = next.Tile; tile != start; tile = parent[tile])
                        route.Push(tile);
                    route.Push(start);
                    return route;
                }
                if (next.Distance >= stepLimit)
                    continue;
                foreach (var direction in directions)
                {
                    var tile = next.Tile + direction;
                    if (tile == ladder || parent.ContainsKey(tile) || !passable(tile) || !allowed(tile))
                        continue;
                    parent.Add(tile, next.Tile);
                    frontier.Enqueue((tile, next.Distance + 1));
                }
            }
            return null;
        }

        if (Route(_ => true) is not { } terrain)
            return null;
        if (Route(tile => monsters.All(monster => !Near(tile, monster))) is not null)
            return [];
        return Enumerable.Range(0, monsters.Count).Where(i => terrain.Any(tile => Near(tile, monsters[i]))).ToArray();
    }

    internal static bool CanStrike(Rectangle from, Rectangle target, Func<Point, Rectangle?> passable, bool ordinarySword = false)
        => CurrentStrikeFacing(from, target, passable, ordinarySword) is not null;

    internal static Point? LateralStand(Point origin, Rectangle body, IReadOnlyList<Point> directions,
        Func<Point, Rectangle?> passable, Rectangle target, IReadOnlyList<Threat> threats, IReadOnlySet<Point> visited,
        Func<Rectangle, bool>? canStrikeFrom)
    {
        var toward = target.Center - body.Center;
        foreach (var direction in directions.OrderBy(step => Math.Abs(step.X * toward.X + step.Y * toward.Y)))
        {
            var tile = origin + direction;
            if (direction.X * toward.X + direction.Y * toward.Y < 0 || visited.Contains(tile)
                || passable(tile) is not { } bounds || !SafeStep(body, bounds, threats)
                || !(canStrikeFrom?.Invoke(bounds) ?? CanStrike(bounds, target, passable)))
                continue;
            return tile;
        }
        return null;
    }

    internal static bool SafeEngagementStep(Rectangle from, Rectangle to, Rectangle target,
        IReadOnlyList<Threat> threats, Func<Point, Rectangle?> passable, bool allowCloseStep, bool ordinarySword = false)
    {
        if (!SafeStep(from, to, threats))
            return false;
        bool closeTarget = false;
        foreach (var threat in threats)
        {
            if (GapSquared(from, threat.Sweep) > 24 * 24)
                continue;
            var stationary = threat.Body;
            stationary.Inflate(4, 4);
            if (!allowCloseStep || closeTarget || threat.Body != target || threat.Flying || threat.Sweep != stationary
                || from.Intersects(threat.Sweep) || GapSquared(to, threat.Sweep) < GapSquared(from, threat.Sweep))
                return false;
            closeTarget = true;
        }
        // Close range permits the final safe lateral step only, never travel
        // into contact or towards an approaching or flying threat.
        return !closeTarget || CanStrike(to, target, passable, ordinarySword);
    }

    internal static Stack<Point>? EngagementRoute(Point origin, Rectangle body, IReadOnlyList<Point> directions,
        Func<Point, Rectangle?> passable, Rectangle target, IReadOnlyList<Threat> threats, int maxSteps, IReadOnlySet<Point>? visited,
        bool allowCloseStep, bool ordinarySword)
        => FindStand(origin, body, directions, passable, maxSteps, visited, (_, bounds) => CanStrike(bounds, target, passable, ordinarySword),
            (from, to) => SafeEngagementStep(from, to, target, threats, passable, allowCloseStep, ordinarySword));

    internal static Stack<Point>? ShellApproach(Point origin, Rectangle body, IReadOnlyList<Point> directions,
        Func<Point, Rectangle?> passable, Point shell, IReadOnlyList<Threat> threats, int maxSteps, IReadOnlySet<Point>? visited)
        => FindStand(origin, body, directions, tile => tile == shell ? null : passable(tile), maxSteps, visited,
            (tile, bounds) => tile != origin && directions.Contains(shell - tile) && SafeStep(bounds, bounds, threats),
            (from, to) => SafeStep(from, to, threats));

    private static Stack<Point>? FindStand(Point origin, Rectangle body, IReadOnlyList<Point> directions,
        Func<Point, Rectangle?> passable, int maxSteps, IReadOnlySet<Point>? visited,
        Func<Point, Rectangle, bool> isStand, Func<Rectangle, Rectangle, bool> safeStep)
    {
        var parents = new Dictionary<Point, Point> { [origin] = origin };
        var frontier = new Queue<(Point Tile, Rectangle Bounds, int Steps)>();
        frontier.Enqueue((origin, body, 0));
        while (frontier.TryDequeue(out var current))
        {
            if (isStand(current.Tile, current.Bounds))
            {
                var path = new Stack<Point>();
                for (var tile = current.Tile; tile != origin; tile = parents[tile])
                    path.Push(tile);
                return path;
            }
            if (current.Steps >= maxSteps)
                continue;
            // Replan after each step. A moving actor can cross our trail,
            // so prefer a fresh first step on ties without fencing old cells.
            // The search's own parents still exclude cycles.
            IEnumerable<Point> choices = current.Steps == 0 && visited is { Count: > 0 }
                ? directions.OrderBy(step => visited.Contains(origin + step)) : directions;
            foreach (var direction in choices)
            {
                var next = current.Tile + direction;
                if (parents.ContainsKey(next) || passable(next) is not { } bounds
                    || !safeStep(current.Bounds, bounds))
                    continue;
                parents.Add(next, current.Tile);
                frontier.Enqueue((next, bounds, current.Steps + 1));
            }
        }
        return null;
    }
}
