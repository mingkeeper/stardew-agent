using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Monsters;
using StardewValley.Tools;

namespace AgentControl;

internal sealed class MineShellPickaxe
{
    private sealed record Authorization(string Id, int MaxHits, int StaminaReserve);
    private sealed record Strike(string id, string visit_id, string target_id, int control_epoch,
        bool native_invoked, string status, string reason, int shell_before, int shell_after,
        float stamina_before, float stamina_after, float stamina_cost);

    private readonly List<Strike> strikes = [];
    private readonly HashSet<string> attemptedTargets = [];
    private Authorization? authorization;
    private string? attemptedVisit;
    private bool enabled;
    private bool effectUnknown;

    internal bool TryConfigure(JToken? option)
    {
        Authorization? next = null;
        if (option is not null)
        {
            if (option is not JObject { Count: 2 } fields
                || !Control.ReadInt(fields["max_hits"], out int hits) || hits is < 1 or > 10
                || !Control.ReadInt(fields["stamina_reserve"], out int reserve) || reserve is < 0 or > 270)
                return false;
            next = new(Guid.NewGuid().ToString("N"), hits, reserve);
        }
        authorization = next;
        enabled = authorization is not null;
        effectUnknown = false;
        strikes.Clear();
        return true;
    }

    internal void Disable() => enabled = false;

    internal object Snapshot() => new
    {
        enabled,
        authorization_id = enabled ? authorization?.Id : null,
        max_hits = authorization?.MaxHits,
        stamina_reserve = authorization?.StaminaReserve,
        hits_used = strikes.Count,
        strikes = strikes.ToArray(),
    };

    internal static RockCrab? NativeLavaCrab(Monster target)
        => target is RockCrab crab && crab.GetType() == typeof(RockCrab) && crab.Name == "Lava Crab"
            && crab.Health > 0 && !crab.isStickBug.Value ? crab : null;

    internal static bool IsShelledLavaCrab(Monster target)
        // The original RockCrab.takeDamage uses this sprite frame to recognize protection.
        => NativeLavaCrab(target) is { shellGone.Value: false, shellHealth.Value: > 0, Sprite: { } sprite }
            && sprite.currentFrame % 4 == 0;

    internal static bool IsExposedLavaCrab(Monster target)
        => NativeLavaCrab(target) is { Sprite: { } sprite, IsInvisible: false } crab
            && (crab.shellGone.Value || crab.shellHealth.Value > 0 && sprite.currentFrame % 4 != 0);

    internal bool CanApproach(GameLocation location, Farmer player, Monster target)
        => enabled && authorization is { } permission && !effectUnknown && strikes.Count < permission.MaxHits
            && IsShelledLavaCrab(target) && !target.isGlider.Value && !target.isCharging
            && MineSurvivalPursuit.WithinRange(player.TilePoint, target.TilePoint)
            && CanTarget(location, player, target) && MineWorld.Visit(location) is { } visit
            && (attemptedVisit != visit || !attemptedTargets.Contains(MineWorld.Id(target)))
            && MineWorld.FirstPickaxe(player) is { Tool: { } tool } && tool.GetType() == typeof(Pickaxe)
            && tool.UpgradeLevel is >= 0 and <= 4 && HasStamina(player, tool, permission, out _);

    internal static bool Adjacent(Farmer player, Monster target)
        => Math.Abs(player.TilePoint.X - target.TilePoint.X) + Math.Abs(player.TilePoint.Y - target.TilePoint.Y) == 1;

