namespace AgentControl;

/// <summary>Owner-bound authorization and local decision state, independent of request cadence.</summary>
internal sealed class MineSurvival
{
    internal const string Command = "mine_survival";
    internal const int ThreatDistance = 4;
    internal enum Response { Watch, Fight, Retreat, Dodge }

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
        Set("watching", null);
    }

    internal void Renew(int seconds, long now) => ExpiresAt = now + seconds * 1000L;

    internal void Disable(string reason)
    {
        Owner = Session = null;
        ExpiresAt = 0;
        Intervening = false;
        recoveredEpoch = null;
        Set("disabled", reason);
    }

    internal void Reset()
    {
        Disable("save_changed");
        Interrupted = null;
    }

    internal Response Select(int health, int nearest, bool weapon)
    {
        if (!Active || health <= 0)
            return Response.Watch;
        if (health <= MinHealth)
            return Response.Retreat;
        if (nearest > ThreatDistance)
            return Response.Watch;
        return weapon ? Response.Fight : Response.Dodge;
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
        recoveredEpoch = nextEpoch;
        Set("watching", null);
        return true;
    }

    internal void Set(string state, string? reason)
    {
        State = state;
        Reason = reason;
    }

    internal object Snapshot(long now) => new
    {
        enabled = Active, state = State, reason = Reason, min_health = Active ? (int?)MinHealth : null,
        remaining_ms = Active ? Math.Max(0, ExpiresAt - now) : 0,
        interrupted_operation_id = Interrupted,
        recovered_epoch = recoveredEpoch,
    };
}
