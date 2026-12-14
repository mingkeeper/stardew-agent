using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.TerrainFeatures;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Objects;
using StardewValley.Tools;
using SObject = StardewValley.Object;

namespace AgentControl;

internal static class Homestead
{
    public static readonly string[] Commands =
        ["farm_clear", "farm_scythe", "farm_fill", "farm_fertilize", "farm_harvest", "machine_load", "machine_collect", "farm_ship",
         "farm_craft", "chest_place", "animal_pet", "animal_feed", "animal_collect", "farm_sleep", "farm_settle",
         "farm_build_order", "tool_upgrade_order", "tool_upgrade_collect"];

    public static bool NeedsTarget(string command)
        => command is not ("farm_craft" or "farm_settle" or "tool_upgrade_order" or "tool_upgrade_collect");

    public static string? ClearKind(SObject? obj, TerrainFeature? terrain, ResourceClump? clump)
        => obj switch
        {
            { } value when value.IsWeeds() => "weed",
            { } value when value.IsTwig() => "twig",
            { } value when value.IsBreakableStone() => "stone",
            { } value when value.IsSpawnedObject && value.isForage() => "forage",
            _ => terrain is Tree ? "tree" : terrain is Grass ? "weed" : clump?.parentSheetIndex.Value switch
            {
                600 or 602 => "tree",
                672 => "stone",
                _ => null,
            },
        };

    internal sealed record Clearance(string kind, string item_id, float energy);

    internal static Clearance? RouteClearance(GameLocation location, Farmer player, Point target,
        SObject? obj, TerrainFeature? terrain, ResourceClump? clump, bool? routePassable = null)
    {
        var point = target.ToVector2();
        var bounds = Control.RouteBounds(player, target);
        if (location is not Farm || player.isRidingHorse() || Game1.eventUp
            || obj is null || obj.GetType() != typeof(SObject)
            || obj.isPassable() || !obj.boundingBox.Value.Intersects(bounds)
            || terrain is not null || clump is not null
            || !location.isTilePassable(bounds, Game1.viewport)
            || location.doesTileHaveProperty(target.X, target.Y, "TemporaryBarrier", "Back") is not null
            || location.doesTileHaveProperty(target.X, target.Y, "Passable", "Back") is not null
            || (routePassable ?? Control.ObserveRoutePassable(location, player, target, obj)) != false
            || location.getBuildingAt(point) is not null
            || location.largeTerrainFeatures.Any(f => f.getBoundingBox().Intersects(bounds))
            || location.animals.Values.Any(animal => animal.GetBoundingBox().Intersects(bounds))
            || location.characters.Any(other => other.GetBoundingBox().Intersects(bounds))
            || location.furniture.Any(f => f.IntersectsForCollision(bounds))
            || location.CanRefillWateringCanOnTile(target.X, target.Y)
            || location.doesTileHaveProperty(target.X, target.Y, "Action", "Buildings") is not null
            || location.doesTileHaveProperty(target.X, target.Y, "TouchAction", "Back") is not null
            || location.isCollidingWithWarpOrDoor(bounds, player) is not null)
            return null;

        // Native farm litter only. Grass is a terrain feature and keeps its normal passage.
        string? kind = obj.ItemId switch
        {
            "674" or "675" or "676" or "677" or "678" or "679" or "784" or "785" or "786" when obj.IsWeeds() => "weed",
            "343" or "450" when obj.IsBreakableStone() => "stone",
            _ => null,
        };
        if (kind is null || ClearToolSlot(player, kind) is not int slot || player.Items[slot] is not Tool tool)
            return null;
        if (tool is Pickaxe pickaxe && obj.MinutesUntilReady > Math.Max(1, pickaxe.UpgradeLevel + 1))
            return null;
        // Match both the bridge's preflight and the most a native uncharged pickaxe swing can use.
        float energy = tool is Pickaxe ? Math.Max(ClearEnergy(player, tool), 2 - player.MiningLevel * 0.1f) : 0;
        return new Clearance(kind, tool.QualifiedItemId, energy);
    }

