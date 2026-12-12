using System.Reflection;
using System.Runtime.Loader;
using System.Runtime.Serialization;
using System.Text.Json;
using Microsoft.Xna.Framework;
using Netcode;
using StardewValley;
using StardewValley.GameData.Objects;
using StardewValley.GameData.Tools;
using StardewValley.Inventories;
using StardewValley.ItemTypeDefinitions;
using StardewValley.Locations;
using StardewValley.Network;
using StardewValley.Tools;
using SObject = StardewValley.Object;

if (args.Length != 2)
    throw new ArgumentException("Expected the game assembly directory and AgentControl.dll path.");
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string path = Path.GetFullPath(Path.Combine(args[0], name.Name + ".dll"));
    if (!File.Exists(path))
        path = Path.GetFullPath(Path.Combine(args[0], "smapi-internal", name.Name + ".dll"));
    return File.Exists(path) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(path) : null;
};

Game1.netWorldState = new NetRoot<NetWorldState>(new NetWorldState());
Game1.objectData = new Dictionary<string, ObjectData>
{
    ["751"] = new() { Name = "Stone", DisplayName = "Copper Node", Description = "Copper Node", Type = "Minerals", Category = -999 },
    ["130"] = new() { Name = "Chest", DisplayName = "Chest", Description = "Chest", Type = "Basic" },
};
Game1.toolData = new Dictionary<string, ToolData>
{
    ["Axe"] = new(),
    ["Pickaxe"] = new(),
    ["CopperPickaxe"] = new(),
};
ItemRegistry.AddTypeDefinition(new ObjectDataDefinition());
ItemRegistry.AddTypeDefinition(new ToolDataDefinition());

var mine = (MineShaft)FormatterServices.GetUninitializedObject(typeof(MineShaft));
var objects = new GameLocation().Objects;
typeof(GameLocation).GetField("objects")!.SetValue(mine, objects);
typeof(GameLocation).GetField("characters")!.SetValue(mine, new NetCollection<NPC>());
typeof(GameLocation).GetField("name")!.SetValue(mine, new NetString("UndergroundMine1"));
typeof(GameLocation).GetField("uniqueName")!.SetValue(mine, new NetString());
typeof(MineShaft).GetField("netMineLevel", BindingFlags.Instance | BindingFlags.NonPublic)!
    .SetValue(mine, new NetInt(1));
mine.Map = new xTile.Map();

var farmer = (Farmer)FormatterServices.GetUninitializedObject(typeof(Farmer));
typeof(Farmer).GetField(nameof(Farmer.netItems))!.SetValue(farmer, new NetRef<Inventory>(new Inventory()));
typeof(Character).GetField("position")!.SetValue(farmer, new NetPosition());
Game1.game1 = (Game1)FormatterServices.GetUninitializedObject(typeof(Game1));
Game1.game1.instanceGameLocation = mine;
GameRunner.instance = (GameRunner)FormatterServices.GetUninitializedObject(typeof(GameRunner));
GameRunner.instance.gameInstances = new List<Game1> { Game1.game1 };
typeof(Game1).GetField("_player", BindingFlags.Static | BindingFlags.NonPublic)!.SetValue(null, farmer);

var rock = new SObject { ItemId = "751", Name = "Stone", Category = -999, MinutesUntilReady = 5 };
var chest = new SObject { ItemId = "130", Name = "Chest" };
objects.Add(new Vector2(3, 4), rock);
objects.Add(new Vector2(5, 4), chest);

var axe = new Axe { ItemId = "Axe" };
var basic = new Pickaxe { ItemId = "Pickaxe" };
var copper = new Pickaxe { ItemId = "CopperPickaxe", UpgradeLevel = 1, IsEfficient = true };
copper.additionalPower.Value = 1;
farmer.Items.Add(axe);
farmer.Items.Add(null);
farmer.Items.Add(basic);
farmer.Items.Add(copper);

