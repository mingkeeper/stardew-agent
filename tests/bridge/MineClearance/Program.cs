using System.Reflection;
using System.Runtime.Loader;
using System.Runtime.Serialization;
using System.Text.Json;
using Microsoft.Xna.Framework;
using Netcode;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Audio;
using StardewValley.Characters;
using StardewValley.GameData.Objects;
using StardewValley.GameData.Tools;
using StardewValley.GameData.Weapons;
using StardewValley.Inventories;
using StardewValley.ItemTypeDefinitions;
using StardewValley.Locations;
using StardewValley.Monsters;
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
    ["316"] = new() { Name = "Weeds", DisplayName = "Weeds", Description = "Weeds", Type = "Basic", Category = -999 },
};
Game1.toolData = new Dictionary<string, ToolData>
{
    ["Axe"] = new(),
    ["Pickaxe"] = new(),
    ["CopperPickaxe"] = new(),
};
ItemRegistry.AddTypeDefinition(new ObjectDataDefinition());
ItemRegistry.AddTypeDefinition(new ToolDataDefinition());
Game1.weaponData = new Dictionary<string, WeaponData>
{
    ["4"] = new() { Name = "Sword", DisplayName = "Sword", Description = "Sword" },
    ["47"] = new() { Name = "Scythe", DisplayName = "Scythe", Description = "Scythe" },
    ["53"] = new() { Name = "Golden Scythe", DisplayName = "Golden Scythe", Description = "Golden Scythe" },
};
ItemRegistry.AddTypeDefinition(new WeaponDataDefinition());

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
JsonElement Frame() => JsonSerializer.SerializeToElement(snapshot.Invoke(null, new object?[] { mine, farmer, null, null, null, null }));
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
mine.mineLevel = 81;
var weed = new SObject { ItemId = "316", Name = "Weeds", Category = -999, MinutesUntilReady = 2 };
var unknown = new SObject { ItemId = "unrecognized-weed", Name = "Weeds", Category = -999 };
objects.Add(new Vector2(6, 4), weed);
objects.Add(new Vector2(7, 4), unknown);
var purple = Frame();
var weedRow = purple.GetProperty("weeds").EnumerateArray().Single();
Require(weedRow.GetProperty("item_id").GetString() == "(O)316" && Number(weedRow, "remaining_durability") == 2,
    "The floor-81 purple weed is missing or an unknown item was advertised.");
Require(purple.GetProperty("scythe").ValueKind == JsonValueKind.Null,
    "An axe was advertised as a scythe.");
farmer.Items[0] = new MeleeWeapon("4");
farmer.Items[1] = new MeleeWeapon("47");
farmer.Items[2] = new MeleeWeapon("53");
var scytheFrame = Frame();
Require(Number(scytheFrame.GetProperty("scythe"), "slot") == 1
    && Number(scytheFrame.GetProperty("scythe"), "hit_damage") == 1, "The observed native scythe doesn't match its slot or damage.");
farmer.Items[1] = null;
Require(Number(Frame().GetProperty("scythe"), "hit_damage") == 2, "The upgraded native scythe must report its own damage.");
Require(Frame().GetProperty("weeds")[0].GetProperty("id").GetString() == weedRow.GetProperty("id").GetString()
    && weed.MinutesUntilReady == 2, "Reading weeds or tools must not change the floor or weed identity.");
weed.isTemporarilyInvisible = true;
Require(Frame().GetProperty("weeds").GetArrayLength() == 0, "Invisible or unknown weeds must be excluded.");
weed.isTemporarilyInvisible = false;
mine.mineLevel = 82;
Require(Frame().GetProperty("weeds")[0].GetProperty("id").GetString() != weedRow.GetProperty("id").GetString(),
    "The stale weed identity crossed mine visits.");

// Exercise the real bridge's damage hooks around synthetic map changes, without invoking the game loop.
typeof(GameLocation).GetField("terrainFeatures")!.SetValue(mine, new GameLocation().terrainFeatures);
mine.Map.AddLayer(new xTile.Layers.Layer("Back", mine.Map, new xTile.Dimensions.Size(12, 12),
    new xTile.Dimensions.Size(16, 16)));
var blade = (MeleeWeapon)farmer.Items[2];
blade.mostRecentArea = new Rectangle(6 * 64 + 1, 4 * 64 + 1, 100, 15);
var swingType = world.Assembly.GetType("AgentControl.Control+ScytheSwing", throwOnError: true)!;
var swing = Activator.CreateInstance(swingType, mine, farmer, blade, new Point(6, 4), weed)!;
int? BeforeDamage(Farmer actor)
{
    object?[] arguments = { blade, mine, actor, null };
    swingType.GetMethod("BeforeDamage")!.Invoke(null, arguments);
    return (int?)arguments[3];
}
void AfterDamage(int? before) =>
    swingType.GetMethod("TrackDamage")!.Invoke(null, new object?[] { blade, mine, farmer, before });
bool Flag(string name) => (bool)swingType.GetProperty(name)!.GetValue(swing)!;
Require(BeforeDamage((Farmer)FormatterServices.GetUninitializedObject(typeof(Farmer))) is null,
    "A different farmer supplied damage evidence.");
var durability = BeforeDamage(farmer);
Require(durability == 2, "The original weed was not verified before damage.");
weed.MinutesUntilReady = 1;
AfterDamage(durability);
Require(Flag("MineWeedDamaged") && !Flag("MineWeedRemoved"), "Partial damage was mistaken for removal.");
durability = BeforeDamage(farmer);
objects.Remove(new Vector2(6, 4));
AfterDamage(durability);
Require(Flag("MineWeedRemoved"), "The tracked sweep did not verify actual removal.");
var coverage = (HashSet<Point>)swingType.GetField("swept", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(swing)!;
Require(coverage.Contains(new Point(6, 4)) && coverage.Contains(new Point(7, 4)),
    "The native sweep was narrowed to its requested target.");
Require(BeforeDamage(farmer) is null, "A missing object remained eligible for effect evidence.");
CheckInterruptedMining();
CheckSurvivalCombatEvidence();
CheckShamanFollowUp();
CheckGuardedCrabAndMisses();
CheckNativeMineIsolation();
CheckNativeBruteIsolation();
CheckEngagementNodeOffer();
CheckCrabIsolation();
CheckCompactLadderRoutes();
CheckEngagementRangeDetour();
CheckExecutableCompactCandidates();
Console.WriteLine("Native mine rock and weed classification, tools, durability, visits and observed sweep effects passed.");

void CheckExecutableCompactCandidates()
{
    const BindingFlags flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    var type = world.Assembly.GetType("AgentControl.Control", true)!;
    var bridge = Activator.CreateInstance(type, nonPublic: true)!;
    var map = new xTile.Map();
    var size = new xTile.Dimensions.Size(70, 8);
    var cell = new xTile.Dimensions.Size(64, 64);
    var back = new xTile.Layers.Layer("Back", map, size, cell);
    var walls = new xTile.Layers.Layer("Buildings", map, size, cell);
    var sheet = new xTile.Tiles.TileSheet("mine", map, "fixture.png", size, cell);
    map.AddLayer(back);
    map.AddLayer(walls);
    map.AddTileSheet(sheet);
    void Wall(int x, int y, int index = 1)
        => walls.Tiles[x, y] = new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, index);
    void Reset()
    {
        objects.Clear();
        mine.characters.Clear();
        for (int x = 0; x < size.Width; x++)
        for (int y = 0; y < size.Height; y++)
        {
            back.Tiles[x, y] = new xTile.Tiles.StaticTile(back, sheet, xTile.Tiles.BlendMode.Alpha, 0);
            if (y == 3 && x is >= 4 and <= 63 || y == 1 && x is 6 or 22 or 25)
                walls.Tiles[x, y] = null;
            else
                Wall(x, y);
        }
    }
    mine.Map = map;
    mine.mineLevel = 81;
    ((NetString)typeof(GameLocation).GetField("name")!.GetValue(mine)!).Value = "UndergroundMine81";
    Game1.game1.instanceGameLocation = mine;
    farmer.currentLocation = mine;
    farmer.Position = new Vector2(4 * 64, 3 * 64 + 32);
    farmer.health = 100;
    ((NetFloat)typeof(Farmer).GetField("netStamina", flags)!.GetValue(farmer)!).Value = 40;
    farmer.Items.Clear();
    farmer.Items.Add(new Pickaxe { ItemId = "Pickaxe" });
    var survival = type.GetField("mineSurvival", flags)!.GetValue(bridge)!;
    survival.GetType().GetMethod("Enable", flags)!.Invoke(survival,
        new object?[] { "fixture-owner", "fixture-session", farmer.UniqueMultiplayerID, 10, 60, Environment.TickCount64, null });
    type.GetField("survivalLocation", flags)!.SetValue(bridge, mine);
    type.GetField("isolationEpoch", flags)!.SetValue(bridge, 0);
    JArray Observe(string method) => JArray.FromObject(type.GetMethod(method, flags)!
        .Invoke(bridge, new object[] { mine, farmer, "fixture-session", 16 })!);
    void Stone(int x, int y, string id = "751")
    {
        var obj = new SObject { ItemId = id, Name = "Stone", Category = -999, MinutesUntilReady = 2,
            TileLocation = new Vector2(x, y) };
        obj.boundingBox.Value = new Rectangle(x * 64, y * 64, 64, 64);
        objects.Add(obj.TileLocation, obj);
    }
    Reset();
    Wall(22, 1, 173);
    Wall(25, 1, 173);
    Wall(63, 3, 173);
    var ladders = Observe("ObserveLadderRoutes");
    Reset();
    Stone(22, 1);
    Stone(25, 1);
    Stone(57, 3);
    var nodes = Observe("ObserveMineTargetRoutes");
    Reset();
    Stone(22, 3);
    Stone(30, 3);
    Stone(57, 3);
    var cheapest = Observe("ObserveMineTargetRoutes");
    Reset();
    Stone(6, 1, "32");
    Stone(57, 3, "32");
    var exploration = Observe("ObserveMineTargetRoutes");
    Stone(8, 3, "32");
    var easyLocal = Observe("ObserveMineTargetRoutes");
    Reset();
    Wall(63, 3, 173);
    Stone(49, 3);
    Stone(6, 5);
    for (int x = 4; x <= 54; x++)
        walls.Tiles[x, 5] = null;
    walls.Tiles[4, 4] = null;
    walls.Tiles[54, 4] = null;
    var earlier = Observe("ObserveLadderRoutes");
    walls.Tiles[63, 3] = null;
    Stone(63, 3);
    var earlierNode = Observe("ObserveMineTargetRoutes").SingleOrDefault(route => (int?)route["target"]?["x"] == 63);
    objects.Remove(new Vector2(63, 3));
    Wall(63, 3, 173);
    objects.Remove(new Vector2(6, 5));
    Wall(6, 5);
    var noAction = Observe("ObserveLadderRoutes");
    Console.WriteLine($"Compact candidates: ladders={ladders.Count}, nodes={nodes.Count}, exploration={exploration.Count}, earlier={earlier.Count}.");
    Require(ladders.Count == 1 && (int?)ladders[0]["target"]?["x"] == 63,
        "Two geometrically nearer sealed ladders must not hide the reachable third ladder.");
    Require(nodes.Count == 1 && (int?)nodes[0]["target"]?["x"] == 57,
        "Two geometrically nearer sealed ore nodes must not hide the reachable third node.");
    Require(cheapest.Select(route => (int)route["target"]!["x"]!).SequenceEqual(new[] { 22, 30 })
        && (int?)cheapest[0]["cost"] < (int?)cheapest[1]["cost"],
        "Candidate discovery must retain only the two lowest-cost reachable ore targets.");
    Require(exploration.Count == 1 && (int?)exploration[0]["target"]?["x"] == 57 && easyLocal.Count == 0,
        "Only a proved local route may suppress the reachable exploratory stone.");
    Require(earlier.Count == 1 && (int?)earlier[0]["clearance"]?["target"]?["x"] == 6 && noAction.Count == 0,
        "A cheaper route with a late obstacle must not hide an actionable first stone on a safe alternative.");
    Require((int?)earlierNode?["clearance"]?["target"]?["x"] == 6 && earlierNode?["path"] is JArray trace
        && trace.Select(tile => ((int)tile["x"]!, (int)tile["y"]!)).Distinct().Count() == trace.Count,
        "Compact node planning must use the same actionable prefix and never cycle through an irrelevant early obstacle.");

    // A distant obstruction is beyond the executable prefix. It still
    // provides a direction without authorizing its future removal.
    var guide = type.GetMethod("MineGoalSteps", flags);
    Require(guide is not null, "Long paths need a bounded advisory step independent of tool requests.");
    JArray Hints() => JArray.FromObject(guide!.Invoke(bridge, new object[] { mine, farmer })!);
    Require((int?)Hints().Single()["next"]?["x"] == 5,
        "A late obstruction must leave a single walk edge and must not become an executable full route.");
    Reset();
    for (int x = 4; x <= 63; x++)
        walls.Tiles[x, 5] = null;
    walls.Tiles[63, 4] = null;
    Wall(4, 5, 173);
    Stone(54, 3);
    var longWalk = Hints().Single();
    Require((int?)longWalk["next"]?["x"] == 5 && (int?)longWalk["next"]?["y"] == 3
        && (int?)longWalk["goal"]?["x"] == 4 && (int?)longWalk["cost"] > 96 && longWalk["path"] is null,
        "Follow the long bend away from the target. Never grant the entire speculative route.");
    Stone(5, 3);
    Require((string?)Hints().Single()["obstacle_id"] is { Length: > 0 },
        "An immediate obstacle must retain its identity.");
    walls.Tiles[63, 4] = new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1);
    Require(Hints().Count == 0, "Do not guide into a pocket sealed from the goal.");
    // Before the ladder appears, the same bend must lead to unexplored
    // rocks or a remaining monster, even with no visible work by the start.
    objects.Clear();
    walls.Tiles[63, 4] = null;
    walls.Tiles[4, 5] = null;
    Stone(4, 5, "762");
    var rockStep = Hints().Single();
    Require((int?)rockStep["next"]?["x"] == 5 && (int?)rockStep["goal"]?["y"] == 5
        && (int?)rockStep["cost"] > 96, "A distant rock beyond the detour must use the same one-step hint.");
    objects.Clear();
    var farActor = new ShadowBrute { Position = new Vector2(4, 5) * 64, Health = 160,
        currentLocation = mine, Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 } };
    mine.characters.Add(farActor);
    Require((int?)Hints().Single()["next"]?["x"] == 5, "A sealed bend on a monster floor needs the same search.");
    mine.characters.Clear();
    const BindingFlags methods = BindingFlags.Static | BindingFlags.NonPublic;
    var planner = world.Assembly.GetType("AgentControl.MineLadderRoutes", true)!;
    var budgetType = planner.GetNestedType("ExpansionBudget", BindingFlags.NonPublic)!;
    var budget = Activator.CreateInstance(budgetType, 32)!;
    int probes = 0;
    bool Safe(Point _, Point __) { probes++; return true; }
    Func<Point, int> walk = _ => 1;
    var bound = new Point(200, 200);
    var unreachable = planner.GetMethod("Find", methods)!.Invoke(null,
        new object[] { Point.Zero, bound, walk, (Func<Point, Point, bool>)Safe, true, budget });
    Require(unreachable is null && (int)budgetType.GetProperty("Remaining", flags)!.GetValue(budget)! == 0
        && probes == 32 * 4, "Shared ladder searches must stop at their exact expansion allowance.");
    probes = 0;
    var batch = (System.Collections.IEnumerable)planner.GetMethod("FindTargets", methods)!.Invoke(null,
        new object[] { Point.Zero, new[] { bound, bound + new Point(1, 0) }, walk, (Func<Point, Point, bool>)Safe })!;
    Require(!batch.Cast<object>().Any() && probes <= 4096 * 4,
        "An unreachable compact target batch must share one finite expansion ceiling.");
    Console.WriteLine($"No-route budget: exhausted 32 shared ladder expansions and made {probes} edge probes in one target batch.");

}

void CheckEngagementRangeDetour()
{
    const BindingFlags fields = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    const BindingFlags methods = BindingFlags.Static | BindingFlags.NonPublic;
    var type = world.Assembly.GetType("AgentControl.Control", true)!;
    var bridge = Activator.CreateInstance(type, nonPublic: true)!;
    var start = new Point(10, 4);
    var target = new Point(12, 8);
    var stand = new Point(11, 8);
    var path = new[] { new Point(9, 4), new Point(8, 4), new Point(8, 5), new Point(8, 6), new Point(8, 7),
        new Point(9, 7), new Point(9, 8), new Point(10, 8), stand };
    // Observed frame 15 at x=4..15 and y=2..10. Other tiles close the
    // headless fixture. Actor positions after the recorded cancellation are synthetic.
    string[] rows = {
        "############", "############", "####....####", "..#S.S#SWWW#",
        "..S..SW..SS.", "S.....SWWWW.", ".S..S...S#..", ".S.....S.W..", "SWW.W.SSS.S.",
    };
    var map = new xTile.Map();
    var size = new xTile.Dimensions.Size(20, 14);
    var cell = new xTile.Dimensions.Size(64, 64);
    var back = new xTile.Layers.Layer("Back", map, size, cell);
    var walls = new xTile.Layers.Layer("Buildings", map, size, cell);
    var sheet = new xTile.Tiles.TileSheet("mine", map, "fixture.png", size, cell);
    map.AddLayer(back);
    map.AddLayer(walls);
    map.AddTileSheet(sheet);
    mine.Map = map;
    mine.mineLevel = 81;
    ((NetString)typeof(GameLocation).GetField("name")!.GetValue(mine)!).Value = "UndergroundMine81";
    Game1.game1.instanceGameLocation = mine;
    farmer.currentLocation = mine;
    farmer.health = 100;
    ((NetFloat)typeof(Farmer).GetField("netStamina", fields)!.GetValue(farmer)!).Value = 40;
    farmer.Items.Clear();
    farmer.Items.Add(new MeleeWeapon { ItemId = "4" });
    var pickaxe = new Pickaxe { ItemId = "Pickaxe" };
    farmer.Items.Add(pickaxe);
    objects.Clear();
    mine.characters.Clear();
    var brute = new ShadowBrute { Name = "Shadow Brute", Health = 160, currentLocation = mine,
        Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 }, willDestroyObjectsUnderfoot = false,
        Position = new Vector2(13, 8) * 64 };
    mine.characters.Add(brute);
    SObject At(Point tile, string itemId, string name, int health)
    {
        var obj = new SObject { ItemId = itemId, Name = name, MinutesUntilReady = health,
            Category = -999, TileLocation = tile.ToVector2() };
        obj.boundingBox.Value = new Rectangle(tile.X * 64, tile.Y * 64, 64, 64);
        objects.Add(tile.ToVector2(), obj);
        return obj;
    }
    for (int x = 0; x < size.Width; x++)
    for (int y = 0; y < size.Height; y++)
    {
        back.Tiles[x, y] = new xTile.Tiles.StaticTile(back, sheet, xTile.Tiles.BlendMode.Alpha, 0);
        char tile = x is >= 4 and <= 15 && y is >= 2 and <= 10 ? rows[y - 2][x - 4] : '#';
        if (tile == '#' && (x, y) != (13, 8))
            walls.Tiles[x, y] = new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1);
        if (tile == 'S')
            At(new Point(x, y), "751", "Stone", 2);
        if (tile == 'W')
            At(new Point(x, y), "316", "Weeds", 0);
    }
    var stone = objects[target.ToVector2()];
    var guard = type.GetField("mineSurvival", fields)!.GetValue(bridge)!;
    guard.GetType().GetMethod("Enable", fields)!.Invoke(guard,
        new object?[] { "fixture-owner", "fixture-session", farmer.UniqueMultiplayerID, 10, 60, Environment.TickCount64, null });
    type.GetField("survivalLocation", fields)!.SetValue(bridge, mine);
    var sample = type.GetMethod("SampleSurvivalThreats", fields)!;
    void Sample()
    {
        long now = Environment.TickCount64;
        sample.Invoke(bridge, new object[] { mine, now - 16 });
        sample.Invoke(bridge, new object[] { mine, now });
    }
    void Move(Point tile)
    {
        farmer.Position = tile.ToVector2() * 64 + new Vector2(0, 32);
        Sample();
    }
    object[] Observe() => (object[])type.GetMethod("ObserveEngagementNodeRoutes", fields)!
        .Invoke(bridge, new object[] { mine, farmer, "fixture-session" })!;
    Move(start);
    var offeredAt = Environment.TickCount64;
    var offers = Observe();
    Require(offers.Length == 1, "Frame 15 must acquire the initial in-range ground target.");
    var proof = JObject.FromObject(offers[0]);
    Require(proof["path"] is JArray moves && moves.Select(row => new Point((int)row["x"]!, (int)row["y"]!)).SequenceEqual(path)
        && (int?)proof["target"]?["x"] == target.X && (int?)proof["target"]?["y"] == target.Y,
        "The first two steps lead west before the nine-step route returns to the recorded stand.");
    var route = type.GetField("offeredEngagement", fields)!.GetValue(bridge)!;
    var expires = route.GetType().GetProperty("Expires", fields)!;
    var deadline = (long)expires.GetValue(route)!;
    Require(deadline >= offeredAt + 3000 && deadline <= Environment.TickCount64 + 3000,
        "The original offer retains its three-second deadline.");

    var requestType = type.GetNestedType("Request", BindingFlags.NonPublic)!;
    var jobType = type.GetNestedType("Job", BindingFlags.NonPublic)!;
    var miningType = type.GetNestedType("MiningJob", BindingFlags.NonPublic)!;
    object Job(Point rock, int epoch) => Activator.CreateInstance(jobType,
        Activator.CreateInstance(requestType, "fixture-owner", "detour-233", "fixture-session", epoch,
            "mine_node", mine.NameOrUniqueName, rock, null, null, null, null, null)!)!;
    var job = Job(target, 0);
    var mining = Activator.CreateInstance(miningType, mine, farmer, (string)proof["visit_id"]!, (string)proof["target_id"]!)!;
    miningType.GetProperty("Node", fields)!.SetValue(mining, stone);
    var verify = type.GetMethod("VerifyEngagementNodeRoute", fields)!;
    bool Verify(object active) => (bool)verify.Invoke(bridge, new[] { active, mining, mine, farmer, proof })!;
    void SetSuffix(int visited)
        => type.GetMethod("StartRoute", methods)!.Invoke(null,
            new object[] { job, mine, farmer, new Stack<Point>(path.Skip(visited).Reverse()) });
    Require(Verify(job), "The original offer binds at the actual starting tile.");
    Move(path[0]);
    SetSuffix(1);
    Require(Verify(job), "The first west step stays inside the original radius.");
    Move(path[1]);
    SetSuffix(2);
    Require((path[1] - brute.TilePoint).ToVector2().LengthSquared() == 41 && Observe().Length == 0,
        "At the second step, a fresh observation cannot acquire a new target beyond six tiles.");
    Require(Verify(job), "The already accepted native suffix retains this same target through the transient range gap.");

    SetSuffix(3);
    Require(!Verify(job), "A controller that skips part of the approved prefix cannot use the route.");
    SetSuffix(2);
    Require(!Verify(Job(new Point(11, 9), 0)) && !Verify(Job(target, 1)),
        "A different requested stone or generation cannot borrow the accepted route.");
    farmer.Items[1] = new Pickaxe { ItemId = "Pickaxe" };
    Require(!Verify(job), "A replacement pickaxe cannot continue an accepted detour.");
    farmer.Items[1] = pickaxe;
    objects.Remove(target.ToVector2());
    At(target, "751", "Stone", 2);
    Require(!Verify(job), "A replacement stone on the same tile cannot borrow the accepted route.");
    objects[target.ToVector2()] = stone;
    brute.Position += new Vector2(1, 0);
    Sample();
    Require(!Verify(job), "Even movement within the bound monster's original tile revokes the detour.");
    brute.Position -= new Vector2(1, 0);
    Sample();
    var other = new ShadowBrute { Name = "Shadow Brute", currentLocation = mine, Health = 160,
        Position = new Vector2(8, 6) * 64, Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 } };
    mine.characters.Add(other);
    Sample();
    Require(!Verify(job), "A newly nearby monster invalidates the remaining approach.");
    mine.characters.Remove(other);
    Sample();
    expires.SetValue(route, Environment.TickCount64 - 1);
    Require(!Verify(job), "An expired accepted route cannot be renewed from an out-of-range cell.");
    expires.SetValue(route, deadline);

    for (int index = 2; index < path.Length; index++)
    {
        Move(path[index]);
        if (index + 1 < path.Length)
            SetSuffix(index + 1);
        else
            jobType.GetProperty("Route", fields)!.SetValue(job, null);
        Require(Verify(job), "Each remaining tile must independently revalidate the original accepted route.");
    }
    Require((long)expires.GetValue(route)! == deadline, "Validating movement cannot extend the offer deadline.");
    stone.MinutesUntilReady = 1;
    Require(!Verify(job), "A changed durability invalidates the original hit authorization.");
    var fromStand = JObject.FromObject(Observe().Single());
    Require(fromStand["path"] is JArray { Count: 0 } && (int?)fromStand["required_hits"] == 1
        && JToken.DeepEquals(fromStand["guarded_approach"]?[0], fromStand["start"]),
        "The guarded stand may independently offer one new hit after a held stone's durability changes.");
    mine.mineLevel = 82;
    Require(!Verify(job), "The same map and objects under a new native visit cannot continue an old intent.");
    Console.WriteLine("Floor 81 frame 15: retained the nine-step accepted approach across squared range 41 without extending its deadline.");
}

