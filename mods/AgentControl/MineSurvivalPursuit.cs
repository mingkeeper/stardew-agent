using Microsoft.Xna.Framework;

namespace AgentControl;

internal sealed class MineSurvivalPursuit
{
    // Shared by all targets between confirmed hits, including failed movement attempts.
    internal const int StepLimit = 12;
    private readonly HashSet<Point> visited = [];
    private (object Target, Point Destination, int Distance)? step;
    private (object Target, string Visit, Point Return, Point Trigger, Point TargetTile, Rectangle Origin, int Gap)? boundary;
    private int health;
    private int spent;

    internal object? Target { get; private set; }
    internal int Remaining => StepLimit - spent;
    internal IReadOnlySet<Point> Visited => visited;
    internal bool IsSideStep { get; private set; }
    internal object? BoundaryTarget => boundary?.Target;

    internal static (int Contact, int Action, int Effort, int Continuity, int Threat, int Urgency) TargetPriority(
        int urgency, bool retained, bool blocking, bool special, int steps)
        // A one-step difference can change as actors cross. Keep the selected
        // target within that margin, unless contact or a current strike wins.
        => (urgency == 0 ? 0 : 1, steps == 0 ? 0 : 1, Math.Max(0, steps - (retained ? 1 : 0)),
            retained ? 0 : 1, blocking ? 0 : special ? 1 : 2, urgency);

    internal static bool WithinRange(Point origin, Point target)
    {
        var delta = target - origin;
        return delta.X * delta.X + delta.Y * delta.Y <= 36;
    }

    internal void Reset()
    {
        Target = null;
        step = null;
        boundary = null;
        spent = 0;
        IsSideStep = false;
        visited.Clear();
    }

    internal void Select(object target, int currentHealth)
    {
        if (!ReferenceEquals(BoundaryTarget, target))
            boundary = null;
        if (ReferenceEquals(Target, target))
            return;
        Target = target;
        health = currentHealth;
        step = null;
    }

    internal void RememberBoundary(object target, string visit, Point returned, Point trigger, Point targetTile,
        Rectangle origin, Rectangle monster)
    {
        var delta = trigger - returned;
        if (Math.Abs(delta.X) + Math.Abs(delta.Y) == 1 && !WithinRange(returned, targetTile) && WithinRange(trigger, targetTile))
            boundary = (target, visit, returned, trigger, targetTile, origin, MineSurvivalSpacing.GapSquared(origin, monster));
    }

    internal bool RetainBoundary(string? visit, Point player, Point target, MineSurvivalSpacing.Threat threat)
    {
        if (boundary is { } saved && saved.Visit == visit && (player == saved.Trigger || player == saved.Return)
            && target == saved.TargetTile && !threat.Flying
            && MineSurvivalSpacing.GapSquared(saved.Origin, threat.Body) <= saved.Gap)
            return player == saved.Return;
        boundary = null;
        return false;
    }

    internal void ForgetBoundary() => boundary = null;

    internal bool ObserveHealth(int currentHealth)
    {
        if (Target is null || currentHealth >= health)
            return false;
        health = currentHealth;
        // Knockback changes the route. The old stand may again be the only
        // way forward. Neither changing targets nor walking resets this.
        spent = 0;
        visited.Clear();
        return true;
    }

    internal void StartStep(Point from, Point destination, int distance)
    {
        visited.Add(from);
        step = (Target!, destination, distance);
        spent++;
        IsSideStep = distance == 0;
    }

    internal bool ObserveStep(object? target, Point current, int distance)
    {
        if (step is not { } move || current != move.Destination)
            return false;
        step = null;
        return visited.Add(current) && ReferenceEquals(target, move.Target) && distance < move.Distance;
    }

    internal void FinishStep(bool arrived)
    {
        if (!arrived)
            step = null;
        IsSideStep = false;
    }

    internal void ObserveClearanceTile(Point tile) => visited.Add(tile);

    internal void StartClearance(Point from, int distance)
    {
        ObserveClearanceTile(from);
        spent += distance;
    }
}
