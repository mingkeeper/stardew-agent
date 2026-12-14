using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Buildings;
using StardewValley.Characters;
using StardewValley.GameData.Machines;
using StardewValley.Menus;
using StardewValley.Network;
using StardewValley.Objects;
using StardewValley.TerrainFeatures;
using SObject = StardewValley.Object;

namespace AgentControl;

internal sealed partial class Control
{
    // Called at admission and again after walking, including inside delayed native lock callbacks.
    private static string? FarmWorkBlock(Request request, GameLocation location, Farmer player)
    {
        var farm = Game1.getFarm();
        if (FarmOperations.Block(farm) is { } block)
            return block;
        if (player.isRidingHorse() && request.Command != "horse_dismount" || player.currentLocation != location
            || Game1.eventUp || Game1.activeClickableMenu is not null)
            return "player_busy";
        var args = JObject.Parse(request.ActionArgs!);
        if (!ReadInt(args["day"], out int day) || day != Game1.Date.TotalDays)
            return "stale_day";
        Point tile = request.Target;
        if (location.NameOrUniqueName != request.Map || !InBounds(location, tile))
            return "wrong_map";
        if (Context.IsMultiplayer && request.Command is not ("depot_deposit" or "depot_withdraw")
            && location.farmers.Any(other => !ReferenceEquals(other, player)
                && Math.Max(Math.Abs(other.TilePoint.X - tile.X), Math.Abs(other.TilePoint.Y - tile.Y)) <= 2))
            return "farm_target_busy";
        Vector2 point = tile.ToVector2();
        location.Objects.TryGetValue(point, out var obj);
        var building = location is Farm ? farm.getBuildingAt(point) : null;
        bool Bound(string type) => building is not null && !building.isUnderConstruction()
            && building.id.Value.ToString("N") == ReadId(args["building_id"]) && building.buildingType.Value == type;
        bool allowed = request.Command switch
        {
            "depot_expand" or "depot_deposit" or "depot_withdraw" => location is Farm && FarmLayout.Slots.Contains(tile),
            "farm_clear" or "farm_till" or "farm_fertilize" or "farm_plant" or "farm_water" or "farm_harvest"
                => FarmOperations.Beds(location, tile) && building is null
                    && !location.largeTerrainFeatures.Any(feature => feature.Tile == point),
            "farm_fill" => (location is Farm && FarmLayout.Water(farm, tile) || location.NameOrUniqueName == "Greenhouse")
                && location.CanRefillWateringCanOnTile(tile.X, tile.Y),
            "animal_door" => building is not null && Bound(building.buildingType.Value)
                && FarmLayout.BuildingZone(building)?.kind is "barn" or "coop"
                && tile == new Point(building.tileX.Value, building.tileY.Value) + building.animalDoor.Value,
            "animal_pet" or "animal_collect" => (location is Farm || location is AnimalHouse)
                && long.TryParse(ReadId(args["animal_id"]), out long id) && location.Animals.TryGetValue(id, out var animal)
                && animal.home is { } home && FarmLayout.BuildingZone(home)?.kind is "barn" or "coop",
            "animal_feed" or "hay_take" => location is AnimalHouse && FarmOperations.Interior(location) is "barn" or "coop",
            "ground_collect" => obj is not null && FarmOperations.GroundProduct(location, obj),
            "slime_water" or "slime_collect" => location is SlimeHutch && FarmOperations.Interior(location) == "slime",
            "pond_collect" => Bound("Fish Pond") && FarmLayout.BuildingZone(building!) is not null,
            "output_collect" => FarmOperations.OutputChests(location).Any(c => c.Tile == tile && c.Id == ReadId(args["building_id"])),
            "mill_load" => Bound("Mill") && FarmLayout.BuildingZone(building!) is not null
                && tile == new Point(building!.tileX.Value + 1, building.tileY.Value + 1),
            "machine_collect" or "machine_load" => obj is not null && FarmOperations.Machine(location, tile, obj),
            "farm_ship" => Bound("Shipping Bin"),
            "shrine_note" => location is Farm && tile == farm.GetGrandpaShrinePosition(),
            "obelisk_use" => building is not null && Bound(building.buildingType.Value)
                && FarmOperations.ObeliskDestination(building) is { } destination && destination == ReadId(args["destination"]),
            "horse_mount" => location is Farm && HorseAt(farm, player, tile, args) is not null,
            "horse_dismount" => location is Farm && player.mount is { } horse && FarmOperations.OwnedHorse(farm, horse, player)
                && horse.HorseId.ToString("N") == ReadId(args["horse_id"]) && player.TilePoint == tile,
            _ => false,
        };
        if (!allowed)
            return "farm_target_changed";
        if (request.Command == "farm_clear")
        {
            location.terrainFeatures.TryGetValue(point, out var feature);
            if (feature is Tree tree && (tree.tapped.Value || obj is not null)
                || location.resourceClumps.Any(c => c.occupiesTile(tile.X, tile.Y)
                    && !FarmLayout.Fields.Any(zone => zone.Contains(c.Tile.ToPoint()) && zone.Contains(
                        c.Tile.ToPoint() + new Point(c.width.Value - 1, c.height.Value - 1)))))
                return "protected_obstacle";
        }
        if (request.Command == "farm_plant")
        {
            args["item_id"] = request.Seed;
            if (!MatchFarmStack(player.Items, args, out var seed) || seed is not SObject)
                return "seed_missing";
            if (FarmDepot.Protected(seed, Storage.Keep(player)))
                return "protected_item";
        }
        if (request.Command == "machine_collect"
            && location.Objects.TryGetValue(point - Vector2.UnitY, out var hopper) && hopper.QualifiedItemId == "(BC)275")
            return "automatic_input_unverified";
        if (request.Command is "farm_fertilize" or "animal_feed" or "machine_load" or "mill_load" or "farm_ship"
            or "depot_deposit" or "depot_expand")
        {
            if (!MatchFarmStack(player.Items, args, out var item))
                return "slot_changed";
            if (FarmDepot.Protected(item, Storage.Keep(player)))
                return "protected_item";
        }
        return null;
    }

