#nullable enable

using System.Collections;
using System.Reflection;
using System.Runtime.Loader;
using System.Runtime.Serialization;
using System.Text.Json;
using Microsoft.Xna.Framework;
using Netcode;
using StardewValley;
using StardewValley.GameData.Objects;
using StardewValley.Inventories;
using StardewValley.ItemTypeDefinitions;
using StardewValley.Menus;
using StardewValley.Network;
using StardewValley.TerrainFeatures;

if (args.Length != 2)
    throw new ArgumentException("Expected the game assembly directory and AgentControl.dll path.");
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string path = Path.GetFullPath(Path.Combine(args[0], name.Name + ".dll"));
    if (!File.Exists(path))
        path = Path.GetFullPath(Path.Combine(args[0], "smapi-internal", name.Name + ".dll"));
    return File.Exists(path) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(path) : null;
};

// Initialize only the native network state and item metadata needed for these objects.
Game1.netWorldState = new NetRoot<NetWorldState>(new NetWorldState());
Game1.objectData = new Dictionary<string, ObjectData>
{
    ["388"] = new() { Name = "Wood", DisplayName = "Wood", Description = "Wood", Type = "Basic" },
};
ItemRegistry.AddTypeDefinition(new HeadlessObjectData());
var location = new GameLocation();
var mod = Assembly.LoadFrom(args[1]);
var observe = mod.GetType("AgentControl.BackpackPickup")!
    .GetMethod("Observe", BindingFlags.Static | BindingFlags.NonPublic)!;
var origin = new Vector2(320, 320);

Game1.createRadialDebris(location, 12, 4, 4, 12, resource: true);
var batches = location.debris.ToArray();
Require(batches.Length == 4 && batches.All(batch => batch.Chunks.Count == 3 && batch.item is null),
    "Expected native radial wood debris to split twelve pieces across four resource entities.");
var stack = new Debris(ItemRegistry.Create("(O)388", 7), origin, origin + Vector2.UnitX * 64);
location.debris.Add(stack);
location.debris.Add(new Debris(12, 3, origin, origin, groundLevel: 320));
location.debris.Add(new Debris(12, 3, origin + new Vector2(2048), origin));
var ambiguous = new Debris(12, 3, origin, origin) { item = ItemRegistry.Create("(O)388", 7) };
location.debris.Add(ambiguous);
// The representative position must be an in-range chunk, even if the first chunk is far away.
batches[0].Chunks[0].position.Value = new Vector2(2048);

var first = Snapshot();
Require(first.Count == 5, $"Expected four resource groups and a single stack, got {first.Count} rows.");
Require(first.Values.Sum(row => row.GetProperty("quantity").GetInt32()) == 19,
    "Expected twelve resource chunks plus seven wood in the ordinary item stack.");
Require(first[Id(stack)].GetProperty("chunk_count").GetInt32() == 1, "A stack is still one chunk.");
foreach (var batch in batches)
    Require(first[Id(batch)].GetProperty("chunk_count").GetInt32() == 3, "Missing a three-chunk resource group.");
var target = first[Id(batches[0])].GetProperty("target");
Require(target.GetProperty("x").GetInt32() == 5 && target.GetProperty("y").GetInt32() == 5,
    "Expected the target of a nearby chunk.");
var repeated = Snapshot();
Require(first.All(pair => repeated[pair.Key].GetRawText() == pair.Value.GetRawText()),
    "Repeated samples changed the IDs or quantities.");
Require(batches.All(batch => batch.Chunks.Count == 3) && stack.item.Stack == 7,
    "Sampling modified the native debris.");

batches[0].Chunks.RemoveAt(0);
var reduced = Snapshot();
Require(reduced[Id(batches[0])].GetProperty("quantity").GetInt32() == 2,
    "Removing a chunk must update quantity under the original ID.");
batches[0].Chunks.Clear();
Require(!Snapshot().ContainsKey(Id(batches[0])), "An empty batch was reported as still on the ground.");
Console.WriteLine("Native wood debris batch quantities, stable IDs, nearest chunk, and exclusions passed.");

location.debris.Clear();
var provenance = mod.GetType("AgentControl.WoodProvenance")!;
var tree = new Tree();
var sourceTile = new Point(1, 4);
var branchTile = new Point(4, 4);
location.name.Value = "Farm";
var branch = new Debris(ItemRegistry.Create("(O)388", 2), origin, origin);
using ((IDisposable)Provenance("CaptureClear", location, branchTile, "branch-clear", "branch", null)!)
    location.debris.Add(branch);

using ((IDisposable)Provenance("CaptureClear", location, sourceTile, "tree-clear", "tree", tree)!)
    tree.falling.Value = true;
using ((IDisposable)Provenance("CaptureClear", location, sourceTile, "retry", "tree", tree)!)
    Require(Provenance("CaptureFall", new Tree(), location) is null, "A different tree must stay unknown.");