void CheckNativeMineIsolation()
{
    var control = world.Assembly.GetType("AgentControl.Control", throwOnError: true)!;
    var isolation = world.Assembly.GetType("AgentControl.MineIsolation", throwOnError: true)!;
    const BindingFlags methods = BindingFlags.Static | BindingFlags.NonPublic;
    var nativeBarrier = control.GetMethod("FullMineBarrier", methods)!;
    var separated = isolation.GetMethod("Separated", methods)!;
    var quiet = control.GetMethod("QuietSlime", methods)!;
    // Replay actor cells. Walls and exact raw native flags are synthetic because the
    // journal's farmer route_passable does not record the monster's collision plane.
    var start = new Point(12, 11);
    var monster = new Point(15, 10);
    var candidate = new Point(12, 12);
    var plug = new Point(19, 10);
    var location = new GameLocation { Map = new xTile.Map() };
    ((NetString)typeof(GameLocation).GetField("name")!.GetValue(location)!).Value = "UndergroundMine81";
    var tileSize = new xTile.Dimensions.Size(64, 64);
    var size = new xTile.Dimensions.Size(20, 20);
    var buildings = new xTile.Layers.Layer("Buildings", location.Map, size, tileSize);
    location.Map.AddLayer(new xTile.Layers.Layer("Back", location.Map, size, tileSize));
    location.Map.AddLayer(buildings);
    var sheet = new xTile.Tiles.TileSheet("mine", location.Map, "fixture.png", size, tileSize);
    location.Map.AddTileSheet(sheet);
    foreach (var tile in Enumerable.Range(15, 4).SelectMany(x => new[] { new Point(x, 9), new Point(x, 11) })
                .Append(new Point(14, 10)))
        buildings.Tiles[tile.X, tile.Y] = new xTile.Tiles.StaticTile(buildings, sheet, xTile.Tiles.BlendMode.Alpha, 1);
    var barrier = new SObject { ItemId = "751", Name = "Stone", Category = -999, TileLocation = plug.ToVector2() };
    typeof(StardewValley.TerrainFeatures.Flooring).GetField("_FloorPathItemLookup", methods)!
        .SetValue(null, new Dictionary<string, string>());
    barrier.boundingBox.Value = new Rectangle(plug.X * 64, plug.Y * 64, 64, 64);
    location.Objects.Add(plug.ToVector2(), barrier);
    var slime = new GreenSlime { Name = "Sludge", willDestroyObjectsUnderfoot = false };
    bool Solid(Point tile) => (bool)nativeBarrier.Invoke(null, new object[] { location, slime, tile })!;
    bool InMap(Point tile) => tile.X is >= 0 and < 20 && tile.Y is >= 0 and < 20;
    bool Sealed(Point target, params Point[] path)
        => (bool)separated.Invoke(null, new object[] { monster, start, start, target, path, (Func<Point, bool>)InMap, (Func<Point, bool>)Solid })!;
    Require(Solid(plug) && Solid(new Point(14, 10)) && !Solid(new Point(16, 10)),
        "The proof must use the native slime's full object and wall collision.");
    Require(Sealed(candidate) && Sealed(new Point(10, 11), new Point(11, 11)),
        "A stationary ground threat in the synthetic seal permits safe stays and steps away.");
    Require(!Sealed(plug) && !Sealed(candidate, new Point(13, 11)) && !Sealed(new Point(13, 11)),
        "Removing a boundary stone, approaching the monster, or choosing a nearer target must invalidate the proof.");
    barrier.boundingBox.Value = new Rectangle(plug.X * 64, plug.Y * 64, 48, 64);
    Require(!Sealed(candidate), "A partial collision box is not a full-cell seal.");
    Require(location.Objects.Count() == 1 && ReferenceEquals(location.Objects[plug.ToVector2()], barrier),
        "Prospective removal must not alter the native world.");
    Require(quiet.Invoke(null, new object[] { slime }) is true, "An inactive native ground slime is eligible for sampling.");
    slime.readyToJump = 800;
    Require(quiet.Invoke(null, new object[] { slime }) is false, "A slime winding up to jump must remain a threat.");
    slime.readyToJump = -1;
    slime.isGlider.Value = true;
    Require(quiet.Invoke(null, new object[] { slime }) is false, "A flying actor must remain a threat.");
    slime.isGlider.Value = false;
    slime.xVelocity = 1;
    Require(quiet.Invoke(null, new object[] { slime }) is false, "A closing trajectory must invalidate evidence.");
    slime.xVelocity = 0;
    slime.blockedInterval = 3500;
    Require(quiet.Invoke(null, new object[] { slime }) is false, "The native blocked timer can lead to a collision bypass.");
    slime.blockedInterval = 0;
    slime.isCharging = true;
    Require(quiet.Invoke(null, new object[] { slime }) is false, "Native charging bypasses ordinary collision.");

    var bridge = Activator.CreateInstance(control, nonPublic: true)!;
    const BindingFlags instance = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public;
    control.GetProperty("Epoch", instance)!.SetValue(bridge, 6);
    var route = Activator.CreateInstance(control.GetNestedType("IsolationRoute", BindingFlags.NonPublic)!,
        start, new[] { new Point(11, 11) }, new[] { "fixture-sludge" })!;
    var evidence = JObject.FromObject(control.GetMethod("IsolationEvidence", instance)!.Invoke(bridge,
        new[] { location, "fixture-visit", "fixture-node", (object)new Point(10, 11), route })!);
    Require((int?)evidence["control_epoch"] == 6 && (int?)evidence["start"]?["x"] == 12
        && (int?)evidence["stand"]?["x"] == 11 && (int?)evidence["target"]?["x"] == 10
        && (string?)evidence["monster_ids"]?[0] == "fixture-sludge", "The bridge must serialize the exact scoped route.");
    Console.WriteLine($"ISOLATED_ROUTE {evidence.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine("Floor 81 isolated Sludge replay passed with native collision, prospective removal and charge fences.");
}

void CheckNativeBruteIsolation()
{
    const BindingFlags staticMethods = BindingFlags.Static | BindingFlags.NonPublic;
    const BindingFlags instance = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public;
    var control = world.Assembly.GetType("AgentControl.Control", throwOnError: true)!;
    var proof = control.GetMethod("ProveIsolation", instance)!;
    var sample = control.GetMethod("SampleIsolationMonsters", instance)!;
    var idOf = world.GetMethod("Id", staticMethods)!;
    var ground = control.GetMethod("GroundBrute", staticMethods)!;
    var bridge = Activator.CreateInstance(control, nonPublic: true)!;

    // Reconstruct the recorded farmer (4,6) and ground threat (8,6).
    // Tile collision for the actor and its combat flags are constructed,
    // since the recording only exposes the farmer's route_passable.
    var start = new Point(4, 6);
    var node = new Point(2, 6);
    var plug = new Point(7, 6);
    var farPlug = new Point(8, 10);
    var path = new[] { new Point(3, 6) };
    var location = new GameLocation { Map = new xTile.Map() };
    ((NetString)typeof(GameLocation).GetField("name")!.GetValue(location)!).Value = "UndergroundMine82";
    var size = new xTile.Dimensions.Size(20, 20);
    var tileSize = new xTile.Dimensions.Size(64, 64);
    var layer = new xTile.Layers.Layer("Buildings", location.Map, size, tileSize);
    location.Map.AddLayer(new xTile.Layers.Layer("Back", location.Map, size, tileSize));
    location.Map.AddLayer(layer);
    var sheet = new xTile.Tiles.TileSheet("mine", location.Map, "fixture.png", size, tileSize);
    location.Map.AddTileSheet(sheet);
    var walls = Enumerable.Range(7, 3).SelectMany(y => new[] { new Point(7, y), new Point(9, y) })
        .Append(new Point(8, 5)).Append(new Point(9, 6));
    foreach (var cell in walls)
        layer.Tiles[cell.X, cell.Y] = new xTile.Tiles.StaticTile(layer, sheet, xTile.Tiles.BlendMode.Alpha, 1);

    SObject AddStone(Point cell)
    {
        var stone = new SObject { ItemId = "751", Name = "Stone", Category = -999, TileLocation = cell.ToVector2() };
        stone.boundingBox.Value = new Rectangle(cell.X * 64, cell.Y * 64, 64, 64);
        location.Objects.Add(cell.ToVector2(), stone);
        return stone;
    }
    var barrier = AddStone(plug);
    var farBarrier = AddStone(farPlug);
    var brute = new ShadowBrute { Name = "localized fixture", Position = new Vector2(8 * 64, 6 * 64),
        Sprite = new AnimatedSprite(), Health = 160, willDestroyObjectsUnderfoot = false };
    brute.Sprite.SpriteWidth = 16;
    brute.currentLocation = location;
    location.characters.Add(brute);
    var originalPosition = farmer.Position;
    var originalLocation = farmer.currentLocation;
    farmer.Position = start.ToVector2() * 64;
    farmer.currentLocation = location;
    Require(ground.Invoke(null, new object[] { brute }) is true
        && ground.Invoke(null, new object[] { new ShadowShaman { Name = "Shadow Brute" } }) is false
        && ground.Invoke(null, new object[] { new Bat { Name = "Shadow Brute" } }) is false,
        "Exact native ground behavior is required; display names and stationary ranged or flying actors confer no proof.");
    var sampleAt = Environment.TickCount64;
    var actors = (System.Collections.IDictionary)control.GetField("survivalActors", instance)!.GetValue(bridge)!;
    var spacing = world.Assembly.GetType("AgentControl.MineSurvivalSpacing", throwOnError: true)!;
    var bounds = brute.GetBoundingBox();
    actors.Add(brute, spacing.GetMethod("Predict", staticMethods)!
        .Invoke(null, new object[] { bounds, bounds, 16L, false })!);
    foreach (long elapsed in new[] { 600L, 400L, 200L, 0L })
        sample.Invoke(bridge, new object[] { new Monster[] { brute }, sampleAt - elapsed });

    string[]? Prove(Point candidate, Point[] approach)
        => (string[]?)proof.Invoke(bridge, new object?[] { location, farmer, candidate, approach, null });
    string actorId = (string)idOf.Invoke(null, new object[] { brute })!;
    var monsters = Prove(node, path);
    Require(monsters is { Length: 1 } && monsters[0] == actorId,
        "Native terrain and a full collision stone seal the grounded brute while the farmer moves west.");
    Require(Prove(node, new[] { new Point(5, 6) }) is null,
        "Walking toward the actor cannot produce isolation evidence.");
    Require(Prove(farPlug, Array.Empty<Point>()) is null && ReferenceEquals(location.Objects[farPlug.ToVector2()], farBarrier),
        "Even an equally distant stone cannot be struck if its prospective removal opens the seal. The probe preserves the stone.");
    brute.isCharging = true;
    Require(Prove(node, path) is null, "A charging actor bypasses stone and wall collision.");
    brute.isCharging = false;
    brute.isGlider.Value = true;
    Require(Prove(node, path) is null, "An exact brute with a flying flag remains a threat.");
    brute.isGlider.Value = false;
    brute.willDestroyObjectsUnderfoot = true;
    Require(Prove(node, path) is null, "An actor enabled to destroy the obstacle cannot certify it.");
    brute.willDestroyObjectsUnderfoot = false;
    brute.blockedInterval = 5000;
    Require(Prove(node, path) is null, "A pending native charge cannot certify the seal.");
    brute.blockedInterval = 0;
    barrier.boundingBox.Value = new Rectangle(7 * 64, 6 * 64, 48, 64);
    var missing = Prove(node, path);
    Require(missing is null, "Partial object collision is not a durable full-cell barrier.");

    var route = Activator.CreateInstance(control.GetNestedType("IsolationRoute", BindingFlags.NonPublic)!, start, path, monsters)!;
    var evidence = JObject.FromObject(control.GetMethod("IsolationEvidence", instance)!.Invoke(bridge,
        new[] { location, "fixture-visit-82", "fixture-west-node", (object)node, route })!);
    Console.WriteLine($"ISOLATED_BRUTE_ROUTE {evidence.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"ISOLATED_BRUTE_MISSING {JsonSerializer.Serialize(missing ?? Array.Empty<string>())}");
    farmer.Position = originalPosition;
    farmer.currentLocation = originalLocation;
}

void CheckEngagementNodeOffer()
{
    const BindingFlags fields = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    var control = world.Assembly.GetType("AgentControl.Control", throwOnError: true)!;
    var bridge = Activator.CreateInstance(control, nonPublic: true)!;
    var size = new xTile.Dimensions.Size(12, 18);
    var tileSize = new xTile.Dimensions.Size(64, 64);
    var map = new xTile.Map();
    var back = new xTile.Layers.Layer("Back", map, size, tileSize);
    var walls = new xTile.Layers.Layer("Buildings", map, size, tileSize);
    map.AddLayer(back);
    map.AddLayer(walls);
    var sheet = new xTile.Tiles.TileSheet("mine", map, "fixture.png", size, tileSize);
    map.AddTileSheet(sheet);
    for (int x = 0; x < size.Width; x++)
    for (int y = 0; y < size.Height; y++)
    {
        back.Tiles[x, y] = new xTile.Tiles.StaticTile(back, sheet, xTile.Tiles.BlendMode.Alpha, 0);
        if (x != 4 || y is < 6 or > 12)
            walls.Tiles[x, y] = new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1);
    }
    var empty = new GameLocation();
    foreach (var field in new[] { "buildings", "largeTerrainFeatures", "resourceClumps", "furniture", "warps", "doors", "animals", "isFarm", "farmers", "_visitedCollisionTiles" })
        typeof(GameLocation).GetField(field, fields)!.SetValue(mine, typeof(GameLocation).GetField(field, fields)!.GetValue(empty));
    mine.Map = map;
    mine.mineLevel = 82;
    ((NetString)typeof(GameLocation).GetField("name")!.GetValue(mine)!).Value = "UndergroundMine82";
    Game1.game1.instanceGameLocation = mine;
    farmer.currentLocation = mine;
    farmer.Position = new Vector2(4 * 64, 6 * 64 + 32);
    var stamina = new NetFloat(40);
    typeof(Farmer).GetField("netStamina", fields)!.SetValue(farmer, stamina);
    typeof(Farmer).GetField("maxStamina", fields)!.SetValue(farmer, new NetInt(270));
    farmer.Items.Clear();
    farmer.Items.Add(new MeleeWeapon { ItemId = "4" });
    farmer.Items.Add(new Pickaxe { ItemId = "Pickaxe" });
    objects.Clear();
    mine.characters.Clear();
    var stone = new SObject { ItemId = "751", Name = "Stone", Category = -999,
        MinutesUntilReady = 2, TileLocation = new Vector2(4, 8) };
    stone.boundingBox.Value = new Rectangle(4 * 64, 8 * 64, 64, 64);
    objects.Add(stone.TileLocation, stone);
    var brute = new ShadowBrute { Health = 160, willDestroyObjectsUnderfoot = false, Position = new Vector2(4, 12) * 64, currentLocation = mine,
        Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 } };
    mine.characters.Add(brute);

    var planMethod = control.GetMethod("PlanEngagementNode", fields)!;
    object? Plan() => planMethod.Invoke(bridge, new object[] { mine, farmer });
    var collisionBounds = stone.boundingBox.Value;
    var misplaced = collisionBounds;
    misplaced.Offset(8, 0);
    stone.boundingBox.Value = misplaced;
    Require(Plan() is null, "A stone with unverified native collision position cannot be offered.");
    stone.boundingBox.Value = collisionBounds;
    var plan = Plan();
    Require(plan is not null, "The isolated native corridor must offer its one needed engagement stone.");
    JObject Evidence(object route) => JObject.FromObject(control.GetMethod("EngagementEvidence", fields)!.Invoke(bridge, new[] { route })!);
    var evidence = Evidence(plan!);
    Require((int?)evidence["target"]?["y"] == 8 && (int?)evidence["stand"]?["y"] == 7
        && (int?)evidence["engagement_stand"]?["y"] == 11 && (int?)evidence["required_hits"] == 2,
        "The exact runtime serialization must preserve the approach and native clear cost.");
    stone.MinutesUntilReady = 1;
    Require(Plan() is { } partial && (int?)Evidence(partial)["required_hits"] == 1,
        "One remaining hit must be observed freshly after a partial strike.");
    objects.Remove(stone.TileLocation);
    Require(Plan() is null, "An opened path hands priority back to local combat without requesting another stone.");
    objects.Add(stone.TileLocation, stone);
    stone.MinutesUntilReady = 2;

    SObject AddStone(int x, int y, int hits)
    {
        var node = new SObject { ItemId = "751", Name = "Stone", Category = -999,
            MinutesUntilReady = hits, TileLocation = new Vector2(x, y) };
        node.boundingBox.Value = new Rectangle(x * 64, y * 64, 64, 64);
        objects.Add(node.TileLocation, node);
        return node;
    }
    var second = AddStone(4, 9, 1);
    var twoStones = Evidence(Plan() ?? throw new InvalidOperationException("Two consecutive feasible stones must be traced in order."));
    Require(twoStones["blockers"] is JArray { Count: 2 } list && (int?)list[0]["target"]?["y"] == 8
        && (int?)list[1]["target"]?["y"] == 9 && (int?)list[1]["required_hits"] == 1
        && (string?)twoStones["target_id"] == (string?)list[0]["target_id"],
        "Two consecutive obstructions retain the first authorized stone and the later cost separately.");
    stamina.Value = 4;
    Require(Plan() is null, "The first stone alone cannot justify the route when both exceed stamina.");
    stamina.Value = 40;
    objects.Remove(stone.TileLocation);
    Require(Plan() is { } next && (int?)Evidence(next)["target"]?["y"] == 9,
        "After opening the first stone, a fresh sample can select the next obstruction.");
    objects.Add(stone.TileLocation, stone);
    for (int y = 6; y <= 11; y++)
        walls.Tiles[5, y] = null;
    var cheaper = AddStone(5, 7, 1);
    var alternate = Evidence(Plan() ?? throw new InvalidOperationException("A lower-cost alternative should be available."));
    Require((int?)alternate["target"]?["x"] == 5 && (int?)alternate["target"]?["y"] == 7
        && alternate["blockers"] is JArray { Count: 1 }
        && ((JArray)alternate["engagement_path"]!).Count > ((JArray)twoStones["engagement_path"]!).Count,
        "One quick stone can beat a shorter route through two rocks at the shared step and hit rates.");
    objects.Remove(cheaper.TileLocation);
    Require(Plan() is null, "A safe walk should keep priority over all proved clearances.");
    objects.Add(cheaper.TileLocation, cheaper);
    objects.Remove(second.TileLocation);
    brute.Position = new Vector2(4, 7) * 64;
    Require(Plan() is null, "A changed position within immediate strike range invalidates the offer.");
    var sludge = new GreenSlime
    {
        Name = "Sludge", Health = 205, Position = new Vector2(4, 12) * 64, currentLocation = mine,
        Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 }, willDestroyObjectsUnderfoot = false,
    };
    mine.characters.Clear();
    mine.characters.Add(sludge);
    var lookahead = control.GetMethod("EngagementLookahead", BindingFlags.Static | BindingFlags.NonPublic)!;
    int Lookahead(Point start) => (int)lookahead.Invoke(null, new object[] { start, sludge, 12, false })!;
    Require(Lookahead(new Point(4, 6)) == 12 && Lookahead(new Point(4, 5)) == 6,
        "The quiet native slime uses the existing detour budget only when already inside the ordinary detection radius.");
    sludge.readyToJump = 500;
    Require(Lookahead(new Point(4, 6)) == 6, "A jumping slime cannot receive extra offensive reach.");
    var probeMethod = control.GetMethod("PlanEngagementNodeCore", fields)!;
    var probeField = control.GetField("engagementProbe", fields)!;
    JObject Probe()
    {
        probeMethod.Invoke(bridge, new object?[] { mine, farmer, true, null });
        return JObject.FromObject(probeField.GetValue(bridge)!);
    }
    var unverified = Probe();
    Require((string?)unverified["reason"] == "ground_state_unverified"
        && (int?)unverified["target"]?["ready_to_jump"] == 500,
        "The no-offer diagnostic must distinguish jump windup from unknown stone geometry.");
    Require((string?)(unverified["opening"] as JObject)?["kind"] == "walk" && Plan() is null,
        "A slime winding up behind a wall permits a single safe approach, never an isolated mining route.");
    sludge.isCharging = true;
    Require(Probe()["opening"]?.Type is null or JTokenType.Null, "Charging excludes the provisional approach.");
    sludge.isCharging = false;
    sludge.readyToJump = -1;
    sludge.isCharging = true;
    Require(Lookahead(new Point(4, 6)) == 6, "Charging still disables the quiet-ground detour.");
    sludge.isCharging = false;
    sludge.isGlider.Value = true;
    Require(Lookahead(new Point(4, 6)) == 6, "Flying still disables the quiet-ground detour.");
    sludge.isGlider.Value = false;
    objects.Remove(cheaper.TileLocation);
    var free = Probe();
    Require((string?)free["reason"] == "free_route" && (int?)free["free_steps"] > 0
        && (bool?)free["target"]?["ground_eligible"] == true, "The free route diagnostic must report the accepted movement budget.");
    Console.WriteLine($"ENGAGEMENT_PROBE_GROUND {unverified.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"ENGAGEMENT_PROBE_FREE {free.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"ENGAGEMENT_NODE_ROUTE {evidence.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"ENGAGEMENT_NODE_DOUBLE {twoStones.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"ENGAGEMENT_NODE_ALTERNATE {alternate.ToString(Newtonsoft.Json.Formatting.None)}");

    // Two live actors within six tiles and mixed barriers. A complete
    // single-actor route is unavailable, but the first cut is locally safe.
    objects.Clear();
    for (int y = 6; y <= 11; ++y)
        walls.Tiles[5, y] = new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1);
    walls.Tiles[5, 11] = null;
    var metal = new MetalHead { Health = 120, Position = new Vector2(5, 11) * 64, currentLocation = mine,
        Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 16 }, willDestroyObjectsUnderfoot = false };
    mine.characters.Add(metal);
    var cutters = new MeleeWeapon("47");
    farmer.Items.Add(cutters);
    var frontWeed = RestoreWeed(4, 7, "316");
    AddStone(4, 9, 2);
    Require((string?)Probe()["opening"]?["kind"] == "weed", "A pair of actors cannot suppress an adjacent weed cut.");
    objects.Remove(frontWeed.TileLocation);
    Require((string?)Probe()["opening"]?["kind"] == "walk", "After the weed clears, the next action is only one walk step.");
    farmer.Position = new Vector2(4 * 64, 8 * 64 + 32);
    Require((string?)Probe()["opening"]?["kind"] == "stone", "At the next blocker the actor must be resampled before a strike.");
    // A second safe first edge must survive a cheaper path that returns to
    // the previous cell, so the host can reject a cycle without guessing.
    for (int y = 8; y <= 10; y++)
        walls.Tiles[5, y] = null;
    AddStone(5, 8, 2);
    Require(Probe()["alternatives"] is JArray { Count: > 0 },
        "A blocked group needs a second executable first step when available.");
    metal.isGlider.Value = true;
    Require(Probe()["opening"]?.Type is null or JTokenType.Null, "An approaching flier must preempt opening a barrier.");
    farmer.Items.Remove(cutters);

    // Recorded frame 45 geometry near the second stone. The already-mined
    // first stone is restored for the synthetic preceding and partial frames.
    string[] frame45 = {
        ".#.#.....", "##...#...", "##..#.#..", "####.####", "#######.#", "#..####..", "##.####.#",
    };
    mine.characters.Clear();
    objects.Clear();
    for (int x = 0; x < size.Width; x++)
    for (int y = 0; y < size.Height; y++)
    {
        bool walkable = y is >= 6 and <= 12 && x < 9 && frame45[y - 6][x] == '.'
            || (x, y) is (2, 9) or (2, 10);
        walls.Tiles[x, y] = walkable ? null : new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1);
    }
    farmer.Position = new Vector2(4 * 64, 7 * 64 + 32);
    brute.Position = new Vector2(2, 10) * 64;
    brute.Name = "Shadow Brute";
    mine.characters.Add(brute);
    SObject RestoreWeed(int x, int y, string item)
    {
        var tile = new Vector2(x, y);
        walls.Tiles[x, y] = null;
        var weed = new SObject { ItemId = item, Name = "Weeds", Category = -999, TileLocation = tile };
        weed.boundingBox.Value = new Rectangle(x * 64, y * 64, 64, 64);
        objects.Add(tile, weed);
        return weed;
    }
    var flankWeeds = new[] { RestoreWeed(3, 9, "316"), RestoreWeed(3, 10, "318") };
    RestoreWeed(3, 11, "316");
    RestoreWeed(4, 8, "317");
    var first230 = AddStone(3, 7, 2);
    var second230 = AddStone(2, 9, 2);
    var sampling = control.GetMethod("SampleSurvivalThreats", fields)!;
    long sampleTime = Environment.TickCount64 - 64;
    void Sample() => sampling.Invoke(bridge, new object[] { mine, sampleTime++ });
    (JObject? Route, JObject Probe) Floor82()
    {
        var route = probeMethod.Invoke(bridge, new object?[] { mine, farmer, true, null });
        return (route is null ? null : Evidence(route), JObject.FromObject(probeField.GetValue(bridge)!));
    }
    Sample();
    Sample();
    var both = Floor82();
    Require(both.Route?["blockers"] is JArray { Count: 2 }
        && (int?)both.Route?["target"]?["x"] == 3 && both.Route?["guarded_approach"] is null,
        "The first stone is authorized independently of future close combat after it breaks.");
    first230.MinutesUntilReady = 1;
    Sample();
    Require((int?)Floor82().Route?["required_hits"] == 1, "The first stone's new durability determines its next hit.");
    objects.Remove(first230.TileLocation);
    Sample();
    var next230 = Floor82();
    Require(next230.Route?["path"] is JArray { Count: 3 }
        && next230.Route?["guarded_approach"] is JArray { Count: 1 } guarded
        && (int?)guarded[0]["x"] == 2 && (int?)guarded[0]["y"] == 8
        && (int?)next230.Route?["target"]?["y"] == 9 && (int?)next230.Route?["required_hits"] == 2,
        "The second stone protects the one marked stand across the actual three-step approach.");
    Console.WriteLine($"ENGAGEMENT_GUARDED_APPROACH {new JObject { ["route"] = next230.Route, ["probe"] = next230.Probe }.ToString(Newtonsoft.Json.Formatting.None)}");
    typeof(GameLocation).GetField("projectiles")!.SetValue(mine, new GameLocation().projectiles);
    var survival = control.GetField("mineSurvival", fields)!.GetValue(bridge)!;
    survival.GetType().GetMethod("Enable", fields)!.Invoke(survival,
        new object?[] { "fixture-owner", "fixture-session", farmer.UniqueMultiplayerID, 10, 60, Environment.TickCount64, null });
    control.GetField("survivalLocation", fields)!.SetValue(bridge, mine);
    farmer.health = 100;
    Sample();
    var offered = (object[])control.GetMethod("ObserveEngagementNodeRoutes", fields)!
        .Invoke(bridge, new object[] { mine, farmer, "fixture-session" })!;
    Require(offered.Length == 1 && JToken.DeepEquals(JObject.FromObject(offered[0]), next230.Route),
        "The public observe path must emit the exact serialized guarded proof.");
    var requestType = control.GetNestedType("Request", BindingFlags.NonPublic)!;
    var jobType = control.GetNestedType("Job", BindingFlags.NonPublic)!;
    var miningJobType = control.GetNestedType("MiningJob", BindingFlags.NonPublic)!;
    var request = Activator.CreateInstance(requestType, "fixture-owner", "guarded-230", "fixture-session", 0,
        "mine_node", mine.NameOrUniqueName, new Point(2, 9), null, null, null, null, null)!;
    var job = Activator.CreateInstance(jobType, request)!;
    var miningJob = Activator.CreateInstance(miningJobType, mine, farmer,
        (string)next230.Route!["visit_id"]!, (string)next230.Route["target_id"]!)!;
    miningJobType.GetProperty("Node")!.SetValue(miningJob, second230);
    var verify = control.GetMethod("VerifyEngagementNodeRoute", fields)!;
    bool Verify(JObject proof) => (bool)verify.Invoke(bridge, new[] { job, miningJob, mine, farmer, proof })!;
    var oldProof = (JObject)next230.Route.DeepClone();
    oldProof.Remove("guarded_approach");
    Require(!Verify(oldProof) && Verify(next230.Route),
        "Stripping the guarded evidence cannot authorize a new operation.");
    foreach (var cell in new[] { new Point(3, 7), new Point(3, 8), new Point(2, 8) })
    {
        farmer.Position = cell.ToVector2() * 64 + new Vector2(0, 32);
        Sample();
        Require(Verify(next230.Route), "The same native monster and stone must certify every step of an accepted route.");
    }
    brute.Position -= new Vector2(0, 4);
    Sample();
    Require(!Verify(next230.Route), "A live approaching monster must revoke the already-accepted route before the strike.");
    brute.Position += new Vector2(0, 4);
    Sample();
    Sample();
    farmer.Position = new Vector2(2 * 64, 8 * 64 + 32);
    second230.MinutesUntilReady = 1;
    Sample();
    var partial230 = Floor82();
    Require(partial230.Route?["path"] is JArray { Count: 0 } && (int?)partial230.Route?["required_hits"] == 1
        && JToken.DeepEquals(partial230.Route?["guarded_approach"]?[0], partial230.Route?["start"]),
        "A still-present stone must independently protect the close start on the next one-hit operation.");
    Console.WriteLine($"ENGAGEMENT_GUARDED_PARTIAL {new JObject { ["route"] = partial230.Route, ["probe"] = partial230.Probe }.ToString(Newtonsoft.Json.Formatting.None)}");

    brute.Position -= new Vector2(0, 4);
    Sample();
    Require(Floor82().Route is null, "A live approach after the offer revokes the guarded stand.");
    brute.Position += new Vector2(0, 4);
    Sample();
    Sample();
    Require(Floor82().Route is not null, "The unchanged stone can be recertified only after a new stable native sample.");
    brute.isCharging = true;
    Require(Floor82().Route is null, "A charging monster cannot certify the guarded stand.");
    brute.isCharging = false;
    brute.isGlider.Value = true;
    Require(Floor82().Route is null, "A flying monster cannot certify the guarded stand.");
    brute.isGlider.Value = false;
    var other = new ShadowBrute { Name = "Shadow Brute", Health = 160, Position = new Vector2(4, 11) * 64,
        currentLocation = mine, Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 } };
    mine.characters.Add(other);
    Sample();
    Require(Floor82().Route is null, "A second nearby monster vetoes the short approach even behind terrain.");
    mine.characters.Remove(other);
    Sample();
    foreach (var weed in flankWeeds)
        objects.Remove(weed.TileLocation);
    Require(Floor82().Route is null, "A short native collision detour invalidates the stone as protection.");
    foreach (var weed in flankWeeds)
        objects.Add(weed.TileLocation, weed);
    // Floor 95: a stationary ranged monster behind one full stone. This
    // authorizes only removing the barrier, not ignoring a ranged threat.
    mine.characters.Remove(brute);
    var shaman = new ShadowShaman { Name = "Shadow Shaman", Health = 80, Position = brute.Position, currentLocation = mine,
        willDestroyObjectsUnderfoot = false, Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 } };
    mine.characters.Add(shaman);
    Sample();
    Sample();
    var offer = Floor82();
    Require(offer.Route?["guarded_approach"] is JArray { Count: 1 },
        $"A stationary shaman behind one barrier needs a one-hit route: {offer.Probe}");
    Require(control.GetMethod("IsolationEligible", BindingFlags.Static | BindingFlags.NonPublic)!
        .Invoke(null, new object[] { shaman }) is false, "Do not treat a ranged actor as safely isolated.");
    shaman.isCharging = true;
    Require(Floor82().Route is null, "A changing ranged threat must revoke the route.");
    shaman.isCharging = false;
    var inReach = control.GetMethod("WithinMinePickupReach", BindingFlags.Static | BindingFlags.NonPublic);
    Require(inReach is not null && inReach.Invoke(null, new object[] { new Vector2(10, 89), 128 }) is true
        && inReach.Invoke(null, new object[] { new Vector2(10, 89), 64 }) is false
        && inReach.Invoke(null, new object[] { new Vector2(0, 131), 128 }) is false,
        "Floor 92 edge pickup must use a reachable stand within native magnetic range.");
    var balance = control.GetMethod("MinePickupBalanced", BindingFlags.Static | BindingFlags.NonPublic)!;
    bool Balanced(int collected, int gained) => (bool)balance.Invoke(null, new object[] { collected, gained, 1 })!;
    Require(Balanced(1, 2) && Balanced(1, 1) && Balanced(0, 0) && !Balanced(0, 1)
        && !Balanced(1, 0) && !Balanced(2, 2), "Adjacent coal drops must not obscure the target GUID or mask a loss.");
    objects.Remove(second230.TileLocation);
    Require(Floor82().Route is null, "A broken protective stone cannot authorize another strike.");
    Console.WriteLine("ENGAGEMENT_NODE_MISSING []");

    // A shorter path revealed beyond the first stone must not cancel the
    // walk already authorized to its stand. The stone itself is still bound.
    mine.characters.Clear();
    objects.Clear();
    for (int x = 0; x < size.Width; x++)
    for (int y = 0; y < size.Height; y++)
    {
        bool open = x == 4 && y is >= 6 and <= 11 and not 9 || x == 3 && y is >= 8 and <= 10
            || y == 11 && x is 5 or 6;
        walls.Tiles[x, y] = open ? null : new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1);
    }
    farmer.Position = new Vector2(4 * 64, 6 * 64 + 32);
    brute.Position = new Vector2(6, 11) * 64;
    mine.characters.Add(brute);
    var first = AddStone(4, 8, 2);
    Sample();
    Sample();
    var detours = (object[])control.GetMethod("ObserveEngagementNodeRoutes", fields)!
        .Invoke(bridge, new object[] { mine, farmer, "fixture-session" })!;
    Require(detours.Length == 1, $"Publish the detour to the first stone: {Floor82().Probe}");
    var detour = JObject.FromObject(detours[0]);
    job = Activator.CreateInstance(jobType, Activator.CreateInstance(requestType, "fixture-owner", "approach", "fixture-session", 0,
        "mine_node", mine.NameOrUniqueName, new Point(4, 8), null, null, null, null, null))!;
    miningJob = Activator.CreateInstance(miningJobType, mine, farmer,
        (string)detour["visit_id"]!, (string)detour["target_id"]!)!;
    miningJobType.GetProperty("Node")!.SetValue(miningJob, first);
    Require(Verify(detour), "Accept the one-step approach before discovering the shorter path.");
    farmer.Position += new Vector2(0, 64);
    walls.Tiles[4, 9] = null;
    Sample();
    var direct = Evidence(Plan()!);
    Require(direct["engagement_path"]!.Count() < detour["engagement_path"]!.Count() - 1
        && Verify(detour), "Repricing the future path beyond the first stone must not revoke the same safe strike.");
    first.MinutesUntilReady = 1;
    Require(!Verify(detour), "Repricing beyond the stone must not relax the bound first stone's durability.");

    // Translate the floor 113 corner nine cells west. The monster closes
    // during the walk, leaving no safe strike from the original stand.
    objects.Clear();
    for (int x = 0; x < size.Width; x++)
    for (int y = 0; y < size.Height; y++)
    {
        bool open = x is 4 or 5 && y is >= 5 and <= 8;
        walls.Tiles[x, y] = open ? null : new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1);
    }
    AddStone(4, 8, 4);
    AddStone(5, 7, 4);
    AddStone(5, 6, 4);
    AddStone(5, 5, 4);
    farmer.Position += new Vector2(264 - farmer.GetBoundingBox().X, 435 - farmer.GetBoundingBox().Y);
    brute.Position += new Vector2(321 - brute.GetBoundingBox().X, 512 - brute.GetBoundingBox().Y);
    Sample();
    Sample();
    var corner = Probe();
    Require(farmer.TilePoint == new Point(4, 7) && brute.TilePoint == new Point(5, 8)
        && (string?)corner["reason"] == "no_clearance_route", $"The corner must block direct strikes: {corner}");
    Require(corner["opening"] is JObject side && (string?)side["kind"] == "walk" && (int?)side["target"]?["x"] == 4
        && (int?)side["target"]?["y"] == 6 && corner["alternatives"] is not JArray { Count: > 0 },
        "Reposition outside tool range without swinging at either adjacent obstacle.");
    walls.Tiles[4, 6] = new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1);
    Require(Probe()["opening"]?.Type is null or JTokenType.Null,
        "When boxed in, a blocked step cannot authorize a closer strike.");
    walls.Tiles[4, 6] = null;
    farmer.Position = new Vector2(4 * 64, 6 * 64 + 32);
    Sample();
    Require(Plan() is not null || (string?)(Probe()["opening"] as JObject)?["kind"] == "stone",
        "After the step, re-observation must reveal an executable strike toward this threat.");

    // Floor 94 translated by (-27,-24). The only exit from behind a wall
    // improves clearance without reaching a full tile of separation yet.
    mine.characters.Clear();
    objects.Clear();
    for (int x = 0; x < size.Width; x++)
    for (int y = 0; y < size.Height; y++)
    {
        bool open = (x, y) is (4, 7) or (3, 7) or (3, 8) or (3, 9) or (4, 9) or (5, 9) or (5, 8);
        walls.Tiles[x, y] = open ? null : new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1);
    }
    farmer.TemporaryPassableTiles = new();
    AddStone(3, 9, 4);
    AddStone(4, 9, 4);
    farmer.Position += new Vector2(240 - farmer.GetBoundingBox().X, 455 - farmer.GetBoundingBox().Y);
    shaman.Position += new Vector2(302 - shaman.GetBoundingBox().X, 545 - shaman.GetBoundingBox().Y);
    mine.characters.Add(shaman);
    Sample();
    Sample();
    var narrow = Probe();
    Require((string?)narrow["reason"] == "no_clearance_route" && farmer.TilePoint == new Point(4, 7),
        $"Reproduce the pocket behind the wall: {narrow}");
    Require(narrow["opening"] is JObject safer && (string?)safer["kind"] == "walk"
        && (int?)safer["target"]?["x"] == 3 && (int?)safer["target"]?["y"] == 7,
        "A sheltered step which improves the gap must not require clearing the whole buffer at once.");
    shaman.Position -= new Vector2(2, 0);
    Require(Probe()["opening"]?.Type is null or JTokenType.Null, "Motion toward the opening invalidates the stationary margin.");

    // Floor 98, sample 1098. The one-HP flyer is out of reach across
    // rocks and walls. Only the first step toward it can be authorized.
    string[] room = { "######**..", "#####...*.", "###..*....", "....*...*.", ".....##..*", "**..####..", "...#....##", "...#....##" };
    mine.characters.Clear();
    objects.Clear();
    for (int x = 0; x < size.Width; x++)
    for (int y = 0; y < size.Height; y++)
    {
        char symbol = x is >= 1 and <= 10 && y is >= 3 and <= 10 ? room[y - 3][x - 1] : '#';
        walls.Tiles[x, y] = symbol == '#' ? new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1) : null;
        if (symbol == '*')
            AddStone(x, y, 4);
    }
    var flyer = new SquidKid { Health = 1, Name = "Squid Kid", currentLocation = mine,
        Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 16 } };
    flyer.isGlider.Value = true;
    farmer.Position += new Vector2(541 - farmer.GetBoundingBox().X, 322 - farmer.GetBoundingBox().Y);
    flyer.Position += new Vector2(200 - flyer.GetBoundingBox().X, 528 - flyer.GetBoundingBox().Y);
    mine.characters.Add(flyer);
    long end = Environment.TickCount64;
    void FlightSample(long when) => sampling.Invoke(bridge, new object[] { mine, when });
    FlightSample(end - 300);
    Require(Probe()["opening"]?.Type is null or JTokenType.Null, "One observation cannot establish a stationary flyer.");
    FlightSample(end - 200);
    FlightSample(end - 100);
    FlightSample(end);
    var staged = Probe();
    Require(staged["opening"] is JObject step98 && (string?)step98["kind"] == "walk"
        && (string?)step98["monster_id"] == (string?)staged["target"]?["id"] && Plan() is null,
        $"A screened stationary flyer needs one local opening, never an isolation route: {staged}");
    flyer.isCharging = true;
    Require(Probe()["opening"]?.Type is null or JTokenType.Null, "A charging flyer must retain combat priority.");
    flyer.isCharging = false;
    flyer.Position += new Vector2(3, 0);
    Require(Probe()["opening"]?.Type is null or JTokenType.Null, "The first motion revokes the stationary opening.");

    // Floor 98 sample 1452, translated by (-10,-10). Line of sight
    // survived knockback, but for eight seconds there was no local step.
    mine.characters.Clear();
    objects.Clear();
    string[] approach = { "....*#", ".....#", "...**#", ".....#", "...###", "...*.*" };
    for (int x = 0; x < size.Width; x++)
    for (int y = 0; y < size.Height; y++)
    {
        char symbol = x is >= 2 and <= 7 && y is >= 3 and <= 8 ? approach[y - 3][x - 2] : '#';
        walls.Tiles[x, y] = symbol == '#' ? new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1) : null;
        if (symbol == '*')
            AddStone(x, y, 4);
    }
    farmer.Position += new Vector2(263 - farmer.GetBoundingBox().X, 292 - farmer.GetBoundingBox().Y);
    shaman.Position += new Vector2(335 - shaman.GetBoundingBox().X, 479 - shaman.GetBoundingBox().Y);
    shaman.Health = 11;
    mine.characters.Add(shaman);
    end = Environment.TickCount64;
    FlightSample(end - 300);
    Require((string?)Probe()["reason"] == "threat_has_priority", "One ranged sample cannot establish room for a step.");
    FlightSample(end - 200);
    FlightSample(end - 100);
    FlightSample(end);
    var ranged = Probe();
    Require(ranged["opening"] is JObject forward && (string?)forward["kind"] == "walk"
        && (int?)forward["target"]?["x"] == 4 && (int?)forward["target"]?["y"] == 5
        && (string?)forward["monster_id"] == (string?)ranged["target"]?["id"] && Plan() is null,
        $"No direct local action should permit a single approach toward the distant stationary actor: {ranged}");
    mine.projectiles.Add(new StardewValley.Projectiles.BasicProjectile());
    Require((string?)Probe()["reason"] == "threat_has_priority", "An active projectile must preempt the opening.");
    mine.projectiles.Clear();
    shaman.isCharging = true;
    Require((string?)Probe()["reason"] == "threat_has_priority", "The start of a charge must preempt the step.");
    shaman.isCharging = false;
    shaman.Position -= new Vector2(0, 1);
    Require((string?)Probe()["reason"] == "threat_has_priority", "The first new motion must preempt the step.");
    farmer.Position += new Vector2(0, 64);
    end = Environment.TickCount64;
    for (int offset = -300; offset <= 0; offset += 100)
        FlightSample(end + offset);
    Require((string?)Probe()["reason"] == "threat_has_priority", "The next step must restore close-range combat.");
}

