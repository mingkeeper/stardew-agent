using System.Reflection;
using System.Runtime.Loader;
using System.Runtime.Serialization;
using HarmonyLib;
using Microsoft.Xna.Framework;
using Netcode;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Audio;
using StardewValley.BellsAndWhistles;
using StardewValley.Buffs;
using StardewValley.GameData.Tools;
using StardewValley.Inventories;
using StardewValley.ItemTypeDefinitions;
using StardewValley.Locations;
using StardewValley.Monsters;
using StardewValley.Network;
using StardewValley.Tools;
using xTile;
using xTile.Dimensions;
using xTile.Layers;
using xTile.Tiles;
using SObject = StardewValley.Object;

if (args.Length != 2)
    throw new ArgumentException("Expected isolated assembly directory and AgentControl.dll");
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string path = Path.Combine(args[0], "smapi-internal", name.Name + ".dll");
    return File.Exists(path) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.GetFullPath(path)) : null;
};
var bridge = Assembly.LoadFrom(Path.GetFullPath(args[1]));
var type = bridge.GetType("AgentControl.MineShellPickaxe", true)!;
var guard = Activator.CreateInstance(type, nonPublic: true)!;
const BindingFlags fields = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
const BindingFlags statics = BindingFlags.Static | BindingFlags.NonPublic;
object? Call(string name, params object?[] args) => type.GetMethod(name, fields)!.Invoke(guard, args);
bool Configure(JToken? options) => (bool)Call("TryConfigure", options)!;
JObject Options(int hits, int reserve) => new() { ["max_hits"] = hits, ["stamina_reserve"] = reserve };
JObject State() => JObject.FromObject(Call("Snapshot")!);
JToken Last() => State()["strikes"]!.Last!;

Check(Configure(null) && (bool?)State()["enabled"] == false, "Omitting options must disable shell strikes");
Check(!Configure(Options(0, 0)) && !Configure(Options(11, 0)) && !Configure(Options(1, -1))
    && !Configure(Options(1, 271)) && !Configure(new JObject { ["max_hits"] = 1.0, ["stamina_reserve"] = 0 })
    && !Configure(JValue.CreateNull()), "Reject invalid explicit options");

// Use a genuine MineShaft, Pickaxe and RockCrab with a synthetic map and no game loop.
Game1.random = new Random(123);
Game1.sounds = new SilentSounds();
Game1.netWorldState = new NetRoot<NetWorldState>(new NetWorldState());
Game1.toolData = new Dictionary<string, ToolData> { ["Pickaxe"] = new() };
ItemRegistry.AddTypeDefinition(new ToolDataDefinition());
Game1.game1 = Uninitialized<Game1>();
GameRunner.instance = Uninitialized<GameRunner>();
GameRunner.instance.gameInstances = new List<Game1> { Game1.game1 };
typeof(Game1).GetField("screenFade", statics)!.SetValue(null, new ScreenFade(() => false, () => { }));
var map = new Map();
var size = new Size(12, 12);
var cellSize = new Size(64, 64);
var buildingsLayer = new Layer("Buildings", map, size, cellSize);
var sheet = new TileSheet("mine", map, "isolated.png", size, cellSize);
map.AddLayer(new Layer("Back", map, size, cellSize));
map.AddLayer(buildingsLayer);
map.AddTileSheet(sheet);
var mine = Uninitialized<MineShaft>();
var empty = new GameLocation();
foreach (var field in new[] { "objects", "characters", "buildings", "terrainFeatures", "largeTerrainFeatures",
    "resourceClumps", "debris", "furniture", "warps", "doors", "animals", "isFarm", "farmers", "_visitedCollisionTiles" })
    Field(typeof(GameLocation), field, mine, typeof(GameLocation).GetField(field, fields)!.GetValue(empty)!);