    internal static int? ClearToolSlot(Farmer player, string kind)
    {
        int slot = Enumerable.Range(0, player.Items.Count).FirstOrDefault(i => (kind, player.Items[i]) switch
        {
            ("weed", MeleeWeapon) => true,
            ("tree" or "twig", Axe) => true,
            ("stone", Pickaxe) => true,
            _ => false,
        }, -1);
        return slot < 0 ? null : slot;
    }

    internal static float ClearEnergy(Farmer player, Tool tool)
        => tool is MeleeWeapon ? 0 : Math.Max(0, 2 - player.ForagingLevel * 0.1f);

    public static string MachineState(SObject machine)
        => machine.heldObject.Value is null ? "idle" : machine.readyForHarvest.Value ? "ready" : "processing";
}

internal sealed partial class Control
{
    private void TickHomestead(Job job, GameLocation location, Farmer player)
    {
        var request = job.Request;
        if (request.Command is "farm_settle" or "farm_build_order" or "tool_upgrade_order" or "tool_upgrade_collect")
        {
            InvokeFarmMenu(job, location, player, JObject.Parse(request.ActionArgs!));
            return;
        }
        if (request.Map is not null && location.NameOrUniqueName != request.Map)
        {
            Cancel("map_changed");
            return;
        }
        if (request.Command == "farm_scythe" && location is not Farm)
        {
            Finish(job, "failed", "wrong_map");
            return;
        }
        if (job.Invoked && request.Command == "animal_collect")
        {
            VerifyAnimalCollect(job, player);
            return;
        }
        if (job.Scythe is { } swing && !player.UsingTool)
        {
            Finish(job, swing.HasCoverage ? "succeeded" : "failed",
                swing.HasCoverage ? "completed" : "swing_not_started");
            return;
        }
        if (job.Elapsed.ElapsedMilliseconds > 25000)
        {
            Finish(job, "failed", "movement_timeout");
            return;
        }
        if (Game1.activeClickableMenu is not null || Game1.eventUp || !Context.IsPlayerFree && !player.UsingTool)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (player.UsingTool || !player.CanMove)
            return;
        if (request.Command == "farm_craft")
        {
            Craft(job, location, player, JObject.Parse(request.ActionArgs!));
            return;
        }
        if (!InBounds(location, request.Target))
        {
            Finish(job, "failed", "out_of_bounds");
            return;
        }
        if (FollowRoute(job, player))
            return;
        var delta = request.Target - player.TilePoint;
        int direction = Array.IndexOf(Directions, delta);
        if (direction >= 0)
        {
            player.faceDirection(direction);
            InvokeHomestead(job, location, player, JObject.Parse(request.ActionArgs!));
            return;
        }
        if (player.controller is not null)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (++job.RouteAttempts > 3 || FindRoute(location, player, request.Target, adjacent: true, preferRoads: request.FarmWork) is not { } path)
        {
            Finish(job, "failed", "unreachable");
            return;
        }
        StartRoute(job, location, player, path);
    }

    private void InvokeHomestead(Job job, GameLocation location, Farmer player, JObject args)
    {
        if (job.Request.FarmWork && InvokeFarmWork(job, location, player, args))
            return;
        var target = job.Request.Target;
        var point = target.ToVector2();
        location.Objects.TryGetValue(point, out var obj);
        location.terrainFeatures.TryGetValue(point, out var terrain);
        switch (job.Request.Command)
        {
            case "farm_fill":
                FillCan(job, location, player);
                break;
            case "farm_fertilize":
                Fertilize(job, location, player, terrain as HoeDirt, args);
                break;
            case "farm_harvest":
                Harvest(job, location, player, terrain as HoeDirt);
                break;
            case "farm_clear":
                ClearTile(job, location, player, obj, terrain, (string?)args["obstacle"], (string?)args["route_clearance"]);
                break;
            case "farm_scythe":
                BeginScythe(job, location, player);
                break;
            case "chest_place":
                PlaceWoodenChest(job, location, player, obj, args);
                break;
            case "machine_load":
            case "machine_collect":
                OperateMachine(job, player, obj, args);
                break;
            case "farm_ship":
                Ship(job, location as Farm, player, args);
                break;
            case "animal_feed":
                FeedAnimalHouse(job, location, player, args);
                break;
            case "animal_pet":
            case "animal_collect":
                HandleAnimal(job, location, player, args);
                break;
            case "farm_sleep":
                Sleep(job, location, player, args);
                break;
        }
    }