void CheckCompactLadderRoutes()
{
    const BindingFlags members = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    var control = world.Assembly.GetType("AgentControl.Control", throwOnError: true)!;
    var bridge = Activator.CreateInstance(control, nonPublic: true)!;
    var plan = control.GetMethod("PlanLadderRoute", members)!;
    var evidence = control.GetMethod("LadderRouteEvidence", members)!;
    var transitionType = world.GetNestedType("Transition", BindingFlags.NonPublic)!;
    var nativeId = world.GetMethod("Id", BindingFlags.Static | BindingFlags.NonPublic)!;
    var rockTile = new Point(16, 23);
    var ladder = new Point(29, 21);
    // Synthetic geometry assembled offline from frame 23 and the separately
    // recorded diagnostic tiles. This is not a same-frame observation.
    string[] cells = {
        ".......####........................?", "..###############..................?",
        ".#################.................?", ".#################.................?",
        ".#################.................?", ".###.#....#....###.................?",
        ".#............#..#.................?", "##............##.#.................?",
        "##...#.....#.....#.................?", "##.#...#....#....#.................?",
        "##...........#.###.................?", "#..#..........#.........#######....?",
        "#.#........#.##.......#########....?", "#..........#.##......##############?",
        "####.........##......##############?", "..###.......###......######...#####?",
        "....######...##......###......#####?", ".........#.#..#....#####.#.....#..#?",
        "..........##..#..#####...#.#......#?", "..........#.#.#########.#......##.#?",
        "..........##..#########.....##....#?", "..........#.#.#######...#..#.#....#?",
        "..........#...#####.#............#.?", "..........#.....S...##.#....#.####.?",
        "..........#....#.#..###.......##.#.?", "..........##..###.......##.......#.?",
        "...........##....#######......#..#.?", "............######...##.......#.##.?",
        ".....................###........#..?", ".....................###...#...##..?",
        "......................###......##..?", ".......................###....##...?",
        "..........................####.....?", "...................................?",
    };
    var map = new xTile.Map();
    var size = new xTile.Dimensions.Size(36, 34);
    var tileSize = new xTile.Dimensions.Size(64, 64);
    var back = new xTile.Layers.Layer("Back", map, size, tileSize);
    var walls = new xTile.Layers.Layer("Buildings", map, size, tileSize);
    map.AddLayer(back);
    map.AddLayer(walls);
    var sheet = new xTile.Tiles.TileSheet("mine", map, "fixture.png", new xTile.Dimensions.Size(16, 16), tileSize);
    map.AddTileSheet(sheet);
    void Terrain(bool partial)
    {
        for (int y = 0; y < cells.Length; y++)
        for (int x = 0; x < cells[y].Length; x++)
        {
            back.Tiles[x, y] = cells[y][x] == '?' || partial && (x > 20 || y > 22)
                ? null : new xTile.Tiles.StaticTile(back, sheet, xTile.Tiles.BlendMode.Alpha, 0);
            walls.Tiles[x, y] = cells[y][x] == '#'
                ? new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1) : null;
        }
    }
    Terrain(partial: true);
    mine.Map = map;
    mine.mineLevel = 82;
    farmer.TemporaryPassableTiles = new();
    typeof(GameLocation).GetField("projectiles")!.SetValue(mine, new GameLocation().projectiles);
    farmer.Position = new Vector2(4 * 64, 6 * 64 + 32);
    mine.characters.Clear();
    objects.Clear();
    SObject AddObstacle(Point tile, string id, string name)
    {
        var item = new SObject { ItemId = id, Name = name, Category = -999, MinutesUntilReady = 4, TileLocation = tile.ToVector2() };
        item.boundingBox.Value = new Rectangle(tile.X * 64, tile.Y * 64, 64, 64);
        objects.Add(tile.ToVector2(), item);
        return item;
    }
    var rock = AddObstacle(rockTile, "751", "Stone");
    object BindLadder()
    {
        walls.Tiles[ladder.X, ladder.Y] = new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 173);
        string id = (string)nativeId.Invoke(null, new object[] { walls.Tiles[ladder.X, ladder.Y]! })!;
        return Activator.CreateInstance(transitionType, $"ladder_down:{id}", "ladder_down", ladder, 83)!;
    }
    var bound = BindLadder();
    object? Plan() => plan.Invoke(bridge, new[] { mine, farmer, bound });
    JObject Proof(object route) => JObject.FromObject(evidence.Invoke(bridge, new[] { route })!);
    Require(Plan() is null, "The incomplete frame-23 plane must not invent a route to the observed ladder.");
    Terrain(partial: false);
    bound = BindLadder();
    var clearance = Proof(Plan() ?? throw new InvalidOperationException("No native clearance proof on the synthetic full layout."));
    Require((string?)clearance["status"] == "clearance" && (int?)clearance["clearance"]?["target"]?["x"] == 16
        && (int?)clearance["clearance"]?["target"]?["y"] == 23 && clearance["path"] is JArray { Count: 47 }
        && clearance["clearance"]?["path"] is JArray { Count: > 16 and <= 40 } && rock.MinutesUntilReady == 4,
        "A compact full-layout proof binds the original first stone and read-only walk prefix.");
    var crab = new RockCrab { Name = "Lava Crab", Health = 120, Position = new Vector2(16, 25) * 64,
        currentLocation = mine, Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 } };
    mine.characters.Add(crab);
    var danger = Plan() ?? throw new InvalidOperationException("No mixed obstruction diagnostic on the synthetic full layout.");
    var blocked = Proof(danger);
    var prefix = (Point[])danger.GetType().GetProperty("DefensePrefix", members)!.GetValue(danger)!;
    Require((string?)blocked["status"] == "threat_blocked" && blocked["blocker_ids"] is JArray { Count: 1 }
        && blocked["clearance"]?.Type == JTokenType.Null && prefix.Length > 0 && !prefix.Contains(rockTile),
        "A monster within two tiles of the first rock permits only safe defense staging.");
    var step = control.GetMethod("SafeLadderApproachStep", members)!;
    Require(step.Invoke(bridge, new object[] { mine, farmer, prefix[0] }) is true,
        "Staging can move along its currently safe native prefix.");
    var oldPosition = crab.Position;
    crab.Position = prefix[0].ToVector2() * 64;
    Require(step.Invoke(bridge, new object[] { mine, farmer, prefix[0] }) is false,
        "A monster entering a certified step blocks it before movement.");
    crab.Position = oldPosition;
    var slime = new GreenSlime { Name = "Sludge", Health = 205, Position = new Vector2(10, 5) * 64,
        currentLocation = mine, Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 } };
    mine.characters.Add(slime);
    var layeredThreats = Plan() ?? throw new InvalidOperationException("The nearer replay threat must retain a defense route.");
    var lead = (string[])layeredThreats.GetType().GetProperty("LeadBlockers", members)!.GetValue(layeredThreats)!;
    Require(Proof(layeredThreats)["blocker_ids"] is JArray { Count: 2 }
        && lead.SequenceEqual(new[] { (string)nativeId.Invoke(null, new object[] { slime })! }),
        "An earlier threat takes precedence over the crab next to the first stone.");
    mine.characters.Remove(slime);
    mine.characters.Remove(crab);
    objects.Remove(rockTile.ToVector2());
    var clear = Proof(Plan() ?? throw new InvalidOperationException("No clear route after the simulated stone removal."));
    Require((string?)clear["status"] == "clear" && clear["path"] is JArray { Count: 47 }
        && clear["blocker_ids"] is JArray { Count: 0 }, "A fresh native clear proof can authorize the full route.");
    var survival = control.GetField("mineSurvival", members)!.GetValue(bridge)!;
    survival.GetType().GetMethod("Enable", members)!.Invoke(survival,
        new object?[] { "fixture-owner", "fixture-session", farmer.UniqueMultiplayerID, 10, 60, Environment.TickCount64, null });
    control.GetField("survivalLocation", members)!.SetValue(bridge, mine);
    control.GetField("isolationEpoch", members)!.SetValue(bridge, 0);
    farmer.health = 100;
    var observed = (object[])control.GetMethod("ObserveLadderRoutes", members)!
        .Invoke(bridge, new object[] { mine, farmer, "fixture-session", 16 })!;
    Require(observed.Length == 1 && JToken.DeepEquals(clear, JObject.FromObject(observed[0])),
        "The public same-frame observation must serialize the native route beyond the ordinary radius.");
    var walkMethod = control.GetMethod("ApproachLadderRoute", members)!;
    var requestType = control.GetNestedType("Request", BindingFlags.NonPublic)!;
    var jobType = control.GetNestedType("Job", BindingFlags.NonPublic)!;
    var miningType = control.GetNestedType("MiningJob", BindingFlags.NonPublic)!;
    object BindWalk(string operation, JObject submitted)
    {
        var request = Activator.CreateInstance(requestType, "fixture-owner", operation, "fixture-session", 0,
            "mine_transition", mine.NameOrUniqueName, ladder, null, null, null, null, null)!;
        var job = Activator.CreateInstance(jobType, request)!;
        var mining = Activator.CreateInstance(miningType, mine, farmer,
            (string)clear["visit_id"]!, (string)clear["target_id"]!)!;
        jobType.GetProperty("Mining")!.SetValue(job, mining);
        Require(walkMethod.Invoke(bridge, new[] { job, mining, mine, farmer, submitted, bound, null }) is false,
            "A distant ladder may never be invoked while binding the route.");
        return job;
    }
    var stale = (JObject)clear.DeepClone();
    stale["control_epoch"] = 1;
    Require(jobType.GetProperty("Route")!.GetValue(BindWalk("stale-proof", stale)) is null,
        "A mismatched generation must fail before a native walk is prepared.");
    var walk = jobType.GetProperty("Route")!.GetValue(BindWalk("matching-proof", clear));
    var walkPath = walk?.GetType().GetField("pathToEndPoint", members)?.GetValue(walk) as Stack<Point>;
    Require(walkPath is { Count: 47 } && walkPath.Select(tile => (tile.X, tile.Y))
            .SequenceEqual(clear["path"]!.Select(tile => ((int)tile["x"]!, (int)tile["y"]!))),
        "The bridge must prepare exactly the witnessed path, not a separate unguarded route.");
    AddObstacle(rockTile, "316", "Weeds");
    farmer.Items.Add(new MeleeWeapon("47"));
    Require((string?)Proof(Plan()!)["clearance"]?["kind"] == "weed", "A native weed uses the same first-obstacle route evidence.");
    var sameDownLadder = world.GetMethod("SameDownLadder", BindingFlags.Static | BindingFlags.NonPublic)!;
    Require(sameDownLadder.Invoke(null, new[] { mine, bound }) is true, "The native ladder ID is bound to the planned tile.");
    BindLadder();
    Require(sameDownLadder.Invoke(null, new[] { mine, bound }) is false, "A replacement ladder at the same coordinates invalidates the proof.");

    // A single synthetic native map at each assertion. The short bypass around
    // two stones costs less than striking them. Removing that bypass yields a
    // prospect for both stones while authorizing only the first action.
    for (int y = 0; y < size.Height; y++)
    for (int x = 0; x < size.Width; x++)
    {
        back.Tiles[x, y] = y == 6 && x is >= 4 and <= 30
            ? new xTile.Tiles.StaticTile(back, sheet, xTile.Tiles.BlendMode.Alpha, 0) : null;
        walls.Tiles[x, y] = null;
    }
    objects.Clear();
    var distant = new Point(28, 6);
    var firstTile = new Point(10, 6);
    var secondTile = new Point(14, 6);
    var distantNode = AddObstacle(distant, "751", "Stone");
    var firstStone = AddObstacle(firstTile, "751", "Stone");
    var secondStone = AddObstacle(secondTile, "751", "Stone");
    for (int x = 9; x <= 15; x++)
        back.Tiles[x, 5] = new xTile.Tiles.StaticTile(back, sheet, xTile.Tiles.BlendMode.Alpha, 0);
    var targetObserver = control.GetMethod("ObserveMineTargetRoutes", members)
        ?? throw new InvalidOperationException("The native observation cannot route to a valuable stone outside radius 16.");
    JArray Targets() => JArray.FromObject(targetObserver.Invoke(bridge, new object[] { mine, farmer, "fixture-session", 16 })!);
    JObject TargetFrame(JArray routes)
        => JObject.FromObject(snapshot.Invoke(null, new object?[] { mine, farmer, null, null, null, routes.ToArray() })!);
    var nodeRoutes = Targets();
    var detour = nodeRoutes.Single();
    Require((string?)detour["status"] == "clear" && (int?)detour["cost"] == 25
        && (string?)detour["target_id"] == (string)nativeId.Invoke(null, new object[] { distantNode })!
        && detour["path"]!.Any(step => (int)step["y"]! == 5), "A cheaper walk must beat the prospective stone shortcut.");
    var nodeFrame = TargetFrame(nodeRoutes);
    for (int x = 9; x <= 15; x++)
        back.Tiles[x, 5] = null;
    var clearanceRoutes = Targets();
    var targetClearance = clearanceRoutes.Single();
    var clearanceFrame = TargetFrame(clearanceRoutes);
    var obstacle = targetClearance["clearance"]!;
    Require((string?)targetClearance["status"] == "clearance"
        && (string?)obstacle["kind"] == "stone" && (int?)obstacle["target"]?["x"] == 10
        && obstacle["path"] is JArray { Count: 5 } && targetClearance["path"] is JArray { Count: 23 }
        && (int?)targetClearance["cost"] > 23 + 5 && (int?)obstacle["remaining_durability"] == 4,
        "The cost covers the route but the action ends at the first stone.");
    objects.Remove(firstTile.ToVector2());
    var targetWeed = AddObstacle(firstTile, "316", "Weeds");
    var weedRoute = Targets().Single();
    Require((string?)weedRoute["clearance"]?["kind"] == "weed"
        && (int?)weedRoute["clearance"]?["target"]?["x"] == 10 && targetWeed.MinutesUntilReady == 4,
        "A native weed is a bounded prospective route obstacle.");
    objects.Remove(firstTile.ToVector2());
    objects.Add(firstTile.ToVector2(), firstStone);

    var routeMethod = control.GetMethod("ApproachTargetRoute", members)!;
    var routeProperty = jobType.GetProperty("Route")!;
    var heldPickaxe = farmer.Items.OfType<Pickaxe>().First();
    (object Job, object Mining) BindTarget(string operation, string command, Point aim, JToken proof, string id, Item? tool, int hits = 1)
    {
        var request = Activator.CreateInstance(requestType, "fixture-owner", operation, "fixture-session", 0,
            command, mine.NameOrUniqueName, aim, null, null, null, null, null)!;
        var job = Activator.CreateInstance(jobType, request)!;
        var mining = Activator.CreateInstance(miningType, mine, farmer, (string)proof["visit_id"]!, id)!;
        jobType.GetProperty("Mining")!.SetValue(job, mining);
        Require(routeMethod.Invoke(bridge, new[] { job, mining, mine, farmer, proof, tool, hits }) is false,
            "No native action on the first frame of a distant route.");
        return (job, mining);
    }
    string firstId = (string)obstacle["target_id"]!;
    string distantId = (string)targetClearance["target_id"]!;
    farmer.movementDirections = new List<int>();
    farmer.isSitting = new NetBool();
    var activeJob = control.GetField("active", members)!;
    var poll = control.GetMethod("Handle", members)!;
    var finish = control.GetMethod("Finish", members)!;
    JObject RejectAfterWalk(string scenario, string routeArg, JToken proof)
    {
        var aimed = proof["clearance"] as JObject ?? proof;
        var tile = new Point((int)aimed["target"]!["x"]!, (int)aimed["target"]!["y"]!);
        var id = (string)aimed["target_id"]!;
        var stone = objects[tile.ToVector2()];
        var args = new JObject { ["visit_id"] = proof["visit_id"], ["target_id"] = id,
            ["max_hits"] = 1, [routeArg] = proof };
        var request = Activator.CreateInstance(requestType, "fixture-owner", scenario, "fixture-session", 0,
            "mine_node", mine.NameOrUniqueName, tile, null, null, null, null, args.ToString(Newtonsoft.Json.Formatting.None))!;
        var job = Activator.CreateInstance(jobType, request)!;
        var mining = Activator.CreateInstance(miningType, mine, farmer, (string)proof["visit_id"]!, id)!;
        miningType.GetProperty("Node")!.SetValue(mining, stone);
        miningType.GetProperty("EffectTile")!.SetValue(mining, tile);
        jobType.GetProperty("Mining")!.SetValue(job, mining);
        jobType.GetProperty("NavigationBefore")!.SetValue(job, miningType.GetMethod("Evidence")!.Invoke(mining, new object[] { mine, farmer }));
        activeJob.SetValue(bridge, job);
        var oldPosition = farmer.Position;
        object? Approach() => routeArg == "ladder_route" ? walkMethod.Invoke(bridge, new[] { job, mining, mine, farmer, proof, null, heldPickaxe })
            : routeMethod.Invoke(bridge, new[] { job, mining, mine, farmer, proof, heldPickaxe, 1 });
        Point? blockedStep = null;
        xTile.Tiles.Tile? previousTerrain = null;
        Monster? entered = null;
        if (scenario != "unbound")
        {
            Require(Approach() is false && routeProperty.GetValue(job) is { }, "The prefix must be verified before this rejection fixture.");
            var route = routeProperty.GetValue(job)!;
            var pending = (Stack<Point>)route.GetType().GetField("pathToEndPoint", members)!.GetValue(route)!;
            var arrived = pending.Pop();
            farmer.Position += (arrived - farmer.TilePoint).ToVector2() * 64;
            ((List<object>)jobType.GetProperty("Traversed")!.GetValue(job)!).Add(new { x = arrived.X, y = arrived.Y });
            var next = pending.Peek();
            if (scenario == "ladder-threat")
            {
                entered = new GreenSlime { Name = "Sludge", Health = 205, Position = next.ToVector2() * 64,
                    currentLocation = mine, Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 } };
                mine.characters.Add(entered);
            }
            else
            {
                blockedStep = next;
                previousTerrain = back.Tiles[next.X, next.Y];
                back.Tiles[next.X, next.Y] = null;
            }
        }
        var incidental = new SObject { ItemId = "751", Stack = 1 };
        farmer.Items.Add(incidental);
        var slot = farmer.Items.IndexOf(heldPickaxe);
        if (scenario == "changed-tool")
            farmer.Items[slot] = new Pickaxe { ItemId = heldPickaxe.ItemId };
        if (scenario == "changed-stone")
            stone.MinutesUntilReady--;
        if (scenario == "replaced-stone")
            objects[tile.ToVector2()] = new SObject { ItemId = stone.ItemId, Category = -999,
                MinutesUntilReady = stone.MinutesUntilReady, TileLocation = tile.ToVector2() };
        var epoch = control.GetProperty("Epoch", members)!;
        if (scenario == "changed-epoch")
            epoch.SetValue(bridge, 1);
        if (scenario == "changed-visit")
            miningType.GetField("<Visit>k__BackingField", members)!.SetValue(mining, "earlier-visit");
        if (scenario == "pending-action")
            miningType.GetProperty("NextAction")!.SetValue(mining, 1L);
        if (scenario == "already-hit")
            miningType.GetProperty("Hits")!.SetValue(mining, 1);
        farmer.UsingTool = scenario == "busy-tool";
        jobType.GetProperty("Invoked")!.SetValue(job, scenario == "already-invoked");
        string reason = routeArg == "ladder_route" ? "mine_ladder_route_unverified" : "mine_target_route_unverified";
        string status = scenario is "unknown" or "partial" ? scenario : "failed";
        if (scenario is "direct-terrain" or "target-terrain" or "ladder-threat" or "changed-tool" or "changed-stone"
            or "replaced-stone" or "changed-epoch" or "changed-visit")
            Require(Approach() is false, "The changed step or binding must reject without invoking the pickaxe.");
        else
            finish.Invoke(bridge, new object?[] { job, status, reason, null, null });
        var raw = new JObject
        {
            ["op"] = "mine_node", ["owner"] = "fixture-owner", ["operation_id"] = scenario, ["session_id"] = "fixture-session",
            ["control_epoch"] = 0, ["poll"] = true, ["action_args"] = args,
            ["target"] = aimed["target"]!.DeepClone(),
        };
        var receipt = JObject.FromObject(poll.Invoke(bridge, new object[] { raw, "fixture-session" })!);
        Require((string?)receipt["status"] == status && (string?)receipt["reason"] == reason
            && JToken.DeepEquals(receipt, JObject.FromObject(poll.Invoke(bridge, new object[] { raw, "fixture-session" })!)),
            "Route rejection must preserve its original status and replay exactly.");
        if (blockedStep is { } cell)
            back.Tiles[cell.X, cell.Y] = previousTerrain;
        if (entered is not null)
            mine.characters.Remove(entered);
        if (scenario == "replaced-stone")
            objects[tile.ToVector2()] = stone;
        if (scenario == "changed-stone")
            stone.MinutesUntilReady++;
        farmer.Items[slot] = heldPickaxe;
        farmer.Items.Remove(incidental);
        farmer.UsingTool = false;
        farmer.Position = oldPosition;
        epoch.SetValue(bridge, 0);
        return receipt;
    }
    void RequireUnstruck(JObject receipt)
    {
        Require((string?)receipt["after"]?["node_strike"] == "not_invoked" && (int?)receipt["after"]?["hits"] == 0
            && (int?)receipt["after"]?["remaining_durability"] == 4
            && (int?)receipt["before"]?["position"]?["x"] == 4 && (int?)receipt["after"]?["position"]?["x"] == 5
            && receipt["route"] is JArray { Count: 1 } && receipt["after"]?["inventory_gains"] is JArray { Count: 1 }
            && receipt["after"]?["picked_up"] is JArray { Count: 0 } && receipt["after"]?["pickup_batches"] is JArray { Count: 0 },
            "A verified prefix rejection should attest no pickaxe call while preserving travel and incidental inventory gains.");
    }
    RequireUnstruck(RejectAfterWalk("target-terrain", "target_route", targetClearance));
    for (int x = 9; x <= 15; x++)
        back.Tiles[x, 5] = new xTile.Tiles.StaticTile(back, sheet, xTile.Tiles.BlendMode.Alpha, 0);
    RequireUnstruck(RejectAfterWalk("direct-terrain", "target_route", Targets().Single()));
    for (int x = 9; x <= 15; x++)
        back.Tiles[x, 5] = null;
    walls.Tiles[29, 6] = new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 173);
    var ladderClearance = JArray.FromObject(control.GetMethod("ObserveLadderRoutes", members)!
        .Invoke(bridge, new object[] { mine, farmer, "fixture-session", 16 })!).Single();
    RequireUnstruck(RejectAfterWalk("ladder-threat", "ladder_route", ladderClearance));
    walls.Tiles[29, 6] = null;
    foreach (string scenario in new[] { "unbound", "unknown", "partial", "already-invoked", "already-hit", "busy-tool",
        "pending-action", "changed-tool", "changed-stone", "replaced-stone", "changed-epoch", "changed-visit" })
        Require(RejectAfterWalk(scenario, "target_route", targetClearance)["after"]?["node_strike"] is null,
            $"The {scenario} rejection must not get a no-strike marker.");
    Console.WriteLine("Far ladder and target rejection preserve travel and incidental pickup with native no-strike proof.");
    var staleTarget = (JObject)targetClearance.DeepClone();
    staleTarget["control_epoch"] = 1;
    Require(routeProperty.GetValue(BindTarget("target-epoch", "mine_node", firstTile, staleTarget, firstId, heldPickaxe).Job) is null
        && routeProperty.GetValue(BindTarget("wrong-root", "mine_node", distant, targetClearance, distantId, heldPickaxe).Job) is null
        && routeProperty.GetValue(BindTarget("two-strikes", "mine_node", firstTile, targetClearance, firstId, heldPickaxe, 2).Job) is null,
        "Reject a stale epoch, the root past a blocker, and more than one strike.");
    var accepted = BindTarget("first-target-obstacle", "mine_node", firstTile, targetClearance, firstId, heldPickaxe);
    var acceptedPath = (Stack<Point>)routeProperty.GetValue(accepted.Job)!.GetType()
        .GetField("pathToEndPoint", members)!.GetValue(routeProperty.GetValue(accepted.Job))!;
    Require(acceptedPath.Count == 5 && acceptedPath.Last() == new Point(9, 6),
        "The bound route ends one tile before the first obstacle, not at the far target.");
    var ambush = new GreenSlime { Name = "Sludge", Health = 205, Position = acceptedPath.Peek().ToVector2() * 64,
        currentLocation = mine, Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 } };
    mine.characters.Add(ambush);
    farmer.movementDirections = new List<int>();
    farmer.isSitting = new NetBool();
    Require(routeMethod.Invoke(bridge, new[] { accepted.Job, accepted.Mining, mine, farmer, targetClearance, heldPickaxe, 1 }) is false
        && routeProperty.GetValue(accepted.Job) is null && firstStone.MinutesUntilReady == 4,
        "A monster crossing into the next step must cancel before moving or striking.");
    mine.characters.Remove(ambush);
    objects.Remove(firstTile.ToVector2());
    Require(routeProperty.GetValue(BindTarget("old-target-obstacle", "mine_node", firstTile, targetClearance, firstId, heldPickaxe).Job) is null
        && (int?)Targets().Single()["clearance"]?["target"]?["x"] == 14,
        "Clearing the first obstacle requires a new frame before acting on the next.");
    objects.Remove(secondTile.ToVector2());
    objects.Remove(distant.ToVector2());

    var front = new xTile.Layers.Layer("Front", map, size, tileSize);
    map.AddLayer(front);
    walls.Tiles[28, 6] = new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 194);
    front.Tiles[28, 5] = new xTile.Tiles.StaticTile(front, sheet, xTile.Tiles.BlendMode.Alpha, 178);
    typeof(GameLocation).GetField(nameof(GameLocation.overlayObjects))!.SetValue(mine, new GameLocation().overlayObjects);
    typeof(Farmer).GetField(nameof(Farmer.chestConsumedMineLevels))!.SetValue(farmer, new NetIntDictionary<bool, NetBool>());
    var rewardChest = new StardewValley.Objects.Chest();
    rewardChest.Items.Add(new SObject { ItemId = "382", Stack = 1 });
    var chestTile = new Point(29, 6);
    mine.overlayObjects[chestTile.ToVector2()] = rewardChest;
    // The coal bag itself may not be prospectively traversed to reach the chest.
    for (int x = 27; x <= 29; x++)
        back.Tiles[x, 5] = new xTile.Tiles.StaticTile(back, sheet, xTile.Tiles.BlendMode.Alpha, 0);
    var rewardRoutes = Targets();
    var coalRoute = rewardRoutes.Single(row => (string?)row["target_kind"] == "coal_bag");
    var chestRoute = rewardRoutes.Single(row => (string?)row["target_kind"] == "chest");
    Require((string?)coalRoute["status"] == "clear" && (string?)chestRoute["status"] == "clear"
        && (string?)coalRoute["target_id"] == "coal_bag:28:6"
        && (string?)chestRoute["target_id"] == $"chest:{nativeId.Invoke(null, new object[] { rewardChest })}",
        "Same-frame native chest and coal pairs get separate actionable far routes.");
    string visit = (string)coalRoute["visit_id"]!;
    var wireFrame = TargetFrame(rewardRoutes);
    Require((string?)wireFrame["visit_id"] == visit && JToken.DeepEquals(wireFrame["target_routes"], rewardRoutes),
        "MineWorld publishes each witness in the same mine snapshot.");
    string coalId = (string)coalRoute["target_id"]!;
    var coalWalk = BindTarget("distant-coal", "mine_reward", distant, coalRoute, coalId, null);
    Require(routeProperty.GetValue(coalWalk.Job) is not null, "Route proof must bind the existing reward action.");
    walls.Tiles[28, 6] = new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 194);
    Require(routeMethod.Invoke(bridge, new[] { coalWalk.Job, coalWalk.Mining, mine, farmer, coalRoute, null, 1 }) is false
        && routeProperty.GetValue(coalWalk.Job) is null, "Replacing an active coal pair must invalidate its movement.");

    Console.WriteLine($"FAR_TARGET_REWARDS {wireFrame.ToString(Newtonsoft.Json.Formatting.None)}");
    front.Tiles[28, 5] = null;
    walls.Tiles[28, 6] = null;
    mine.overlayObjects.Clear();
    Game1.objectData["32"] = Game1.objectData["751"];
    var plain = AddObstacle(distant, "32", "Stone");
    Require((string?)Targets().Single()["target_id"] == (string)nativeId.Invoke(null, new object[] { plain })!,
        "Use a far exploratory stone only without a ladder or local targets.");
    walls.Tiles[29, 6] = new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 173);
    Require(Targets().Count == 0, "A known far ladder suppresses the exploratory stone fallback.");
    walls.Tiles[29, 6] = null;
    var near = AddObstacle(new Point(6, 6), "32", "Stone");
    Require(Targets().Count == 0, "A local node suppresses the exploratory far-stone fallback.");
    objects.Remove(near.TileLocation);
    back.Tiles[20, 6] = null;
    Require(Targets().Count == 0, "A missing native terrain cell must not authorize a far route.");
    Console.WriteLine($"FAR_TARGET_NODE {nodeFrame.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"FAR_TARGET_CLEARANCE {clearanceFrame.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"FAR_LADDER_CLEARANCE {clearance.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"FAR_LADDER_THREAT {blocked.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"FAR_LADDER_CLEAR {clear.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine("FAR_LADDER_MISSING []");
}

void CheckCrabIsolation()
{
    const BindingFlags fields = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    const BindingFlags methods = BindingFlags.Static | BindingFlags.NonPublic;
    var control = world.Assembly.GetType("AgentControl.Control", throwOnError: true)!;
    var bridge = Activator.CreateInstance(control, nonPublic: true)!;
    var plan = control.GetMethod("PlanEngagementNodeCore", fields)!;
    var probeField = control.GetField("engagementProbe", fields)!;
    var sample = control.GetMethod("SampleIsolationMonsters", fields)!;
    var prove = control.GetMethod("ProveIsolation", fields)!;
    var pathFor = control.GetMethod("FindIsolationPath", methods)!;
    var start = new Point(4, 7);
    var rockTile = new Point(3, 7);

    // Frame 24 terrain and actor tiles. Shell flags are synthetic because the
    // bridge did not capture them in the recording.
    string[] rows = {
        ".......####....", "..#############", ".##############", ".##############", ".##############",
        ".###..#....##.#", ".#............#", "##.#...........", "##.............", "##.............",
        "##........#....", "#..#....#.#.#.#", "#..#.#..#....##", "#...##.......##", "####....###..##",
    };
    var map = new xTile.Map();
    var size = new xTile.Dimensions.Size(15, 15);
    var tileSize = new xTile.Dimensions.Size(64, 64);
    var back = new xTile.Layers.Layer("Back", map, size, tileSize);
    var walls = new xTile.Layers.Layer("Buildings", map, size, tileSize);
    map.AddLayer(back);
    map.AddLayer(walls);
    var sheet = new xTile.Tiles.TileSheet("fixture", map, "fixture.png", size, tileSize);
    map.AddTileSheet(sheet);
    void SetWall(int x, int y, bool blocked)
        => walls.Tiles[x, y] = blocked ? new xTile.Tiles.StaticTile(walls, sheet, xTile.Tiles.BlendMode.Alpha, 1) : null;
    for (int y = 0; y < rows.Length; y++)
    for (int x = 0; x < rows[y].Length; x++)
    {
        back.Tiles[x, y] = new xTile.Tiles.StaticTile(back, sheet, xTile.Tiles.BlendMode.Alpha, 0);
        SetWall(x, y, rows[y][x] == '#' && (x, y) is not (3, 7) and not (8, 11));
    }
    mine.Map = map;
    mine.characters.Clear();
    objects.Clear();
    SObject AddRock(Point tile)
    {
        var node = new SObject { ItemId = "751", Name = "Stone", Category = -999, MinutesUntilReady = 4,
            TileLocation = tile.ToVector2() };
        node.boundingBox.Value = new Rectangle(tile.X * 64, tile.Y * 64, 64, 64);
        objects.Add(node.TileLocation, node);
        return node;
    }
    var node = AddRock(rockTile);
    farmer.Position = new Vector2(start.X * 64, start.Y * 64 + 36);
    var crab = new RockCrab { Name = "Lava Crab", Health = 120, Position = new Vector2(512, 704), currentLocation = mine,
        Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 }, waiter = true, willDestroyObjectsUnderfoot = false };
    mine.characters.Add(crab);
    var shaman = new ShadowShaman { Health = 80, Position = new Vector2(10, 11) * 64, currentLocation = mine,
        Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 } };
    mine.characters.Add(shaman);

    string Id(object actor) => (string)world.GetMethod("Id", methods)!.Invoke(null, new[] { actor })!;
    var visit = (string)world.GetMethod("Visit", methods)!.Invoke(null, new object[] { mine })!;
    Point[]? PathFor(Point tile) => (Point[]?)pathFor.Invoke(null, new object[] { mine, farmer, tile });
    string[]? Prove(Point tile, Point[] path, object? accepted = null)
        => (string[]?)prove.Invoke(bridge, new object?[] { mine, farmer, tile, path, accepted });
    (object? Plan, JObject Probe) Observe()
    {
        var route = plan.Invoke(bridge, new object?[] { mine, farmer, true, null });
        return (route, JObject.FromObject(probeField.GetValue(bridge)!));
    }
    var path = PathFor(rockTile);
    Require(path is { Length: 0 } && Prove(rockTile, path) is null,
        "The observed nearby west stone has no native shell proof until movement has been sampled.");
    var guarded = Observe().Probe;
    Require((string?)guarded["target"]?["shell_state"] == "guarded", "A closed animation alone is insufficient.");
    var actors = (System.Collections.IDictionary)control.GetField("survivalActors", fields)!.GetValue(bridge)!;
    var spacing = world.Assembly.GetType("AgentControl.MineSurvivalSpacing", throwOnError: true)!;
    var box = crab.GetBoundingBox();
    actors.Add(crab, spacing.GetMethod("Predict", methods)!.Invoke(null, new object[] { box, box, 16L, false })!);
    long stamp = Environment.TickCount64;
    foreach (long age in new[] { 600L, 400L, 200L, 0L })
        sample.Invoke(bridge, new object[] { new Monster[] { crab }, stamp - age });
    var stationary = Observe().Probe;
    var ids = Prove(rockTile, path!);
    Require((string?)stationary["reason"] == "stationary_shell" && (string?)stationary["target"]?["shell_state"] == "stationary_guarded"
        && (int?)stationary["target"]?["shell_health"] == 5 && ids is { Length: 1 } && ids[0] == Id(crab),
        "A single intact, idle native waiter can prove this away-facing stone.");
    var routeType = control.GetNestedType("IsolationRoute", BindingFlags.NonPublic)!;
    var proof = Activator.CreateInstance(routeType, start, path!, ids!)!;
    var evidence = JObject.FromObject(control.GetMethod("IsolationEvidence", fields)!
        .Invoke(bridge, new[] { mine, visit, Id(node), (object)rockTile, proof })!);
    Require(JToken.DeepEquals(stationary["target"]?["id"], evidence["monster_ids"]?[0]),
        "The same native actor must bind the observation to the original isolated-route contract.");

    var farRock = new Point(2, 7);
    AddRock(farRock);
    var away = PathFor(farRock);
    Require(away is { Length: > 0 } && Prove(farRock, away) is { Length: 1 }
        && Prove(rockTile, new[] { new Point(5, 7) }) is null,
        "Each native movement step must increase or preserve separation from the shell.");
    var bound = Activator.CreateInstance(routeType, start, away!, ids!)!;
    routeType.GetProperty("Shell", fields)!.SetValue(bound, (crab as Monster, crab.Position));
    var crabPosition = crab.Position;
    crab.Position += new Vector2(1, 0);
    Require(Prove(farRock, away!, bound) is null, "A mid-route position change cancels the bound proof.");
    crab.Position = crabPosition;
    shaman.Position = new Vector2(7, 10) * 64;
    Require(Prove(rockTile, path!) is null, "An independent near threat invalidates the single-shell proof.");
    shaman.Position = new Vector2(10, 11) * 64;
    crab.waiter = false;
    Require(Prove(rockTile, path!) is null, "Even a motionless closed crab cannot prove a bypass without the waiter branch.");
    crab.Sprite = null;
    var unknown = Observe().Probe;
    Require((string?)unknown["target"]?["shell_state"] == "unverified" && Prove(rockTile, path!) is null,
        "A missing sprite supplies neither a shell proof nor verified exposure.");
    crab.Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32, currentFrame = 1 };
    var exposed = Observe().Probe;
    Require((string?)exposed["target"]?["shell_state"] == "exposed" && Prove(rockTile, path!) is null,
        "An exposed crab is a local combat candidate, not an isolation shortcut.");

    mine.characters.Remove(shaman);
    crab.Position = new Vector2(4, 12) * 64;
    for (int y = 0; y < 15; y++)
    for (int x = 0; x < 15; x++)
        SetWall(x, y, x != 4 || y is < 7 or > 12);
    AddRock(new Point(4, 9));
    var blocked = Observe();
    Require(blocked.Plan is not null && (string?)blocked.Probe["reason"] == "clearance_route",
        "A reachable exposed crab behind a single proved stone uses the existing one-strike clearance contract.");
    Console.WriteLine($"CRAB_STATIONARY {stationary.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"CRAB_ISOLATED_ROUTE {evidence.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"CRAB_EXPOSED {exposed.ToString(Newtonsoft.Json.Formatting.None)}");
    Console.WriteLine($"CRAB_UNVERIFIED {unknown.ToString(Newtonsoft.Json.Formatting.None)}");
}

