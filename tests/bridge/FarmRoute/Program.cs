#nullable enable

using System.Diagnostics;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Loader;
using System.Text.Json;
using Microsoft.Xna.Framework;
using Netcode;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Buffs;
using StardewValley.GameData.Objects;
using StardewValley.GameData.Tools;
using StardewValley.GameData.Weapons;
using StardewValley.ItemTypeDefinitions;
using StardewValley.Inventories;
using StardewValley.Network;
using StardewValley.TerrainFeatures;
using StardewValley.Tools;
using xTile;
using xTile.Layers;
using xTile.Tiles;
using SObject = StardewValley.Object;

if (args.Length != 2)
    throw new ArgumentException("Expected the isolated game assembly directory and AgentControl.dll path.");
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string path = Path.Combine(args[0], name.Name + ".dll");
    if (!File.Exists(path))
        path = Path.Combine(args[0], "smapi-internal", name.Name + ".dll");
    return File.Exists(path) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.GetFullPath(path)) : null;
};

var farm = new Farm { map = new Map() };
farm.name.Value = "Farm";
var layerSize = new xTile.Dimensions.Size(35, 35);
var tileSize = new xTile.Dimensions.Size(64, 64);
var back = new Layer("Back", farm.map, layerSize, tileSize);
farm.map.AddLayer(back);
farm.map.AddLayer(new Layer("Buildings", farm.map, layerSize, tileSize));
var sheet = new TileSheet("headless", farm.map, "unused", new xTile.Dimensions.Size(1, 1), tileSize);
farm.map.AddTileSheet(sheet);
var barrier = new Point(17, 16);
back.Tiles[barrier.X, barrier.Y] = new StaticTile(back, sheet, BlendMode.Alpha, 0);
back.Tiles[barrier.X, barrier.Y].Properties["TemporaryBarrier"] = "T";

Game1.game1 = (Game1)RuntimeHelpers.GetUninitializedObject(typeof(Game1));
GameRunner.instance = (GameRunner)RuntimeHelpers.GetUninitializedObject(typeof(GameRunner));
GameRunner.instance.gameInstances = new List<Game1> { Game1.game1 };
Game1.netWorldState = new NetRoot<NetWorldState>(new NetWorldState());
Game1.game1.instanceGameLocation = farm;
Game1.objectData = new Dictionary<string, ObjectData>
{
    ["674"] = new() { Name = "Weeds", DisplayName = "Weeds", Description = "Weeds", Type = "Litter", Category = -999 },
    ["343"] = new() { Name = "Stone", DisplayName = "Stone", Description = "Stone", Type = "Litter", Category = -999 },
};

Game1.weaponData = new Dictionary<string, WeaponData>
{
    ["47"] = new() { Name = "Scythe", DisplayName = "Scythe", Description = "Scythe" },
};
Game1.toolData = new Dictionary<string, ToolData>
{
    ["Pickaxe"] = new() { ClassName = "Pickaxe", Name = "Pickaxe", DisplayName = "Pickaxe", Description = "Pickaxe" },
    ["CopperPickaxe"] = new() { ClassName = "Pickaxe", Name = "Copper Pickaxe", DisplayName = "Copper Pickaxe", Description = "Copper Pickaxe" },
};
ItemRegistry.AddTypeDefinition(new ObjectDataDefinition());
ItemRegistry.AddTypeDefinition(new ToolDataDefinition());
ItemRegistry.AddTypeDefinition(new WeaponDataDefinition());
Set(typeof(Flooring), null, "_FloorPathItemLookup", new Dictionary<string, string>());