Field(typeof(GameLocation), "name", mine, new NetString("UndergroundMine81"));
Field(typeof(GameLocation), "uniqueName", mine, new NetString());
Field(typeof(GameLocation), "isStructure", mine, new NetBool());
Field(typeof(MineShaft), "netMineLevel", mine, new NetInt(81));
mine.Map = map;
Game1.game1.instanceGameLocation = mine;
var farmer = Uninitialized<Farmer>();
var sprite = Uninitialized<FarmerSprite>();
Field(typeof(AnimatedSprite), "spriteHeight", sprite, new NetInt(32));
sprite.SpriteHeight = 32;
Field(typeof(Character), "sprite", farmer, new NetRef<AnimatedSprite>(sprite));
Field(typeof(Character), "position", farmer, new NetPosition());
Field(typeof(Character), "facingDirection", farmer, new NetDirection { Value = 1 });
Field(typeof(Character), "currentLocationRef", farmer, new NetLocationRef());
Field(typeof(Farmer), "netItems", farmer, new NetRef<Inventory>(new Inventory()));
Field(typeof(Farmer), "currentToolIndex", farmer, new NetInt(0));
Field(typeof(Farmer), "netStamina", farmer, new NetFloat(12));
Field(typeof(Farmer), "maxStamina", farmer, new NetInt(270));
Field(typeof(Farmer), "miningLevel", farmer, new NetInt());
Field(typeof(Farmer), "toolPower", farmer, new NetInt());
Field(typeof(Farmer), "buffs", farmer, new BuffManager { Dirty = false });
Field(typeof(Farmer), "netItemStowed", farmer, new NetBool());
Field(typeof(Farmer), "temporaryItem", farmer, new NetRef<Item>());
Field(typeof(Farmer), "usingTool", farmer, new NetBool());
Field(typeof(Farmer), "netMount", farmer, new NetRef<StardewValley.Characters.Horse>());
Field(typeof(Farmer), "uniqueMultiplayerID", farmer, new NetLong(1));
var team = Uninitialized<FarmerTeam>();
Field(typeof(FarmerTeam), "useLegacyRandom", team, new NetBool());
var teamRoot = new NetRoot<FarmerTeam>();
Field(typeof(NetRef<FarmerTeam>), "value", teamRoot, team);
Field(typeof(Farmer), "teamRoot", farmer, teamRoot);
typeof(Game1).GetField("_player", statics)!.SetValue(null, farmer);
farmer.Position = new Vector2(4, 4) * 64;
farmer.currentLocation = mine;
farmer.CanMove = true;
farmer.health = 100;
var slotProbe = new SlotProbe();
var pickaxe = new Pickaxe { ItemId = "Pickaxe" };
farmer.Items.Add(slotProbe);
farmer.Items.Add(pickaxe);

var harmony = new Harmony("stardewagent.AgentControl.MineShellPickaxe.Test");
// Vibration is the only skipped side effect in the successful swing. Leave native stamina
// subtraction, hitbox dispatch and the vanilla crab's actual shell decrement in place.
var rumble = typeof(Game1).Assembly.GetType("StardewValley.Rumble", true)!;
harmony.Patch(AccessTools.Method(rumble, "rumble", new[] { typeof(float), typeof(float) }),
    prefix: new HarmonyMethod(typeof(Fixture), nameof(Fixture.SkipRumble)));
harmony.Patch(AccessTools.DeclaredMethod(typeof(RockCrab), nameof(RockCrab.hitWithTool)),
    prefix: new HarmonyMethod(typeof(Fixture), nameof(Fixture.NativeHit)));

RockCrab Crab(int x, int y, string name = "Lava Crab")
{
    var crab = new RockCrab { Name = name, Health = 120, Position = new Vector2(x, y) * 64,
        Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32, currentFrame = 0 } };
    crab.currentLocation = mine;
    mine.characters.Add(crab);
    return crab;
}
bool Approach(Monster target) => (bool)Call("CanApproach", mine, farmer, target)!;
bool Strike(Monster target) => (bool)Call("TryNearbyStrike", mine, farmer, target, 7)!;