    private void FillCan(Job job, GameLocation location, Farmer player)
    {
        Point target = job.Request.Target;
        if (!location.CanRefillWateringCanOnTile(target.X, target.Y))
        {
            Finish(job, "failed", "not_water_source");
            return;
        }
        int slot = player.CurrentToolIndex;
        if (At(player.Items, slot) is not WateringCan)
            slot = Enumerable.Range(0, player.Items.Count).FirstOrDefault(i => At(player.Items, i) is WateringCan, -1);
        if (At(player.Items, slot) is not WateringCan can)
        {
            Finish(job, "failed", "tool_missing");
            return;
        }

        int water = can.WaterLeft;
        job.NavigationBefore = new { water, slot };
        if (water >= can.waterCanMax)
        {
            Finish(job, "succeeded", "already_satisfied", job.NavigationBefore);
            return;
        }
        player.CurrentToolIndex = slot;
        job.Invoked = true;
        can.DoFunction(location, target.X * 64 + 32, target.Y * 64 + 32, 1, player);
        Finish(job, can.WaterLeft > water ? "succeeded" : "unknown",
            can.WaterLeft > water ? "completed" : "effect_unverified", new { water = can.WaterLeft, slot });
    }

    private void Fertilize(Job job, GameLocation location, Farmer player, HoeDirt? dirt, JObject args)
    {
        if (dirt is null)
        {
            Finish(job, "failed", "not_tilled");
            return;
        }
        bool stackMatches = MatchSlot(player.Items, args, out int slot, out Item item);
        string? applied = ItemRegistry.QualifyItemId(dirt.fertilizer.Value);
        if (ReadId(args["item_id"]) is { } requested && applied == requested)
        {
            job.NavigationBefore = new { fertilizer = dirt.fertilizer.Value, quantity = stackMatches ? item.Stack : 0 };
            Finish(job, "succeeded", "already_satisfied", job.NavigationBefore);
            return;
        }
        if (!stackMatches || item is not SObject fertilizer || item.Category != SObject.fertilizerCategory)
        {
            Finish(job, "failed", "fertilizer_missing");
            return;
        }
        int before = item.Stack;
        string id = item.QualifiedItemId;
        job.NavigationBefore = new { fertilizer = dirt.fertilizer.Value, quantity = before };
        if (!dirt.CanApplyFertilizer(id))
        {
            Finish(job, "failed", "fertilizer_rejected", job.NavigationBefore);
            return;
        }
        PlaceSelectedItem(job, location, player, slot, fertilizer);
        int after = At(player.Items, slot)?.Stack ?? 0;
        bool verified = ItemRegistry.QualifyItemId(dirt.fertilizer.Value) == id && before - after == 1;
        Finish(job, verified ? "succeeded" : job.NativeAccepted ? "unknown" : "failed",
            verified ? "completed" : job.NativeAccepted ? "effect_unverified" : "fertilizer_rejected",
            new { fertilizer = dirt.fertilizer.Value, quantity = after });
    }

    private static void PlaceSelectedItem(Job job, GameLocation location, Farmer player, int slot, SObject item)
    {
        var point = job.Request.Target;
        player.CurrentToolIndex = slot;
        job.Invoked = true;
        job.NativeAccepted = Utility.tryToPlaceItem(location, item, point.X * 64 + 32, point.Y * 64 + 32);
    }