var farmer = (Farmer)RuntimeHelpers.GetUninitializedObject(typeof(Farmer));
var origin = new Point(17, 17);
Set(typeof(Farmer), farmer, "netItems", new NetRef<Inventory>(new Inventory()));
Set(typeof(Farmer), farmer, "netMount", new NetRef<StardewValley.Characters.Horse>());
Set(typeof(Farmer), farmer, "currentToolIndex", new NetInt(0));
Set(typeof(Farmer), farmer, "buffs", new BuffManager { Dirty = false });
Set(typeof(Farmer), farmer, "foragingLevel", new NetInt(0));
Set(typeof(Farmer), farmer, "miningLevel", new NetInt(0));
Set(typeof(Farmer), farmer, "maxStamina", new NetInt(270));
Set(typeof(Farmer), farmer, "netStamina", new NetFloat(100));
farmer.Stamina = 100f;
Set(typeof(Character), farmer, "position", new NetPosition(new NetVector2(origin.ToVector2() * 64)));
Set(typeof(Character), farmer, "sprite", new NetRef<AnimatedSprite>(
    (FarmerSprite)RuntimeHelpers.GetUninitializedObject(typeof(FarmerSprite))));
farmer.Sprite.tempSpriteHeight = 64;
Set(typeof(Character), farmer, "cachedStandingPixel", origin * new Point(64, 64) + new Point(32, 40));
Set(typeof(Game1), null, "_player", farmer);

var mod = Assembly.LoadFrom(args[1]);
var sampler = mod.GetType("AgentControl.Sampler")!;
var controlType = mod.GetType("AgentControl.Control")!;
var describe = sampler.GetMethod("DescribeTile", BindingFlags.Static | BindingFlags.NonPublic)!;
var sampleTiles = sampler.GetMethod("SampleTiles", BindingFlags.Static | BindingFlags.NonPublic)!;
var control = Activator.CreateInstance(controlType, nonPublic: true)!;
var invoke = controlType.GetMethod("InvokeHomestead", BindingFlags.Instance | BindingFlags.NonPublic)!;
var handle = controlType.GetMethod("Handle")!;
var active = controlType.GetField("active", BindingFlags.Instance | BindingFlags.NonPublic)!;

var weedPoint = new Point(18, 17);
var rockPoint = new Point(19, 17);
var grassPoint = new Point(16, 17);
var warpPoint = new Point(17, 18);
farm.warps.Add(new Warp(warpPoint.X, warpPoint.Y, "BusStop", 0, 0, false));
var weed = Litter("674", "Weeds", weedPoint);
var rock = Litter("343", "Stone", rockPoint);
rock.MinutesUntilReady = 2;
var grass = new ProbeGrass();
farm.terrainFeatures.Add(grassPoint.ToVector2(), grass);
farm.Objects.Add(weedPoint.ToVector2(), weed);
farm.Objects.Add(rockPoint.ToVector2(), rock);

var scythe = new MeleeWeapon("47");
var pickaxe = new Pickaxe { ItemId = "Pickaxe" };
farmer.Items.Add(scythe);
farmer.Items.Add(pickaxe);
var sampledWeed = Tile(weedPoint);
Require(sampledWeed.GetProperty("walkable").GetBoolean() && !sampledWeed.GetProperty("route_passable").GetBoolean(),
    "Base tile passability failed to differ from the original farmer collision.");
Require(Marker(weedPoint).GetProperty("item_id").GetString() == "(W)47"
    && Marker(weedPoint).GetProperty("energy").GetDouble() == 0, "The actual scythe was not reported as a zero-energy tool.");
Require(Tile(grassPoint).GetProperty("route_passable").GetBoolean() && Missing(grassPoint),
    "Passable terrain grass became a shortcut blocker.");
Require(!Tile(warpPoint).GetProperty("route_passable").GetBoolean() && Missing(warpPoint),
    "A native exit became walkable through the farm route.");
Require(Missing(rockPoint), "The weak pickaxe incorrectly qualifies for a one-hit shortcut.");
pickaxe.UpgradeLevel = 1;
pickaxe.ItemId = "CopperPickaxe";
Require(Marker(rockPoint).GetProperty("item_id").GetString() == "(T)CopperPickaxe"
    && Marker(rockPoint).GetProperty("energy").GetDouble() == 2, "The actual upgraded pickaxe was not selected.");