void CheckSurvivalCombatEvidence()
{
    var type = world.Assembly.GetType("AgentControl.MineSurvivalCombat", throwOnError: true)!;
    var guard = Activator.CreateInstance(type, nonPublic: true)!;
    const BindingFlags members = BindingFlags.Static | BindingFlags.Instance | BindingFlags.NonPublic;
    object? Call(string name, params object?[] values) => type.GetMethod(name, members)!.Invoke(guard, values);
    var weapon = (MeleeWeapon)farmer.Items[0];
    var arena = new GameLocation();
    var slime = new Monster { Health = 205, currentLocation = arena };
    arena.characters.Add(slime);
    farmer.health = 100;
    Game1.random = new Random(12);
    // Use the original monster's damage path without asking the game for playback.
    Game1.sounds = new SilentSounds();
    int immediateEvents = 0;
    var beginTool = new NetEvent0(interpolate: true);
    beginTool.onEvent += () => immediateEvents++;
    beginTool.Fire();
    Require(immediateEvents == 1, "The native local tool-start event must poll exactly once when fired.");
    Call("Reset", farmer.health);
    Call("Start", arena, farmer, weapon, slime, Environment.TickCount64);
    JObject Evidence() => JObject.FromObject(Call("Snapshot")!);
    object? Before(Farmer who)
    {
        object?[] values = { weapon, arena, who, null };
        Call("BeforeDamage", values);
        return values[3];
    }
    var requested = Evidence();
    Require((int?)requested["swing_requests"] == 1 && (int?)requested["native_damage_frames"] == 0
        && Before((Farmer)FormatterServices.GetUninitializedObject(typeof(Farmer))) is null,
        "A request and another farmer must not count as native execution.");
    Call("AfterDamage", Before(farmer));
    var miss = Evidence();
    Require((int?)miss["native_damage_frames"] == 1 && (int?)miss["confirmed_hits"] == 0
        && slime.Health == 205, "A damage frame without HP change must not be a confirmed hit.");
    var frame = Before(farmer);
    int applied = slime.takeDamage(32, 0, 0, false, 0, farmer);
    Call("AfterDamage", frame);
    Call("ObserveHealth", 88);
    var hit = Evidence();
    Require(applied > 0 && (int?)hit["confirmed_hits"] == 1 && (int?)hit["player_lowest_health"] == 88
        && (int?)hit["last_swing"]?["hits"]?[0]?["health_before"] == 205
        && (int?)hit["last_swing"]?["hits"]?[0]?["health_after"] == slime.Health && slime.Health == 205 - applied,
        "Only the native monster's actual HP change must confirm the hit.");
    Call("End", "interrupted");
    Require(Before(farmer) is null, "Player takeover must remove native frame attribution.");
    Call("Reset", new object?[] { null });
    Require(Call("Snapshot") is null, "A new session must clear prior combat evidence.");
    Console.WriteLine($"Native damage replay: requests 1, damage frames 2, confirmed HP changes 1 (205 to {slime.Health}).");
}