    private void Harvest(Job job, GameLocation location, Farmer player, HoeDirt? dirt)
    {
        if (dirt?.crop is not { dead.Value: false } crop || !dirt.readyForHarvest())
        {
            Finish(job, "failed", "not_mature");
            return;
        }

        bool scythe = crop.GetHarvestMethod() == StardewValley.GameData.Crops.HarvestMethod.Scythe;
        if (scythe)
        {
            int slot = Enumerable.Range(0, player.Items.Count)
                .FirstOrDefault(i => At(player.Items, i) is MeleeWeapon weapon && weapon.isScythe(), -1);
            if (slot < 0)
            {
                Finish(job, "failed", "harvest_tool_required");
                return;
            }
            player.CurrentToolIndex = slot;
        }

        // Native wild onions create the item in Crop.harvest without setting indexOfHarvest.
        string id = crop.forageCrop.Value && crop.whichForageCrop.Value == Crop.forageCrop_springOnionID
            ? "(O)399" : ItemRegistry.QualifyItemId(crop.indexOfHarvest.Value);
        int before = CountItem(player.Items, id);
        int debris = location.debris.Count;
        job.NavigationBefore = new { item_id = id, quantity = before, mature = true };
        job.Invoked = true;
        Point point = job.Request.Target;
        if (scythe)
        {
            if (crop.harvest(point.X, point.Y, dirt, null, true))
                dirt.destroyCrop(true);
        }
        else
            dirt.performUseAction(point.ToVector2());

        int after = CountItem(player.Items, id);
        int dropped = Math.Max(0, location.debris.Count - debris);
        bool stillMature = dirt.crop == crop && dirt.readyForHarvest();
        bool verified = !stillMature && (after > before || scythe && dropped > 0);
        bool unchanged = after == before && dropped == 0 && stillMature;
        Finish(job, verified ? "succeeded" : unchanged ? "failed" : "unknown",
            verified ? "completed" : unchanged ? "harvest_not_collected" : "effect_unverified",
            new { item_id = id, quantity = after, mature = stillMature, new_debris = dropped });
    }

    private static int CountItem(IEnumerable<Item> inventory, string id)
        => inventory.Where(item => item?.QualifiedItemId == id).Sum(item => item.Stack);

    private void ClearTile(Job job, GameLocation location, Farmer player, SObject? obj, TerrainFeature? terrain, string? obstacle, string? routeClearance)
    {
        var target = job.Request.Target;
        var point = target.ToVector2();
        var clump = location.resourceClumps.FirstOrDefault(candidate => candidate.occupiesTile(target.X, target.Y));
        string? actual = Homestead.ClearKind(obj, terrain, clump);
        var clearance = routeClearance is null ? null : Homestead.RouteClearance(location, player, target, obj, terrain, clump);
        if (actual is null || actual != obstacle || routeClearance is not null && clearance?.kind != routeClearance)
        {
            Finish(job, "failed", "obstacle_mismatch", new { obstacle = actual });
            return;
        }

        if (clearance is not null && player.Stamina < clearance.energy)
        {
            Finish(job, "failed", "energy_low");
            return;
        }

        var grass = actual == "weed" && obj?.IsWeeds() != true ? terrain as Grass : null;
        var before = InventoryAmounts(player);
        int debris = location.debris.Count;
        job.NavigationBefore = new { obstacle = actual, debris };
        if (actual == "forage")
        {
            if (obj is null || AvailableSpace(player.Items, player.maxItems.Value, obj) < obj.Stack)
            {
                Finish(job, "failed", "inventory_full", job.NavigationBefore);
                return;
            }
            job.Invoked = true;
            location.checkAction(new xTile.Dimensions.Location(target.X, target.Y), Game1.viewport, player);
        }
        else
        {
            if (Homestead.ClearToolSlot(player, actual) is not int slot || player.Items[slot] is not Tool tool)
            {
                Finish(job, "failed", "tool_missing");
                return;
            }
            if (tool is not MeleeWeapon && player.Stamina < Homestead.ClearEnergy(player, tool))
            {
                Finish(job, "failed", "energy_low");
                return;
            }
            if (clump is not null && tool.UpgradeLevel < ClumpToolLevel(clump))
            {
                Finish(job, "failed", "tool_level_low");
                return;
            }
            player.CurrentToolIndex = slot;
            player.toolPower.Value = 0;
            job.Invoked = true;
            if (tool is MeleeWeapon weapon)
            {
                // The native swing visits multiple tiles. Apply its weed hit only to the requested tile.
                weapon.lastUser = player;
                if (grass is not null)
                {
                    if (grass.performToolAction(weapon, 0, point))
                        location.terrainFeatures.Remove(point);
                }
                else if (obj?.performToolAction(weapon) == true)
                {
                    location.Objects.Remove(point);
                }
            }
            else
            {
                using var woodCapture = !Context.IsMultiplayer && (actual is "tree" or "twig")
                    ? WoodProvenance.CaptureClear(location, target, job.Request.Id, actual == "twig" ? "branch" : "tree", actual == "tree" ? terrain as Tree : null)
                    : null;
                tool.DoFunction(location, target.X * 64 + 32, target.Y * 64 + 32, 1, player);
            }
        }
        bool removed = grass is not null ? !location.terrainFeatures.ContainsKey(point)
            : obj is not null ? !location.Objects.ContainsKey(point)
            : clump is not null ? !location.resourceClumps.Contains(clump) : !location.terrainFeatures.ContainsKey(point);
        var after = InventoryAmounts(player);
        var picked = after.Where(pair => pair.Value > before.GetValueOrDefault(pair.Key))
            .ToDictionary(pair => pair.Key, pair => pair.Value - before.GetValueOrDefault(pair.Key));
        Finish(job, removed ? "succeeded" : "partial", removed ? "completed" : "obstacle_remains",
            new { cleared = removed, picked_up = picked, new_debris = Math.Max(0, location.debris.Count - debris) });
    }

