#nullable enable

using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Loader;
using System.Text.Json;
using HarmonyLib;
using Microsoft.Xna.Framework;
using Netcode;
using StardewValley;
using StardewValley.Buffs;
using StardewValley.Inventories;
using StardewValley.Network;
using StardewValley.Tools;

if (args.Length != 2)
    throw new ArgumentException("Expected the game assembly directory and AgentControl.dll path.");
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string path = Path.Combine(args[0], name.Name + ".dll");
    if (!File.Exists(path))
        path = Path.Combine(args[0], "smapi-internal", name.Name + ".dll");
    return File.Exists(path) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.GetFullPath(path)) : null;
};

var farmer = (Farmer)RuntimeHelpers.GetUninitializedObject(typeof(Farmer));
Set(typeof(Farmer), farmer, "netItems", new NetRef<Inventory>(new Inventory()));
Set(typeof(Farmer), farmer, "temporaryItem", new NetRef<Item>());
Set(typeof(Farmer), farmer, "currentToolIndex", new NetInt(0));
Set(typeof(Farmer), farmer, "usingTool", new NetBool(true));
Set(typeof(Farmer), farmer, "uniqueMultiplayerID", new NetLong(42));
Set(typeof(Farmer), farmer, "fishingLevel", new NetInt(0));
Set(typeof(Farmer), farmer, "buffs", new BuffManager { Dirty = false });
Set(typeof(Character), farmer, "position", new NetPosition());
Set(typeof(Character), farmer, "sprite", new NetRef<AnimatedSprite>(
    (FarmerSprite)RuntimeHelpers.GetUninitializedObject(typeof(FarmerSprite))));
Set(typeof(Character), farmer, "facingDirection", new NetDirection(2));
Game1.game1 = (Game1)RuntimeHelpers.GetUninitializedObject(typeof(Game1));
GameRunner.instance = (GameRunner)RuntimeHelpers.GetUninitializedObject(typeof(GameRunner));
GameRunner.instance.gameInstances = new List<Game1> { Game1.game1 };
Game1.netWorldState = new NetRoot<NetWorldState>(new NetWorldState());
Set(typeof(Game1), null, "_player", farmer);

var rod = new FishingRod(0) { ItemId = "BambooPole" };
farmer.Items.Add(rod);
var mod = Assembly.LoadFrom(args[1]);
var profile = mod.GetType("AgentControl.FishingController")!
    .GetMethod("DescribeFullCast", BindingFlags.Static | BindingFlags.NonPublic)!;
var nativeTile = typeof(FishingRod).GetMethod("calculateBobberTile", BindingFlags.Instance | BindingFlags.NonPublic)!;

// Only skip the update's visual setup, stopping exactly after vanilla sets the bobber position.
var harmony = new Harmony("stardew-agent.headless-fishing-cast");
var animate = typeof(FarmerSprite).GetMethods().Single(method => method.Name == nameof(FarmerSprite.animateOnce)
    && method.GetParameters().Length == 7 && method.GetParameters()[0].ParameterType == typeof(int));
harmony.Patch(animate,
    prefix: new HarmonyMethod(typeof(Headless), nameof(Headless.Skip)));
harmony.Patch(AccessTools.Method(typeof(Tool), "Update", new[] { typeof(int), typeof(int), typeof(Farmer) }),
    prefix: new HarmonyMethod(typeof(Headless), nameof(Headless.Skip)));
harmony.Patch(AccessTools.Method(typeof(FishingRod), "getBobberStyle", new[] { typeof(Farmer) }),
    prefix: new HarmonyMethod(typeof(Headless), nameof(Headless.StopBeforeDrawing)));

int casts = 0;
foreach (int level in new[] { 0, 1, 4, 8, 15 })
foreach (var stand in new[] { new Point(640, 640), new Point(671, 687), new Point(703, 703) })
foreach (int direction in Enumerable.Range(0, 4))
{
    farmer.fishingLevel.Value = level;
    farmer.FacingDirection = direction;
    Set(typeof(Character), farmer, "cachedStandingPixel", stand);
    var cast = JsonSerializer.SerializeToElement(profile.Invoke(null, new object[] { rod, farmer }));
    Require(cast.GetProperty("standing_x").GetInt32() == stand.X && cast.GetProperty("standing_y").GetInt32() == stand.Y,
        "The profile did not use the real cast origin.");
    int x = cast.GetProperty("horizontal_pixels").GetInt32();
    int y = cast.GetProperty("vertical_pixels").GetInt32();
    Point expected = direction switch
    {
        0 => new(stand.X, stand.Y - y), 1 => new(stand.X + x, stand.Y),
        2 => new(stand.X, stand.Y + y), _ => new(stand.X - x, stand.Y),
    };
    rod.castingPower = 1f;
    rod.castingChosenCountdown = 1f;
    rod.bobber.Set(Vector2.Zero);
    try
    {
        rod.tickUpdate(new GameTime(TimeSpan.Zero, TimeSpan.FromMilliseconds(16)), farmer);
        throw new InvalidOperationException("Native cast did not reach the visual boundary.");
    }
    catch (Headless.DrawingBoundary)
    {
        Require(rod.bobber.Value == expected.ToVector2(), $"Native bobber differs at level {level}, facing {direction}.");
        var tile = ((Vector2)nativeTile.Invoke(rod, null)!).ToPoint();
        Require(tile == new Point(expected.X / 64, expected.Y / 64), "Native tile conversion differs.");
        casts++;
    }
}
Console.WriteLine($"Native {Game1.version} Bamboo Pole: {casts} full-power bobber positions and tiles matched.");
farmer.buffs.Dirty = true;
Require(profile.Invoke(null, new object[] { rod, farmer }) is null && farmer.buffs.Dirty,
    "An unresolved buff change must not be evaluated while sampling.");

static void Set(Type type, object? instance, string field, object value) =>
    type.GetField(field, BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic)!
        .SetValue(instance, value);

static void Require(bool condition, string message)
{
    if (!condition)
        throw new InvalidOperationException(message);
}

static class Headless
{
    internal sealed class DrawingBoundary : Exception { }
    public static bool Skip() => false;
    public static void StopBeforeDrawing() => throw new DrawingBoundary();
}