void CheckShamanFollowUp()
{
    const BindingFlags members = BindingFlags.Static | BindingFlags.Instance | BindingFlags.NonPublic;
    var space = world.Assembly.GetType("AgentControl.MineSurvivalSpacing", throwOnError: true)!;
    var combat = world.Assembly.GetType("AgentControl.MineSurvivalCombat", throwOnError: true)!;
    var guard = Activator.CreateInstance(combat, nonPublic: true)!;
    object? Act(string name, params object?[] values) => combat.GetMethod(name, members)!.Invoke(guard, values);
    bool NativeReady(Monster actor) => Act("CanStrikeAt", actor, new Point(8, 10)) is true;
    var weapon = (MeleeWeapon)farmer.Items[0];
    int oldType = weapon.type.Value;
    weapon.type.Value = MeleeWeapon.defenseSword;
    int oldLevel = mine.mineLevel;
    FieldInfo levelField = typeof(MineShaft).GetField("netMineLevel", BindingFlags.Instance | BindingFlags.NonPublic)!;
    var level = (NetInt)levelField.GetValue(mine)!;
    level.Value = 82;
    var actor = new ShadowShaman { Health = 80, currentLocation = mine, Sprite = new AnimatedSprite() };
    mine.characters.Add(actor);
    try
    {
        var visit = (string)world.GetMethod("Visit", members)!.Invoke(null, new object[] { mine })!;
        Act("Start", mine, farmer, weapon, actor, Environment.TickCount64);
        object?[] input = { weapon, mine, farmer, null };
        Act("BeforeDamage", input);
        actor.takeDamage(64, 0, 0, false, 0, farmer);
        Act("AfterDamage", input[3]);
        Require(Act("LastHitOn", actor, visit) is false, "An unfinished native swing cannot authorize a follow-up.");
        Act("End", "finished");
        Require(actor.Health == 16 && Act("LastHitOn", actor, visit) is true
            && Act("LastHitOn", actor, "other-visit") is false
            && Act("LastHitOn", new ShadowShaman { Health = 16 }, visit) is false,
            "The 80→16 HP evidence binds the completed swing to the exact survivor and visit.");

        // Frame 24 records the tiles but not pixels. These bounds preserve
        // the observed north/south cells and reproduce a legacy gap refusal.
        var player = new Rectangle(520, 628, 48, 32);
        actor.Position = new Vector2(512, 698);
        var target = actor.GetBoundingBox();
        var tile1 = Vector2.Zero;
        var tile2 = Vector2.Zero;
        Rectangle NativeFrame(int facing, int frame)
            => weapon.getAreaOfEffect(player.Center.X, player.Center.Y, facing, ref tile1, ref tile2, player, frame);
        Require(actor.TilePoint == new Point(8, 11)
            && space.GetMethod("StrikeFacing", members)!.Invoke(null, new object[] { player, target }) is null
            && actor.TakesDamageFromHitbox(NativeFrame(2, 3)),
            "The old 48 px check can reject an adjacent target that the normal sword's actual downstroke reaches.");
        int? Facing(Rectangle bounds, bool ordinarySword)
            => (int?)space.GetMethod("CurrentStrikeFacing", members)!.Invoke(null,
                new object[] { player, bounds, (Func<Point, Rectangle?>)(_ => null), ordinarySword });
        Require(Facing(target, ordinarySword: true) == 2 && Facing(target, ordinarySword: false) is null,
            "A verified current downstroke should work with no traversable adjacent route.");
        actor.setInvincibleCountdown(Monster.defaultInvincibleCountdown);
        Require(Facing(target, ordinarySword: true) == 2 && !NativeReady(actor),
            "A geometrically valid pose still waits through native invulnerability.");
        actor.invincibleCountdown = 0; // Model the original update decrementing the native countdown.
        Require(NativeReady(actor) && Facing(target, ordinarySword: true) == 2,
            "The same pose should become actionable once the native countdown ends.");
        target.Offset(0, 40);
        Require(Facing(target, ordinarySword: true) is null, "A second cell does not gain follow-up reach.");
        int[] sampledFrames = { 2, 2, 3, 2 };
        Point[] adjacent = { new(8, 9), new(9, 10), new(8, 11), new(7, 10) };
        for (int direction = 0; direction < adjacent.Length; direction++)
        {
            Rectangle native = NativeFrame(direction, sampledFrames[direction]);
            for (int x = 4; x < 64; x += 8)
            for (int y = 4; y < 64; y += 8)
            {
                var cell = adjacent[direction];
                var sample = new Rectangle(cell.X * 64 + x - 8, cell.Y * 64 + y - 8, 16, 16);
                if (Facing(sample, ordinarySword: false) is null)
                    Require((Facing(sample, ordinarySword: true) == direction) == native.Intersects(sample),
                        $"Follow-up reach diverged from native frame {sampledFrames[direction]} in direction {direction}.");
            }
        }
        // Verify the actual rectangles rather than inferring reach from
        // floor number, health or the previous swing's result.
        player = new Rectangle(708, 1345, 48, 32);
        var recorded = new Rectangle(720, 1437, 48, 32);
        Act("Start", mine, farmer, weapon, actor, Environment.TickCount64);
        Act("End", "finished");
        Require(Act("LastHitOn", actor, visit) is false && NativeFrame(2, 3).Intersects(recorded)
            && Facing(recorded, ordinarySword: true) == 2 && Facing(recorded, ordinarySword: false) is null,
            "Floor 83: a miss cannot remove the next native strike from a reachable stance.");
        Console.WriteLine("Floor 82/83 shaman: native reach, missed swing and short invulnerability reproduced.");
    }
    finally
    {
        Act("Reset", new object?[] { null });
        mine.characters.Remove(actor);
        level.Value = oldLevel;
        weapon.type.Value = oldType;
    }
}

