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

var bridge = Assembly.LoadFrom(Path.GetFullPath(args.Single()));
var rewards = bridge.GetType("AgentControl.MineRewards", throwOnError: true)!;
var world = bridge.GetType("AgentControl.MineWorld", throwOnError: true)!;
const BindingFlags Static = BindingFlags.Static | BindingFlags.NonPublic;
const BindingFlags Instance = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public;
static void Require(bool expected, string reason)
{
    if (!expected)
        throw new InvalidOperationException(reason);
}
object? Call(string name, params object?[] arguments) => rewards.GetMethod(name, Static)!.Invoke(null, arguments);

var mine = (MineShaft)FormatterServices.GetUninitializedObject(typeof(MineShaft));
typeof(MineShaft).GetField("netMineLevel", Instance)!.SetValue(mine, new NetInt(100));
typeof(GameLocation).GetField("name")!.SetValue(mine, new NetString("UndergroundMine100"));
typeof(GameLocation).GetField("uniqueName")!.SetValue(mine, new NetString());
typeof(GameLocation).GetField(nameof(GameLocation.overlayObjects))!.SetValue(mine, new GameLocation().overlayObjects);
var farmer = (Farmer)FormatterServices.GetUninitializedObject(typeof(Farmer));
typeof(Farmer).GetField(nameof(Farmer.chestConsumedMineLevels))!.SetValue(farmer, new NetIntDictionary<bool, NetBool>());
typeof(Farmer).GetField(nameof(Farmer.netItems))!.SetValue(farmer, new NetRef<Inventory>(new Inventory()));
typeof(Farmer).GetField(nameof(Farmer.uniqueMultiplayerID))!.SetValue(farmer, new NetLong(12));
typeof(Farmer).GetField(nameof(Farmer.maxStamina))!.SetValue(farmer, new NetInt(270));
typeof(Farmer).GetField(nameof(Farmer.mailReceived))!.SetValue(farmer, new NetStringHashSet());
Game1.game1 = (Game1)FormatterServices.GetUninitializedObject(typeof(Game1));
Game1.game1.instanceGameLocation = mine;
GameRunner.instance = (GameRunner)FormatterServices.GetUninitializedObject(typeof(GameRunner));
GameRunner.instance.gameInstances = new List<Game1> { Game1.game1 };
Game1.netWorldState = new NetRoot<NetWorldState>(new NetWorldState());
typeof(Game1).GetField("_player", Static)!.SetValue(null, farmer);
var activeMenu = typeof(Game1).GetField("_activeClickableMenu", Static)!;
Game1.delayedActions = new List<DelayedAction>();

var fruit = new StardewValley.Object { ItemId = "434" };
var key = new SpecialItem();
key.which.Value = SpecialItem.skullKey;
Require(Equals(Call("SpecialKind", 100, fruit), "stardrop")
    && Equals(Call("SpecialKind", 120, key), "skull_key")
    && Call("SpecialKind", 120, new StardewValley.Object { ItemId = "4" }) is null
    && Call("SpecialKind", 90, fruit) is null, "Special classification must be native and floor-scoped.");
JsonElement Snapshot() => JsonSerializer.SerializeToElement(Call("SpecialSnapshot", mine, farmer));
Require(!Snapshot().GetProperty("received").GetBoolean()
    && Snapshot().GetProperty("base_max_stamina").GetInt32() == 270, "Fruit before evidence is missing.");

var chest = new Chest { TileLocation = new Vector2(9, 13) };
chest.Items.Add(fruit);
mine.overlayObjects[chest.TileLocation] = chest;
var beforeDump = new object?[] { chest, null };
Call("BeforeDump", beforeDump);
Require(beforeDump[1] is not null, "The original native fruit chest must be identified.");
farmer.itemToEat = fruit;
farmer.mailReceived.Add("CF_Mines");
farmer.chestConsumedMineLevels[100] = true;
chest.Items.Clear();
Call("AfterDump", beforeDump);

DelayedAction.showDialogueAfterDelay("unrelated fixture prompt", 6000);
var beforeEating = new object?[] { farmer, null };
Call("BeforeStardropEating", beforeEating);
Require(beforeEating[1] is not null, "Only the actual item handed off by the native chest can bind.");
DelayedAction.showDialogueAfterDelay("fruit fixture prompt", 6000);
farmer.maxStamina.Value += 34;
Call("AfterStardropEating", beforeEating[1]);
Require(Snapshot().GetProperty("received").GetBoolean()
    && Snapshot().GetProperty("base_max_stamina").GetInt32() == 304, "Fruit effect is permanent base stamina, not inventory.");

var unrelated = new object?[] { Game1.delayedActions[0], null };
Call("BeforeStardropDialogue", unrelated);
Require(unrelated[1] is null, "Unrelated existing dialogue was accepted.");
var source = new object?[] { Game1.delayedActions[1], null };
Call("BeforeStardropDialogue", source);
Require(source[1] is not null, "The exact native delayed action must be recognized.");
var prompt = (DialogueBox)FormatterServices.GetUninitializedObject(typeof(DialogueBox));
activeMenu.SetValue(null, prompt);
Call("AfterStardropDialogue", source[1]);
var visit = world.GetMethod("Visit", Static)!.Invoke(null, new object[] { mine });
Require(ReferenceEquals(Call("RewardDialogue", fruit, farmer, visit, 1), prompt)
    && Call("RewardDialogue", fruit, farmer, "other-visit", 1) is null
    && Call("RewardDialogue", new StardewValley.Object { ItemId = "434" }, farmer, visit, 1) is null,
    "Only the original item, farmer, visit and prompt can be used.");
Call("BeforeStardropDialogue", source);
Require(source[1] is null, "A preexisting menu cannot be adopted by the reward.");

mine.mineLevel = 120;
Require(!Snapshot().GetProperty("received").GetBoolean(), "No chest is not a key.");
farmer.mailReceived.Add("HasSkullKey");
Require(Snapshot().GetProperty("received").GetBoolean()
    && !Snapshot().GetProperty("chest_consumed").GetBoolean(), "An existing native key is distinct from a newly consumed chest.");
mine.mineLevel = 90;
Require(Call("SpecialSnapshot", mine, farmer) is null, "Ordinary chests must retain their existing inventory contract.");
Console.WriteLine("Floor 100 and 120 native reward classification, delayed prompt attribution and visit fences passed.");
