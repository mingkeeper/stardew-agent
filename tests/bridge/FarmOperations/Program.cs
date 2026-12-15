using System.Runtime.Loader;
using AgentControl;
using Microsoft.Xna.Framework;
using Microsoft.Xna.Framework.Content;
using StardewValley;
using StardewValley.GameData.BigCraftables;
using StardewValley.GameData.Buildings;
using StardewValley.GameData.Objects;

if (args.Length != 3)
    throw new ArgumentException("Supply the game assembly directory, Content directory and AgentControl.dll.");
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string path = Path.Combine(args[0], name.Name + ".dll");
    if (!File.Exists(path))
        path = Path.Combine(args[0], "smapi-internal", name.Name + ".dll");
    return File.Exists(path) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.GetFullPath(path)) : null;
};

using var content = new ContentManager(new EmptyServices(), Path.GetFullPath(args[1]));
var farm = new Farm { map = content.Load<xTile.Map>("Maps/Farm") };
farm.name.Value = "Farm";
var greenhouse = new GameLocation { map = content.Load<xTile.Map>("Maps/Greenhouse") };
var objects = content.Load<Dictionary<string, ObjectData>>("Data/Objects");
var machines = content.Load<Dictionary<string, BigCraftableData>>("Data/BigCraftables");
var buildings = content.Load<Dictionary<string, BuildingData>>("Data/Buildings");

Require(FarmLayout.Calibrated(farm, 0), "Neither the drawing nor a modded map may substitute for Farm.");
Require(!FarmLayout.Calibrated(farm, 1), "Other farm types must be rejected.");
var back = farm.Map.GetLayer("Back");
var original = back.Tiles[70, 28];
back.Tiles[70, 28] = back.Tiles[69, 28];
Require(!FarmLayout.Calibrated(farm, 0), "Changed shoreline accepted.");
back.Tiles[70, 28] = original;
var zones = FarmLayout.Zones;
Require(zones.SelectMany(z => z.Tiles()).GroupBy(p => p).All(g => g.Count() == 1), "Overlapping zones.");
Require(FarmLayout.Roads.Contains(new Point(71, 48)) && !FarmLayout.Roads.Contains(new Point(72, 48))
    && FarmLayout.Roads.Contains(new Point(68, 60)) && !FarmLayout.Roads.Contains(new Point(68, 61))
    && FarmLayout.Roads.Contains(new Point(40, 62)) && !FarmLayout.Roads.Contains(new Point(77, 36)),
    "A road edge drifted into another zone or the drawing's row labels.");
var beds = FarmLayout.Fields.SelectMany(z => z.Tiles()).ToHashSet();
Require(FarmLayout.Fields.Length == 23 && beds.Count == 594, "Plot count or orientation changed.");
foreach (Point p in beds)
    Require(farm.doesTileHaveProperty(p.X, p.Y, "Diggable", "Back", false) != null, $"Not a field: {p}");
for (int y = 0; y < 24; y++)
for (int x = 0; x < 20; x++)
    Require(FarmLayout.Glass.Contains(new Point(x, y)) ==
        (greenhouse.doesTileHaveProperty(x, y, "Diggable", "Back", false) != null), $"Greenhouse ({x},{y})");
for (int y = 0; y < 65; y++)
for (int x = 0; x < 80; x++)
{
    var p = new Point(x, y);
    Require(FarmLayout.Slots.Contains(p) == (x >= 69 && x <= 76 && (y == 20 || y == 22)), $"Slot {p}");
    if (FarmLayout.Water(farm, p))
        Require(FarmLayout.Region(farm, p) == "natural_pond" && !beds.Contains(p) && !FarmLayout.Roads.Contains(p), $"Water {p}");
    if (FarmLayout.Slots.Contains(p))
        Require(farm.Map.GetLayer("Buildings").Tiles[x, y] == null && !FarmLayout.Water(farm, p), $"Chest {p}");
}
foreach (var (kind, type) in new Dictionary<string, string>
{
    ["greenhouse"] = "Greenhouse", ["barn"] = "Deluxe Barn", ["coop"] = "Coop",
    ["junimo"] = "Junimo Hut", ["mill"] = "Mill", ["fish_pond"] = "Fish Pond",
    ["slime"] = "Slime Hutch", ["cabin"] = "Cabin", ["stable"] = "Stable",
    ["house"] = "Farmhouse", ["silo"] = "Silo", ["brewery"] = "Big Shed", ["obelisk"] = "Water Obelisk",
})
{
    var size = buildings[type].Size;
    foreach (var zone in zones.Where(z => z.kind == kind))
        Require(zone.width == size.X && zone.height == size.Y, $"Building footprint {kind}");
}
Require(FarmCatalog.Objects.Keys.ToHashSet().SetEquals(objects.Keys.Select(id => "(O)" + id)), "Unclassified ID.");
Require(FarmCatalog.Groups.Count == 8 && FarmCatalog.Groups.Values.Select(g => g.color).Distinct().Count() == 8,
    "Duplicate category color.");
Require(FarmCatalog.Objects.Values.ToHashSet().SetEquals(FarmCatalog.Groups.Keys), "Missing category.");
Require(machines.Keys.All(id => FarmCatalog.Category("(BC)" + id) == "equipment"), "Unclassified machine.");
foreach (var (id, group) in new[] { ("(O)388", "materials"), ("(O)72", "minerals"), ("(O)CarrotSeeds", "supplies"),
    ("(O)176", "produce"), ("(O)812", "fishery"), ("(O)DriedFruit", "food"), ("(T)Hoe", "equipment"),
    ("(O)unknown", "other") })
    Require(FarmCatalog.Category(id) == group, $"Category for {id}");
Console.WriteLine($"PASS: 80x65 Farm, {beds.Count} beds, 120 greenhouse cells, {objects.Count} objects, {machines.Count} big craftables.");
using var gameContent = new HeadlessContent(new EmptyServices(), Path.GetFullPath(args[1]));
Game1.content = gameContent;
Game1.cropData = DataLoader.Crops(gameContent);
NativeDepot.Check(args[2], farm, objects, machines, buildings);

static void Require(bool condition, string message)
{
    if (!condition)
        throw new InvalidOperationException(message);
}

sealed class EmptyServices : IServiceProvider
{
    public object? GetService(Type serviceType) => null;
}

sealed class HeadlessContent(IServiceProvider services, string path) : LocalizedContentManager(services, path)
{
    public override T Load<T>(string assetName) => base.Load<T>(assetName.Replace('\\', '/'));
}
