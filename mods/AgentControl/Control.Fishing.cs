using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Objects;
using StardewValley.Tools;

namespace AgentControl;

internal sealed partial class Control
{
    private void TickFishing(Job job, GameLocation location, Farmer player)
    {
        var request = job.Request;
        if (request.Map is not null && request.Map != location.NameOrUniqueName)
        {
            Cancel("map_changed");
            return;
        }
        if (job.Fishing is { } cast)
        {
            if (job.Elapsed.Elapsed.TotalSeconds >= 115)
                Finish(job, cast.HasSubmittedCatch ? "unknown" : "failed", "fishing_timeout");
            else if (cast.Tick(location, request.Target) is { } result)
                Finish(job, result.Status, result.Reason);
            return;
        }
        if (!Context.IsPlayerFree || !player.CanMove || player.UsingTool || player.controller is not null)
        {
            Finish(job, "failed", "player_busy");
            return;
        }

        var args = JObject.Parse(request.ActionArgs!);
        if (request.Command.StartsWith("crab_pot_", StringComparison.Ordinal))
        {
            TickCrabPot(job, location, player, args);
            return;
        }
        if (!ReadInt(args["rod_slot"], out int rodSlot) || At(player.Items, rodSlot) is not FishingRod rod
            || rod.QualifiedItemId != ReadId(args["rod_id"]))
        {
            Finish(job, "failed", "rod_missing");
            return;
        }
        if (request.Command != "fish_once")
        {
            ChangeAttachment(job, player, rod, args);
            return;
        }
        var target = request.Target;
        var stand = player.TilePoint;
        if (!ReadInt(args["stand_x"], out int x) || !ReadInt(args["stand_y"], out int y)
            || stand != new Point(x, y) || !InBounds(location, stand)
            || !location.isTilePassable(stand.ToVector2()))
        {
            Finish(job, "failed", "invalid_stand");
            return;
        }
        if (!InBounds(location, target) || !location.isTileFishable(target.X, target.Y))
        {
            Finish(job, "failed", "not_fishable");
            return;
        }
        Point delta = target - stand;
        if (delta == Point.Zero || delta.X != 0 && delta.Y != 0)
        {
            Finish(job, "failed", "invalid_cast_direction");
            return;
        }
        if (!ReadInt(args["cast_power"], out int power) || power is < 10 or > 100
            || !ReadInt(args["bite_timeout_seconds"], out int timeout) || timeout is < 1 or > 60)
        {
            Finish(job, "failed", "invalid_request");
            return;
        }
        if (Game1.eventUp || Game1.isFestival())
        {
            Finish(job, "failed", "player_busy");
            return;
        }

        job.NavigationBefore = new { rod_slot = rodSlot, rod = FishingController.DescribeRod(rod), energy = player.Stamina };
        player.CurrentToolIndex = rodSlot;
        job.Fishing = new FishingController(player, rod, power, timeout, job.Pickup);
        job.Fishing.Start(location, delta.X > 0 ? 1 : delta.X < 0 ? 3 : delta.Y > 0 ? 2 : 0);
    }

    private void ChangeAttachment(Job job, Farmer player, FishingRod rod, JObject args)
    {
        if (!ReadInt(args["attachment_slot"], out int slot) || slot < 0 || slot >= rod.AttachmentSlotsCount)
        {
            Finish(job, "failed", "invalid_attachment_slot");
            return;
        }
        var stored = rod.attachments[slot];
        job.NavigationBefore = FishingController.DescribeRod(rod);
        if (job.Request.Command == "fishing_detach")
        {
            if (stored is null || stored.QualifiedItemId != ReadId(args["item_id"]))
            {
                Finish(job, "failed", "attachment_changed");
                return;
            }
            if (AvailableSpace(player.Items, player.maxItems.Value, stored) < stored.Stack)
            {
                Finish(job, "failed", "inventory_full");
                return;
            }
            int quantity = stored.Stack;
            int before = Total(player.Items, stored.QualifiedItemId, stored.Quality);
            // Transfer the actual attachment so that tackle uses and bait metadata survive.
            job.Invoked = true;
            rod.attachments[slot] = null;
            bool accepted = player.addItemToInventoryBool(stored);
            bool verified = accepted && Total(player.Items, stored.QualifiedItemId, stored.Quality) == before + quantity;
            Finish(job, verified ? "succeeded" : "unknown", verified ? "attachment_removed" : "attachment_not_verified",
                new { rod = FishingController.DescribeRod(rod), quantity });
            return;
        }
        if (stored is not null)
        {
            Finish(job, "failed", "attachment_slot_occupied");
            return;
        }
        if (!MatchSlot(player.Items, args, out int sourceSlot, out var item))
        {
            Finish(job, "failed", "source_changed");
            return;
        }
        if (item is not StardewValley.Object attachment || !FishingController.IsCompatible(rod, attachment, slot))
        {
            Finish(job, "failed", "incompatible_attachment");
            return;
        }
        int amount = slot == 0 ? item.Stack : 1;
        int sourceBefore = item.Stack;
        job.Invoked = true;
        var attached = (StardewValley.Object)attachment.getOne();
        attached.Stack = amount;
        rod.attachments[slot] = attached;
        DeductPlayer(player, sourceSlot, item, amount);
        bool verifiedAttach = ReferenceEquals(rod.attachments[slot], attached) && attached.Stack == amount
            && (At(player.Items, sourceSlot)?.Stack ?? 0) == sourceBefore - amount;
        Finish(job, verifiedAttach ? "succeeded" : "unknown", verifiedAttach ? "attachment_added" : "attachment_not_verified",
            new { rod = FishingController.DescribeRod(rod), quantity = amount });
    }

