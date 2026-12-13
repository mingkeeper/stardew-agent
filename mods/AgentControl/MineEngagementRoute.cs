using Microsoft.Xna.Framework;

namespace AgentControl;

internal static class MineEngagementRoute
{
    internal sealed record Stone(Rectangle Bounds, int Hits);
    internal sealed record Plan(Point Target, Point[] Path, Point[] EngagementPath, int Hits)
    {
        internal int Cost => EngagementPath.Length + Hits * 2;
    }

    // Admit one obstacle only when clearing it yields a complete, bounded strike route.
    internal static Plan? Find(Point start, Rectangle body, IReadOnlyList<Point> directions,
        Func<Point, Rectangle?> passable, IReadOnlyDictionary<Point, Stone> stones,
        Rectangle monster, IReadOnlyList<MineSurvivalSpacing.Threat> threats, int steps)
    {
        var frontier = new Queue<(Point Tile, Rectangle Bounds, Point[] Path)>();
        frontier.Enqueue((start, body, []));
        var visited = new HashSet<Point> { start };
        Plan? best = null;
        while (frontier.TryDequeue(out var current))
        {
            if (current.Path.Length >= steps)
                continue;
            foreach (var direction in directions)
            {
                var next = current.Tile + direction;
                if (stones.TryGetValue(next, out var stone)
                    && MineSurvivalSpacing.SafeStep(current.Bounds, stone.Bounds, threats))
                {
                    var tail = MineSurvivalSpacing.EngagementRoute(next, stone.Bounds, directions,
                        tile => tile == next ? stone.Bounds : passable(tile), monster, threats,
                        steps - current.Path.Length - 1, current.Path.Prepend(start).ToHashSet());
                    if (tail is null)
                        continue;
                    var candidate = new Plan(next, current.Path, [.. current.Path, next, .. tail], stone.Hits);
                    if (best is null || candidate.Cost < best.Cost)
                        best = candidate;
                }
                else if (!visited.Contains(next) && passable(next) is { } bounds
                    && MineSurvivalSpacing.SafeStep(current.Bounds, bounds, threats))
                {
                    visited.Add(next);
                    frontier.Enqueue((next, bounds, [.. current.Path, next]));
                }
            }
        }
        return best;
    }
}
