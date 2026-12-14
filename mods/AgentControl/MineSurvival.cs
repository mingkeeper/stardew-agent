namespace AgentControl;

/// <summary>Owner-bound authorization and local decision state, independent of request cadence.</summary>
internal sealed class MineSurvival
{
    internal const string Command = "mine_survival";
    internal enum Response { Watch, Hold, Fight, Retreat, Dodge }

    internal string? Owner { get; private set; }
    internal string? AuthorizationId { get; private set; }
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
    private TimeSpan combatTime;
    private long lastProgressAt;
    private bool repositioned;
    internal bool EngagementExhausted { get; private set; }
    internal int FoodTrigger { get; private set; }
    internal int FoodTarget { get; private set; }
    internal int? FoodStaminaThreshold { get; private set; }

    internal bool Active => Owner is not null;
    internal bool Expired(long now) => Active && now >= ExpiresAt;
    internal bool Owns(string owner, string session, long farmer)
        => Owner == owner && Session == session && Farmer == farmer;

    internal void Enable(string owner, string session, long farmer, int minHealth, int seconds, long now, int? foodStaminaThreshold)
    {
        Owner = owner;
        AuthorizationId = Guid.NewGuid().ToString("N");
        Session = session;
        Farmer = farmer;
        MinHealth = minHealth;
        ExpiresAt = now + seconds * 1000L;
        Intervening = false;
        Interrupted = null;
        recoveredEpoch = null;
        clearSince = null;
        ResetEngagement();
        FoodTrigger = FoodTarget = 0;
        FoodStaminaThreshold = foodStaminaThreshold;
        Set("watching", null);
    }

    internal void Renew(int seconds, long now) => ExpiresAt = now + seconds * 1000L;

    internal void Disable(string reason)
    {
        Owner = Session = AuthorizationId = null;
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
        if (health <= MinHealth || EngagementExhausted && nearby)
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
        // The outer buffer fences work, but is not a request to move. Repeated
        // dodges here can keep a returning flyer just outside engagement range.
        if (!nearby)
            return Response.Hold;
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
        combatTime = TimeSpan.Zero;
        EngagementExhausted = false;
        repositioned = false;
    }

    internal long AdvanceCombatTime(TimeSpan elapsed, bool frozen)
    {
        if (!frozen && elapsed > TimeSpan.Zero)
        {
            long previous = (long)combatTime.TotalMilliseconds;
            combatTime += elapsed;
            // A deliberate hold is not a failed attack or movement. Keep
            // charging it to the overall encounter bound, but not the stall.
            if (State == "rechecking" && engagementStarted is not null)
                lastProgressAt += (long)combatTime.TotalMilliseconds - previous;
        }
        return (long)combatTime.TotalMilliseconds;
    }

    internal bool TrackEngagement(long now, bool progressed)
    {
        if (engagementStarted is null || progressed)
        {
            engagementStarted ??= now;
            lastProgressAt = now;
            repositioned = false;
        }
        EngagementExhausted |= now - lastProgressAt >= 8000 || now - engagementStarted.Value >= 22000;
        return !EngagementExhausted && !repositioned && now - lastProgressAt >= 2500;
    }

    internal void MarkRepositioned() => repositioned = true;

    internal bool ObserveFoodNeed(int health, int maxHealth, float stamina)
    {
        FoodTarget = maxHealth / 2 + maxHealth % 2;
        FoodTrigger = Math.Max(0, FoodTarget - 1);
        return Active && health > MinHealth
            && (BelowHalfHealth(health, maxHealth) || LowFoodStamina(stamina, FoodStaminaThreshold));
    }

    internal static bool BelowHalfHealth(int health, int maxHealth) => 2L * health < maxHealth;

    internal static bool LowFoodStamina(float stamina, int? threshold) => threshold is int limit && stamina <= limit;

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
