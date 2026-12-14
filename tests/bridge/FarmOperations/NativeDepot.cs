using System.Reflection;
using System.Runtime.CompilerServices;
using Microsoft.Xna.Framework;
using Netcode;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Audio;
using StardewValley.Buildings;
using StardewValley.GameData.BigCraftables;
using StardewValley.GameData.Buildings;
using StardewValley.GameData.Objects;
using StardewValley.Inventories;
using StardewValley.ItemTypeDefinitions;
using StardewValley.Network;
using StardewValley.Objects;
using StardewValley.TerrainFeatures;
using SObject = StardewValley.Object;

internal static class NativeDepot
{
    public static void Check(string dll, Farm farm, Dictionary<string, ObjectData> objects,
        Dictionary<string, BigCraftableData> machines, Dictionary<string, BuildingData> buildings)
    {
        var mod = Assembly.LoadFrom(dll);
        var depot = mod.GetType("AgentControl.FarmDepot")!;
        var type = mod.GetType("AgentControl.Control")!;
        const BindingFlags statics = BindingFlags.Static | BindingFlags.NonPublic;
        object? Call(string name, params object[] args) => depot.GetMethod(name, statics)!.Invoke(null, args);

        Game1.game1 = (Game1)RuntimeHelpers.GetUninitializedObject(typeof(Game1));
        GameRunner.instance = (GameRunner)RuntimeHelpers.GetUninitializedObject(typeof(GameRunner));
        GameRunner.instance.gameInstances = new List<Game1> { Game1.game1 };
        Game1.netWorldState = new NetRoot<NetWorldState>(new NetWorldState());
        Game1.game1.instanceGameLocation = farm;
        Game1.game1._locations = new List<GameLocation> { farm };
        Game1._locationLookup = new Dictionary<string, GameLocation>();
        Game1.objectData = objects;
        // This runner has no localized text manager or graphics device.
        objects["24"].DisplayName = objects["24"].Description = "Parsnip";
        Game1.bigCraftableData = machines;
        Game1.buildingData = buildings;
        Game1.locationContextData = new Dictionary<string, StardewValley.GameData.LocationContexts.LocationContextData>();
        Game1.netWorldState.Value.GetWeatherForLocation("Default");
        Game1.locationContextData["Default"] = new();
        farm.IsOutdoors = true;
        ItemRegistry.AddTypeDefinition(new ObjectDataDefinition());
        ItemRegistry.AddTypeDefinition(new BigCraftableDataDefinition());
        var farmer = (Farmer)RuntimeHelpers.GetUninitializedObject(typeof(Farmer));
        Set(typeof(Game1), null, "_player", farmer);
        farmer.stats = new Stats();
        Set(typeof(Farmer), farmer, "netItems", new NetRef<Inventory>(new Inventory()));
        Set(typeof(Farmer), farmer, "currentToolIndex", new NetInt(1));
        Set(typeof(Farmer), farmer, "maxItems", new NetInt(12));
        Set(typeof(Farmer), farmer, "netStamina", new NetFloat(100));
        Set(typeof(Farmer), farmer, "netGender", new NetEnum<Gender>());
        Set(typeof(Farmer), farmer, "craftingRecipes", new NetStringDictionary<int, NetInt>());
        var team = (FarmerTeam)RuntimeHelpers.GetUninitializedObject(typeof(FarmerTeam));
        Set(typeof(FarmerTeam), team, "<NetFields>k__BackingField", new NetFields("team"));
        Set(typeof(FarmerTeam), team, "useSeparateWallets", new NetBool(false));
        Set(typeof(FarmerTeam), team, "buildLock", new NetMutex());
        team.specialOrders = new();
        farmer.teamRoot = new NetRoot<FarmerTeam>(team);
        Set(typeof(Farmer), farmer, "uniqueMultiplayerID", new NetLong(42));
        Set(typeof(Character), farmer, "currentLocationRef", new NetLocationRef(farm));
        Set(typeof(Character), farmer, "<modData>k__BackingField", new StardewValley.Mods.ModDataDictionary());
        Game1.year = 1;
        Game1.dayOfMonth = 1;
        Set(typeof(Farmer), farmer, "netMount", new NetRef<StardewValley.Characters.Horse>());
        Set(typeof(Character), farmer, "position", new NetPosition(new NetVector2(new Vector2(69, 21) * 64)));
        Set(typeof(Character), farmer, "sprite", new NetRef<AnimatedSprite>(
            (FarmerSprite)RuntimeHelpers.GetUninitializedObject(typeof(FarmerSprite))));
        Set(typeof(Character), farmer, "cachedStandingPixel", new Point(69 * 64 + 32, 21 * 64 + 40));

        var tile = new Point(69, 20);
        var spare = new Point(70, 20);
        var west = new Point(61, 20);
        var chest = new Chest { ItemId = "130" };
        chest.playerChest.Value = true;
        farm.Objects.Add(tile.ToVector2(), chest);
        Require(Call("Read", farm, tile) is null, "Unmarked empty chest adopted.");
        Call("Mark", chest, tile, "materials");
        Require(Call("Read", farm, tile) is not null, "Could not recover a marked chest.");
        farm.Objects.Remove(tile.ToVector2());
        farm.Objects.Add(spare.ToVector2(), chest);
        Require(Call("Read", farm, spare) is null, "A moved chest was silently re-adopted.");
        farm.Objects.Remove(spare.ToVector2());
        farm.Objects.Add(west.ToVector2(), chest);
        Call("Mark", chest, west, "materials");
        Require(Call("Read", farm, west) is null, "Left zone admitted a marked chest.");
        farm.Objects.Remove(west.ToVector2());
        Point[] Candidates(string group, Point[] existing, Point[] allowed)
            => ((IEnumerable<Point>)Call("Candidates", group, existing, allowed)!).ToArray();
        Require(Candidates("materials", [], [west, spare, tile])[0] == tile, "Incorrect category anchor.");
        Require(Candidates("materials", [tile], [new Point(71, 20), west, spare]).SequenceEqual(new[] { spare }),
            "An expansion left its aisle or ceased to be adjacent.");
        Require(!Candidates("materials", [tile], [west, new Point(69, 21), new Point(71, 20)]).Any(),
            "Full row overflowed into a reserved slot.");
        var fruit = new SObject { ItemId = "24", Stack = 9, Quality = 2 };
        var normal = new SObject { ItemId = "24", Stack = 987 };
        var gold = new SObject { ItemId = "24", Stack = 992, Quality = 2 };
        farmer.Items.Add(fruit);
        var stock = new Inventory { normal, gold };
        Require((int)Call("MergeRoom", stock, fruit)! == 7, "Different qualities merged.");
        Require((bool)Call("Protected", fruit, new[] { "(O)24" })!, "Permanent keep ignored.");
        fruit.questItem.Value = true;
        Require((bool)Call("Protected", fruit, Array.Empty<string>())!, "Quest item allowed.");
        fruit.questItem.Value = false;

        var controller = Activator.CreateInstance(type, nonPublic: true)!;
        var handle = type.GetMethod("Handle")!;
        var active = type.GetField("active", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var transfer = type.GetMethod("TransferStacks", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var payload = new JObject
        {
            ["op"] = "chest_transfer", ["owner"] = "headless", ["operation_id"] = "merge", ["session_id"] = "test",
            ["control_epoch"] = 0, ["poll"] = false,
            ["target"] = new JObject { ["map_id"] = "Farm", ["x"] = tile.X, ["y"] = tile.Y },
            ["action_args"] = new JObject { ["source_slot"] = 0, ["item_id"] = "(O)24", ["quality"] = 2,
                ["quantity"] = 9, ["direction"] = "deposit" },
        };
        JObject Submit() => JObject.FromObject(handle.Invoke(controller, new object[] { payload, "test" })!);
        Require((string?)Submit()["status"] == "running", "The real queue rejected a valid request.");
        transfer.Invoke(controller, new[] { active.GetValue(controller), farmer, payload["action_args"], stock, 36 });
        payload["poll"] = true;
        var receipt = Submit();
        Require((string?)receipt["status"] == "succeeded" && (int?)receipt["after"]?["quantity"] == 9
            && farmer.Items[0] is null && normal.Stack == 987 && gold.Stack == 999 && stock[2].Stack == 2,
            "Native stack transfer did not merge before filling a new slot.");
        Require(JToken.DeepEquals(receipt, Submit()), "Polling repeated a transfer.");
        payload["op"] = "farm_work";
        payload["operation_id"] = "west";
        payload["poll"] = false;
        payload["target"]!["x"] = west.X;
        payload["action_args"] = new JObject { ["task"] = "depot_expand", ["day"] = Game1.Date.TotalDays };
        Require((string?)Submit()["reason"] == "farm_target_changed", "Bridge accepted an expansion in the left zone.");
        payload["operation_id"] = "stale";
        payload["action_args"]!["day"] = Game1.Date.TotalDays + 1;
        Require((string?)Submit()["reason"] == "stale_day", "Next-day request reached execution.");
        payload["operation_id"] = "on-path";
        payload["target"]!["x"] = 40;
        payload["action_args"] = new JObject { ["task"] = "farm_till", ["day"] = Game1.Date.TotalDays };
        Require((string?)Submit()["reason"] == "farm_target_changed", "Stone road admitted cultivation.");
        payload["operation_id"] = "on-field";
        payload["target"]!["x"] = 4;
        Require((string?)Submit()["status"] == "running", "An actual field was not admitted.");
        type.GetMethod("Cancel")!.Invoke(controller, ["player_takeover", true, false]);
        payload["poll"] = true;
        Require((string?)Submit()["reason"] == "player_takeover", "Lost cancelled receipt.");
        payload["operation_id"] = "after-takeover";
        payload["poll"] = false;
        Require((string?)Submit()["reason"] == "stale_control", "Old epoch accepted after takeover.");
        var operations = mod.GetType("AgentControl.FarmOperations")!.GetMethod("Sample", statics)!;
        farm.Objects.Add(new Vector2(5, 20), new SObject { ItemId = "621", TileLocation = new Vector2(5, 20) });
        var keg = new SObject { ItemId = "12", TileLocation = new Vector2(62, 20) };
        keg.bigCraftable.Value = true;
        farm.Objects.Add(keg.TileLocation, keg);
        Game1.netWorldState.Value.GetWeatherForLocation("Default").IsRaining = true;
        var sample = JObject.FromObject(operations.Invoke(null, [farm, farmer, "operations", "test", 1, 2])!);
        Require(sample["data"]?["fields"]?.Count() == 594, "Full operations snapshot lost field rows.");
        Require(sample["data"]?["depot"]?["chests"]?.Count() == 0, "A private object became a managed chest.");
        Require(sample["data"]!["fields"]!.Count(t => (bool)t["sprinkler"]!) == 9, "Sprinkler footprint changed.");
        Require((bool)sample["data"]!["rain"]! && !(bool)sample["data"]!["can_graze"]!, "Rain did not block grazing.");
        Require((string?)sample["data"]!["machines"]!.Single()["state"] == "idle", "Keg was not recognized.");
        keg.heldObject.Value = new SObject { ItemId = "348", Stack = 1 };
        keg.readyForHarvest.Value = true;
        sample = JObject.FromObject(operations.Invoke(null, [farm, farmer, "operations", "test", 1, 3])!);
        Require((string?)sample["data"]!["machines"]!.Single()["output_id"] == "(O)348", "Ready keg output missing.");
        var coop = new Building();
        coop.buildingType.Value = "Coop";
        coop.tileX.Value = 32;
        coop.tileY.Value = 38;
        coop.tilesWide.Value = 6;
        coop.tilesHigh.Value = 3;
        coop.animalDoor.Value = buildings["Coop"].AnimalDoor.Location;
        coop.humanDoor.Value = buildings["Coop"].HumanDoor;
        var house = new AnimalHouse { map = Game1.content.Load<xTile.Map>("Maps/Coop") };
        house.name.Value = "Coop";
        house.uniqueName.Value = "Coop_test";
        house.updateWarps();
        house.animalsThatLiveHere.Add(17);
        coop.indoors.Value = house;
        farm.buildings.Add(coop);
        var egg = new SObject { ItemId = "176", Stack = 1, Category = -5, IsSpawnedObject = true };
        house.Objects.Add(new Vector2(3, 5), egg);
        sample = JObject.FromObject(operations.Invoke(null, [house, farmer, "operations", "test", 1, 4])!);
        var barn = sample["data"]!["buildings"]!.Single();
        Require((string?)barn["kind"] == "coop" && (int?)barn["animal_door"]!["x"] == 34
            && (string?)barn["entry"]!["map_id"] == "Coop_test", "Native coop door mismatch.");
        Require(sample["data"]!["troughs"]!.Count() == 4 && sample["data"]!["ground"]!.Count() == 1,
            "The native coop feed row or dropped egg was lost.");
        coop.tileX.Value++;
        sample = JObject.FromObject(operations.Invoke(null, [house, farmer, "operations", "test", 1, 5])!);
        Require(sample["data"]!["ground"]!.Count() == 0, "Moved coop still scheduled for pickup.");
        // Contention and a late native callback after takeover must both leave the original inventory intact.
        farm.Objects.Add(tile.ToVector2(), chest);
        Call("Mark", chest, tile, "produce");
        var snapshot = JObject.FromObject(Call("Snapshot", farm, farmer, Array.Empty<string>())!);
        string managed = (string)snapshot["chests"]!.Single()["chest_id"]!;
        farmer.Items[0] = fruit;
        int original = fruit.Stack;
        payload["control_epoch"] = 1;
        payload["operation_id"] = "depot-locked";
        payload["target"]!["x"] = tile.X;
        payload["action_args"] = new JObject { ["task"] = "depot_deposit", ["day"] = Game1.Date.TotalDays,
            ["source_slot"] = 0, ["item_id"] = "(O)24", ["quality"] = 2, ["quantity"] = 1,
            ["stack"] = original, ["stack_id"] = (string)Call("StackId", fruit)!, ["merge_only"] = false, ["chest_id"] = managed };
        farmer.Items[0] = new SObject { ItemId = "24", Stack = original, Quality = 2 };
        Require((string?)Submit()["reason"] == "slot_changed", "Another stack with the same count and quality was accepted.");
        farmer.Items[0] = fruit;
        var mutex = chest.GetMutex();
        var owner = (NetLong)typeof(NetMutex).GetField("owner", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(mutex)!;
        owner.Value = 500;
        var invoke = type.GetMethod("InvokeHomestead", BindingFlags.Instance | BindingFlags.NonPublic)!;
        Require((string?)Submit()["status"] == "running", "Could not enqueue a managed transfer.");
        invoke.Invoke(controller, [active.GetValue(controller), farm, farmer, payload["action_args"]]);
        payload["poll"] = true;
        Require((string?)Submit()["reason"] == "container_locked" && owner.Value == 500, "Foreign lock was touched.");
        owner.Value = NetMutex.NoOwner;
        payload["operation_id"] = "depot-cancel";
        payload["poll"] = false;
        Require((string?)Submit()["status"] == "running", "Second enqueue failed.");
        invoke.Invoke(controller, [active.GetValue(controller), farm, farmer, payload["action_args"]]);
        type.GetMethod("Cancel")!.Invoke(controller, ["player_takeover", true, false]);
        var acquired = (Action?)typeof(NetMutex).GetField("onLockAcquired", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(mutex);
        Require(acquired is not null, "Lock callback never queued.");
        owner.Value = farmer.UniqueMultiplayerID;
        acquired!();
        Require(!mutex.IsLocked() && fruit.Stack == original && chest.Items.Count == 0, "Late callback consumed an item.");
        var obelisk = new Building();
        obelisk.buildingType.Value = "Water Obelisk";
        obelisk.tileX.Value = 43;
        obelisk.tileY.Value = 9;
        obelisk.tilesWide.Value = 3;
        obelisk.tilesHigh.Value = 2;
        farm.buildings.Add(obelisk);
        var layout = JObject.FromObject(operations.Invoke(null, [farm, farmer, "layout", "test", 2, 6])!)["data"]!;
        Require((string?)layout["buildings"]!.Last!["destination"] == "Beach"
            && (int?)layout["shrine"]!["x"] == 8 && (int?)layout["shrine"]!["y"] == 7,
            "The native shrine or obelisk was not identified.");
        payload["control_epoch"] = 2;
        payload["operation_id"] = "obelisk-changed";
        payload["target"] = layout["buildings"]!.Last!["obelisk"]!.DeepClone();
        payload["action_args"] = new JObject { ["day"] = Game1.Date.TotalDays, ["task"] = "obelisk_use",
            ["building_id"] = obelisk.id.Value.ToString("N"), ["destination"] = "Desert" };
        Require((string?)Submit()["reason"] == "farm_target_changed", "Wrong destination allowed.");
        // Execute post-route handlers in memory. No character walk, audio device or graphics service is used.
        Game1.sounds = new SilentSounds();
        Set(typeof(Farmer), farmer, "netItemStowed", new NetBool(false));
        Set(typeof(Farmer), farmer, "temporaryItem", new NetRef<Item>());
        coop.tileX.Value = 32;
        payload["target"] = barn["animal_door"]!.DeepClone();
        payload["action_args"] = new JObject { ["day"] = Game1.Date.TotalDays, ["task"] = "animal_door",
            ["building_id"] = coop.id.Value.ToString("N") };
        string? Perform(string id, GameLocation location)
        {
            payload["operation_id"] = id;
            payload["poll"] = false;
            var queued = Submit();
            Require((string?)queued["status"] == "running", $"Request rejected: {queued}");
            invoke.Invoke(controller, [active.GetValue(controller), location, farmer, payload["action_args"]]);
            payload["poll"] = true;
            return (string?)Submit()["reason"];
        }
        Require(Perform("rain", farm) == "grazing_unavailable" && !coop.animalDoorOpen.Value, "Grazed in rain.");
        Game1.netWorldState.Value.GetWeatherForLocation("Default").IsRaining = false;
        Require(Perform("graze", farm) == "opened" && coop.animalDoorOpen.Value, "Did not open the native coop.");
        Require(Perform("already-open", farm) == "already_satisfied" && coop.animalDoorOpen.Value, "Closed an open door.");
        Game1.game1.instanceGameLocation = house;
        farmer.currentLocation = house;
        objects["178"].DisplayName = objects["178"].Description = "Hay";
        var hay = new SObject { ItemId = "178", Stack = 2 };
        farmer.Items[0] = hay;
        payload["target"] = sample["data"]!["troughs"]!.First!["target"]!.DeepClone();
        payload["action_args"] = new JObject { ["day"] = Game1.Date.TotalDays, ["task"] = "animal_feed",
            ["source_slot"] = 0, ["stack"] = 2, ["stack_id"] = (string)Call("StackId", hay)!,
            ["item_id"] = "(O)178", ["quality"] = 0 };
        Require(Perform("feed", house) == "completed" && hay.Stack == 1, "Native trough consumed the wrong amount.");
        payload["action_args"]!["stack"] = 1;
        Require(Perform("fed", house) == "already_satisfied" && hay.Stack == 1, "Re-fed a stocked trough.");
        Game1.game1.instanceGameLocation = farm;
        farmer.currentLocation = farm;
        var mill = new Building();
        mill.buildingType.Value = "Mill";
        mill.tileX.Value = 25;
        mill.tileY.Value = 57;
        mill.tilesWide.Value = 4;
        mill.tilesHigh.Value = 2;
        var input = new Chest { Name = "Input" };
        mill.buildingChests.Add(input);
        objects["262"].DisplayName = objects["262"].Description = "Wheat";
        farm.buildings.Add(mill);
        var wheat = new SObject { ItemId = "262", Name = "Wheat", Stack = 3, Category = -75 };
        farmer.Items[0] = wheat;
        payload["target"] = new JObject { ["map_id"] = "Farm", ["x"] = 26, ["y"] = 58 };
        payload["action_args"] = new JObject { ["day"] = Game1.Date.TotalDays, ["task"] = "mill_load",
            ["building_id"] = mill.id.Value.ToString("N"), ["source_slot"] = 0, ["stack"] = 3,
            ["stack_id"] = (string)Call("StackId", wheat)!, ["item_id"] = "(O)262", ["quality"] = 0, ["quantity"] = 2 };
        Require(Perform("mill-limit", farm) == "input_rejected" && wheat.Stack == 3, "Mill ignored a partial-stack limit.");
        payload["action_args"]!["quantity"] = 3;
        Require(Perform("mill-load", farm) == "completed" && farmer.Items[0] is null && input.Items.Single().Stack == 3,
            "Mill input did not reconcile.");
        keg.readyForHarvest.Value = false;
        keg.heldObject.Value = null;
        keg.GetMachineData().LoadEffects = null; // omit the load animation, keep all input and output rules
        keg.GetMachineData().WorkingEffects = null;
        keg.GetMachineData().WorkingEffectChance = 0;
        objects["400"].DisplayName = objects["400"].Description = "Strawberry";
        objects["348"].DisplayName = objects["348"].Description = "Wine";
        var strawberry = new SObject { ItemId = "400", Name = "Strawberry", Stack = 2, Category = -79 };
        farmer.Items[0] = strawberry;
        payload["target"] = new JObject { ["map_id"] = "Farm", ["x"] = 62, ["y"] = 20 };
        payload["action_args"] = new JObject { ["day"] = Game1.Date.TotalDays, ["task"] = "machine_load",
            ["machine_id"] = "(BC)12", ["source_slot"] = 0, ["stack"] = 2, ["stack_id"] = (string)Call("StackId", strawberry)!,
            ["item_id"] = "(O)400", ["quality"] = 0, ["quantity"] = 2 };
        Require(Perform("keg-limit", farm) == "input_rejected" && strawberry.Stack == 2, "Wrong batch accepted.");
        payload["action_args"]!["quantity"] = 1;
        Require(Perform("keg-load", farm) == "completed" && strawberry.Stack == 1
            && keg.heldObject.Value?.QualifiedItemId == "(O)348", "Keg input did not reconcile.");
        payload["action_args"]!["stack"] = 1;
        Require(Perform("busy-keg", farm) == "machine_occupied" && strawberry.Stack == 1, "Repeated keg load consumed fruit.");
        payload["action_args"] = new JObject { ["task"] = "machine_collect", ["day"] = Game1.Date.TotalDays,
            ["machine_id"] = "(BC)12", ["output_id"] = "(O)348" };
        Require(Perform("early", farm) == "machine_not_ready", "Collected an unfinished product.");
        keg.MinutesUntilReady = 0;
        keg.readyForHarvest.Value = true;
        keg.heldObject.Value!.HasBeenInInventory = true; // no quest log or HUD in the isolated runner
        while (farmer.Items.Count < farmer.maxItems.Value)
            farmer.Items.Add(null!);
        Require(Perform("collect", farm) == "completed" && keg.heldObject.Value is null
            && farmer.Items.Any(o => o?.QualifiedItemId == "(O)348" && o.Stack == 1), "Keg collection did not reconcile.");
        Require(Perform("empty-keg", farm) == "output_changed", "Re-collected an empty keg.");
        var soil = new HoeDirt();
        soil.state.Value = HoeDirt.watered;
        farm.terrainFeatures.Add(new Vector2(4, 19), soil);
        payload["target"] = new JObject { ["map_id"] = "Farm", ["x"] = 4, ["y"] = 19 };
        payload["action_args"] = new JObject { ["task"] = "farm_water", ["day"] = Game1.Date.TotalDays };
        float stamina = farmer.Stamina;
        Require(Perform("wet", farm) == "already_satisfied" && farmer.Stamina == stamina, "Re-watered wet soil.");
        payload["action_args"]!["task"] = "farm_till";
        Require(Perform("tilled", farm) == "already_satisfied" && farmer.Stamina == stamina, "Re-tilled existing dirt.");
        var tree = new Tree();
        tree.tapped.Value = true;
        farm.terrainFeatures.Add(new Vector2(6, 21), tree);
        payload["target"] = new JObject { ["map_id"] = "Farm", ["x"] = 6, ["y"] = 21 };
        payload["operation_id"] = "protected-tree";
        payload["poll"] = false;
        payload["action_args"] = new JObject { ["task"] = "farm_clear", ["obstacle"] = "tree", ["day"] = Game1.Date.TotalDays };
        Require((string?)Submit()["reason"] == "protected_obstacle", "Tapped tree was cleared.");
        Console.WriteLine("PASS: ownership, adjacency, protected items, transfers, replay, takeover, delayed lock callback.");
        Console.WriteLine("PASS: day and road guards, sprinkler, wet soil, protected tree, rain, grazing and feeding.");
        Console.WriteLine("PASS: mill batch limit and input, keg loading, occupied, early, collection and repeated collection.");
    }

    private static void Set(Type type, object? instance, string field, object value) =>
        type.GetField(field, BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic)!
            .SetValue(instance, value);

    private sealed class SilentSounds : SoundsHelper
    {
        public override void PlayAll(string cueName, GameLocation location, Vector2? position, int? pitch, SoundContext context) { }
        public override bool PlayLocal(string cueName, GameLocation location, Vector2? position, int? pitch, SoundContext context, out ICue cue)
        {
            cue = null!;
            return false;
        }
    }

    private static void Require(bool condition, string message)
    {
        if (!condition)
            throw new InvalidOperationException(message);
    }
}