    private void TickCrabPot(Job job, GameLocation location, Farmer player, JObject args)
    {
        var target = job.Request.Target;
        if (!InBounds(location, target) || Array.IndexOf(Directions, target - player.TilePoint) < 0)
        {
            Finish(job, "failed", "crab_pot_out_of_reach");
            return;
        }
        Vector2 tile = target.ToVector2();
        location.Objects.TryGetValue(tile, out var occupant);
        var pot = occupant as CrabPot;
        job.NavigationBefore = pot is null ? null : FishingController.DescribePot(pot);

        if (job.Request.Command == "crab_pot_collect")
        {
            if (pot?.heldObject.Value is not { } held || !pot.readyForHarvest.Value)
            {
                Finish(job, "failed", pot is null ? "crab_pot_missing" : "crab_pot_not_ready");
                return;
            }
            if (AvailableSpace(player.Items, player.maxItems.Value, held) < held.Stack)
            {
                Finish(job, "failed", "inventory_full");
                return;
            }
            int expected = held.Stack;
            int before = Total(player.Items, held.QualifiedItemId, held.Quality);
            job.Invoked = true;
            pot.checkForAction(player);
            int quantity = Total(player.Items, held.QualifiedItemId, held.Quality) - before;
            bool verified = quantity == expected && pot.heldObject.Value is null && !pot.readyForHarvest.Value;
            Finish(job, verified ? "succeeded" : "unknown", verified ? "crab_pot_collected" : "crab_pot_not_verified",
                new { crab_pot = FishingController.DescribePot(pot), item_id = held.QualifiedItemId, quality = held.Quality, quantity });
            return;
        }
        if (!MatchSlot(player.Items, args, out int slot, out var item))
        {
            Finish(job, "failed", "source_changed");
            return;
        }
        int sourceBefore = item.Stack;
        if (job.Request.Command == "crab_pot_place")
        {
            if (item is not StardewValley.Object source || source.QualifiedItemId != "(O)710"
                || occupant is not null || !CrabPot.IsValidCrabPotLocationTile(location, target.X, target.Y))
            {
                Finish(job, "failed", "invalid_crab_pot_placement");
                return;
            }
            // Vanilla turns the inventory object into a placed CrabPot. Give it a single-item copy.
            var placed = (StardewValley.Object)source.getOne();
            job.Invoked = true;
            if (!placed.placementAction(location, target.X * 64, target.Y * 64, player))
            {
                Finish(job, "failed", "invalid_crab_pot_placement");
                return;
            }
            DeductPlayer(player, slot, item, 1);
            location.Objects.TryGetValue(tile, out occupant);
            pot = occupant as CrabPot;
        }
        else
        {
            if (pot is null || !pot.performObjectDropInAction(item, true, player))
            {
                Finish(job, "failed", pot is null ? "crab_pot_missing" : "crab_pot_bait_rejected");
                return;
            }
            job.Invoked = true;
            if (!pot.performObjectDropInAction(item, false, player))
            {
                Finish(job, "unknown", "crab_pot_bait_rejected");
                return;
            }
            DeductPlayer(player, slot, item, 1);
            if (pot.bait.Value?.QualifiedItemId != item.QualifiedItemId)
                pot = null;
        }
        bool confirmed = pot is not null && (At(player.Items, slot)?.Stack ?? 0) == sourceBefore - 1;
        Finish(job, confirmed ? "succeeded" : "unknown",
            !confirmed ? "crab_pot_not_verified" : job.Request.Command == "crab_pot_place" ? "crab_pot_placed" : "crab_pot_baited",
            new { crab_pot = pot is null ? null : FishingController.DescribePot(pot), quantity = sourceBefore - (At(player.Items, slot)?.Stack ?? 0) });
    }
}
