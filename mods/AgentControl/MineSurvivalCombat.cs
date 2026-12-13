using HarmonyLib;
using StardewValley;
using StardewValley.Monsters;
using StardewValley.Tools;

namespace AgentControl;

/// <summary>Evidence from native melee frames, scoped to one bridge-owned swing.</summary>
internal sealed class MineSurvivalCombat
{
    private static MineSurvivalCombat? active;
    private GameLocation? location;
    private Farmer? farmer;
    private MeleeWeapon? weapon;
    private long startedAt;
    private int requests;
    private int nativeFrames;
    private int confirmedHits;
    private int evasions;
    private int health;
    private int? lowHealth;
    private Swing? last;

    internal int ConfirmedHits => confirmedHits;

    private sealed class Swing(string target, string item, string? visit, int? floor, int playerHealth)
    {
        internal string Target { get; } = target;
        internal string Weapon { get; } = item;
        internal string? Visit { get; } = visit;
        internal int? Floor { get; } = floor;
        internal int HealthBefore { get; } = playerHealth;
        internal long? FirstNativeMs { get; set; }
        internal int Frames { get; set; }
        internal string State { get; set; } = "requested";
        internal Hit[] LastHits { get; set; } = [];
    }

    private sealed record Hit(string target_id, int health_before, int health_after);
    private sealed record NativeFrame(MineSurvivalCombat Owner, Swing Swing, (Monster Monster, int Health)[] Before);

    internal static void Install(string modId)
        => new Harmony(modId).Patch(AccessTools.DeclaredMethod(typeof(MeleeWeapon), nameof(MeleeWeapon.DoDamage)),
            prefix: new HarmonyMethod(typeof(MineSurvivalCombat), nameof(BeforeDamage)),
            postfix: new HarmonyMethod(typeof(MineSurvivalCombat), nameof(AfterDamage)));

    internal void ObserveHealth(int value)
    {
        health = value;
        lowHealth = lowHealth is { } previous ? Math.Min(previous, value) : value;
    }

    internal void Reset(int? health = null)
    {
        End("reset");
        requests = nativeFrames = confirmedHits = evasions = 0;
        last = null;
        lowHealth = health;
        this.health = health ?? 0;
    }

    internal void Start(GameLocation location, Farmer farmer, MeleeWeapon weapon, Monster target, long now)
    {
        this.location = location;
        this.farmer = farmer;
        this.weapon = weapon;
        startedAt = now;
        requests++;
        string? visit = MineWorld.Visit(location);
        last = new Swing(MineWorld.Id(target), weapon.QualifiedItemId, visit, MineWorld.Floor(location), farmer.health);
        active = this;
    }

    internal void End(string state)
    {
        if (active != this)
            return;
        active = null;
        location = null;
        farmer = null;
        weapon = null;
        if (last is { } swing)
            swing.State = state == "finished" && swing.Frames == 0 ? "no_native_frame" : state;
    }

    internal void Evade() => evasions++;

    private static void BeforeDamage(MeleeWeapon __instance, GameLocation __0, Farmer __5, out NativeFrame? __state)
    {
        __state = null;
        if (active is not { last: { } swing } guard || !ReferenceEquals(guard.weapon, __instance)
            || !ReferenceEquals(guard.location, __0) || !ReferenceEquals(guard.farmer, __5))
            return;
        swing.FirstNativeMs ??= Environment.TickCount64 - guard.startedAt;
        swing.Frames++;
        guard.nativeFrames++;
        swing.State = "native_damage_frame";
        __state = new NativeFrame(guard, swing, __0.characters.OfType<Monster>()
            .Where(monster => monster.Health > 0).Select(monster => (monster, monster.Health)).ToArray());
    }

    private static void AfterDamage(NativeFrame? __state)
    {
        if (__state is not { } frame || active != frame.Owner || frame.Owner.last != frame.Swing)
            return;
        var hits = frame.Before.Where(row => row.Monster.Health < row.Health)
            .Select(row => new Hit(MineWorld.Id(row.Monster), row.Health, Math.Max(0, row.Monster.Health))).ToArray();
        if (hits.Length == 0)
            return;
        frame.Owner.confirmedHits += hits.Length;
        frame.Swing.LastHits = hits;
    }

    internal object? Snapshot() => lowHealth is null ? null : new
    {
        swing_requests = requests, native_damage_frames = nativeFrames, confirmed_hits = confirmedHits,
        evade_requests = evasions, player_health = health, player_lowest_health = lowHealth,
        last_swing = last is not { } swing ? null : new
        {
            target_id = swing.Target, weapon_id = swing.Weapon, player_health_before = swing.HealthBefore,
            visit_id = swing.Visit, floor = swing.Floor,
            first_native_frame_ms = swing.FirstNativeMs, native_damage_frames = swing.Frames,
            state = swing.State, hits = swing.LastHits,
        },
    };
}
