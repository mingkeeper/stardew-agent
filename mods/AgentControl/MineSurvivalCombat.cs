using HarmonyLib;
using Microsoft.Xna.Framework;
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
    private const int MaxMissesPerStand = 2;
    private readonly Dictionary<(Monster Actor, Point Stand, Point Target), int> misses = new();

    internal static bool ShellGuarding(Monster target)
        => target.GetType() == typeof(RockCrab) && target is RockCrab { shellGone.Value: false, Sprite: { } sprite }
            && sprite.currentFrame % 4 == 0;

    internal bool StalledAt(Monster target, Point stand)
        => misses.GetValueOrDefault((target, stand, target.TilePoint)) >= MaxMissesPerStand;

    internal bool CanStrikeAt(Monster target, Point stand)
        => CanFight(target) && !target.isInvincible() && !StalledAt(target, stand);

    internal static bool CanFight(Monster target)
        => !ShellGuarding(target) && (MineShellPickaxe.NativeLavaCrab(target) is null || MineShellPickaxe.IsExposedLavaCrab(target));

    internal bool LastHitOn(Monster target, string? visit)
        => visit is not null && last is { State: "finished", TargetDamaged: true } swing
            && swing.Visit == visit && ReferenceEquals(swing.Actor, target);

    internal void ResetMisses() => misses.Clear();

    internal void ClearMisses(Monster target)
    {
        foreach (var key in misses.Keys.Where(key => ReferenceEquals(key.Actor, target)).ToArray())
            misses.Remove(key);
    }

    internal int ConfirmedHits => confirmedHits;

    private sealed class Swing(Monster actor, Point stand, string item, string? visit, int? floor, int playerHealth)
    {
        internal string Target { get; } = MineWorld.Id(actor);
        internal Monster Actor { get; } = actor;
        internal Point Stand { get; } = stand;
        internal Point ActorTile { get; } = actor.TilePoint;
        internal string Weapon { get; } = item;
        internal string? Visit { get; } = visit;
        internal int? Floor { get; } = floor;
        internal int HealthBefore { get; } = playerHealth;
        internal long? FirstNativeMs { get; set; }
        internal int Frames { get; set; }
        internal bool TargetDamaged { get; set; }
        internal int? ConsecutiveNoDamage { get; set; }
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
        ResetMisses();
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
        last = new Swing(target, farmer.TilePoint, weapon.QualifiedItemId, visit, MineWorld.Floor(location), farmer.health);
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
        if (last is not { } swing)
            return;
        swing.State = state == "finished" && swing.Frames == 0 ? "no_native_frame" : state;
        if (swing.TargetDamaged)
            ClearMisses(swing.Actor);
        if (swing.State != "finished")
            return;
        var key = (swing.Actor, swing.Stand, swing.ActorTile);
        int count = swing.TargetDamaged ? 0 : misses[key] = misses.GetValueOrDefault(key) + 1;
        swing.ConsecutiveNoDamage = count;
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
        var changed = frame.Before.Where(row => row.Monster.Health < row.Health).ToArray();
        frame.Swing.TargetDamaged |= changed.Any(row => ReferenceEquals(row.Monster, frame.Swing.Actor));
        var hits = changed.Select(row => new Hit(MineWorld.Id(row.Monster), row.Health, Math.Max(0, row.Monster.Health))).ToArray();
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
            target_damaged = swing.TargetDamaged, consecutive_no_damage = swing.ConsecutiveNoDamage,
        },
    };
}
