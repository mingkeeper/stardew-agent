using System.Reflection;
using System.Runtime.Serialization;
using System.Text.Json;
using Microsoft.Xna.Framework;
using Netcode;
using StardewValley;
using StardewValley.Inventories;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Network;
using StardewValley.Objects;
using xTile;
using xTile.Dimensions;
using xTile.Layers;
using xTile.Tiles;

// Real xTile map structures with synthetic cells; no game world or save is loaded.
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

// Redacted floor-80 sequence: the item is in the backpack before its delayed prompt appears.
const BindingFlags instanceFields = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
var controlType = bridge.GetType("AgentControl.Control", true)!;
var requestType = controlType.GetNestedType("Request", BindingFlags.NonPublic)!;
var jobType = controlType.GetNestedType("Job", BindingFlags.NonPublic)!;
var miningType = controlType.GetNestedType("MiningJob", BindingFlags.NonPublic)!;
var claimType = controlType.GetNestedType("RewardClaim", BindingFlags.NonPublic)!;
var active = controlType.GetField("active", instanceFields)!;
var tick = controlType.GetMethod("ClaimMineReward", instanceFields)!;
typeof(GameLocation).GetField("name")!.SetValue(shaft, new NetString("UndergroundMine80"));
typeof(GameLocation).GetField("uniqueName")!.SetValue(shaft, new NetString());
typeof(GameLocation).GetField("isStructure")!.SetValue(shaft, new NetBool());
typeof(GameLocation).GetField("debris")!.SetValue(shaft, new NetCollection<Debris>());
typeof(MineShaft).GetField("netMineLevel", instanceFields)!.SetValue(shaft, new NetInt(80));
typeof(Farmer).GetField(nameof(Farmer.netItems))!.SetValue(farmer, new NetRef<Inventory>(new Inventory()));
typeof(Farmer).GetField(nameof(Farmer.uniqueMultiplayerID))!.SetValue(farmer, new NetLong(1));
typeof(Farmer).GetField(nameof(Farmer.maxStamina))!.SetValue(farmer, new NetInt(270));
typeof(Farmer).GetField(nameof(Farmer.mailReceived))!.SetValue(farmer, new NetStringHashSet());
typeof(Farmer).GetField("usingTool", instanceFields)!.SetValue(farmer, new NetBool());
typeof(Character).GetField("position")!.SetValue(farmer, new NetPosition());
Game1.game1 = (Game1)FormatterServices.GetUninitializedObject(typeof(Game1));
Game1.game1.instanceGameLocation = shaft;
GameRunner.instance = (GameRunner)FormatterServices.GetUninitializedObject(typeof(GameRunner));
GameRunner.instance.gameInstances = new List<Game1> { Game1.game1 };
Game1.netWorldState = new NetRoot<NetWorldState>(new NetWorldState());
typeof(Game1).GetField("_player", flags)!.SetValue(null, farmer);
var visitId = world.GetMethod("Visit", flags)!.Invoke(null, new object[] { shaft })!;
shaft.overlayObjects[target.ToVector2()] = chest;
id = "chest:" + world.GetMethod("Id", flags)!.Invoke(null, new object[] { chest });
chestTarget = find.Invoke(null, new object[] { shaft, visitId, id, target })!;
var boots = new Boots { ItemId = "512" };
chest.Items.Clear();
chest.Items.Add(boots);
var control = Activator.CreateInstance(controlType)!;
var request = Activator.CreateInstance(requestType, "lab", "claim-once", "isolated", 0,
    "mine_reward", "UndergroundMine80", target, null, null, null, null, null)!;
var activeMenu = typeof(Game1).GetField("_activeClickableMenu", flags)!;
var receipts = controlType.GetField("receipts", instanceFields)!;

