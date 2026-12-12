using System.Reflection;
using System.Runtime.Serialization;
using Microsoft.Xna.Framework;
using Netcode;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Network;
using StardewValley.Objects;
using xTile;
using xTile.Dimensions;
using xTile.Layers;
using xTile.Tiles;

// Real xTile map structures with synthetic cells; no game world or save is created.
var bridge = Assembly.LoadFrom(Path.GetFullPath(args.Single()));
var rewards = bridge.GetType("AgentControl.MineRewards", true)!;
const BindingFlags flags = BindingFlags.Static | BindingFlags.NonPublic;
var state = rewards.GetMethod("CoalState", flags, null, new[] { typeof(Layer), typeof(Layer), typeof(Point) }, null)!;
var pickup = rewards.GetMethod("ProvedPickup", flags)!;
var map = new Map();
var size = new Size(3, 3);
var tileSize = new Size(16, 16);
var buildings = new Layer("Buildings", map, size, tileSize);
var front = new Layer("Front", map, size, tileSize);
var mine = new TileSheet("mine", map, "mine.png", new Size(20, 20), tileSize);
var other = new TileSheet("other", map, "other.png", new Size(20, 20), tileSize);
map.AddTileSheet(mine);
map.AddTileSheet(other);
map.AddLayer(buildings);
map.AddLayer(front);
var target = new Point(1, 2);

object? State(Point tile) => state.Invoke(null, new object[] { buildings, front, tile });
void Assert(bool good, string message)
{
    if (!good)
        throw new InvalidOperationException(message);
}

buildings.Tiles[1, 2] = new StaticTile(buildings, mine, BlendMode.Alpha, 194);
Assert(State(target) is null, "A lower tile alone does not prove a native coal bag");
front.Tiles[1, 1] = new StaticTile(front, other, BlendMode.Alpha, 178);
Assert(State(target) is null, "Coincident tile indices from another sheet are not coal");
front.Tiles[1, 1] = new StaticTile(front, mine, BlendMode.Alpha, 178);
Assert(Equals(State(target), "available"), "Requires the openable native pair");
buildings.Tiles[1, 2].TileIndex = 195;
Assert(State(target) is null, "The incomplete native transition is not consumption");
front.Tiles[1, 1].TileIndex = 179;
Assert(Equals(State(target), "consumed"), "Both native tiles changed");
Assert(State(new Point(1, 0)) is null && State(new Point(20, 20)) is null, "Out-of-bounds targets are unknown");

var shaft = (MineShaft)FormatterServices.GetUninitializedObject(typeof(MineShaft));
typeof(MineShaft).GetField("netMineLevel", BindingFlags.Instance | BindingFlags.NonPublic)!.SetValue(shaft, new NetInt(10));
typeof(GameLocation).GetField(nameof(GameLocation.overlayObjects))!.SetValue(shaft, new GameLocation().overlayObjects);
var farmer = (Farmer)FormatterServices.GetUninitializedObject(typeof(Farmer));
typeof(Farmer).GetField(nameof(Farmer.chestConsumedMineLevels))!.SetValue(farmer, new NetIntDictionary<bool, NetBool>());
var chest = new Chest();
chest.Items.Add(new StardewValley.Object { ItemId = "382" });
shaft.overlayObjects[target.ToVector2()] = chest;
var world = bridge.GetType("AgentControl.MineWorld", true)!;
var id = "chest:" + world.GetMethod("Id", flags)!.Invoke(null, new object[] { chest });
var find = rewards.GetMethod("Find", flags)!;
var chestTarget = find.Invoke(null, new object[] { shaft, "visit", id, target })!;
var chestState = chestTarget.GetType().GetMethod("State", BindingFlags.Instance | BindingFlags.NonPublic)!;
object? ChestState() => chestState.Invoke(chestTarget, new object[] { shaft, farmer });
Assert(Equals(ChestState(), "available"), "The native overlay chest was not available");
shaft.overlayObjects.Remove(target.ToVector2());
Assert(ChestState() is null, "Disappearance alone must leave the chest effect unknown");
farmer.chestConsumedMineLevels[10] = true;
Assert(Equals(ChestState(), "consumed")
    && ReferenceEquals(chestTarget, find.Invoke(null, new object[] { shaft, "visit", id, target })),
    "Native per-farmer consumption must be readable under the original visit and ID");
Assert(find.Invoke(null, new object[] { shaft, "fresh-visit", id, target }) is null, "A new visit must forget the old chest ID");

foreach (var (expected, gain, attributable, result) in new[]
    { (6, 6, 6, 6), (6, 4, 4, 4), (6, 6, 0, 0), (6, 6, 5, 0), (6, 7, 7, 0), (1, 1, 1, 1), (1, 0, 1, 0) })
    Assert(Equals(pickup.Invoke(null, new object[] { expected, gain, attributable }), result),
        $"Expected {result} with net {gain} and source evidence {attributable}");
Console.WriteLine("Production native coal tiles, chest consumption and pickup evidence passed");