void CheckGuardedCrabAndMisses()
{
    var type = world.Assembly.GetType("AgentControl.MineSurvivalCombat", throwOnError: true)!;
    var guard = Activator.CreateInstance(type, nonPublic: true)!;
    const BindingFlags methods = BindingFlags.Static | BindingFlags.Instance | BindingFlags.NonPublic;
    object? Call(string name, params object?[] values) => type.GetMethod(name, methods)!.Invoke(guard, values);
    var arena = new GameLocation();
    var crab = new RockCrab { Name = "Lava Crab", Health = 120, currentLocation = arena, Sprite = new AnimatedSprite() };
    var other = new Monster { Name = "Lava Crab", Health = 120, currentLocation = arena };
    arena.characters.Add(crab);
    arena.characters.Add(other);
    var weapon = (MeleeWeapon)farmer.Items[0];
    var stand = farmer.TilePoint;
    bool Ready(Monster actor, Point tile) => Call("CanStrikeAt", actor, tile) is true;
    void Start(Monster target) => Call("Start", arena, farmer, weapon, target, 0L);
    object? Frame()
    {
        object?[] values = { weapon, arena, farmer, null };
        Call("BeforeDamage", values);
        return values[3];
    }
    Call("Reset", 100);
    crab.Sprite.currentFrame = 0;
    Require(!Ready(crab, stand) && Ready(other, stand),
        "A guarded native crab yields to a damageable nearby actor with the same display name.");
    int blocked = crab.takeDamage(25, 0, 0, false, 0, farmer);
    Require(blocked == 0 && crab.Health == 120, "Vanilla confirms no ordinary damage on the closed frame.");

    crab.Sprite.currentFrame = 1;
    Require(Ready(crab, stand) && crab.takeDamage(5, 0, 0, false, 0, farmer) > 0,
        "An exposed native crab can take ordinary damage even before it loses its shell.");
    crab.Sprite.currentFrame = 16;
    crab.shellGone.Value = true;
    Require(Ready(crab, stand) && crab.takeDamage(5, 0, 0, false, 0, farmer) > 0,
        "A shell-free crab can take damage on an otherwise guarded frame.");
    crab.shellGone.Value = false;
    crab.Sprite.currentFrame = 1;

    Start(crab);
    Call("End", "finished");
    Start(crab);
    Call("AfterDamage", Frame());
    Call("End", "interrupted");
    Require(Ready(crab, stand), "No-frame and interrupted attempts cannot exhaust a pose.");

    Start(crab);
    for (int frame = 0; frame < 6; frame++)
        Call("AfterDamage", Frame());
    Call("End", "finished");
    Require(Ready(crab, stand), "Six native frames in one swing count as one complete miss.");
    Start(crab);
    var splash = Frame();
    other.takeDamage(1, 0, 0, false, 0, farmer);
    Call("AfterDamage", splash);
    Call("End", "finished");
    Require(!Ready(crab, stand) && Ready(other, stand) && Ready(crab, stand + new Point(0, 1)),
        "Two complete misses exhaust that target at this pose; splash damage leaves the other actor actionable.");

    Start(crab);
    var hit = Frame();
    crab.takeDamage(5, 0, 0, false, 0, farmer);
    Call("AfterDamage", hit);
    splash = Frame();
    other.takeDamage(1, 0, 0, false, 0, farmer);
    Call("AfterDamage", splash);
    Call("End", "finished");
    var finish = JObject.FromObject(Call("Snapshot")!)["last_swing"];
    Require(Ready(crab, stand) && (bool?)finish?["target_damaged"] == true && (int?)finish?["consecutive_no_damage"] == 0,
        "Actual native damage to the selected actor survives a later splash frame and clears its miss history.");
    Console.WriteLine("Native RockCrab replay: guarded, exposed and shell-free; completed misses, splash and takeover checked.");
}