void CheckPrompt(string scenario)
{
    // Construct the already-invoked bridge job without issuing live clicks or loading assets.
    control = Activator.CreateInstance(controlType)!;
    var job = Activator.CreateInstance(jobType, request)!;
    var mining = Activator.CreateInstance(miningType, shaft, farmer, visitId, id)!;
    var item = new Boots { ItemId = "512" };
    farmer.Items.Clear();
    var claim = Activator.CreateInstance(claimType, shaft, farmer, visitId, chestTarget, item)!;
    miningType.GetProperty("Reward")!.SetValue(mining, claim);
    jobType.GetProperty("Mining")!.SetValue(job, mining);
    jobType.GetProperty("Invoked")!.SetValue(job, true);
    claimType.GetProperty("Invoked", instanceFields)!.SetValue(claim, true);
    claimType.GetProperty("DirectPickup", instanceFields)!.SetValue(claim, 1);
    active.SetValue(control, job);
    farmer.Items.Add(item);
    farmer.chestConsumedMineLevels[80] = true;
    farmer.CanMove = false;
    farmer.mostRecentlyGrabbedItem = item;
    activeMenu.SetValue(null, null);
    void Tick() => tick.Invoke(control, new[] { job, mining, shaft, farmer, new Newtonsoft.Json.Linq.JObject() });
    Tick();
    Assert(ReferenceEquals(active.GetValue(control), job), "Reward receipt was released before the delayed item prompt");
    var prompt = (FixtureDialogue)FormatterServices.GetUninitializedObject(typeof(FixtureDialogue));
    prompt.dialogues = scenario == "two-pages" ? new() { "Boots", "Next page" } : new() { "Boots" };
    prompt.isQuestion = scenario == "question";
    prompt.safetyTimer = 100;
    var source = scenario == "wrong-item" ? new Boots { ItemId = "512" } : item;
    if (scenario == "wrong-item")
        farmer.mostRecentlyGrabbedItem = source;
    if (scenario != "unrelated")
    {
        var creation = new object?[] { farmer, source, null };
        rewards.GetMethod("BeforePickupPrompt", flags)!.Invoke(null, creation);
        Assert(ReferenceEquals(creation[2], shaft), "The isolated native hold-up callback should be eligible");
        activeMenu.SetValue(null, prompt);
        rewards.GetMethod("AfterPickupPrompt", flags)!.Invoke(null,
            new[] { farmer, source, (object)(scenario == "wrong-quantity" ? 2 : 1), creation[2] });
    }
    else
        activeMenu.SetValue(null, prompt);
    Game1.dialogueUp = true;
    if (scenario == "takeover")
        controlType.GetProperty("Epoch")!.SetValue(control, 1);
    Game1.eventUp = scenario == "event";
    Tick();
    Assert(prompt.Clicks == 0, "Issued a confirmation while unrelated or still unready");
    if (scenario == "valid")
    {
        Assert(active.GetValue(control) is not null, "The native timer should leave the claim in flight");
        prompt.safetyTimer = 0;
        Tick();
        Tick();
        Assert(prompt.Clicks == 1 && active.GetValue(control) is not null, "Expected a single continuing click before release");
        activeMenu.SetValue(null, null);
        Game1.dialogueUp = false;
        farmer.CanMove = true;
        Tick();
    }
    else
        Assert(ReferenceEquals(Game1.activeClickableMenu, prompt), "Replaced an unrelated or blocked menu");
    Game1.eventUp = false;
    Assert(active.GetValue(control) is null, "Missing terminal receipt");
    var entry = ((System.Collections.IDictionary)receipts.GetValue(control)!).Values.Cast<object>().Single();
    var receipt = JsonSerializer.SerializeToElement(entry.GetType().GetField("Item2")!.GetValue(entry));
    Assert(receipt.GetProperty("status").GetString() == (scenario == "valid" ? "succeeded" : "unknown"),
        $"Unexpected {scenario} receipt: {receipt}");
    Assert(farmer.Items.Count == 1 && ReferenceEquals(farmer.Items[0], item)
        && receipt.GetProperty("after").GetProperty("picked_up")[0].GetProperty("quantity").GetInt32() == 1,
        "Confirming or refusing the prompt must leave exact pickup evidence and one item");
}

foreach (var scenario in new[] { "valid", "unrelated", "wrong-item", "wrong-quantity", "two-pages", "question", "event", "takeover" })
    CheckPrompt(scenario);
Console.WriteLine("Production chest prompt wait, exact binding, one continuation, and rejection cases passed");

void ArtifactPrompt(string scenario)
{
    control = Activator.CreateInstance(controlType)!;
    var watch = controlType.GetField("mineSurvival", instanceFields)!.GetValue(control)!;
    watch.GetType().GetMethod("Enable", instanceFields)!.Invoke(watch,
        new object?[] { "lab", "isolated", 1L, 30, 120, Environment.TickCount64, null });
    var advance = controlType.GetMethod("ContinueMineArtifact", instanceFields)
        ?? throw new InvalidOperationException("No local artifact prompt handler");
    bool Tick() => (bool)advance.Invoke(control, new object[] { shaft, farmer })!;
    activeMenu.SetValue(null, null);
    Game1.dialogueUp = false;
    farmer.Items.Clear();
    var artifact = new StardewValley.Object { ItemId = "98", Type = "Arch" };
    farmer.Items.Add(artifact);
    farmer.mostRecentlyGrabbedItem = artifact;
    farmer.CanMove = false;
    farmer.freezePause = 4000;
    Assert(Tick(), "Wait for a discovered artifact during the native hold-up animation");
    var prompt = (FixtureDialogue)FormatterServices.GetUninitializedObject(typeof(FixtureDialogue));
    prompt.dialogues = new() { "Artifact" };
    prompt.isQuestion = scenario == "question";
    prompt.safetyTimer = 200;
    activeMenu.SetValue(null, prompt);
    if (scenario != "unrelated")
        rewards.GetMethod("AfterPickupPrompt", flags)!.Invoke(null, new object[] { farmer, artifact, 1, shaft });
    Game1.dialogueUp = true;
    if (scenario == "takeover")
        controlType.GetProperty("Epoch")!.SetValue(control, 1);
    if (scenario == "event")
        Game1.eventUp = true;
    Tick();
    Assert(prompt.Clicks == 0, "Observed a premature click");
    prompt.safetyTimer = 0;
    Tick();
    Tick();
    Assert(prompt.Clicks == (scenario == "valid" ? 1 : 0), $"Unexpected artifact handling for {scenario}");
    activeMenu.SetValue(null, null);
    farmer.CanMove = true;
    Game1.dialogueUp = Game1.eventUp = false;
    Assert(!Tick(), "The discovery must release the original action");
}

foreach (var scenario in new[] { "valid", "unrelated", "event", "question", "takeover" })
    ArtifactPrompt(scenario);
Console.WriteLine("Bound artifact continuation and guard cases passed");

sealed class FixtureDialogue : DialogueBox
{
    public FixtureDialogue() : base("unused") { }
    public int Clicks { get; private set; }
    public override void receiveLeftClick(int x, int y, bool playSound = true) => Clicks++;
}
