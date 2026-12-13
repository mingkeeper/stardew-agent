using Microsoft.Xna.Framework;

namespace AgentControl;

/// <summary>Conservative, read-only geometry for local mine defense.</summary>
internal static class MineSurvivalSpacing
{
    internal readonly record struct Threat(Rectangle Body, Rectangle Sweep, bool Flying);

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
        return new Threat(body, sweep, flying);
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

    internal static int? StrikeFacing(Rectangle player, Rectangle target)
    {
        if (GapSquared(player, target) > 48 * 48)
            return null;
        var delta = target.Center - player.Center;
        bool horizontal = Math.Abs(delta.X) > Math.Abs(delta.Y);
        // The native weapon still decides reach, arc, contact and damage.
        if (horizontal ? Math.Abs(delta.Y) > 40 : Math.Abs(delta.X) > 40)
            return null;
        return horizontal ? delta.X > 0 ? 1 : 3 : delta.Y > 0 ? 2 : 0;
    }
}