var crab = Crab(5, 4);
Check(!Approach(crab) && !Strike(crab), "No unrequested approach or swing");
Check(Configure(Options(2, 10)), "Valid explicit authorization");
var authorization = (string)State()["authorization_id"]!;
Check(Guid.TryParseExact(authorization, "N", out _), "Authorization has its own stable identity");
Check(Approach(crab), "A nearby armored crab in open terrain qualifies without an active route");
crab.Position = new Vector2(7, 7) * 64;
Check(Approach(crab) && !Strike(crab), "Planning may approach a reachable crab but may only strike from an adjacent tile");
crab.Position = new Vector2(10, 5) * 64;
Check(!Approach(crab), "A crab outside the six-tile acquisition radius must not be pursued");
crab.Position = new Vector2(5, 4) * 64;
crab.Sprite.currentFrame = 1;
Check(!Approach(crab) && !Strike(crab), "An emerged crab with an intact shell must return to ordinary combat");
crab.Sprite.currentFrame = 0;
crab.Position = new Vector2(5, 5) * 64;
Check(!Strike(crab), "Diagonal neighbors must not be hit");
crab.Position = new Vector2(5, 4) * 64;
var normal = Crab(4, 5, "Rock Crab");
Check(!Strike(normal), "Other original crabs do not qualify");
mine.characters.Remove(normal);
var coTarget = Crab(5, 4);
Check(!Strike(crab), "Do not swing through another monster");
mine.characters.Remove(coTarget);
var key = new Vector2(crab.TilePoint.X, crab.TilePoint.Y);
var stone = new SObject { ItemId = "751", MinutesUntilReady = 5 };
mine.Objects.Add(key, stone);
Check(!Strike(crab) && stone.MinutesUntilReady == 5, "Do not damage a mineral under the crab");
mine.Objects.Remove(key);
buildingsLayer.Tiles[crab.TilePoint.X, crab.TilePoint.Y] = new StaticTile(buildingsLayer, sheet, BlendMode.Alpha, 1);
Check(!Strike(crab), "No strike through a blocking map tile");
buildingsLayer.Tiles[crab.TilePoint.X, crab.TilePoint.Y] = null;
farmer.toolPower.Value = 1;
Check(!Strike(crab), "Never consume a charged tool state");
farmer.toolPower.Value = 0;
farmer.Stamina = 11.9f;
Check(!Strike(crab), "Do not cross the reserve even fractionally");
farmer.Stamina = 12;
slotProbe.OnUnhold = player => player.Stamina = 11;
Check(!Strike(crab) && (int?)State()["hits_used"] == 0 && Fixture.NativeHits == 0
    && farmer.CurrentToolIndex == 0, "Recheck stamina and restore the slot without charging an attempt");
slotProbe.OnUnhold = null;
farmer.Stamina = 12;
Check(Strike(crab) && Fixture.NativeHits == 1 && crab.shellHealth.Value == 4 && crab.Health == 120
    && farmer.Stamina == 10 && farmer.CurrentToolIndex == 0, "Original uncharged pickaxe must reach and weaken only this shell");
Check((string?)Last()["status"] == "succeeded" && (int?)Last()["shell_before"] == 5
    && (int?)Last()["shell_after"] == 4 && (float?)Last()["stamina_cost"] == 2
    && (int?)Last()["control_epoch"] == 7 && (bool?)Last()["native_invoked"] == true,
    "A success requires original shell and stamina evidence");
Check(!Approach(crab) && !Strike(crab) && (int?)State()["hits_used"] == 1 && (string?)State()["authorization_id"] == authorization,
    "The same native target cannot be hit twice in a visit and reading does not change its budget");

mine.mineLevel = 82;
var nextCrab = Crab(4, 5);
pickaxe.IsEfficient = true;
Check(Strike(nextCrab) && (string?)Last()["status"] == "succeeded" && (float?)Last()["stamina_cost"] == 0
    && farmer.Stamina == 10 && (int?)State()["hits_used"] == 2 && (string?)State()["authorization_id"] == authorization,
    "Across floors the authorization persists, and original efficient pickaxes cost zero");
