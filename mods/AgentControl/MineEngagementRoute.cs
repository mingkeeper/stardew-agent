using Microsoft.Xna.Framework;

namespace AgentControl;

internal static class MineEngagementRoute
{
    private const int StepMs = 250;
    private const int HitMs = 1200;
    private const int MaxLabels = 4096;
    internal sealed record Stone(Rectangle Bounds, int Hits);
    internal readonly record struct Blocker(Point Target, int Hits);
    internal sealed record Plan(Point[] Path, Point[] EngagementPath, Blocker[] Blockers)
    {
        internal Point Target => Blockers[0].Target;
        internal int Hits => Blockers[0].Hits;
        internal int Cost => EngagementPath.Length * StepMs + Blockers.Sum(blocker => blocker.Hits) * HitMs;
    }

    private sealed record Route(Point Tile, Rectangle Bounds, Point[] Path, Blocker[] Blockers, int Hits)
    {
        internal (Point Tile, Point? First, Point? Second) Key
            => (Tile, Blockers.Length > 0 ? Blockers[0].Target : null, Blockers.Length > 1 ? Blockers[1].Target : null);
    }

    internal static Plan? Find(Point start, Rectangle body, IReadOnlyList<Point> directions,
        Func<Point, Rectangle?> passable, IReadOnlyDictionary<Point, Stone> stones,
        Rectangle monster, IReadOnlyList<MineSurvivalSpacing.Threat> threats, int steps, int hitLimit)
        => FindCore(start, body, directions, passable, stones, monster, threats, steps, hitLimit, shell: null);

    internal static Plan? FindShell(Point start, Rectangle body, IReadOnlyList<Point> directions,
        Func<Point, Rectangle?> passable, IReadOnlyDictionary<Point, Stone> stones,
        Point shell, IReadOnlyList<MineSurvivalSpacing.Threat> threats, int steps, int hitLimit)
        => FindCore(start, body, directions, passable, stones, Rectangle.Empty, threats, steps, hitLimit, shell);

    private static Plan? FindCore(Point start, Rectangle body, IReadOnlyList<Point> directions,
        Func<Point, Rectangle?> passable, IReadOnlyDictionary<Point, Stone> stones,
        Rectangle monster, IReadOnlyList<MineSurvivalSpacing.Threat> threats, int steps, int hitLimit, Point? shell)
    {
        var frontier = new PriorityQueue<Route, (int Cost, int Order)>();
        var bestSteps = new Dictionary<(Point Tile, Point? First, Point? Second), int>();
        int order = 0;
        int expanded = 0;
        void Enqueue(Route route)
        {
            if (bestSteps.TryGetValue(route.Key, out int shortest) && shortest <= route.Path.Length)
                return;
            bestSteps[route.Key] = route.Path.Length;
            frontier.Enqueue(route, (route.Path.Length * StepMs + route.Hits * HitMs, order++));
        }
        Enqueue(new(start, body, [], [], 0));

        while (frontier.TryDequeue(out var current, out _))
        {
            if (bestSteps[current.Key] != current.Path.Length)
                continue;
            if (++expanded > MaxLabels)
                return null;
            Rectangle? WithClearing(Point tile)
                => current.Blockers.Any(blocker => blocker.Target == tile) ? stones[tile].Bounds : passable(tile);
            bool Safe(Rectangle next, Func<Point, Rectangle?> route)
                => shell is not null ? MineSurvivalSpacing.SafeStep(current.Bounds, next, threats)
                    : MineSurvivalSpacing.SafeEngagementStep(current.Bounds, next, monster, threats, route, allowCloseStep: true);
            // A zero-blocker label is not clearance evidence. The shared
            // direct-route check owns free approaches and their lookahead.
            if (current.Blockers.Length > 0 && (shell is Point target ? directions.Contains(target - current.Tile)
                    : MineSurvivalSpacing.CanStrike(current.Bounds, monster, WithClearing)))
            {
                int first = Array.IndexOf(current.Path, current.Blockers[0].Target);
                return new(current.Path[..first], current.Path, current.Blockers);
            }
            if (current.Path.Length >= steps)
                continue;
            foreach (var direction in directions)
            {
                var next = current.Tile + direction;
                if (next == start || next == shell || current.Path.Contains(next))
                    continue;
                if (stones.TryGetValue(next, out var stone))
                {
                    if (current.Blockers.Length < 2 && current.Hits + stone.Hits <= hitLimit
                        && Safe(stone.Bounds, tile => tile == next ? stone.Bounds : WithClearing(tile)))
                        Enqueue(new(next, stone.Bounds, [.. current.Path, next], [.. current.Blockers, new(next, stone.Hits)],
                            current.Hits + stone.Hits));
                }
                else if (passable(next) is { } bounds && Safe(bounds, WithClearing))
                    Enqueue(new(next, bounds, [.. current.Path, next], current.Blockers, current.Hits));
            }
        }
        return null;
    }
}