var fallScope = (IDisposable)Provenance("CaptureFall", tree, location)!;
tree.falling.Value = false; // The native tree does this just before creating its resource batches.
Game1.createRadialDebris(location, 12, 4, 4, 12, resource: true);
Provenance("AfterTreeTick", tree, fallScope, false, null);
Require(Provenance("CaptureFall", tree, location) is null, "A finished fall still has a capture.");
var treeBatches = location.debris.Where(drop => drop != branch).ToArray();

var interrupted = new Tree();
using ((IDisposable)Provenance("CaptureClear", location, sourceTile, "interrupted", "tree", interrupted)!)
    interrupted.falling.Value = true;
var interruptedScope = (IDisposable)Provenance("CaptureFall", interrupted, location)!;
Provenance("AfterTreeTick", interrupted, interruptedScope, false, new InvalidOperationException());
Require(Provenance("CaptureFall", interrupted, location) is null, "An exception left the tree tracked.");
var unknown = new Debris(ItemRegistry.Create("(O)388"), origin, origin);
location.debris.Add(unknown); // Same landing tile with no active operation.
var rows = Snapshot();
Require(rows.Count == 6 && treeBatches.Length == 4, "Expected four native tree batches and two ordinary drops.");
Require(rows[Id(branch)].GetProperty("source_operation_id").GetString() == "branch-clear"
    && rows[Id(branch)].GetProperty("origin").GetString() == "branch", "Missing synchronous branch source.");
Require(treeBatches.All(batch => rows[Id(batch)].GetProperty("source_operation_id").GetString() == "tree-clear"
    && rows[Id(batch)].GetProperty("origin").GetString() == "tree"
    && rows[Id(batch)].GetProperty("source_target").GetProperty("map_id").GetString() == "Farm"
    && rows[Id(batch)].GetProperty("source_target").GetProperty("x").GetInt32() == sourceTile.X
    && rows[Id(batch)].GetProperty("source_target").GetProperty("y").GetInt32() == sourceTile.Y),
    "Delayed native batches were not linked to the original tree hit.");
Require(rows[Id(unknown)].GetProperty("source_operation_id").ValueKind == JsonValueKind.Null
    && Provenance("InspectPickup", location, unknown, unknown.Chunks[0]) is null,
    "The unrelated wood gained provenance from its landing tile.");
var repeatedSources = Snapshot();
Require(rows.All(row => repeatedSources[row.Key].GetRawText() == row.Value.GetRawText()),
    "Repeating the ground observation changed attribution.");
Require(Snapshot(includeWoodSource: false).Values.All(row => row.GetProperty("origin").ValueKind == JsonValueKind.Null),
    "The multiplayer observation option leaked single-player attribution.");

var batchTicket = Provenance("InspectPickup", location, treeBatches[0], treeBatches[0].Chunks[0]);
Require(batchTicket is not null && Provenance("InspectPickup", location, treeBatches[0], null) is null,
    "A multi-chunk pickup needs its exact native chunk.");
Provenance("RecordPickup", batchTicket, "Test", false, 1);
Provenance("RecordPickup", batchTicket, "Test", true, 0);
Provenance("RecordPickup", batchTicket, "Test", true, -1);
Provenance("RecordPickup", batchTicket, "Test", true, 2);
Require(Pickups().GetProperty("events").GetArrayLength() == 0, "Unproven inventory changes produced evidence.");
// Keep the real vanilla inventory paths, skipping the constructor's asset loading and the HUD.
var farmer = (Farmer)FormatterServices.GetUninitializedObject(typeof(Farmer));
typeof(Farmer).GetField(nameof(Farmer.netItems))!.SetValue(farmer, new NetRef<Inventory>(new Inventory()));
typeof(Farmer).GetField(nameof(Farmer.maxItems))!.SetValue(farmer, new NetInt(2));
typeof(Farmer).GetField(nameof(Farmer.uniqueMultiplayerID))!.SetValue(farmer, new NetLong(42));
typeof(Character).GetField(nameof(Character.name))!.SetValue(farmer, new NetString("Test"));
typeof(Character).GetField("currentLocationRef", BindingFlags.Instance | BindingFlags.NonPublic)!
    .SetValue(farmer, new NetLocationRef());
Game1.game1 = (Game1)FormatterServices.GetUninitializedObject(typeof(Game1));
Game1.game1.instanceGameLocation = location;
GameRunner.instance = (GameRunner)FormatterServices.GetUninitializedObject(typeof(GameRunner));
GameRunner.instance.gameInstances = new List<Game1> { Game1.game1 };
Game1.otherFarmers = new NetRootDictionary<long, Farmer>();
farmer.currentLocation = location;
farmer.Items.Add(null);
farmer.Items.Add(null);
typeof(Game1).GetField("_player", BindingFlags.Static | BindingFlags.NonPublic)!.SetValue(null, farmer);
typeof(Game1).GetField("_activeClickableMenu", BindingFlags.Static | BindingFlags.NonPublic)!
    .SetValue(null, FormatterServices.GetUninitializedObject(typeof(ItemGrabMenu)));