    private static bool MatchFarmStack(IList<Item> inventory, JObject args, out Item item)
        => MatchSlot(inventory, args, out _, out item) && ReadInt(args["stack"], out int stack) && item.Stack == stack
            && FarmDepot.StackId(item) == ReadId(args["stack_id"]);

    // True when handled here. Existing P3/P6 actions retain their native postconditions and receipts.
    private bool InvokeFarmWork(Job job, GameLocation location, Farmer player, JObject args)
    {
        var request = job.Request;
        if (FarmWorkBlock(request, location, player) is { } block)
        {
            Finish(job, "failed", block);
            return true;
        }
        var tile = request.Target;
        location.Objects.TryGetValue(tile.ToVector2(), out var obj);
        var building = location.getBuildingAt(tile.ToVector2());
        switch (request.Command)
        {
            case "shrine_note":
                var farm = (Farm)location;
                if (farm.hasSeenGrandpaNote)
                {
                    Finish(job, "succeeded", "already_satisfied", new { note_seen = true });
                    break;
                }
                job.Invoked = true;
                farm.checkAction(new xTile.Dimensions.Location(tile.X, tile.Y), Game1.viewport, player);
                bool read = farm.hasSeenGrandpaNote && Game1.activeClickableMenu is LetterViewerMenu;
                Finish(job, read ? "succeeded" : "unknown", read ? "letter_opened" : "effect_unverified",
                    new { note_seen = read });
                break;
            case "obelisk_use":
                if (!EmptyHands(player) || building!.isTilePassable(tile.ToVector2()))
                {
                    Finish(job, "failed", "interaction_unavailable");
                    break;
                }
                job.Invoked = true;
                if (!building.doAction(tile.ToVector2(), player))
                    Finish(job, "unknown", "warp_unverified");
                else
                    WaitForSpecial(job, 12000, (map, farmer) => map.NameOrUniqueName == ReadId(args["destination"])
                        && !Game1.isWarping && CompleteSpecial(job, "arrived", map, farmer));
                break;
            case "horse_mount":
                var horse = HorseAt((Farm)location, player, tile, args)!;
                WithFarmLock(job, location, player, horse.mutex, () =>
                {
                    int slot = Enumerable.Range(0, player.maxItems.Value).FirstOrDefault(i => At(player.Items, i) is null or Tool, -1);
                    if (slot < 0 || !ReferenceEquals(horse, HorseAt((Farm)location, player, tile, args)))
                    {
                        Finish(job, "failed", "horse_changed");
                        return;
                    }
                    player.CurrentToolIndex = slot;
                    job.Invoked = true;
                    if (!horse.checkAction(player, location))
                        Finish(job, "unknown", "mount_unverified");
                    else
                        WaitForSpecial(job, 3500, (map, farmer) => ReferenceEquals(farmer.mount, horse) && !farmer.isAnimatingMount
                            && CompleteSpecial(job, "mounted", map, farmer));
                });
                break;
            case "farm_till" or "farm_plant" or "farm_water":
                InvokeFarming(job, location, player);
                break;
            case "depot_expand":
                WithFarmLock(job, location, player, player.team.buildLock, () => ExpandDepot(job, (Farm)location, player, args));
                break;
            case "depot_deposit" or "depot_withdraw":
                DepotTransfer(job, (Farm)location, player, args);
                break;
            case "machine_load":
                if (obj?.GetMachineData() is not { } data || data.AdditionalConsumedItems?.Count > 0
                    || !MatchFarmStack(player.Items, args, out var input) || !ReadInt(args["quantity"], out int quantity)
                    || !MachineDataUtility.TryGetMachineOutputRule(obj, data, MachineOutputTrigger.ItemPlacedInMachine,
                        input, player, location, out _, out var trigger, out _, out _) || trigger.RequiredCount != quantity)
                    Finish(job, "failed", "input_rejected");
                else
                    return false;
                break;
            case "machine_collect":
                if (obj?.heldObject.Value?.QualifiedItemId != ReadId(args["output_id"]))
                    Finish(job, "failed", "output_changed");
                else
                    return false;
                break;
            case "output_collect":
                CollectFarmOutput(job, location, player, args);
                break;
            case "mill_load":
                LoadMill(job, building!, player, args);
                break;
            case "animal_door":
                OpenAnimalDoor(job, (Farm)location, player, building!);
                break;
            case "hay_take":
                TakeHay(job, location, player, obj, args);
                break;
            case "ground_collect" or "slime_collect" or "slime_water" or "pond_collect":
                CollectFarmProduct(job, location, player, args, obj, building);
                break;
            default:
                return false;
        }
        return true;
    }

