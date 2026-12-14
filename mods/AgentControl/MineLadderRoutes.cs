using Microsoft.Xna.Framework;

namespace AgentControl;

internal static class MineLadderRoutes
{
    internal const int MaxSteps = 96;
    internal const int MaxPrefix = 40;
    private const int MaxCells = 4096;

    private sealed record Step(Point Tile, Step? Previous, int Distance, int Cost);

    // A zero-cost cell is unverified or blocked. Walking costs one;
    // a larger cost represents prospective removal of a known obstacle.
    internal static Point[]? Find(Point start, Point ladder, Func<Point, int> cellCost, Func<Point, Point, bool> safeStep)
    {
        var first = new Step(start, null, 0, 0);
        var frontier = new PriorityQueue<Step, (int Cost, int Order)>();
        var best = new Dictionary<Point, int> { [start] = 0 };
        int order = 0;
        frontier.Enqueue(first, (0, order++));
        while (frontier.TryDequeue(out var current, out _) && best.Count <= MaxCells)
        {
            if (best[current.Tile] != current.Cost)
                continue;
            if (Distance(current.Tile, ladder) == 1)
            {
                var path = new Point[current.Distance];
                for (Step? step = current; step?.Previous is not null; step = step.Previous)
                    path[step.Distance - 1] = step.Tile;
                return path;
            }
            if (current.Distance >= MaxSteps)
                continue;
            foreach (var offset in Navigation.Directions)
            {
                var next = current.Tile + offset;
                if (next == ladder || !safeStep(current.Tile, next))
                    continue;
                int entering = cellCost(next);
                if (entering <= 0)
                    continue;
                int cost = current.Cost + entering;
                if (best.TryGetValue(next, out int previous) && previous <= cost)
                    continue;
                best[next] = cost;
                frontier.Enqueue(new Step(next, current, current.Distance + 1, cost), (cost, order++));
            }
        }
        return null;
    }

    internal static int Distance(Point a, Point b) => Math.Abs(a.X - b.X) + Math.Abs(a.Y - b.Y);
}