Check(!Strike(Crab(3, 4)), "The authorized budget is exhausted");
Call("Disable");
Check((bool?)State()["enabled"] == false && State()["authorization_id"]?.Type == JTokenType.Null
    && (int?)State()["hits_used"] == 2, "Revocation retains historical evidence and removes authorization");

Check(Configure(Options(2, 0)) && (string?)State()["authorization_id"] != authorization,
    "A new configuration has a fresh authorization identity");
Check(!Strike(nextCrab), "Renewed authorization cannot repeat the same crab in this visit");
var unknownCrab = mine.characters.OfType<RockCrab>().Last();
Fixture.RefuseHit = true;
Check(Strike(unknownCrab) && (string?)Last()["status"] == "unknown"
    && (string?)Last()["reason"] == "shell_pickaxe_effect_unverified" && (int?)State()["hits_used"] == 1
    && unknownCrab.shellHealth.Value == 5, "An invocation with missing effects still charges the budget");
Check(!Strike(unknownCrab) && !Strike(Crab(4, 3)) && (int?)State()["hits_used"] == 1,
    "An unknown outcome fences the authorization and cannot start another strike");
CheckIdleControl();
Console.WriteLine("Original uncharged pickaxe, crab shell, stamina, budget, identity and safety checks passed.");

void CheckIdleControl()
{
    // Supply the SMAPI lifecycle flags without loading content, saves, or a game loop.
    var smapi = Assembly.LoadFrom(Path.Combine(args[0], "StardewModdingAPI.dll"));
    var context = smapi.GetType("StardewModdingAPI.Context", true)!;
    harmony.Patch(typeof(Game1).GetProperty("IsActiveNoOverlay", fields)!.GetMethod!,
        prefix: new HarmonyMethod(typeof(Fixture), nameof(Fixture.ContextTrue)));
    foreach (var name in new[] { "IsWorldReady", "IsPlayerFree", "IsMultiplayer" })
        harmony.Patch(context.GetProperty(name)!.GetMethod!,
            prefix: new HarmonyMethod(typeof(Fixture), name == "IsMultiplayer" ? nameof(Fixture.ContextFalse) : nameof(Fixture.ContextTrue)));
    // There are no movement input or sprite resources in this headless farmer.
    harmony.Patch(typeof(Farmer).GetMethod(nameof(Farmer.Halt), Type.EmptyTypes)!,
        prefix: new HarmonyMethod(typeof(Fixture), nameof(Fixture.SkipRumble)));
    var back = map.GetLayer("Back");
    for (int y = 0; y < size.Height; y++)
    for (int x = 0; x < size.Width; x++)
        back.Tiles[x, y] = new StaticTile(back, sheet, BlendMode.Alpha, 0);
    mine.characters.Clear();
    Fixture.RefuseHit = false;
    farmer.TemporaryPassableTiles = new();
    var shell = Crab(7, 4);
    shell.waiter = false;
    farmer.Stamina = 12;
    pickaxe.IsEfficient = false;
    farmer.maxHealth = 100;
    var controlType = bridge.GetType("AgentControl.Control", true)!;
    var control = Activator.CreateInstance(controlType, nonPublic: true)!;
    var tick = controlType.GetMethod("TickMineSurvival", fields)!;
    var activity = controlType.GetProperty("MineSurvivalActivity", fields)!;
    var job = controlType.GetField("survivalJob", fields)!;
    JObject Frame() => JObject.FromObject(activity.GetValue(control)!);
    bool Tick() => (bool)tick.Invoke(control, null)!;
    bool WalkingToShell() => job.GetValue(control) is { } step
        && (bool)step.GetType().GetProperty("IsShellApproach", fields)!.GetValue(step)!;
    void Enable(bool authorized = false)
    {
        var controllerGuard = controlType.GetField("mineSurvival", fields)!.GetValue(control)!;
        controllerGuard.GetType().GetMethod("Enable", fields)!.Invoke(controllerGuard,
            new object?[] { "fixture", "fixture-session", farmer.UniqueMultiplayerID, 55, 120, Environment.TickCount64, null });
        if (!authorized)
            return;
        var shellGuard = controlType.GetField("survivalShellPickaxe", fields)!.GetValue(control)!;
        Check((bool)shellGuard.GetType().GetMethod("TryConfigure", fields)!.Invoke(shellGuard, new object[] { Options(2, 10) })!,
            "Enable shell authorization.");
        controlType.GetField("survivalShellAuthorized", fields)!.SetValue(control, true);
    }

    Enable();
    Check(!Tick() && (string?)Frame()["state"] == "watching" && job.GetValue(control) is null,
        "With no authorization, the idle controller does not approach the closed shell.");
    Enable(authorized: true);
    Check(Tick() && WalkingToShell() && (string?)Frame()["reason"] == "approaching_threat"
        && Frame()["interrupted_operation_id"]?.Type == JTokenType.Null,
        "In open terrain with no host action, an authorized non-waiter starts a local approach.");
    shell.Sprite.currentFrame = 1;
    Tick();
    Check(!WalkingToShell() && (int?)Frame()["shell_pickaxe"]?["hits_used"] == 0,
        "A crab exposing itself during approach cancels the pickaxe action before invocation.");

    control = Activator.CreateInstance(controlType, nonPublic: true)!;
    Enable(authorized: true);
    shell.Sprite.currentFrame = 0;
    var flyer = new Monster { Health = 60, Position = new Vector2(4, 8) * 64, currentLocation = mine,
        Sprite = new AnimatedSprite { SpriteWidth = 16, SpriteHeight = 32 } };
    flyer.isGlider.Value = true;
    mine.characters.Add(flyer);
    Tick();
    Check(!WalkingToShell() && (int?)Frame()["shell_pickaxe"]?["hits_used"] == 0,
        "A near flying threat preempts an authorized shell approach.");
    mine.characters.Remove(flyer);

    control = Activator.CreateInstance(controlType, nonPublic: true)!;
    Enable(authorized: true);
    farmer.Position = new Vector2(6, 4) * 64;
    Check(Tick() && (string?)Frame()["reason"] == "native_shell_pickaxe_requested"
        && (int?)Frame()["shell_pickaxe"]?["hits_used"] == 1 && shell.shellHealth.Value == 4,
        "The idle scheduler invokes the original pickaxe from an adjacent open stand, without a route obstruction.");
    Tick();
    Check((int?)Frame()["shell_pickaxe"]?["hits_used"] == 1,
        "Reading the following frame cannot invoke the same shell twice.");
    Console.WriteLine("Idle game-thread shell approach, exposure cancellation, flight priority and native hit passed.");
}

static T Uninitialized<T>() where T : class => (T)FormatterServices.GetUninitializedObject(typeof(T));
void Field(Type owner, string field, object instance, object value) => owner.GetField(field, fields)!.SetValue(instance, value);
static void Check(bool condition, string message)
{
    if (!condition)
        throw new InvalidOperationException(message);
}

sealed class SilentSounds : SoundsHelper
{
    public override void PlayAll(string cueName, GameLocation location, Vector2? position, int? pitch, SoundContext context) { }
}

sealed class SlotProbe : SObject
{
    internal Action<Farmer>? OnUnhold { get; set; }
    public override void actionWhenStopBeingHeld(Farmer player) => OnUnhold?.Invoke(player);
}

static class Fixture
{
    public static bool ContextTrue(ref bool __result) { __result = true; return false; }
    public static bool ContextFalse(ref bool __result) { __result = false; return false; }
    internal static int NativeHits;
    internal static bool RefuseHit;
    public static bool SkipRumble() => false;
    public static bool NativeHit(ref bool __result)
    {
        NativeHits++;
        if (!RefuseHit)
            return true;
        __result = true; // The hit consumed native dispatch but failed to change the shell.
        return false;
    }
}