mod.GetType("AgentControl.MineWorld")!.GetMethod("Install", BindingFlags.Static | BindingFlags.NonPublic)!
    .Invoke(null, new object[] { "stardew-agent.headless-wood" });
Provenance("Install", "stardew-agent.headless-wood");

var batchChunk = treeBatches[0].Chunks[0];
Require(treeBatches[0].collect(farmer, batchChunk) && farmer.Items[0].Stack == 1,
    "The actual native batch did not add one wood to the inventory.");
Provenance("RecordPickup", batchTicket, "Test", true, 1);
Require(Provenance("InspectPickup", location, treeBatches[0], treeBatches[0].Chunks[0]) is null,
    "Recording the same native chunk twice was possible.");
Require(treeBatches[0].collect(farmer, treeBatches[0].Chunks[1]) && farmer.Items[0].Stack == 2,
    "A different native chunk under the same GUID did not add one wood.");
var branchTicket = Provenance("InspectPickup", location, branch, branch.Chunks[0]);
Require(branchTicket is not null, "An explicit pickup lost the original branch object.");
Require(branch.collect(farmer, branch.Chunks[0]) && farmer.Items[0].Stack == 4,
    "The actual native single-drop collect did not add the item stack.");
Require(unknown.collect(farmer, unknown.Chunks[0]) && farmer.Items[0].Stack == 5,
    "The unrelated native drop should still collect normally.");
var pickups = Pickups();
var entries = pickups.GetProperty("events");
Require(entries.GetArrayLength() == 3 && entries[0].GetProperty("drop_id").GetString() == Id(treeBatches[0])
    && entries[0].GetProperty("farmer_id").GetString() == "Test"
    && entries[1].GetProperty("drop_id").GetString() == Id(treeBatches[0])
    && entries[2].GetProperty("drop_id").GetString() == Id(branch)
    && entries[2].GetProperty("quantity").GetInt32() == 2,
    "The retained pickup records lost quantity, farmer or exact drop GUID.");
Require(pickups.GetRawText() == Pickups().GetRawText(), "Repeated pickup snapshots consumed or duplicated history.");

location.debris.Remove(branch);
location.debris.Add(branch);
Require(Id(branch) != entries[2].GetProperty("drop_id").GetString()
    && Provenance("FindSource", location, branch) is null, "A reused entity under a new GUID kept its source.");
using ((IDisposable)Provenance("CaptureClear", location, sourceTile, "overflow", "tree", null)!)
{
    for (int i = 0; i < 512; i++)
    {
        var drop = new Debris(12, 1, origin, origin);
        location.debris.Add(drop);
        var pickup = Provenance("InspectPickup", location, drop, drop.Chunks[0]);
        Provenance("RecordPickup", pickup, "Test", true, 1);
        location.debris.Remove(drop);
    }
}
pickups = Pickups();
Require(pickups.GetProperty("events").GetArrayLength() == 512
    && pickups.GetProperty("events")[0].GetProperty("event_id").GetInt64() == 4
    && pickups.GetProperty("dropped_through").GetInt64() == 3, "The retained history did not enforce its bound.");
Provenance("Reset");
Require(Pickups().GetProperty("events").GetArrayLength() == 0
    && Pickups().GetProperty("dropped_through").GetInt64() == 0
    && Provenance("FindSource", location, treeBatches[0]) is null, "The previous session leaked into a fresh save.");
Console.WriteLine("Native debris provenance, delayed fall scope, pickup evidence, and session reset passed.");

object? Provenance(string name, params object?[] arguments)
    => provenance.GetMethod(name, BindingFlags.Static | BindingFlags.NonPublic)!.Invoke(null, arguments);

JsonElement Pickups() => JsonSerializer.SerializeToElement(Provenance("Observation"));


string Id(Debris drop) => location.debris.GuidOf(drop).ToString("N");

Dictionary<string, JsonElement> Snapshot(bool includeWoodSource = true)
{
    var rows = ((IEnumerable)observe.Invoke(null, new object[] { location, origin.ToPoint(), includeWoodSource })!).Cast<object>();
    return rows.Select(row => JsonSerializer.SerializeToElement(row))
        .ToDictionary(row => row.GetProperty("id").GetString()!);
}

static void Require(bool condition, string message)
{
    if (!condition)
        throw new InvalidOperationException(message);
}

sealed class HeadlessObjectData : ObjectDataDefinition
{
    // Skip loading context-tag assets. This test exercises the actual Debris and Chunk types.
    public override Item CreateItem(ParsedItemData data) => new StardewValley.Object { ItemId = data.ItemId, Stack = 1, HasBeenInInventory = true };
}