void CheckInterruptedMining()
{
    var controlType = world.Assembly.GetType("AgentControl.Control", throwOnError: true)!;
    var control = Activator.CreateInstance(controlType, nonPublic: true)!;
    const BindingFlags members = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    var jobType = controlType.GetNestedType("Job", BindingFlags.NonPublic)!;
    var requestType = controlType.GetNestedType("Request", BindingFlags.NonPublic)!;
    var miningJobType = controlType.GetNestedType("MiningJob", BindingFlags.NonPublic)!;
    var finish = controlType.GetMethod("Finish", members)!;
    var handle = controlType.GetMethod("Handle", members)!;

    typeof(GameLocation).GetField("debris")!.SetValue(mine, new GameLocation().debris);
    typeof(Farmer).GetField("uniqueMultiplayerID")!.SetValue(farmer, new NetLong(12L));
    typeof(Farmer).GetField("usingTool")!.SetValue(farmer, new NetBool(false));
    typeof(Farmer).GetField("netMount")!.SetValue(farmer, new NetRef<Horse>());
    typeof(Farmer).GetField("netStamina", members)!.SetValue(farmer, new NetFloat(262f));
    typeof(Character).GetField("sprite")!.SetValue(farmer, new NetRef<AnimatedSprite>(
        (FarmerSprite)FormatterServices.GetUninitializedObject(typeof(FarmerSprite))));
    typeof(Character).GetField("currentLocationRef", members)!.SetValue(farmer, new NetLocationRef());
    ((NetString)typeof(GameLocation).GetField("name")!.GetValue(mine)!).Value = "UndergroundMine81";
    mine.mineLevel = 81;
    var point = new Point(4, 10);
    var testRock = new SObject { ItemId = "751", Name = "Stone", Category = -999, MinutesUntilReady = 2 };
    objects.Add(point.ToVector2(), testRock);
    var weedPoint = new Point(9, 10);
    var testWeed = new SObject { ItemId = "316", Name = "Weeds", Category = -999, MinutesUntilReady = 2 };
    objects.Add(weedPoint.ToVector2(), testWeed);
    farmer.Items[1] = new MeleeWeapon("47");
    var frame = Frame();
    string visit = frame.GetProperty("visit_id").GetString()!;
    string id = frame.GetProperty("nodes").EnumerateArray().Single(row => Number(row.GetProperty("target"), "x") == 4)
        .GetProperty("id").GetString()!;
    string weedId = frame.GetProperty("weeds").EnumerateArray().Single().GetProperty("id").GetString()!;

    CheckRejectedEngagement();

    void CheckRejectedEngagement()
    {
        var routeType = controlType.GetNestedType("EngagementNodeRoute", BindingFlags.NonPublic)!;
        var stoneType = controlType.GetNestedType("EngagementStone", BindingFlags.NonPublic)!;
        var planner = world.Assembly.GetType("AgentControl.MineEngagementRoute", throwOnError: true)!;
        var blockType = planner.GetNestedType("Blocker", BindingFlags.NonPublic)!;
        var blocks = Array.CreateInstance(blockType, 1);
        blocks.SetValue(Activator.CreateInstance(blockType, point, 2), 0);
        var originalPosition = farmer.Position;
        var firstTool = new Pickaxe { ItemId = "CopperPickaxe", UpgradeLevel = 1 };
        farmer.Items.Add(firstTool);
        int slot = farmer.Items.IndexOf(firstTool);
        var stand = point + new Point(-1, 0);
        var plan = Activator.CreateInstance(planner.GetNestedType("Plan", BindingFlags.NonPublic)!,
            new[] { stand }, new[] { stand, point }, blocks)!;
        var stones = Array.CreateInstance(stoneType, 1);
        stones.SetValue(Activator.CreateInstance(stoneType, testRock, testRock.MinutesUntilReady), 0);
        var route = Activator.CreateInstance(routeType, mine, visit, 0, Environment.TickCount64 + 3000,
            stand + new Point(-1, 0), new GreenSlime(), stones, firstTool, 1, 2, plan)!;
        var activeField = controlType.GetField("active", members)!;
        var arguments = new JObject { ["visit_id"] = visit, ["target_id"] = id, ["max_hits"] = 1, ["engagement_route"] = new JObject() };
        const string why = "mine_engagement_route_unverified";

        JObject Reject(string scenario)
        {
            bool atStart = scenario.StartsWith("offered-");
            controlType.GetField("offeredEngagement", members)!.SetValue(control, atStart ? route : null);
            arguments["engagement_route"] = atStart && scenario != "offered-mismatch"
                ? (JObject)controlType.GetMethod("EngagementEvidence", members)!.Invoke(control, new object[] { route })! : new JObject();
            var request = Activator.CreateInstance(requestType, "fixture-owner", scenario, "fixture-session",
                scenario == "old-epoch" ? 1 : 0, "mine_node", mine.NameOrUniqueName, point,
                null, null, null, null, arguments.ToString(Newtonsoft.Json.Formatting.None))!;
            var job = Activator.CreateInstance(jobType, request)!;
            var data = Activator.CreateInstance(miningJobType, mine, farmer, visit, id)!;
            miningJobType.GetProperty("EffectTile")!.SetValue(data, point);
            miningJobType.GetProperty("Node")!.SetValue(data, testRock);
            if (scenario != "unaccepted" && !atStart)
                miningJobType.GetProperty("EngagementRoute")!.SetValue(data, route);
            jobType.GetProperty("Mining")!.SetValue(job, data);
            activeField.SetValue(control, job);
            farmer.Position = new Vector2((stand.X - 1) * 64, stand.Y * 64 + (atStart ? 32 : 0));
            jobType.GetProperty("NavigationBefore")!.SetValue(job, miningJobType.GetMethod("Evidence")!
                .Invoke(data, new object[] { mine, farmer }));
            if (!atStart || scenario == "offered-moved")
            {
                farmer.Position = stand.ToVector2() * 64;
                ((List<object>)jobType.GetProperty("Traversed")!.GetValue(job)!).Add(new { x = stand.X, y = stand.Y });
            }
            var gained = new SObject { ItemId = "751", Stack = 1 };
            farmer.Items.Add(gained);
            farmer.UsingTool = scenario == "pending";
            jobType.GetProperty("Invoked")!.SetValue(job, scenario == "invoked");
            if (scenario == "other-pickaxe")
                farmer.Items[slot] = new Pickaxe { ItemId = firstTool.ItemId };
            if (scenario == "changed-stone")
                testRock.MinutesUntilReady--;
            if (scenario == "replaced-stone")
                objects[point.ToVector2()] = new SObject { ItemId = "751", Name = "Stone", Category = -999, MinutesUntilReady = testRock.MinutesUntilReady };
            finish.Invoke(control, new object?[] { job, scenario == "unknown" ? "unknown" : "failed", why, null, null });
            if (scenario == "changed-stone")
                testRock.MinutesUntilReady++;
            if (scenario == "replaced-stone")
                objects[point.ToVector2()] = testRock;
            farmer.Items[slot] = firstTool;
            farmer.Items.Remove(gained);
            farmer.UsingTool = false;
            var raw = new JObject
            {
                ["op"] = "mine_node", ["owner"] = "fixture-owner", ["operation_id"] = scenario, ["session_id"] = "fixture-session",
                ["control_epoch"] = scenario == "old-epoch" ? 1 : 0, ["poll"] = true, ["action_args"] = arguments.DeepClone(),
                ["target"] = new JObject { ["map_id"] = mine.NameOrUniqueName, ["x"] = point.X, ["y"] = point.Y },
            };
            var receipt = JObject.FromObject(handle.Invoke(control, new object[] { raw, "fixture-session" })!);
            Require(JToken.DeepEquals(receipt, JObject.FromObject(handle.Invoke(control, new object[] { raw, "fixture-session" })!)),
                "Repeated polling must return the exact cached failure.");
            return receipt;
        }

        var receipt = Reject("engagement-rejected-after-walk");
        Require((string?)receipt["status"] == "failed" && (string?)receipt["reason"] == why
            && (string?)receipt["after"]?["node_strike"] == "not_invoked" && (int?)receipt["after"]?["hits"] == 0
            && (int?)receipt["before"]?["position"]?["x"] == stand.X - 1 && (int?)receipt["after"]?["position"]?["x"] == stand.X
            && receipt["after"]?["inventory_gains"] is JArray { Count: 1 } && receipt["route"] is JArray { Count: 1 }
            && receipt["after"]?["picked_up"] is JArray { Count: 0 } && receipt["after"]?["pickup_batches"] is JArray { Count: 0 },
            "The cached failure must retain movement and incidental pickup evidence while attesting only the tool call.");
        var early = Reject("offered-revoked");
        Require((string?)early["after"]?["node_strike"] == "not_invoked" && early["route"] is JArray { Count: 0 },
            "A native offer revoked before walking needs a no-strike receipt for replanning.");
        foreach (var scenario in new[] { "offered-moved", "offered-mismatch", "unknown", "invoked", "pending", "unaccepted", "old-epoch",
            "other-pickaxe", "changed-stone", "replaced-stone" })
            Require(Reject(scenario)["after"]?["node_strike"] is null, $"Unproved engagement rejection {scenario} must not be signed.");
        farmer.Items.Remove(firstTool);
        farmer.Position = originalPosition;
        Console.WriteLine("Floor 86 engagement rejection: native no-strike receipt preserves movement and incidental pickup.");
    }

    JObject Interrupted(string operation, bool invoked = false, bool usingTool = false, bool extraInventory = false,
        bool changedVisit = false, bool scythe = false, bool replaced = false, bool swept = false,
        string reason = "mine_survival_interrupted")
    {
        string command = scythe ? "mine_scythe" : "mine_node";
        Point target = scythe ? weedPoint : point;
        string targetId = scythe ? weedId : id;
        var arguments = new JObject { ["visit_id"] = visit, ["target_id"] = targetId };
        if (scythe)
        {
            arguments["tool_slot"] = 1;
            arguments["tool_item_id"] = "(W)47";
        }
        else
            arguments["max_hits"] = 2;
        var request = Activator.CreateInstance(requestType, "fixture-owner", operation, "fixture-session", 0,
            command, mine.NameOrUniqueName, target, null, null, null, null, arguments.ToString(Newtonsoft.Json.Formatting.None))!;
        var job = Activator.CreateInstance(jobType, request)!;
        var data = Activator.CreateInstance(miningJobType, mine, farmer, visit, targetId)!;
        miningJobType.GetProperty("EffectTile")!.SetValue(data, target);
        if (scythe)
        {
            var binding = controlType.GetNestedType("MineWeedSwing", BindingFlags.NonPublic)!;
            jobType.GetProperty("MineWeed")!.SetValue(job, Activator.CreateInstance(binding, testWeed, 1, "(W)47"));
        }
        else
            miningJobType.GetProperty("Node")!.SetValue(data, testRock);
        jobType.GetProperty("Mining")!.SetValue(job, data);
        jobType.GetProperty("Invoked")!.SetValue(job, invoked);
        jobType.GetProperty("RouteAttempts")!.SetValue(job, 1);
        farmer.Position = (scythe ? new Vector2(10, 4) : new Vector2(4, 5)) * 64;
        jobType.GetProperty("NavigationBefore")!.SetValue(job, miningJobType.GetMethod("Evidence")!
            .Invoke(data, new object[] { mine, farmer }));
        farmer.Position = (scythe ? new Vector2(9, 7) : new Vector2(5, 10)) * 64;
        farmer.UsingTool = usingTool;
        if (extraInventory)
            farmer.Items.Add(new SObject { ItemId = "751", Stack = 1 });
        if (changedVisit)
            mine.mineLevel = 83;
        if (replaced)
            objects[target.ToVector2()] = new SObject { ItemId = "316", Name = "Weeds", Category = -999 };
        if (swept)
        {
            var scytheTool = (MeleeWeapon)farmer.Items[1];
            var tracker = Activator.CreateInstance(swingType, mine, farmer, scytheTool, target, testWeed)!;
            jobType.GetProperty("Scythe")!.SetValue(job, tracker);
            jobType.GetProperty("Invoked")!.SetValue(job, true);
            scytheTool.mostRecentArea = new Rectangle(target.X * 64 + 1, target.Y * 64 + 1, 32, 32);
            object?[] state = { scytheTool, mine, farmer, null };
            swingType.GetMethod("BeforeDamage")!.Invoke(null, state);
            objects.Remove(target.ToVector2());
            swingType.GetMethod("TrackDamage")!.Invoke(null, state);
        }
        finish.Invoke(control, new object?[] { job, "unknown", reason, null, null });
        farmer.UsingTool = false;
        if (replaced || swept)
            objects[target.ToVector2()] = testWeed;

        var raw = new JObject
        {
            ["op"] = command, ["owner"] = "fixture-owner", ["operation_id"] = operation, ["session_id"] = "fixture-session",
            ["control_epoch"] = 0, ["poll"] = true, ["action_args"] = arguments.DeepClone(),
            ["target"] = new JObject { ["map_id"] = mine.NameOrUniqueName, ["x"] = target.X, ["y"] = target.Y },
        };
        var receipt = JObject.FromObject(handle.Invoke(control, new object[] { raw, "fixture-session" })!);
        Require((string?)receipt["status"] == "unknown" && (string?)receipt["operation_id"] == operation,
            "The actual cached interruption must retain its operation and unknown status.");
        return receipt;
    }

    var guard = controlType.GetField("mineSurvival", members)!.GetValue(control)!;
    guard.GetType().GetMethod("Enable", members)!.Invoke(guard,
        new object?[] { "fixture-owner", "fixture-session", 12L, 30, 120, Environment.TickCount64, null });
    var moved = Interrupted("walked-no-hit");
    var execution = controlType.GetMethod("ObserveMineSurvival", members)
        ?? throw new InvalidOperationException("The mine execution boundary must report a terminal operation.");
    JObject ReadExecution(bool focused = true)
        => (JObject)JObject.FromObject(execution.Invoke(control, new object[] { mine, farmer, focused })!)["execution"]!;
    farmer.CanMove = true;
    var screen = typeof(Game1).GetField("screenFade", BindingFlags.Static | BindingFlags.NonPublic)!;
    screen.SetValue(null, FormatterServices.GetUninitializedObject(screen.FieldType));
    Game1.nextClickableMenu = new();
    Game1.fadeToBlackAlpha = 0.5f;
    var fading = ReadExecution();
    Require((bool?)fading["ready"] == false && (int?)fading["serial"] == 1
        && (bool?)fading["last"]?["invoked"] == false && (string?)fading["last"]?["tool"] == "mine_node"
        && JToken.DeepEquals(fading["last"]?["receipt"], moved), "Never lose a receipt or give control during a transition.");
    Game1.fadeToBlackAlpha = 0;
    var idle = ReadExecution();
    Require((bool?)idle["ready"] == true && JToken.DeepEquals(fading["last"], idle["last"])
        && !idle.ToString().Contains("fixture-owner"), "Observing twice must neither resubmit nor expose the owner.");
    var savedOptions = Game1.options;
    try
    {
        Game1.options = (Options)FormatterServices.GetUninitializedObject(typeof(Options));
        Game1.options.pauseWhenOutOfFocus = true;
        Require((bool?)ReadExecution(focused: false)["ready"] == false && (bool?)ReadExecution()["ready"] == true,
            "Do not issue a command while inactive vanilla updates are frozen.");
        var originalFarmers = Game1.otherFarmers;
        var oldPause = Game1.netWorldState.Value.IsTimePaused;
        try
        {
            Game1.otherFarmers = new NetRootDictionary<long, Farmer>();
            Game1.otherFarmers.Roots[111] = new NetRoot<Farmer>();
            Game1.netWorldState.Value.IsTimePaused = false;
            Require((bool?)ReadExecution(focused: false)["ready"] == true,
                "A running network world must not use the local focus preference.");
            Game1.netWorldState.Value.IsTimePaused = true;
            Require((bool?)ReadExecution()["ready"] == false, "A host pause must fence new commands even in focus.");
        }
        finally
        {
            Game1.netWorldState.Value.IsTimePaused = oldPause;
            Game1.otherFarmers = originalFarmers;
        }
        Game1.options.pauseWhenOutOfFocus = false;
        Require((bool?)ReadExecution(focused: false)["ready"] == true, "An unfrozen background world can proceed.");
    }
    finally
    {
        Game1.options = savedOptions;
    }
    var acted = Interrupted("confirmed-call", invoked: true);
    var changed = ReadExecution();
    Require((int?)changed["serial"] == 2 && (bool?)changed["last"]?["invoked"] == true
        && JToken.DeepEquals(changed["last"]?["receipt"], acted), "Exactly one terminal outcome per external job.");
    guard.GetType().GetMethod("Disable", members)!.Invoke(guard, new object[] { "player_takeover" });
    var released = JObject.FromObject(execution.Invoke(control, new object[] { mine, farmer, true })!);
    Require(released["execution"] is null && (bool?)released["execution_supported"] == true,
        "Advertise the capability before enable without exposing a previous action window.");
    Require((int?)moved["before"]?["position"]?["x"] == 4 && (int?)moved["after"]?["position"]?["x"] == 5,
        "The interruption must preserve the movement evidence.");
    Require((string?)moved["after"]?["node_strike"] == "not_invoked",
        "A pre-strike interruption must prove no native call despite its movement and overall unknown status.");
    Require(Interrupted("entered-native-call", invoked: true)["after"]?["node_strike"] is null,
        "An entered native call is uncertain even if the receipt reports zero hits.");
    Require(Interrupted("tool-still-pending", usingTool: true)["after"]?["node_strike"] is null,
        "A pending tool use must suppress no-strike proof.");
    var movedAndCollected = Interrupted("walked-with-inventory-gain", extraInventory: true)["after"]!;
    Require((string?)movedAndCollected["node_strike"] == "not_invoked"
        && movedAndCollected["inventory_gains"] is JArray { Count: 1 }
        && movedAndCollected["picked_up"] is JArray { Count: 0 } && movedAndCollected["pickup_batches"] is JArray { Count: 0 },
        "Movement can affect inventory without producing a pickup attributable to the requested node.");
    var walkedToWeed = Interrupted("walked-no-swing", scythe: true, extraInventory: true);
    Require((int?)walkedToWeed["before"]?["position"]?["x"] == 10
        && (int?)walkedToWeed["after"]?["position"]?["x"] == 9
        && walkedToWeed["after"]?["inventory_gains"] is JArray { Count: 1 },
        "The scythe interruption must retain movement and unattributed inventory effects.");
    Require((string?)walkedToWeed["after"]?["scythe_swing"] == "not_invoked",
        "The floor-81 protection interruption lacks strictly scoped native no-swing evidence.");
    Require(Interrupted("already-invoked-scythe", invoked: true, scythe: true)["after"]?["scythe_swing"] is null,
        "A submitted swing cannot be ruled out merely because its coverage is unavailable.");
    Require(Interrupted("pending-tool-in-scythe-job", usingTool: true, scythe: true)["after"]?["scythe_swing"] is null,
        "Pending tool use must suppress no-swing proof.");
    Require(Interrupted("takeover-scythe", scythe: true, reason: "player_takeover")["after"]?["scythe_swing"] is null,
        "A player takeover must not gain a survival recovery marker.");
    Require(Interrupted("replaced-weed", scythe: true, replaced: true)["after"]?["scythe_swing"] is null,
        "An identical-looking replacement must not count as the original target.");
    var completedSweep = Interrupted("cut-before-interrupt", scythe: true, swept: true)["after"]!;
    Require(completedSweep["scythe_swing"] is null && (bool?)completedSweep["target_cleared"] == true
        && completedSweep["cleared"] is JArray { Count: 1 } && completedSweep["swept_tiles"] is JArray { Count: > 0 },
        "An interrupted original sweep must preserve the verified change and actual coverage.");
    Require(Interrupted("left-weed-visit", changedVisit: true, scythe: true)["after"]?["scythe_swing"] is null,
        "A stale visit must suppress no-swing proof.");
    Require(Interrupted("left-original-visit", changedVisit: true)["after"]?["node_strike"] is null,
        "A stale visit must suppress no-strike proof.");

    CheckInterruptedLadder();
    CheckLadderArrival();
    CheckLocalProtectionConfiguration();
    CheckShellProtectionConfiguration();
    CheckLadderDefenseAuthorization();
    CheckCoopMining();

    void CheckCoopMining()
    {
        var type = world.Assembly.GetType("AgentControl.CoopMineAccess");
        Require(type is not null, "The multiplayer mine gate is missing.");
        object Inspect(int? floor, bool split, params string?[] locations)
            => type!.GetMethod("Inspect", BindingFlags.Static | BindingFlags.NonPublic)!
                .Invoke(null, new object?[] { floor, split, locations })!;
        string? Block(object scope) => (string?)type!.GetProperty("Block")!.GetValue(scope);
        var alone = Inspect(81, false, "Farm", "Town", "UndergroundMine80", "UndergroundMine82");
        Require(Block(alone) is null && Block(Inspect(0, false, "FarmHouse", "Mine")) is null,
            "Any number of helpers elsewhere, including other floors, must permit solo mining.");
        var occupied = (int[])type!.GetProperty("Occupied")!.GetValue(alone)!;
        Require(occupied.SequenceEqual(new[] { 80, 82 }), "Expose only actual occupied mine floors.");
        var joined = Inspect(81, false, "Town", "UndergroundMine81", "Farm");
        Require(Block(joined) == "mine_coop_floor_occupied"
            && Block(Inspect(81, false, "Town", null)) == "mine_coop_peer_unknown"
            && Block(Inspect(81, true, "Town")) is not null && Block(Inspect(null, false, "Farm")) is not null,
            "Same floor, missing peer locations, split-screen and non-mine contexts must be fenced.");
        var control = Activator.CreateInstance(controlType, nonPublic: true)!;
        var apply = controlType.GetMethod("ApplyMineAccess", members)!;
        void Update(object access) => apply.Invoke(control, new[] { access });
        var survival = controlType.GetField("mineSurvival", members)!.GetValue(control)!;
        bool Enabled() => (bool)survival.GetType().GetProperty("Active", members)!.GetValue(survival)!;
        int Epoch() => (int)controlType.GetProperty("Epoch")!.GetValue(control)!;
        string[] Allowed() => (string[])controlType.GetProperty("AllowedActions", members)!.GetValue(control)!;
        Update(alone);
        Require(Allowed().Contains("mine_survival") && Allowed().Contains("mine_transition")
            && Allowed().Contains("mine_node") && !Allowed().Contains("farm_till"),
            "Co-op grants only the additional mine tools, never arbitrary writes.");
        survival.GetType().GetMethod("Enable", members)!.Invoke(survival, new object?[]
            { "owner", "session", farmer.UniqueMultiplayerID, 30, 120, Environment.TickCount64, null });
        int epoch = Epoch();
        Update(Inspect(81, false, "FarmHouse", "UndergroundMine83"));
        Require(Enabled() && Epoch() == epoch, "A change elsewhere cannot abort the local task.");
        Update(joined);
        Require(!Enabled() && Epoch() == epoch + 1 && !Allowed().Any(op => op.StartsWith("mine_"))
            && Allowed().Contains("fish_once"), "Same-floor arrival must revoke only mining immediately.");
        Update(joined);
        Update(alone);
        Require(!Enabled() && Epoch() == epoch + 1, "A quiet floor cannot restart a revoked task.");
    }

    void CheckLadderArrival()
    {
        var originalName = (NetString)typeof(GameLocation).GetField("name")!.GetValue(mine)!;
        typeof(GameLocation).GetField("isStructure")!.SetValue(mine, new NetBool(false));
        var point = new Point(14, 7);
        var buildings = mine.Map.GetLayer("Buildings");
        buildings.Tiles[point.X, point.Y] = new xTile.Tiles.StaticTile(buildings, mine.Map.GetTileSheet("mine"),
            xTile.Tiles.BlendMode.Alpha, 173);
        var clone = typeof(object).GetMethod("MemberwiseClone", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var setWarping = typeof(Game1).GetField("_isWarping", BindingFlags.Static | BindingFlags.NonPublic)!;
        var bind = controlType.GetMethod("BindNativeLadder", BindingFlags.Static | BindingFlags.NonPublic);
        var settle = controlType.GetMethod("SettleMineLadderArrival", members);
        object? visitOf(GameLocation location) => world.GetMethod("Visit", BindingFlags.Static | BindingFlags.NonPublic)!
            .Invoke(null, new object[] { location });

        JObject Run(string scenario)
        {
            var guard = Activator.CreateInstance(controlType, nonPublic: true)!;
            controlType.GetProperty("Epoch")!.SetValue(guard, 2);
            mine.mineLevel = 81;
            originalName.Value = "UndergroundMine81";
            Game1.game1.instanceGameLocation = mine;
            farmer.currentLocation = mine;
            farmer.Position = new Vector2(10 * 64, 4 * 64 + 32);
            farmer.health = 100;
            var visit = (string)visitOf(mine)!;
            var ladder = ((System.Collections.IEnumerable)world.GetMethod("Transitions", BindingFlags.Static | BindingFlags.NonPublic)!
                .Invoke(null, new object[] { mine })!).Cast<object>()
                .Single(entry => Equals(entry.GetType().GetProperty("Tile")!.GetValue(entry), point));
            var id = (string)ladder.GetType().GetProperty("Id")!.GetValue(ladder)!;
            var args = new JObject { ["visit_id"] = visit, ["target_id"] = id, ["destination_level"] = 82 };
            var request = Activator.CreateInstance(requestType, "fixture-owner", scenario, "fixture-session", 2,
                "mine_transition", mine.NameOrUniqueName, point, null, null, null, null,
                args.ToString(Newtonsoft.Json.Formatting.None))!;
            var job = Activator.CreateInstance(jobType, request)!;
            var action = Activator.CreateInstance(miningJobType, mine, farmer, visit, id)!;
            jobType.GetProperty("Mining")!.SetValue(job, action);
            jobType.GetProperty("Invoked")!.SetValue(job, true);
            jobType.GetProperty("NavigationBefore")!.SetValue(job, miningJobType.GetMethod("Evidence")!
                .Invoke(action, new object[] { mine, farmer }));
            miningJobType.GetProperty("ApproachedDownLadder")!.SetValue(action, ladder);
            miningJobType.GetProperty("DestinationLevel")!.SetValue(action, 82);
            controlType.GetField("active", members)!.SetValue(guard, job);

            var destination = (MineShaft)clone.Invoke(mine, null)!;
            int level = scenario == "wrong-floor" ? 83 : 82;
            typeof(MineShaft).GetField("netMineLevel", members)!.SetValue(destination, new NetInt(level));
            typeof(GameLocation).GetField("name")!.SetValue(destination, new NetString($"UndergroundMine{level}"));
            bool remote = scenario.StartsWith("client-");
            byte mode = Game1.multiplayerMode;
            if (remote)
                Game1.multiplayerMode = Game1.multiplayerClient;
            var warp = new LocationRequest(scenario == "client-wrong-request" ? "UndergroundMine83" : destination.NameOrUniqueName,
                false, remote ? null : destination);
            Game1.locationRequest = warp;
            setWarping.SetValue(null, true);
            bind?.Invoke(null, new[] { action, farmer });
            var bound = miningJobType.GetProperty("LadderWarp")?.GetValue(action);
            if (scenario == "client-delayed-map")
            {
                var waiting = controlType.GetMethod("AwaitingMineMap", members)!;
                Game1.game1.instanceGameLocation = null;
                Require(waiting.Invoke(guard, null) is true, "Keep a pending job during the farmhand map gap.");
                Game1.locationRequest = new LocationRequest(warp.Name, false, null);
                Require(waiting.Invoke(guard, null) is false, "A different request to the same level cannot borrow the wait.");
                Game1.locationRequest = warp;
            }
            if (bind is not null && scenario == "arrived-before-threat")
                Require(bound is not null, "The source ladder must bind its exact native destination request.");

            if (scenario == "takeover")
                controlType.GetMethod("Cancel", members)!.Invoke(guard, new object[] { "player_takeover", true, false });
            if (scenario != "not-arrived")
            {
                Game1.game1.instanceGameLocation = destination;
                farmer.currentLocation = destination;
                farmer.Position = new Vector2(4 * 64, 5 * 64 + 32);
                setWarping.SetValue(null, false);
                if (scenario == "other-warp")
                    Game1.locationRequest = new LocationRequest(destination.NameOrUniqueName, false, destination);
                if (remote && scenario != "client-no-map")
                    warp.Location = destination;
                if (scenario is not ("no-callback" or "no-danger-no-callback" or "client-no-callback"))
                    Game1.locationRequest.Warped(destination);
                Game1.multiplayerMode = mode;
                if (bind is not null && scenario == "arrived-before-threat")
                    Require(bound?.GetType().GetProperty("ArrivalVisit")?.GetValue(bound) is string,
                        "The exact native warp callback must capture the new visit.");
                Game1.locationRequest = null;
                if (scenario == "changed-visit")
                {
                    visitOf(mine);
                    visitOf(destination);
                }
            }

            // The danger scheduler would finish the still-active job as unknown on this same frame.
            var active = controlType.GetField("active", members)!;
            settle?.Invoke(guard, new object[] { scenario == "wrong-session" ? "other-session" : "fixture-session" });
            if (scenario == "no-danger-no-callback")
                controlType.GetMethod("TickMining", members)!.Invoke(guard, new[] { job, destination, farmer });
            if (active.GetValue(guard) is not null)
                finish.Invoke(guard, new object?[] { job, "unknown", "mine_survival_interrupted", null, null });
            setWarping.SetValue(null, false);
            Game1.locationRequest = null;

            controlType.GetProperty("Epoch")!.SetValue(guard, 3);
            settle?.Invoke(guard, new object[] { "fixture-session" });
            var poll = new JObject
            {
                ["op"] = "mine_transition", ["owner"] = "fixture-owner", ["operation_id"] = scenario,
                ["session_id"] = "fixture-session", ["control_epoch"] = 2, ["poll"] = true, ["action_args"] = args,
                ["target"] = new JObject { ["map_id"] = mine.NameOrUniqueName, ["x"] = point.X, ["y"] = point.Y },
            };
            var receipt = JObject.FromObject(handle.Invoke(guard, new object[] { poll, "fixture-session" })!);
            Game1.game1.instanceGameLocation = mine;
            farmer.currentLocation = mine;
            return receipt;
        }

        var arrived = Run("arrived-before-threat");
        Require((string?)arrived["status"] == "succeeded" && (string?)arrived["reason"] == "mine_arrived"
            && (int?)arrived["control_epoch"] == 2 && (int?)arrived["before"]?["floor"] == 81
            && (int?)arrived["after"]?["floor"] == 82
            && (int?)arrived["before"]?["position"]?["y"] == 4 && (int?)arrived["after"]?["position"]?["y"] == 5
            && (string?)arrived["before"]?["visit_id"] != (string?)arrived["after"]?["visit_id"],
            $"The first danger frame must preserve the verified native ladder arrival at epoch 2. Received {arrived}.");
        Require((string?)Run("client-delayed-map")["reason"] == "mine_arrived",
            "A client request receives its exact map from the server after binding, before the arrival callback.");
        foreach (string scenario in new[] { "not-arrived", "wrong-floor", "other-warp", "no-callback", "changed-visit", "wrong-session", "takeover",
            "client-no-map", "client-wrong-request", "client-no-callback" })
            Require((string?)Run(scenario)["status"] == "unknown", $"Unverified ladder arrival was accepted for {scenario}.");
        Require((string?)Run("no-danger-no-callback")["reason"] == "mine_arrival_unverified",
            "Without a threat, observing the expected floor alone must still be unverified.");
    }

    void CheckLadderDefenseAuthorization()
    {
        var guard = Activator.CreateInstance(controlType, nonPublic: true)!;
        var handle = controlType.GetMethod("Handle")!;
        mine.mineLevel = 84;
        ((NetString)typeof(GameLocation).GetField("name")!.GetValue(mine)!).Value = "UndergroundMine84";
        Game1.game1.instanceGameLocation = mine;
        farmer.currentLocation = mine;
        farmer.health = farmer.maxHealth = 100;
        var buildings = mine.Map.GetLayer("Buildings");
        buildings.Tiles[14, 7] = new xTile.Tiles.StaticTile(buildings, mine.Map.GetTileSheet("mine"),
            xTile.Tiles.BlendMode.Alpha, 173);
        var visit = (string)world.GetMethod("Visit", BindingFlags.Static | BindingFlags.NonPublic)!
            .Invoke(null, new object[] { mine })!;
        var transitions = (System.Collections.IEnumerable)world.GetMethod("Transitions", BindingFlags.Static | BindingFlags.NonPublic)!
            .Invoke(null, new object[] { mine })!;
        var ladder = transitions.Cast<object>().Single(entry => Equals(entry.GetType().GetProperty("Tile")!.GetValue(entry), new Point(14, 7)));
        var arguments = new JObject {
            ["mode"] = "defend_ladder", ["visit_id"] = visit, ["target_id"] = (string)ladder.GetType().GetProperty("Id")!.GetValue(ladder)!,
            ["target"] = new JObject { ["map_id"] = mine.NameOrUniqueName, ["x"] = 14, ["y"] = 7 },
            ["destination_level"] = 85,
        };
        JObject Submit(string operation, JObject options, int epoch = 0, bool poll = false, string owner = "fixture-owner")
            => JObject.FromObject(handle.Invoke(guard, new object[] { new JObject {
                ["op"] = "mine_survival", ["operation_id"] = operation, ["session_id"] = "fixture-session",
                ["control_epoch"] = epoch, ["poll"] = poll, ["owner"] = owner, ["action_args"] = options,
            }, "fixture-session" })!);
        Require((string?)Submit("unowned", arguments)["reason"] == "mine_survival_not_enabled",
            "A ladder intent cannot enable protection.");
        Require((string?)Submit("enable-ladder", new JObject { ["mode"] = "enable", ["min_health"] = 30, ["lease_seconds"] = 30 })["status"] == "succeeded",
            "The fixture requires an enabled owner-bound lease.");
        var wrong = (JObject)arguments.DeepClone();
        wrong["visit_id"] = "old-visit";
        Require((string?)Submit("old-visit", wrong)["reason"] == "mine_ladder_defense_invalid_target",
            "Old visits cannot authorize the ladder.");
        wrong = (JObject)arguments.DeepClone();
        wrong["destination_level"] = 86;
        Require((string?)Submit("wrong-floor", wrong)["reason"] == "mine_ladder_defense_invalid_target",
            "A wrong floor cannot authorize the ladder.");
        var accepted = Submit("ladder-intent", arguments);
        var evidence = accepted["after"]?["ladder_defense"];
        Require((string?)accepted["reason"] == "mine_ladder_defense_armed" && (int?)accepted["control_epoch"] == 0
            && (string?)evidence?["state"] == "armed" && (string?)evidence?["visit_id"] == visit,
            "Arming records the exact ladder intent without changing control or invoking the ladder.");
        Require((string?)Submit("same-visit-new-id", arguments)["reason"] == "mine_ladder_defense_already_requested",
            "A second operation ID may not restart defense for this visit.");
        var advance = controlType.GetMethod("AdvanceSurvivalEpoch", members)
            ?? throw new InvalidOperationException("Missing coupled control/ladder handoff.");
        var binding = controlType.GetField("ladderDefense", members)!.GetValue(guard)!;
        for (int boundary = 1; boundary <= 6; ++boundary)
        {
            advance.Invoke(guard, null);
            Require((int)binding.GetType().GetProperty("Epoch", members)!.GetValue(binding)! == boundary
                && (int)controlType.GetProperty("Epoch")!.GetValue(guard)! == boundary,
                "Local interruptions, calm and serving boundaries must retain the original ladder binding.");
        }
        controlType.GetProperty("Epoch")!.SetValue(guard, 7);
        Require(JToken.DeepEquals(accepted, Submit("ladder-intent", arguments, poll: true)),
            "Receipt recovery must preserve the original authorization even after the control epoch changes.");
        Require((string?)Submit("different-owner", arguments, epoch: 7, owner: "another-owner")["reason"] == "control_busy",
            "Ladder defense may only be owned by the survival lease holder.");
        var refresh = controlType.GetMethod("RefreshLadderDefense", members)!;
        refresh.Invoke(guard, new object[] { mine, farmer.TilePoint,
            (Func<Point, Rectangle?>)(_ => throw new InvalidOperationException()), Environment.TickCount64, true });
        var after = JObject.FromObject(controlType.GetProperty("MineSurvivalActivity", members)!.GetValue(guard)!);
        Require((string?)after["ladder_defense"]?["state"] == "ended" && (string?)after["ladder_defense"]?["reason"] == "ladder_context_changed",
            "An unrelated epoch change must discard pending movement before querying the path.");
    }

    void CheckShellProtectionConfiguration()
    {
        var guard = Activator.CreateInstance(controlType, nonPublic: true)!;
        var handle = controlType.GetMethod("HandleMineSurvival", members)!;
        mine.mineLevel = 82;
        farmer.health = farmer.maxHealth = 100;
        JObject Submit(string operation, string mode, JObject? option = null)
        {
            var args = new JObject { ["mode"] = mode, ["min_health"] = 30, ["lease_seconds"] = 30 };
            if (option is not null)
                args["shell_pickaxe"] = option;
            var request = Activator.CreateInstance(requestType, "fixture-owner", operation, "fixture-session", 0,
                "mine_survival", mine.NameOrUniqueName, farmer.TilePoint, null, null, null, null,
                args.ToString(Newtonsoft.Json.Formatting.None))!;
            return JObject.FromObject(handle.Invoke(guard, new[] { request, farmer, mine })!);
        }
        var invalid = new JObject { ["max_hits"] = 0, ["stamina_reserve"] = 0 };
        Require((string?)Submit("invalid-shell-budget", "enable", invalid)["reason"] == "invalid_mine_shell_pickaxe",
            "An invalid shell budget cannot enable protection.");
        var off = Submit("standard-protection", "enable");
        Require((string?)off["status"] == "succeeded" && (string?)off["after"]?["shell_pickaxe"]?["authorization_id"] is null,
            "Old clients must not authorize a pickaxe strike by enabling survival protection.");
        Submit("stop-standard", "disable");
        var option = new JObject { ["max_hits"] = 2, ["stamina_reserve"] = 40 };
        var on = Submit("shell-protection", "enable", option);
        string? authorization = (string?)on["after"]?["shell_pickaxe"]?["authorization_id"];
        Require((string?)on["status"] == "succeeded" && !string.IsNullOrEmpty(authorization),
            "Only explicit enable authorizes the native shell module.");
        Require((string?)Submit("change-on-renew", "renew", option)["reason"] == "invalid_mine_shell_pickaxe"
            && (string?)Submit("renew-same", "renew")["after"]?["shell_pickaxe"]?["authorization_id"] == authorization,
            "Renewal must preserve the authorization without adding a new break-shell budget.");
        var disabled = Submit("disable-shell", "disable");
        Require((string?)disabled["status"] == "succeeded" && (string?)disabled["after"]?["shell_pickaxe"]?["authorization_id"] is null,
            "Revoking survival protection also disables shell strikes.");
    }

    void CheckLocalProtectionConfiguration()
    {
        var guard = Activator.CreateInstance(controlType, nonPublic: true)!;
        var handleSurvival = controlType.GetMethod("HandleMineSurvival", members)!;
        farmer.health = farmer.maxHealth = 100;
        mine.mineLevel = 83;
        JObject Enable(string operation, string mode, JArray? food = null, JToken? stamina = null)
        {
            var options = new JObject { ["mode"] = mode, ["min_health"] = 30, ["lease_seconds"] = 30 };
            if (food is not null)
                options["food_allowlist"] = food;
            if (stamina is not null)
                options["food_stamina_threshold"] = stamina;
            var request = Activator.CreateInstance(requestType, "fixture-owner", operation, "fixture-session", 0,
                "mine_survival", mine.NameOrUniqueName, farmer.TilePoint, null, null, null, null,
                options.ToString(Newtonsoft.Json.Formatting.None))!;
            return JObject.FromObject(handleSurvival.Invoke(guard, new[] { request, farmer, mine })!);
        }

        var allowlist = new JArray(new JObject { ["item_id"] = "(O)424", ["reserve"] = 0 });
        bool hasNativeFood = world.Assembly.GetType("AgentControl.MineFood") is not null;
        foreach (var bad in new[] { new JValue(0), new JValue(25), new JValue(24.0), new JValue(true), JValue.CreateNull() })
            Require((string?)Enable("bad-stamina", "enable", allowlist, bad)["reason"] == "invalid_mine_food_stamina_threshold",
                "Reject out-of-range and non-integer stamina thresholds.");
        Require((string?)Enable("no-provisions", "enable", stamina: new JValue(1))["reason"] == "invalid_mine_food_stamina_threshold"
            && (string?)Enable("empty-provisions", "enable", new JArray(), new JValue(24))["reason"] == "invalid_mine_food_stamina_threshold",
            "An explicit stamina threshold requires nonempty authorization.");
        var authorized = Enable("food-explicit", "enable", allowlist, hasNativeFood ? new JValue(24) : null);
        if (hasNativeFood)
        {
            Require((string?)authorized["status"] == "succeeded"
                && (int?)authorized["after"]?["food"]?["food_stamina_threshold"] == 24
                && JToken.DeepEquals(authorized["after"]?["food"]?["food_allowlist"], allowlist),
                "The real public bridge must pass the explicit reserve to the native food instance.");
            Require((string?)Enable("stamina-renew", "renew", stamina: new JValue(1))["reason"]
                == "invalid_mine_food_stamina_threshold"
                && (string?)Enable("stamina-disable", "disable", stamina: new JValue(1))["reason"]
                == "invalid_mine_food_stamina_threshold"
                && (int?)Enable("renew-existing", "renew")["after"]?["food"]?["food_stamina_threshold"] == 24,
                "Renew must preserve the threshold and only enable can specify it.");
        }
        else
        {
            Require((string?)authorized["reason"] == "invalid_mine_food_allowlist",
                "An independent combat build must reject food authorization it cannot honor.");
            authorized = Enable("food-omitted", "enable");
            Require((string?)authorized["status"] == "succeeded" && authorized["after"]?["food"] is null,
                "Existing combat-only enable must remain available.");
        }
        Require((bool?)authorized["after"]?["clearance_supported"] == true
            && (string?)Enable("food-renew", "renew", allowlist)["reason"] == "invalid_mine_food_allowlist",
            "Only enable may authorize food, and independent combat support must remain discoverable.");
    }

    void CheckInterruptedLadder()
    {
        ((NetString)typeof(GameLocation).GetField("name")!.GetValue(mine)!).Value = "UndergroundMine83";
        var fade = typeof(Game1).GetField("screenFade", BindingFlags.Static | BindingFlags.NonPublic)!;
        fade.SetValue(null, FormatterServices.GetUninitializedObject(fade.FieldType));
        Game1.nextClickableMenu = new();
        var emptyLocation = new GameLocation();
        foreach (string fieldName in new[] { "buildings", "furniture" })
        {
            var field = typeof(GameLocation).GetField(fieldName, members)!;
            field.SetValue(mine, field.GetValue(emptyLocation));
        }
        var target = new Point(14, 17);
        var tileSize = new xTile.Dimensions.Size(16, 16);
        var buildings = new xTile.Layers.Layer("Buildings", mine.Map, new xTile.Dimensions.Size(20, 24), tileSize);
        var sheet = new xTile.Tiles.TileSheet("mine", mine.Map, "fixture.png", new xTile.Dimensions.Size(20, 20), tileSize);
        mine.Map.AddTileSheet(sheet);
        mine.Map.AddLayer(buildings);
        xTile.Tiles.StaticTile NewLadder() => new(buildings, sheet, xTile.Tiles.BlendMode.Alpha, 173);
        var original = NewLadder();
        buildings.Tiles[target.X, target.Y] = original;
        var transitions = world.GetMethod("Transitions", BindingFlags.Static | BindingFlags.NonPublic)!;
        var entry = ((System.Collections.IEnumerable)transitions.Invoke(null, new object[] { mine })!).Cast<object>().Single();
        string ladderId = (string)entry.GetType().GetProperty("Id")!.GetValue(entry)!;
        string ladderVisit = (string)world.GetMethod("Visit", BindingFlags.Static | BindingFlags.NonPublic)!
            .Invoke(null, new object[] { mine })!;

        JObject InterruptLadder(string operation, Action<object, object>? beforeStop = null,
            string status = "unknown", int level = 84)
        {
            controlType.GetProperty("Epoch")!.SetValue(control, 4);
            var args = new JObject { ["visit_id"] = ladderVisit, ["target_id"] = ladderId, ["destination_level"] = level };
            var request = Activator.CreateInstance(requestType, "fixture-owner", operation, "fixture-session", 4,
                "mine_transition", mine.NameOrUniqueName, target, null, null, null, null,
                args.ToString(Newtonsoft.Json.Formatting.None))!;
            var job = Activator.CreateInstance(jobType, request)!;
            var mining = Activator.CreateInstance(miningJobType, mine, farmer, ladderVisit, ladderId)!;
            miningJobType.GetProperty("EffectTile")!.SetValue(mining, target);
            miningJobType.GetProperty("ApproachedDownLadder")?.SetValue(mining, entry);
            jobType.GetProperty("Mining")!.SetValue(job, mining);
            jobType.GetProperty("RouteAttempts")!.SetValue(job, 1);
            farmer.Position = new Vector2(6, 22) * 64;
            jobType.GetProperty("NavigationBefore")!.SetValue(job, miningJobType.GetMethod("Evidence")!
                .Invoke(mining, new object[] { mine, farmer }));
            farmer.Position = new Vector2(10, 18) * 64;
            beforeStop?.Invoke(job, mining);
            finish.Invoke(control, new object?[] { job, status, "mine_survival_interrupted", null, null });
            controlType.GetProperty("Epoch")!.SetValue(control, 6);
            var raw = new JObject
            {
                ["op"] = "mine_transition", ["owner"] = "fixture-owner", ["operation_id"] = operation,
                ["session_id"] = "fixture-session", ["control_epoch"] = 4, ["poll"] = true, ["action_args"] = args,
                ["target"] = new JObject { ["map_id"] = mine.NameOrUniqueName, ["x"] = target.X, ["y"] = target.Y },
            };
            var receipt = JObject.FromObject(handle.Invoke(control, new object[] { raw, "fixture-session" })!);
            Require((string?)receipt["status"] == status && (string?)receipt["operation_id"] == operation
                && (int?)receipt["control_epoch"] == 4, "The cached ladder interruption changed its status or original identity.");
            return receipt;
        }

        var walking = InterruptLadder("ladder-walking", (_, _) => farmer.Items.Add(new SObject { ItemId = "751", Stack = 1 }));
        Require((int?)walking["before"]?["position"]?["x"] == 6 && (int?)walking["after"]?["position"]?["x"] == 10
            && walking["after"]?["inventory_gains"] is JArray { Count: 1 }
            && walking["after"]?["pickup_batches"] is JArray { Count: 0 },
            "Ladder approach must retain movement and distinguish inventory gain from attributable pickup.");
        Require((string?)walking["after"]?["ladder_transition"] == "not_invoked"
            && (int?)walking["after"]?["destination_level"] == 84,
            "Floor 83 walk interruption lacks a native pre-invocation ladder receipt.");
        Require(InterruptLadder("ladder-cancelled", status: "cancelled")["after"]?["ladder_transition"] is null,
            "A cancelled request must not gain the new unknown-recovery marker.");
        Require(InterruptLadder("ladder-different-destination", level: 85)["after"]?["ladder_transition"] is null,
            "A different destination must not reuse the observed ladder.");
        Require(InterruptLadder("ladder-invoked", (job, _) => jobType.GetProperty("Invoked")!.SetValue(job, true))
            ["after"]?["ladder_transition"] is null, "An invoked native exit cannot gain no-invocation proof.");
        Require(InterruptLadder("ladder-pending-level", (_, mining) => miningJobType.GetProperty("DestinationLevel")!.SetValue(mining, 84))
            ["after"]?["ladder_transition"] is null, "A pending target floor must suppress proof.");
        var menu = (StardewValley.Menus.DialogueBox)FormatterServices.GetUninitializedObject(typeof(StardewValley.Menus.DialogueBox));
        Require(InterruptLadder("ladder-tracked-menu", (_, mining) => miningJobType.GetProperty("TransitionMenu")!.SetValue(mining, menu))
            ["after"]?["ladder_transition"] is null, "An unclosed transition menu must suppress proof.");
        Require(InterruptLadder("ladder-fade", (_, _) => Game1.fadeToBlackAlpha = 0.005f)["after"]?["ladder_transition"] is null,
            "A nonzero fade prevents transition recovery.");
        Game1.fadeToBlackAlpha = 0;
        Require(InterruptLadder("ladder-pending-warp", (_, _) => Game1.locationRequest = new LocationRequest("fixture", false, null))
            ["after"]?["ladder_transition"] is null, "A pending native warp prevents transition recovery.");
        Game1.locationRequest = null;
        Require(InterruptLadder("ladder-queued-menu", (_, _) => Game1.nextClickableMenu.Add(menu))
            ["after"]?["ladder_transition"] is null, "A queued menu prevents transition recovery.");
        Game1.nextClickableMenu.Clear();
        Require(InterruptLadder("ladder-replaced", (_, _) => buildings.Tiles[target.X, target.Y] = NewLadder())
            ["after"]?["ladder_transition"] is null, "A same-looking replacement cannot supply the original ladder identity.");
        buildings.Tiles[target.X, target.Y] = original;
        Require(InterruptLadder("ladder-stale-visit", (_, _) => mine.mineLevel = 84)["after"]?["ladder_transition"] is null,
            "A changed visit cannot supply the original ladder identity.");
    }
}

static int? Number(JsonElement row, string name) =>
    row.GetProperty(name) is { ValueKind: JsonValueKind.Number } value ? value.GetInt32() : null;

static void Require(bool condition, string message)
{
    if (!condition)
        throw new InvalidOperationException(message);
}

sealed class NonVanillaPickaxe : Pickaxe { }

sealed class SilentSounds : SoundsHelper
{
    public override void PlayAll(string cueName, GameLocation location, Vector2? position, int? pitch, SoundContext context) { }
}