    // True means the native action was invoked and the scheduler owns the input frame.
    internal bool TryNearbyStrike(GameLocation location, Farmer player, Monster target, int controlEpoch)
    {
        if (!Adjacent(player, target) || !CanApproach(location, player, target) || authorization is not { } permission
            || MineWorld.Visit(location) is not { } visit || MineWorld.FirstPickaxe(player) is not { } selected)
            return false;

        if (attemptedVisit != visit)
        {
            attemptedTargets.Clear();
            attemptedVisit = visit;
        }
        string targetId = MineWorld.Id(target);
        if (attemptedTargets.Contains(targetId))
            return false;

        var crab = (RockCrab)target;
        var tile = crab.TilePoint;
        var origin = player.TilePoint;
        var pickaxe = selected.Tool;
        int originalSlot = player.CurrentToolIndex;
        player.CurrentToolIndex = selected.Slot;
        try
        {
            // Slot changes run held-item callbacks. Revalidate before making any native call.
            if (!enabled || authorization != permission || !ReferenceEquals(player.CurrentTool, pickaxe)
                || !IsShelledLavaCrab(crab) || crab.TilePoint != tile || player.TilePoint != origin
                || !Adjacent(player, crab) || !CanApproach(location, player, crab)
                || MineWorld.Visit(location) != visit || !HasStamina(player, pickaxe, permission, out float cost))
                return false;

            attemptedTargets.Add(targetId);
            int shellBefore = crab.shellHealth.Value;
            int healthBefore = crab.Health;
            float staminaBefore = player.Stamina;
            bool threw = false;
            try
            {
                // Tool.DoFunction calls damageMonster, which calls RockCrab.hitWithTool with this held pickaxe.
                pickaxe.DoFunction(location, tile.X * 64 + 32, tile.Y * 64 + 32, 1, player);
            }
            catch (Exception)
            {
                threw = true;
            }

            float staminaAfter = player.Stamina;
            int shellAfter = crab.shellHealth.Value;
            bool verified = !threw && ReferenceEquals(location, player.currentLocation)
                && location.characters.Contains(crab) && crab.Health == healthBefore && shellAfter == shellBefore - 1
                && crab.shellGone.Value == (shellAfter == 0)
                && staminaAfter >= permission.StaminaReserve
                && Math.Abs(staminaAfter - (staminaBefore - cost)) <= 0.001f;
            effectUnknown = !verified;
            strikes.Add(new(Guid.NewGuid().ToString("N"), visit, targetId, controlEpoch, true,
                verified ? "succeeded" : "unknown", verified ? "shell_pickaxe_hit" : "shell_pickaxe_effect_unverified",
                shellBefore, shellAfter, staminaBefore, staminaAfter, cost));
            return true;
        }
        finally
        {
            player.CurrentToolIndex = originalSlot;
        }
    }

    private static bool HasStamina(Farmer player, Pickaxe pickaxe, Authorization permission, out float cost)
    {
        // The native method reads farmer.toolPower instead of its power argument.
        cost = pickaxe.IsEfficient || player.hasBuff("statue_of_blessings_2") ? 0 : 2 - player.MiningLevel * 0.1f;
        return player.toolPower.Value == 0 && cost >= 0 && float.IsFinite(player.Stamina)
            && player.Stamina - cost >= permission.StaminaReserve;
    }

    private static bool CanTarget(GameLocation location, Farmer player, Monster target)
    {
        if (location.GetType() != typeof(MineShaft) || MineWorld.Floor(location) is not > 0
            || !ReferenceEquals(location, player.currentLocation) || !ReferenceEquals(location, target.currentLocation)
            || !ReferenceEquals(player, Game1.player) || !player.CanMove || player.health <= 0
            || player.UsingTool || player.isEating || player.controller is not null || player.netItemStowed.Value
            || player.TemporaryItem is not null || Game1.isWarping || Game1.fadeToBlack || Game1.eventUp
            || Game1.CurrentEvent is not null || Game1.dialogueUp || Game1.activeClickableMenu is not null
            || Game1.currentMinigame is not null || target.IsInvisible || target.isInvincible()
            || !location.characters.Contains(target))
            return false;

        var tile = target.TilePoint;
        if (location.Map.GetLayer("Back") is not { } back || tile.X < 0 || tile.Y < 0
            || tile.X >= back.LayerWidth || tile.Y >= back.LayerHeight || location.BlocksDamageLOS(tile.X, tile.Y))
            return false;

        var pixel = new Point(tile.X * 64, tile.Y * 64);
        var hitbox = new Rectangle(pixel.X, pixel.Y, 64, 64);
        var key = new Vector2(tile.X, tile.Y);
        // Pickaxe.DoFunction still visits the tile after damageMonster returns. At its center,
        // the native ±8 pixel fallback coordinates also stay within the same tile.
        return target.TakesDamageFromHitbox(hitbox)
            && !location.Objects.ContainsKey(key) && !location.terrainFeatures.ContainsKey(key)
            && !location.buildings.Any(building => building.occupiesTile(key))
            && !location.resourceClumps.Any(clump => clump.getBoundingBox().Contains(pixel))
            && !location.largeTerrainFeatures.Any(feature => feature.getBoundingBox().Intersects(hitbox))
            && !location.characters.OfType<Monster>().Any(other => !ReferenceEquals(other, target)
                && other.Health > 0 && other.TakesDamageFromHitbox(hitbox));
    }
}