    private static Horse? HorseAt(Farm farm, Farmer player, Point tile, JObject args)
        => farm.characters.OfType<Horse>().FirstOrDefault(horse => horse.TilePoint == tile && horse.rider is null
            && horse.HorseId.ToString("N") == ReadId(args["horse_id"]) && FarmOperations.OwnedHorse(farm, horse, player));

    private void WithFarmLock(Job job, GameLocation location, Farmer player, NetMutex mutex, Action perform)
    {
        if (mutex.IsLocked())
        {
            Finish(job, "failed", "container_locked");
            return;
        }
        job.FarmLockPending = true;
        job.WaitUntil = Environment.TickCount64 + 2500;
        mutex.RequestLock(() =>
        {
            try
            {
                if (!ReferenceEquals(active, job))
                    return;
                if (!mutex.IsLockHeld() || job.Request.Epoch != Epoch || Environment.TickCount64 >= job.Lease
                    || Environment.TickCount64 >= job.WaitUntil || !Context.IsWorldReady || !Context.IsPlayerFree
                    || !ReferenceEquals(Game1.currentLocation, location) || !ReferenceEquals(Game1.player, player)
                    || !Directions.Contains(job.Request.Target - player.TilePoint))
                    Finish(job, "failed", "lock_expired");
                else if (FarmWorkBlock(job.Request, location, player) is { } block)
                    Finish(job, "failed", block);
                else
                    perform();
            }
            catch (Exception error)
            {
                if (ReferenceEquals(active, job))
                    Cancel("action_error");
                Monitor?.Log($"Farm lock callback: {error}", LogLevel.Error);
            }
            finally
            {
                // A mounted horse retains its native rider lock until the game dismounts it.
                if (mutex.IsLockHeld() && !(job.Request.Command == "horse_mount" && job.VerifySpecial is not null))
                    mutex.ReleaseLock();
            }
        }, () =>
        {
            if (ReferenceEquals(active, job))
                Finish(job, "failed", "container_locked");
        });
    }
}
