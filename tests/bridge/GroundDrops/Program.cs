using System.Collections;
using System.Reflection;
using System.Runtime.Loader;
using System.Text.Json;
using Microsoft.Xna.Framework;
using Netcode;
using StardewValley;
using StardewValley.GameData.Objects;
using StardewValley.ItemTypeDefinitions;
using StardewValley.Network;

if (args.Length != 2)
    throw new ArgumentException("Expected the game assembly directory and AgentControl.dll path.");
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string path = Path.GetFullPath(Path.Combine(args[0], name.Name + ".dll"));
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
var observe = Assembly.LoadFrom(args[1]).GetType("AgentControl.BackpackPickup")!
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

string Id(Debris drop) => location.debris.GuidOf(drop).ToString("N");

Dictionary<string, JsonElement> Snapshot()
{
    var rows = ((IEnumerable)observe.Invoke(null, new object[] { location, origin.ToPoint() })!).Cast<object>();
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
    public override Item CreateItem(ParsedItemData data) => new StardewValley.Object { ItemId = data.ItemId, Stack = 1 };
}
