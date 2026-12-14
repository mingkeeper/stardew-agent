using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Tools;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    private sealed record MineWeedSwing(SObject Weed, int ToolSlot, string ToolItemId);

    private void MineScythe(Job job, MiningJob action, GameLocation location, Farmer player, JObject args)
    {
        var target = job.Request.Target;
        if (MineWorld.Weed(location, target) is not { } weed || MineWorld.Id(weed) != action.TargetId
            || job.MineWeed is { } original && !ReferenceEquals(weed, original.Weed))
        {
            Finish(job, "failed", "weed_changed");
            return;
        }
        if (!ReadInt(args["tool_slot"], out int slot) || ReadId(args["tool_item_id"]) is not { } toolId
            || At(player.Items, slot) is not MeleeWeapon scythe || !MineWorld.IsNativeScythe(scythe)
            || scythe.QualifiedItemId != toolId)
        {
            Finish(job, "failed", "scythe_changed");
            return;
        }
        job.MineWeed ??= new MineWeedSwing(weed, slot, toolId);
        if (args["ladder_route"] is { } proof
                ? !ApproachLadderRoute(job, action, location, player, proof, null, scythe)
                : args["target_route"] is { } targetProof
                ? !ApproachTargetRoute(job, action, location, player, targetProof, scythe)
                : !ApproachMine(job, action, location, player, target, adjacent: true))
            return;
        if (weed.shakeTimer > 0 && weed.MinutesUntilReady > 0)
        {
            Finish(job, "failed", "weed_not_ready");
            return;
        }

        job.NavigationBefore = new
        {
            visit_id = action.Visit, target_id = action.TargetId, item_id = weed.QualifiedItemId,
            tool_slot = slot, tool_item_id = toolId, remaining_durability = Math.Max(0, weed.MinutesUntilReady),
        };
        FaceTile(player, target);
        if (args["target_route"] is { } finalProof)
        {
            player.CurrentToolIndex = slot;
            if (!ApproachTargetRoute(job, action, location, player, finalProof, player.CurrentTool))
                return;
        }
        SwingScythe(job, location, player, slot, scythe);
    }

    private static bool SameUnswungWeed(Job job, GameLocation location, Farmer player)
        => job is { Scythe: null, MineWeed: { } target }
            && ReferenceEquals(target.Weed, MineWorld.Weed(location, job.Request.Target))
            && At(player.Items, target.ToolSlot) is MeleeWeapon scythe && MineWorld.IsNativeScythe(scythe)
            && scythe.QualifiedItemId == target.ToolItemId;

    private void FinishMineScythe(Job job, GameLocation location, ScytheSwing swing)
    {
        var point = job.Request.Target.ToVector2();
        if (swing.MineWeedRemoved && !location.Objects.ContainsKey(point))
            Finish(job, "succeeded", "weed_cleared");
        else if (swing.MineWeedDamaged && location.Objects.TryGetValue(point, out var current)
            && ReferenceEquals(current, job.MineWeed?.Weed))
            Finish(job, "partial", "weed_damaged");
        else
            Finish(job, "unknown", "weed_effect_unverified");
    }

    private static object MineScytheEvidence(Job job, ScytheSwing swing)
    {
        var action = job.Mining!;
        var weed = job.MineWeed!;
        bool sameVisit = ReferenceEquals(Game1.currentLocation, action.Location)
            && Game1.player?.UniqueMultiplayerID == action.FarmerId && MineWorld.Visit(action.Location) == action.Visit;
        var coverage = swing.Complete(verifyChanges: sameVisit);
        var tile = job.Request.Target.ToVector2();
        return new
        {
            visit_id = action.Visit, target_id = action.TargetId, same_visit = sameVisit,
            tool_slot = weed.ToolSlot, tool_item_id = weed.ToolItemId,
            target_cleared = sameVisit ? (bool?)(swing.MineWeedRemoved && !action.Location.Objects.ContainsKey(tile)) : null,
            remaining_durability = sameVisit && action.Location.Objects.TryGetValue(tile, out var item)
                && ReferenceEquals(item, weed.Weed) ? (int?)Math.Max(0, item.MinutesUntilReady) : null,
            coverage.swings, coverage.swept_tiles, coverage.cleared, coverage.changed_tiles, coverage.outside_target,
        };
    }
}