    private static Dictionary<string, int> InventoryAmounts(Farmer player)
        => player.Items.Where(item => item is not null).GroupBy(item => item.QualifiedItemId)
            .ToDictionary(group => group.Key, group => group.Sum(item => item.Stack));

    private static int ClumpToolLevel(ResourceClump clump)
        => clump.parentSheetIndex.Value switch { 600 => 1, 602 or 672 => 2, _ => 0 };

    private void OperateMachine(Job job, Farmer player, SObject? machine, JObject args)
    {
        if (machine is null || machine.QualifiedItemId != ReadId(args["machine_id"]) || machine.GetMachineData() is null)
        {
            Finish(job, "failed", "machine_mismatch");
            return;
        }
        string state = Homestead.MachineState(machine);
        job.NavigationBefore = new { state, minutes = machine.MinutesUntilReady };
        if (job.Request.Command == "machine_load")
        {
            if (state != "idle")
            {
                Finish(job, "failed", "machine_occupied", job.NavigationBefore);
                return;
            }
            if (!MatchSlot(player.Items, args, out int slot, out Item item))
            {
                Finish(job, "failed", "item_mismatch");
                return;
            }
            int quantity = item.Stack;
            player.CurrentToolIndex = slot;
            job.Invoked = true;
            bool accepted = machine.performObjectDropInAction(item, false, player);
            if (item.Stack <= 0 && At(player.Items, slot) == item)
                SetSlot(player.Items, slot, null!);
            int consumed = quantity - (At(player.Items, slot)?.Stack ?? 0);
            string after = Homestead.MachineState(machine);
            bool verified = after != "idle" && consumed > 0;
            Finish(job, verified ? "succeeded" : accepted || after != state || consumed != 0 ? "unknown" : "failed",
                verified ? "completed" : accepted || after != state || consumed != 0 ? "effect_unverified" : "input_rejected",
                new { state = after, minutes = machine.MinutesUntilReady, consumed, item_id = item.QualifiedItemId });
            return;
        }

        if (state != "ready" || machine.heldObject.Value is not { } output)
        {
            Finish(job, "failed", state == "idle" ? "machine_empty" : "machine_not_ready", job.NavigationBefore);
            return;
        }
        if (AvailableSpace(player.Items, player.maxItems.Value, output) < output.Stack)
        {
            Finish(job, "failed", "inventory_full", job.NavigationBefore);
            return;
        }
        string id = output.QualifiedItemId;
        int quality = output.Quality;
        int expected = output.Stack;
        int before = Total(player.Items, id, quality);
        job.Invoked = true;
        machine.checkForAction(player);
        int gained = Total(player.Items, id, quality) - before;
        string final = Homestead.MachineState(machine);
        bool success = gained == expected && (machine.heldObject.Value != output || final != "ready");
        Finish(job, success ? "succeeded" : "unknown", success ? "completed" : "effect_unverified",
            new { state = final, item_id = id, quality, gained });
    }