var weedBounds = weed.boundingBox.Value;
var staleBounds = new Rectangle(weedBounds.X - 1, weedBounds.Y, weedBounds.Width, weedBounds.Height);
weed.boundingBox.Value = staleBounds;
Require(Tile(weedPoint).GetProperty("route_passable").ValueKind == JsonValueKind.Null
    && weed.boundingBox.Value == staleBounds, "Collision sampling repaired stale object state.");
weed.boundingBox.Value = weedBounds;

farm.Objects.Add(barrier.ToVector2(), Litter("674", "Weeds", barrier));
Require(Missing(barrier), "A native map barrier would remain after clearing the weed.");

var stale = Submit(weedPoint, "weed", "replaced");
farm.Objects.Remove(weedPoint.ToVector2());
farm.terrainFeatures.Add(weedPoint.ToVector2(), grass = new ProbeGrass());
Require(InvokeAndPoll(stale) == "obstacle_mismatch"
    && ReferenceEquals(farm.terrainFeatures[weedPoint.ToVector2()], grass), "Guarded clear hit replacement terrain grass.");

farm.terrainFeatures.Remove(weedPoint.ToVector2());
farm.Objects.Add(weedPoint.ToVector2(), weed);
var noTool = Submit(weedPoint, "weed", "no-tool");
farmer.Items[0] = null;
Require(Missing(weedPoint) && InvokeAndPoll(noTool) == "obstacle_mismatch"
    && ReferenceEquals(farm.Objects[weedPoint.ToVector2()], weed), "Guarded clear acted after the scythe was removed.");
farmer.Items[0] = scythe;

var noEnergy = Submit(rockPoint, "stone", "no-energy");
farmer.Stamina = 1f;
Require(InvokeAndPoll(noEnergy) == "energy_low" && rock.MinutesUntilReady == 2, "Guarded clear hit a rock with insufficient stamina.");
farmer.Stamina = 100f;

// Deliberately overfill the requested radius; only the normal 33-by-33 scan is measured.
for (int y = 2; y < 33; y += 2)
for (int x = 2; x < 33; x += 2)
{
    var point = new Point(x, y);
    farm.Objects.Add(point.ToVector2(), Litter("674", "Weeds", point));
}
var request = new JObject { ["radius"] = 200, ["targets"] = new JArray(new JArray(18, 17), new JArray(0, 0)) };
var objects = farm.Objects.Pairs.ToDictionary(pair => pair.Key, pair => pair.Value);
var objectBounds = objects.ToDictionary(pair => pair.Key, pair => pair.Value.boundingBox.Value);
var terrain = farm.terrainFeatures.Pairs.ToDictionary(pair => pair.Key, pair => pair.Value);
var beforeItems = farmer.Items.ToArray();
var originalBounds = farmer.GetBoundingBox();
List<object> Sample() => (List<object>)sampleTiles.Invoke(null, new object[] { farm, farmer, origin, request })!;
var first = Sample();
Require(first.Count == 33 * 33 + 1, "Radius limit or target deduplication failed.");
var mounted = (StardewValley.Characters.Horse)RuntimeHelpers.GetUninitializedObject(typeof(StardewValley.Characters.Horse));
Set(typeof(Farmer), farmer, "netMount", new NetRef<StardewValley.Characters.Horse>(mounted));
Require(Marker(weedPoint).ValueKind == JsonValueKind.Null && Tile(weedPoint).GetProperty("route_passable").ValueKind == JsonValueKind.Null,
    "Mounted sampling must not call the native collision predicate.");
Set(typeof(Farmer), farmer, "netMount", new NetRef<StardewValley.Characters.Horse>());

farm.currentEvent = (Event)RuntimeHelpers.GetUninitializedObject(typeof(Event));
Require(Tile(weedPoint).GetProperty("route_passable").ValueKind == JsonValueKind.Null,
    "A location event without the global event flag must also suppress collision sampling.");
farm.currentEvent = null;

