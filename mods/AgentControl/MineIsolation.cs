using Microsoft.Xna.Framework;

namespace AgentControl;

internal static class MineIsolation
{
    internal static bool Separated(Point monster, Point origin, Point start, Point target, Point[] path,
        Func<Point, bool> inBounds, Func<Point, bool> fullBarrier)
    {
        if (DistanceSquared(target, monster) < DistanceSquared(origin, monster))
            return false;
        var protectedTiles = path.Prepend(start).ToArray();
        int previousDistance = DistanceSquared(start, monster);
        foreach (var tile in protectedTiles)
        {
            int distance = DistanceSquared(tile, monster);
            if (distance < previousDistance || Math.Abs(tile.X - monster.X) + Math.Abs(tile.Y - monster.Y) <= 3)
                return false;
            previousDistance = distance;
        }
        if (!inBounds(monster) || fullBarrier(monster))
            return false;

        var seen = new HashSet<Point> { monster };
        var frontier = new Queue<Point>();
        frontier.Enqueue(monster);
        while (frontier.TryDequeue(out var tile))
        {
            // An adjacent cell may still be within body contact. The target is
            // treated as open throughout, so breaking it cannot invalidate the seal.
            if (seen.Count > 128 || protectedTiles.Any(point => Math.Abs(point.X - tile.X) <= 1
                    && Math.Abs(point.Y - tile.Y) <= 1))
                return false;
            foreach (var direction in Navigation.Directions)
            {
                var next = tile + direction;
                if (seen.Contains(next))
                    continue;
                if (!inBounds(next))
                    return false;
                if (next != target && fullBarrier(next))
                    continue;
                seen.Add(next);
                frontier.Enqueue(next);
            }
        }
        return true;
    }

    private static int DistanceSquared(Point first, Point second)
    {
        var delta = first - second;
        return delta.X * delta.X + delta.Y * delta.Y;
    }
}