    private void PlaceWoodenChest(Job job, GameLocation location, Farmer player, SObject? occupant, JObject args)
    {
        const string chestId = "(BC)130";
        if (occupant is not null)
        {
            Finish(job, "failed", "placement_blocked");
            return;
        }
        if (!MatchSlot(player.Items, args, out int slot, out var item) || item is not SObject chest || chest.QualifiedItemId != chestId)
        {
            Finish(job, "failed", "source_changed");
            return;
        }
        var tile = job.Request.Target;
        int x = tile.X * Game1.tileSize + Game1.tileSize / 2;
        int y = tile.Y * Game1.tileSize + Game1.tileSize / 2;
        if (!Utility.playerCanPlaceItemHere(location, chest, x, y, player))
        {
            Finish(job, "failed", "placement_blocked");
            return;
        }

        int before = chest.Stack;
        job.NavigationBefore = new { item_id = chestId, source_slot = slot, quantity = before };
        job.Invoked = true;
        bool placed = chest.placementAction(location, x, y, player);
        location.Objects.TryGetValue(tile.ToVector2(), out var result);
        if (!placed && result is null)
        {
            Finish(job, "failed", "placement_blocked");
            return;
        }
        bool storageChest = result is Chest { QualifiedItemId: chestId, SpecialChestType: Chest.SpecialChestTypes.None } container
            && Economy.IsChest(container);
        bool canDeduct = placed && storageChest && ReferenceEquals(At(player.Items, slot), chest) && chest.Stack == before;
        if (canDeduct)
            DeductPlayer(player, slot, chest, 1);
        int after = At(player.Items, slot) is { QualifiedItemId: chestId } remaining ? remaining.Stack : 0;
        bool verified = canDeduct && before - after == 1;
        Finish(job, verified ? "succeeded" : "unknown", verified ? "chest_placed" : "placement_not_verified", new
        {
            item_id = chestId, source_slot = slot, quantity = after,
            object_id = storageChest ? $"chest:{tile.X}:{tile.Y}" : null,
        });
    }

    private void Ship(Job job, Farm? farm, Farmer player, JObject args)
    {
        if (!RequireDay(job, args))
            return;
        if (farm is null || (!job.Request.FarmWork && farm.GetStarterShippingBinLocation() != job.Request.Target.ToVector2()))
        {
            Finish(job, "failed", "shipping_bin_mismatch");
            return;
        }
        if (!MatchSlot(player.Items, args, out int slot, out Item item)
            || !Quantity(args, 999, out int quantity) || item.Stack < quantity)
        {
            Finish(job, "failed", "item_mismatch");
            return;
        }
        if (item is not SObject { } shippable || !shippable.canBeShipped())
        {
            Finish(job, "failed", "item_not_shippable");
            return;
        }

        string id = item.QualifiedItemId;
        int quality = item.Quality;
        var bin = farm.getShippingBin(player);
        int before = Total(player.Items, id, quality);
        int shippedBefore = Total(bin, id, quality);
        if (!ReadInt(args["expected_shipped"], out int expected) || expected != shippedBefore)
        {
            Finish(job, "failed", "shipping_changed", new { item_id = id, quality, shipped = shippedBefore });
            return;
        }
        job.NavigationBefore = new { item_id = id, quality, inventory = before, shipped = shippedBefore };
        job.Invoked = true;
        if (item.Stack == quantity)
            farm.shipItem(item, player);
        else
        {
            var part = item.getOne();
            part.Stack = quantity;
            DeductPlayer(player, slot, item, quantity);
            farm.shipItem(part, player);
        }
        int after = Total(player.Items, id, quality);
        int shipped = Total(bin, id, quality);
        bool verified = before - after == quantity && shipped - shippedBefore == quantity;
        Finish(job, verified ? "succeeded" : "unknown", verified ? "completed" : "effect_unverified",
            new { item_id = id, quality, inventory = after, shipped, quantity = shipped - shippedBefore });
    }
}
