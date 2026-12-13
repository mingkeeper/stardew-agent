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
    private long? engagementStarted;
    private long lastHitAt;
    private int observedHits;
    private bool repositioned;
    internal bool EngagementExhausted { get; private set; }
    private long recentDamageUntil;
    private int previousHealth;
    private bool needsFood;
    internal int FoodTrigger { get; private set; }
    internal int FoodTarget { get; private set; }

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
        ResetEngagement();
        previousHealth = FoodTrigger = FoodTarget = 0;
        recentDamageUntil = 0;
        needsFood = false;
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
        ResetEngagement();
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
        if (health <= MinHealth || EngagementExhausted)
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
        ResetEngagement();
        recoveredEpoch = nextEpoch;
        Set("watching", null);
        return true;
    }

    internal void Set(string state, string? reason)
    {
        State = state;
        Reason = reason;
    }

    internal void ResetEngagement()
    {
        engagementStarted = null;
        EngagementExhausted = false;
        repositioned = false;
    }

    internal bool TrackEngagement(long now, int confirmedHits)
    {
        if (engagementStarted is null || confirmedHits > observedHits)
        {
            engagementStarted ??= now;
            lastHitAt = now;
            observedHits = confirmedHits;
            repositioned = false;
        }
        EngagementExhausted |= now - lastHitAt >= 8000 || now - engagementStarted.Value >= 22000;
        if (EngagementExhausted || repositioned || now - lastHitAt < 2500)
            return false;
        repositioned = true;
        return true;
    }

    internal bool ObserveFoodNeed(int health, int maxHealth, long now)
    {
        if (previousHealth > health)
            recentDamageUntil = now + 4000;
        previousHealth = health;
        FoodTrigger = (maxHealth * (now < recentDamageUntil ? 70 : 60) + 99) / 100;
        FoodTarget = (maxHealth * 85 + 99) / 100;
        needsFood = health < FoodTarget && (needsFood || health <= FoodTrigger);
        return needsFood && health > MinHealth;
    }

    internal object Snapshot(long now, object? combat = null) => new
    {
        enabled = Active, state = State, reason = Reason, min_health = Active ? (int?)MinHealth : null,
        remaining_ms = Active ? Math.Max(0, ExpiresAt - now) : 0,
        interrupted_operation_id = Interrupted,
        recovered_epoch = recoveredEpoch,
        clearance_supported = true,
        food_trigger_health = Active && FoodTrigger > 0 ? (int?)FoodTrigger : null,
        food_target_health = Active && FoodTarget > 0 ? (int?)FoodTarget : null,
        combat,
    };
}
