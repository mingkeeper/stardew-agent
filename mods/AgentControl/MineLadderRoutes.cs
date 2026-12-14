using Microsoft.Xna.Framework;

namespace AgentControl;

internal static class MineLadderRoutes
{
    internal const int MaxSteps = 96;
    internal const int MaxPrefix = 40;
    internal const int MaxCells = 4096;

    internal sealed class ExpansionBudget(int remaining)
    {
        internal int Remaining { get; private set; } = remaining;
        internal bool TryExpand()
        {
            if (Remaining <= 0)
                return false;
            Remaining--;
            return true;
        }
    }

    private sealed record Step(Point Tile, Step? Previous, int Distance, int Cost, bool HasObstacle)
    {
        internal (Point Tile, bool HasObstacle) Key => (Tile, HasObstacle);

        internal Point[] Path()
        {
            var path = new Point[Distance];
            for (Step? step = this; step?.Previous is not null; step = step.Previous)
                path[step.Distance - 1] = step.Tile;
            return path;
        }
    }

    // A zero-cost cell is unverified or blocked. Walking costs one;
    // a larger cost represents prospective removal of a known obstacle.
    internal static Point[]? Find(Point start, Point target, Func<Point, int> cellCost, Func<Point, Point, bool> safeStep,
        bool actionable = false, ExpansionBudget? budget = null)
        => Search(start, cellCost, (from, to) => to != target && safeStep(from, to), actionable, budget)
            .FirstOrDefault(step => Distance(step.Tile, target) == 1)?.Path();

    internal static IEnumerable<(Point Target, Point[] Path, int Cost)> FindTargets(Point start,
        IEnumerable<Point> targets, Func<Point, int> cellCost, Func<Point, Point, bool> safeStep)
        => RoutesToTargets(start, targets, cellCost, safeStep, guide: false);

    // Direction only. Keep the cell bound, but do not apply a command's
    // walking limit to the speculative part of a long detour.
    internal static IEnumerable<(Point Target, Point Next, int Cost)> FirstSteps(Point start,
        IEnumerable<Point> targets, Func<Point, int> cellCost)
        => RoutesToTargets(start, targets, cellCost, (_, _) => true, guide: true)
            .Where(route => route.Path.Length > 0)
            .Select(route => (route.Target, route.Path[0], route.Cost));

    private static IEnumerable<(Point Target, Point[] Path, int Cost)> RoutesToTargets(Point start,
        IEnumerable<Point> targets, Func<Point, int> cellCost, Func<Point, Point, bool> safeStep, bool guide)
    {
        var pending = targets.ToHashSet();
        if (pending.Count == 0)
            yield break;
        foreach (var step in Search(start, cellCost, safeStep, actionable: !guide, budget: null,
                     maxSteps: guide ? MaxCells : MaxSteps))
        {
            foreach (var offset in Navigation.Directions)
            {
                var target = step.Tile + offset;
                if (pending.Remove(target))
                    yield return (target, step.Path(), step.Cost);
            }
            if (pending.Count == 0)
                yield break;
        }
    }

    private static IEnumerable<Step> Search(Point start, Func<Point, int> cellCost,
        Func<Point, Point, bool> safeStep, bool actionable, ExpansionBudget? budget, int maxSteps = MaxSteps)
    {
        var first = new Step(start, null, 0, 0, false);
        var frontier = new PriorityQueue<Step, (int Cost, int Order)>();
        var best = new Dictionary<(Point Tile, bool HasObstacle), int> { [first.Key] = 0 };
        int order = 0;
        int expanded = 0;
        frontier.Enqueue(first, (0, order++));
        while (frontier.TryDequeue(out var current, out _))
        {
            if (best[current.Key] != current.Cost)
                continue;
            if (expanded++ >= MaxCells || budget?.TryExpand() == false)
                yield break;
            yield return current;
            if (current.Distance >= maxSteps)
                continue;
            foreach (var offset in Navigation.Directions)
            {
                var next = current.Tile + offset;
                if (!safeStep(current.Tile, next))
                    continue;
                int entering = cellCost(next);
                if (entering <= 0 || actionable && entering > 1 && !current.HasObstacle && current.Distance > MaxPrefix)
                    continue;
                int cost = current.Cost + entering;
                // A cheaper walk to the same cell may already be too late to
                // clear its first obstacle. Keep the actionable approach too.
                bool hasObstacle = current.HasObstacle || actionable && entering > 1;
                var key = (next, hasObstacle);
                if (best.TryGetValue(key, out int previous) ? previous <= cost : best.Count >= MaxCells)
                    continue;
                if (current.HasObstacle && best.ContainsKey((next, false)) && ReusesWalkPrefix(current, next))
                    continue;
                best[key] = cost;
                frontier.Enqueue(new(next, current, current.Distance + 1, cost, hasObstacle), (cost, order++));
            }
        }
    }

    // Do not buy an irrelevant early clearance and then double back over the
    // same walking prefix merely to pass the first-obstacle limit.
    private static bool ReusesWalkPrefix(Step current, Point tile)
    {
        for (Step? step = current; step is not null; step = step.Previous)
            if (!step.HasObstacle && step.Tile == tile)
                return true;
        return false;
    }

    internal static int Distance(Point a, Point b) => Math.Abs(a.X - b.X) + Math.Abs(a.Y - b.Y);
}
