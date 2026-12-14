using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Buildings;
using StardewValley.Objects;
using StardewValley.Tools;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    private void OpenAnimalDoor(Job job, Farm farm, Farmer player, Building building)
    {
        if (!FarmOperations.CanGraze(farm))
        {
            Finish(job, "failed", "grazing_unavailable");
            return;
        }
        if (building.animalDoorOpen.Value)
        {
            Finish(job, "succeeded", "already_satisfied", new { door_open = true });
            return;
        }
        job.NavigationBefore = new { door_open = false };
        job.Invoked = true;
        building.ToggleAnimalDoor(player);
        bool open = building.animalDoorOpen.Value;
        Finish(job, open ? "succeeded" : "unknown", open ? "opened" : "effect_unverified", new { door_open = open });
    }

    // The vanilla hopper and fish pond may consume the held object before returning a product.
    private static bool EmptyHands(Farmer player)
    {
        if (player.ActiveObject is null)
            return true;
        int slot = Enumerable.Range(0, player.maxItems.Value).FirstOrDefault(i => At(player.Items, i) is null or Tool, -1);
        if (slot < 0)
            return false;
        player.CurrentToolIndex = slot;
        return player.ActiveObject is null;
    }

    private void TakeHay(Job job, GameLocation location, Farmer player, SObject? hopper, JObject args)
    {
        var farm = Game1.getFarm();
        var house = (AnimalHouse)location;
        int before = farm.piecesOfHay.Value;
        int amount = Math.Min(Math.Min(house.animalsThatLiveHere.Count, before),
            house.animalLimit.Value - house.numberOfObjectsWithName("Hay"));
        if (hopper?.QualifiedItemId != "(BC)99" || amount <= 0 || !ReadInt(args["quantity"], out int limit)
            || amount > limit || Storage.Keep(player).Any(id => id is "(O)178" or "178"))
        {
            Finish(job, "failed", "hay_unavailable");
            return;
        }
        if (player.freeSpotsInInventory() < 1 || !EmptyHands(player))
        {
            Finish(job, "failed", "inventory_full");
            return;
        }
        int held = CountItem(player.Items, "(O)178");
        job.NavigationBefore = new { silo = before, inventory = held };
        job.Invoked = true;
        hopper.checkForAction(player);
        int gained = CountItem(player.Items, "(O)178") - held;
        int spent = before - farm.piecesOfHay.Value;
        bool ok = gained == amount && spent == amount;
        Finish(job, ok ? "succeeded" : "unknown", ok ? "completed" : "effect_unverified",
            new { silo = farm.piecesOfHay.Value, item_id = "(O)178", gained, spent });
    }

    private void CollectFarmOutput(Job job, GameLocation location, Farmer player, JObject args)
    {
        var tile = job.Request.Target;
        var (target, chest, id) = FarmOperations.OutputChests(location)
            .Single(c => c.Tile == tile && c.Id == ReadId(args["building_id"]));
        var building = location.getBuildingAt(target.ToVector2());
        bool hut = building is JunimoHut;
        void Take()
        {
            if (!FarmOperations.OutputChests(location).Any(c => c.Tile == target && c.Id == id && ReferenceEquals(c.Chest, chest))
                || !MatchFarmStack(chest.Items, args, out var item))
            {
                Finish(job, "failed", "slot_changed");
                return;
            }
            bool product = hut ? FarmCatalog.Category(item.QualifiedItemId) == "produce"
                : id == "grabber" ? item.Category is -5 or -6 or -18 || item.QualifiedItemId == "(O)107"
                : item.QualifiedItemId is "(O)245" or "(O)246" or "(O)423";
            if (!product || FarmDepot.Protected(item, Storage.Keep(player)))
            {
                Finish(job, "failed", "protected_item");
                return;
            }
            args["direction"] = "withdraw";
            TransferStacks(job, player, args, chest.Items, chest.GetActualCapacity());
            if (job.Invoked && id == "grabber" && location.Objects.TryGetValue(tile.ToVector2(), out var grabber))
                grabber.showNextIndex.Value = !chest.isEmpty();
        }
        // Only Junimo output has a network mutex updated by the building. Mill/auto-grabber use plain inventories.
        if (hut)
            WithFarmLock(job, location, player, chest.GetMutex(), Take);
        else if (chest.GetMutex().IsLocked())
            Finish(job, "failed", "container_locked");
        else
            Take();
    }

    private void LoadMill(Job job, Building mill, Farmer player, JObject args)
    {
        if (!MatchFarmStack(player.Items, args, out var item) || !ReadInt(args["source_slot"], out int slot)
            || !Quantity(args, item.Stack, out int amount) || amount != item.Stack
            || item.QualifiedItemId is not ("(O)262" or "(O)271" or "(O)284")
            || mill.GetBuildingChest("Input") is not { } input || !mill.IsValidObjectForChest(item, input)
            || input.GetMutex().IsLocked() || AvailableSpace(input.Items, 36, item) < amount)
        {
            Finish(job, "failed", "input_rejected");
            return;
        }
        string id = item.QualifiedItemId;
        int quality = item.Quality;
        int bag = Total(player.Items, id, quality);
        int stored = Total(input.Items, id, quality);
        job.NavigationBefore = new { item_id = id, inventory = bag, input = stored };
        player.CurrentToolIndex = slot;
        job.Invoked = true;
        bool accepted = mill.PerformBuildingChestAction("Input", player);
        int consumed = bag - Total(player.Items, id, quality);
        int added = Total(input.Items, id, quality) - stored;
        bool ok = accepted && consumed == amount && added == amount;
        Finish(job, ok ? "succeeded" : "unknown", ok ? "completed" : "effect_unverified",
            new { item_id = id, quality, consumed, added });
    }

    private void CollectFarmProduct(Job job, GameLocation location, Farmer player, JObject args, SObject? obj, Building? building)
    {
        var p = job.Request.Target;
        if (job.Request.Command == "slime_water")
        {
            var hutch = (SlimeHutch)location;
            if (p.X != 16 || p.Y is < 6 or > 9)
            {
                Finish(job, "failed", "not_water_trough");
                return;
            }
            if (hutch.waterSpots[p.Y - 6])
            {
                Finish(job, "succeeded", "already_satisfied", new { watered = true });
                return;
            }
            if (player.Items.OfType<WateringCan>().FirstOrDefault() is not { } can || can.WaterLeft <= 0 || player.Stamina < 2)
            {
                Finish(job, "failed", player.Stamina < 2 ? "energy_low" : "water_empty");
                return;
            }
            int water = can.WaterLeft;
            job.NavigationBefore = new { water, watered = false };
            player.CurrentToolIndex = player.Items.IndexOf(can);
            player.toolPower.Value = 0;
            job.Invoked = true;
            can.DoFunction(location, p.X * 64 + 32, p.Y * 64 + 32, 1, player);
            bool watered = hutch.waterSpots[p.Y - 6] && water - can.WaterLeft == (can.IsBottomless ? 0 : 1);
            Finish(job, watered ? "succeeded" : "unknown", watered ? "completed" : "effect_unverified",
                new { water = can.WaterLeft, watered });
            return;
        }
        if (job.Request.Command == "slime_collect")
        {
            if (obj?.QualifiedItemId != "(BC)56" || player.freeSpotsInInventory() < 1)
            {
                Finish(job, "failed", obj?.QualifiedItemId == "(BC)56" ? "inventory_full" : "output_changed");
                return;
            }
            int debris = location.debris.Count;
            job.Invoked = true;
            obj.checkForAction(player);
            bool removed = !location.Objects.ContainsKey(p.ToVector2());
            int dropped = location.debris.Count - debris;
            bool verified = removed && dropped > 0;
            Finish(job, verified ? "succeeded" : "unknown", verified ? "dropped" : "effect_unverified",
                new { removed, new_debris = dropped });
            return;
        }
        var pond = building as FishPond;
        Item? output = job.Request.Command == "pond_collect" ? pond?.output.Value : obj;
        if (output is null || output.QualifiedItemId != ReadId(args["item_id"])
            || !ReadInt(args["quality"], out int expected) || expected != output.Quality)
        {
            Finish(job, "failed", "output_changed");
            return;
        }
        if (AvailableSpace(player.Items, player.maxItems.Value, output) < output.Stack || !EmptyHands(player))
        {
            Finish(job, "failed", "inventory_full");
            return;
        }
        string itemId = output.QualifiedItemId;
        int count = CountItem(player.Items, itemId);
        int stack = output.Stack;
        job.NavigationBefore = new { item_id = itemId, quantity = count, stack };
        job.Invoked = true;
        if (pond is not null)
            pond.doAction(p.ToVector2(), player);
        else
            location.checkAction(new xTile.Dimensions.Location(p.X, p.Y), Game1.viewport, player);
        int gained = CountItem(player.Items, itemId) - count;
        bool collected = gained >= stack && (pond is not null ? pond.output.Value is null : !location.Objects.ContainsKey(p.ToVector2()));
        Finish(job, collected ? "succeeded" : "unknown", collected ? "completed" : "effect_unverified",
            new { item_id = itemId, gained });
    }
}