double baseline = MedianWithoutOrWithCollision(eventUp: true);
double routed = MedianWithoutOrWithCollision(eventUp: false);
Require(routed < 50, $"A warmed 33-by-33 tile scan exceeded 50 ms median: {routed:F2}.");
Require(JsonSerializer.Serialize(first) == JsonSerializer.Serialize(Sample()), "Repeated sampling changed the tile evidence.");
Require(farm.Objects.Pairs.Count() == objects.Count && objects.All(pair => ReferenceEquals(farm.Objects[pair.Key], pair.Value))
    && objects.All(pair => pair.Value.boundingBox.Value == objectBounds[pair.Key])
    && farm.terrainFeatures.Pairs.Count() == terrain.Count && terrain.All(pair => ReferenceEquals(farm.terrainFeatures[pair.Key], pair.Value))
    && terrain.Values.OfType<ProbeGrass>().All(value => value.CollisionActions == 0)
    && farm.debris.Count == 0 && rock.MinutesUntilReady == 2 && farm.warps.Count == 1
    && farmer.Items.SequenceEqual(beforeItems) && farmer.CurrentToolIndex == 0
    && farmer.GetBoundingBox() == originalBounds && farmer.Stamina == 100f,
    "Sampling or a rejected clearance changed native state.");
Console.WriteLine($"Native {Game1.version}: collision, tools, guarded stale actions and pasture passed. "
    + $"Radius 16, {first.Count} tiles: median {baseline:F2} ms without collision, {routed:F2} ms with collision.");

double MedianWithoutOrWithCollision(bool eventUp)
{
    Game1.eventUp = eventUp;
    Sample();
    var samples = new List<double>();
    for (int i = 0; i < 30; i++)
    {
        var timer = Stopwatch.StartNew();
        Sample();
        samples.Add(timer.Elapsed.TotalMilliseconds);
    }
    return samples.OrderBy(value => value).ElementAt(samples.Count / 2);
}

JsonElement Tile(Point point) =>
    JsonSerializer.SerializeToElement(describe.Invoke(null, new object[] { farm, farmer, point.X, point.Y, "target" }));
JsonElement Marker(Point point) => Tile(point).GetProperty("route_clearance");
bool Missing(Point point) => Marker(point).ValueKind == JsonValueKind.Null;

JObject Submit(Point point, string kind, string id)
{
    var request = new JObject
    {
        ["op"] = "farm_clear", ["owner"] = "headless", ["operation_id"] = id, ["session_id"] = "headless",
        ["control_epoch"] = 0, ["poll"] = false,
        ["target"] = new JObject { ["map_id"] = "Farm", ["x"] = point.X, ["y"] = point.Y },
        ["action_args"] = new JObject { ["obstacle"] = kind, ["route_clearance"] = kind },
    };
    var receipt = JsonSerializer.SerializeToElement(handle.Invoke(control, new object[] { request, "headless" }));
    Require(receipt.GetProperty("status").GetString() == "running", "Could not queue the real bridge operation.");
    return request;
}

string? InvokeAndPoll(JObject request)
{
    invoke.Invoke(control, new[] { active.GetValue(control), farm, farmer, request["action_args"] });
    request["poll"] = true;
    var receipt = JsonSerializer.SerializeToElement(handle.Invoke(control, new object[] { request, "headless" }));
    Require(receipt.GetProperty("status").GetString() == "failed", "A guarded rejection did not fail.");
    return receipt.GetProperty("reason").GetString();
}

static SObject Litter(string id, string name, Point point) => new()
{
    ItemId = id, Name = name, Category = -999, TileLocation = point.ToVector2(), Stack = 1,
};

static void Set(Type type, object? instance, string field, object value) =>
    type.GetField(field, BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic)!
        .SetValue(instance, value);

static void Require(bool condition, string message)
{
    if (!condition)
        throw new InvalidOperationException(message);
}

sealed class ProbeGrass : Grass
{
    public int CollisionActions { get; private set; }

    public override void doCollisionAction(Rectangle collider, int speed, Vector2 tile, Character who) => CollisionActions++;
}