var world = Assembly.LoadFrom(Path.GetFullPath(args[1])).GetType("AgentControl.MineWorld", throwOnError: true)!;
var snapshot = world.GetMethod("Snapshot", BindingFlags.Static | BindingFlags.NonPublic)!;
var selected = world.GetMethod("FirstPickaxe", BindingFlags.Static | BindingFlags.NonPublic)!;
JsonElement Frame() => JsonSerializer.SerializeToElement(snapshot.Invoke(null, new object[] { mine, farmer }));
void Tool(JsonElement frame, int slot, Pickaxe pickaxe, int? hit, int? stamina)
{
    var row = frame.GetProperty("pickaxe");
    var actual = ((int Slot, Pickaxe Tool)?)selected.Invoke(null, new object[] { farmer });
    Require(actual is { } tool && tool.Slot == slot && ReferenceEquals(tool.Tool, pickaxe)
        && row.GetProperty("slot").GetInt32() == slot && row.GetProperty("item_id").GetString() == pickaxe.QualifiedItemId
        && row.GetProperty("upgrade_level").GetInt32() == pickaxe.UpgradeLevel
        && Number(row, "hit_damage") == hit && Number(row, "stamina_per_hit_upper_bound") == stamina,
        $"Selection or tool evidence diverged: {row}");
}

var first = Frame();
Tool(first, 2, basic, hit: 1, stamina: 2);
var node = first.GetProperty("nodes").EnumerateArray().Single();
Require(node.GetProperty("item_id").GetString() == "(O)751" && Number(node, "remaining_durability") == 5,
    "Native breakable-node durability or classification is missing.");
Require(Frame().GetRawText() == first.GetRawText() && rock.MinutesUntilReady == 5 && objects.Pairs.Count() == 2,
    "Reading the same visit changed the world or inventory.");

rock.MinutesUntilReady = 2; // Model a partially damaged original node without swinging a tool.
farmer.Items[2] = null;
var fresh = Frame();
Tool(fresh, 3, copper, hit: 3, stamina: 0);
Require(fresh.GetProperty("nodes")[0].GetProperty("id").GetString() == node.GetProperty("id").GetString()
    && Number(fresh.GetProperty("nodes")[0], "remaining_durability") == 2,
    "Fresh evidence lost the node ID or reused stale durability.");
rock.MinutesUntilReady = -1;
Require(Number(Frame().GetProperty("nodes")[0], "remaining_durability") == 0,
    "A native stone at nonpositive durability must be reported at zero.");

farmer.Items[2] = new NonVanillaPickaxe { ItemId = "Pickaxe", UpgradeLevel = 1 };
Tool(Frame(), 2, (Pickaxe)farmer.Items[2], hit: null, stamina: null);
farmer.Items[2] = basic;
basic.additionalPower.Value = -1;
Tool(Frame(), 2, basic, hit: null, stamina: 2);
basic.additionalPower.Value = int.MaxValue;
Tool(Frame(), 2, basic, hit: null, stamina: 2);
farmer.Items[2] = null;
farmer.Items[3] = null;
Require(Frame().GetProperty("pickaxe").ValueKind == JsonValueKind.Null
    && selected.Invoke(null, new object[] { farmer }) is null, "An axe was advertised as a usable pickaxe.");

mine.mineLevel = 2;
var nextVisit = Frame();
Require(nextVisit.GetProperty("visit_id").GetString() != first.GetProperty("visit_id").GetString()
    && nextVisit.GetProperty("nodes")[0].GetProperty("id").GetString() != node.GetProperty("id").GetString(),
    "A previous visit identity stayed valid after a floor change.");
Console.WriteLine("Native mine node durability, read-only resampling, first pickaxe, damage, stamina and visit boundaries passed.");

static int? Number(JsonElement row, string name) =>
    row.GetProperty(name) is { ValueKind: JsonValueKind.Number } value ? value.GetInt32() : null;

static void Require(bool condition, string message)
{
    if (!condition)
        throw new InvalidOperationException(message);
}

sealed class NonVanillaPickaxe : Pickaxe { }
