using Microsoft.Xna.Framework;

namespace AgentControl;

internal sealed class MineSurvivalPursuit
{
    // Shared by all targets until the intervention ends, including failed movement attempts.
    internal const int StepLimit = 12;
    private readonly HashSet<Point> visited = [];
    private (object Target, Point Destination, int Distance)? step;
    private int health;
    private int spent;

    internal object? Target { get; private set; }
    internal int Remaining => StepLimit - spent;
    internal IReadOnlySet<Point> Visited => visited;
    internal bool IsSideStep { get; private set; }

    internal static (int Urgency, int Continuity, int Threat) TargetPriority(int urgency, bool retained, bool blocking, bool special)
        => (urgency, retained ? 0 : 1, blocking ? 0 : special ? 1 : 2);

    internal void Reset()
    {
        Target = null;
        step = null;
        spent = 0;
        IsSideStep = false;
        visited.Clear();
    }

    internal void Select(object target, int currentHealth)
    {
        if (ReferenceEquals(Target, target))
            return;
        Target = target;
        health = currentHealth;
        step = null;
    }

    internal bool ObserveHealth(int currentHealth)
    {
        if (Target is null || currentHealth >= health)
            return false;
        health = currentHealth;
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
