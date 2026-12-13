namespace AgentControl;

/// <summary>Owner-bound authorization and local decision state, independent of request cadence.</summary>
internal sealed class MineSurvival
{
    internal const string Command = "mine_survival";
    internal enum Response { Watch, Hold, Fight, Retreat, Dodge }

    internal string? Owner { get; private set; }
    internal string? Session { get; private set; }
    internal long Farmer { get; private set; }
    internal int MinHealth { get; private set; }
    internal long ExpiresAt { get; private set; }
    internal bool Intervening { get; private set; }
    internal string State { get; private set; } = "disabled";
    internal string? Reason { get; private set; }
    internal string? Interrupted { get; private set; }
    private int? recoveredEpoch;
    private long? clearSince;
    private long? nextClearanceAt;

    internal bool Active => Owner is not null;
    internal bool Expired(long now) => Active && now >= ExpiresAt;
    internal bool Owns(string owner, string session, long farmer)
        => Owner == owner && Session == session && Farmer == farmer;

    internal void Enable(string owner, string session, long farmer, int minHealth, int seconds, long now)
    {
        Owner = owner;
        Session = session;
        Farmer = farmer;
        MinHealth = minHealth;
        ExpiresAt = now + seconds * 1000L;
        Intervening = false;
        Interrupted = null;
        recoveredEpoch = null;
        clearSince = null;
        Set("watching", null);
    }

    internal void Renew(int seconds, long now) => ExpiresAt = now + seconds * 1000L;

    internal void Disable(string reason)
    {
        Owner = Session = null;
        ExpiresAt = 0;
        Intervening = false;
        recoveredEpoch = null;
        clearSince = null;
        Set("disabled", reason);
    }

    internal void Reset()
    {
        Disable("save_changed");
        Interrupted = null;
    }

    internal Response Select(int health, bool nearby, bool clear, bool weapon, long now)
    {
        if (!Active || health <= 0)
            return Response.Watch;
        if (health <= MinHealth)
        {
            clearSince = null;
            return Response.Retreat;
        }
        if (!Intervening && !nearby)
            return Response.Watch;
        if (Intervening && clear)
        {
            clearSince ??= now;
            return now - clearSince >= 450 ? Response.Watch : Response.Hold;
        }
        clearSince = null;
        return weapon && nearby ? Response.Fight : Response.Dodge;
    }

    internal bool Interrupt(string? operation)
    {
        if (Intervening)
            return false;
        Intervening = true;
        Interrupted = operation;
        return true;
    }

    internal bool Calm(int nextEpoch)
    {
        if (!Intervening)
            return false;
        Intervening = false;
        clearSince = null;
        recoveredEpoch = nextEpoch;
        Set("watching", null);
        return true;
    }

    internal void Set(string state, string? reason)
    {
        if (reason is not ("holding_range" or "clearance_unreachable"))
            nextClearanceAt = null;
        State = state;
        Reason = reason;
    }

    internal bool ClearanceDue(long now)
    {
        nextClearanceAt ??= now + 650;
        if (now < nextClearanceAt)
            return false;
        nextClearanceAt = now + 400;
        return true;
    }

    internal object Snapshot(long now, object? combat = null) => new
    {
        enabled = Active, state = State, reason = Reason, min_health = Active ? (int?)MinHealth : null,
        remaining_ms = Active ? Math.Max(0, ExpiresAt - now) : 0,
        interrupted_operation_id = Interrupted,
        recovered_epoch = recoveredEpoch,
        combat,
    };
}
