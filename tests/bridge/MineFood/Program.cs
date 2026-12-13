using System.Reflection;
using System.Runtime.Loader;
using System.Runtime.Serialization;
using System.Text.Json;
using HarmonyLib;
using Netcode;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.BellsAndWhistles;
using StardewValley.GameData.Objects;
using StardewValley.Inventories;
using StardewValley.ItemTypeDefinitions;
using StardewValley.Locations;
using StardewValley.Mods;
using StardewValley.Network;
using StardewValley.Quests;
using SObject = StardewValley.Object;

if (args.Length != 2)
    throw new ArgumentException("Expected the isolated assembly directory and AgentControl.dll");
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string path = Path.GetFullPath(Path.Combine(args[0], name.Name + ".dll"));
    if (!File.Exists(path))
        path = Path.GetFullPath(Path.Combine(args[0], "smapi-internal", name.Name + ".dll"));
    return File.Exists(path) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(path) : null;
};
var type = Assembly.LoadFrom(Path.GetFullPath(args[1])).GetType("AgentControl.MineFood", true)!;
const BindingFlags members = BindingFlags.Instance | BindingFlags.NonPublic;
const BindingFlags statics = BindingFlags.Static | BindingFlags.NonPublic;
var food = Activator.CreateInstance(type, nonPublic: true)!;
var configure = type.GetMethod("TryConfigure", members)!;
bool Configure(JToken? rules, string session = "fixture")
    => (bool)configure.Invoke(food, new object?[] { rules, session, 1L })!;

Check(Configure(null), "A missing food list must be accepted as disabled");
Check(!Configure(JArray.Parse("[{\"item_id\":\"(O)403\",\"reserve\":-1}]")), "A negative reserve must be rejected");
Check(!Configure(JArray.Parse("[{\"item_id\":\"(O)403\",\"reserve\":0},{\"item_id\":\"(O)403\",\"reserve\":0}]")),
    "Duplicate item IDs must be rejected");

// Isolated native Item, Farmer and MineShaft objects, with no world load or game loop.
Game1.netWorldState = new NetRoot<NetWorldState>(new NetWorldState());
Game1.objectData = new Dictionary<string, ObjectData>();
ItemRegistry.AddTypeDefinition(new ObjectDataDefinition());
SObject Stock(string id, int edible, int count, int quality = 0)
{
    Game1.objectData[id] = new ObjectData { Name = id, DisplayName = id, Description = id, Edibility = edible };
    return new SObject { ItemId = id, Edibility = edible, Stack = count, Quality = quality };
}
var farmer = (Farmer)FormatterServices.GetUninitializedObject(typeof(Farmer));
void Field(Type owner, string field, object instance, object value)
    => owner.GetField(field, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic)!.SetValue(instance, value);
Field(typeof(Farmer), nameof(Farmer.netItems), farmer, new NetRef<Inventory>(new Inventory()));
Field(typeof(Farmer), nameof(Farmer.questLog), farmer, new NetObjectList<Quest>());
Field(typeof(Farmer), nameof(Farmer.maxItems), farmer, new NetInt(12));
Field(typeof(Farmer), nameof(Farmer.uniqueMultiplayerID), farmer, new NetLong(1));
Field(typeof(Farmer), nameof(Farmer.netItemStowed), farmer, new NetBool());
Field(typeof(Farmer), "currentToolIndex", farmer, new NetInt(0));
Field(typeof(Farmer), "temporaryItem", farmer, new NetRef<Item>());
Field(typeof(Farmer), "usingTool", farmer, new NetBool());
Field(typeof(Character), nameof(Character.name), farmer, new NetString("Fixture"));
Field(typeof(Character), "currentLocationRef", farmer, new NetLocationRef());
Field(typeof(Character), "<modData>k__BackingField", farmer, new ModDataDictionary());
var shaft = (MineShaft)FormatterServices.GetUninitializedObject(typeof(MineShaft));
Field(typeof(MineShaft), "netMineLevel", shaft, new NetInt(80));
Field(typeof(GameLocation), "name", shaft, new NetString("UndergroundMine80"));
Field(typeof(GameLocation), "uniqueName", shaft, new NetString());
Field(typeof(GameLocation), "isStructure", shaft, new NetBool());
Game1.game1 = (Game1)FormatterServices.GetUninitializedObject(typeof(Game1));
Game1.game1.instanceGameLocation = shaft;
GameRunner.instance = (GameRunner)FormatterServices.GetUninitializedObject(typeof(GameRunner));
GameRunner.instance.gameInstances = new List<Game1> { Game1.game1 };
typeof(Game1).GetField("screenFade", statics)!.SetValue(null, new ScreenFade(() => false, () => { }));
typeof(Game1).GetField("_player", statics)!.SetValue(null, farmer);
farmer.currentLocation = shaft;
farmer.CanMove = true;
farmer.maxHealth = 100;
farmer.health = 53;

var lower = Stock("403", 30, 2);
var upper = Stock("403", 30, 1, 2);
var large = Stock("424", 70, 3);
var unknown = Stock("194", 34, 4);
var quest = Stock("186", 33, 4);
quest.questItem.Value = true;
var stardrop = Stock("434", 50, 1);
var poisonous = Stock("17", -10, 2);
farmer.Items.AddRange(new Item[] { lower, upper, large, unknown, quest, stardrop, poisonous });
var rules = JArray.Parse("[{\"item_id\":\"(O)403\",\"reserve\":2},{\"item_id\":\"(O)424\",\"reserve\":2},"
    + "{\"item_id\":\"(O)186\",\"reserve\":0},{\"item_id\":\"(O)434\",\"reserve\":0},{\"item_id\":\"(O)17\",\"reserve\":0}]");
Check(Configure(rules), "Explicit provisions must be accepted");
var select = type.GetMethod("Select", members)!;
int? Slot(int need)
{
    var choice = select.Invoke(food, new object[] { farmer, need });
    return (int?)choice?.GetType().GetProperty("Slot")!.GetValue(choice);
}
Check(Slot(25) == 0, "Choose the smallest sufficient serving at the lower quality");
Check(Slot(80) == 2, "Choose the largest serving when no single portion is sufficient");
lower.Stack = 1;
Check(Slot(25) == 2, "Reserve must protect stock across quality levels");
large.Stack = 2;
Check(Slot(1) is null, "Unapproved, reserved, quest, permanent and non-healing items must not be chosen");
lower.Stack = 2;
large.Stack = 3;
var storage = type.Assembly.GetType("AgentControl.Storage", true)!;
var setKeep = storage.GetMethod("SetKeep", statics)!;
setKeep.Invoke(null, new object[] { farmer, new[] { "(O)403" } });
Check(Slot(25) == 2, "Backpack keep items are protected even when otherwise authorized");
setKeep.Invoke(null, new object[] { farmer, Array.Empty<string>() });
var delivery = new ItemDeliveryQuest { ItemId = { Value = "(O)403" } };
farmer.questLog.Add(delivery);
Check(Slot(25) == 2, "An active delivery protects an otherwise eligible food");
delivery.completed.Value = true;
Check(Slot(25) == 0, "A completed delivery no longer reserves supplies");

object? Call(string name, params object?[] parameters) => type.GetMethod(name, members)!.Invoke(food, parameters);
bool Tick(long now, int epoch = 7, bool canStart = true)
    => (bool)Call("Tick", shaft, farmer, now, epoch, 85, canStart)!;
JsonElement Snapshot() => JsonSerializer.SerializeToElement(Call("Snapshot"));
JsonElement Last() => Snapshot().GetProperty("consumption").EnumerateArray().Last();

// Replace only the animation-start body in the offline fixture. The native held-item
// method still selects and debits the real inventory stack. Observe completion separately.
new Harmony("stardewagent.AgentControl.MineFood.Test").Patch(
    AccessTools.DeclaredMethod(typeof(Farmer), nameof(Farmer.eatObject)),
    prefix: new HarmonyMethod(typeof(Fixture), nameof(Fixture.Eat)));
Check(!Tick(0, canStart: false) && lower.Stack == 2 && Fixture.Attempts == 0, "An unsafe frame must not eat");
Check(Tick(1) && Tick(2, canStart: false) && Tick(3) && Fixture.Attempts == 1 && lower.Stack == 1,
    "A pending serving must own the frame and native debit must occur only once");
var pending = Snapshot().GetProperty("pending");
Check(pending.GetProperty("debit_verified").GetBoolean() && pending.GetProperty("quantity").GetInt32() == 1
    && pending.GetProperty("inventory_before").GetInt32() == 2 && pending.GetProperty("inventory_after").GetInt32() == 1,
    "Record the same-quality net debit separately from health and reserves");

// Synthetic damage before and after the native completion callback.
farmer.health = 18;
object?[] completion = { farmer, null };
type.GetMethod("BeforeDoneEating", statics)!.Invoke(null, completion);
Check(completion[1] is not null, "Completion must bind to the exact serving");
farmer.health = 52;
type.GetMethod("AfterDoneEating", statics)!.Invoke(null, completion);
farmer.health = 44;
farmer.isEating = false;
farmer.CanMove = true;
Check(Tick(4), "Own the settlement frame for a verified serving");
var receipt = Last();
Check(receipt.GetProperty("status").GetString() == "succeeded" && receipt.GetProperty("quantity").GetInt32() == 1
    && receipt.GetProperty("health_before").GetInt32() == 53 && receipt.GetProperty("health_after").GetInt32() == 44
    && receipt.GetProperty("native_health_before").GetInt32() == 18 && receipt.GetProperty("native_health_after").GetInt32() == 52,
    "Concurrent damage must not erase native serving and debit evidence");

Check(Tick(5) && large.Stack == 2 && Fixture.Attempts == 2, "Re-evaluate after damage without breaking a reserve");
Call("Cancel", farmer, "mine_survival_lease_expired");
receipt = Last();
Check(receipt.GetProperty("status").GetString() == "unknown" && receipt.GetProperty("debit_verified").GetBoolean()
    && receipt.GetProperty("reason").GetString() == "mine_survival_lease_expired", "Expiry must preserve the proven debit");
farmer.isEating = false;
farmer.CanMove = true;
Check(!Configure(rules) && !Tick(6) && Fixture.Attempts == 2, "Expiry must fence ambiguous same-session retries");

Check(Configure(rules, "fresh-fixture"), "A fresh session can receive a new authorization");
large.Stack = 3;
Fixture.Reject = true;
Check(Tick(8) && !Tick(9) && Fixture.Attempts == 3 && large.Stack == 3,
    "Native refusal must own its invocation frame without debiting or retrying");
receipt = Last();
Check(receipt.GetProperty("status").GetString() == "failed" && receipt.GetProperty("quantity").ValueKind == JsonValueKind.Null,
    "Native refusal cannot report a consumed serving");
Check(Configure(rules, "takeover-fixture"), "An independent session can authorize supplies");
Fixture.Reject = false;
Check(Tick(10) && !Tick(11, epoch: 8) && !Tick(12, epoch: 8) && Fixture.Attempts == 4, "A takeover must fence the old serving");
receipt = Last();
Check(receipt.GetProperty("status").GetString() == "unknown" && receipt.GetProperty("reason").GetString() == "food_context_changed"
    && receipt.GetProperty("control_epoch").GetInt32() == 7, "A takeover receipt must retain the original control epoch");

farmer.isEating = false;
farmer.CanMove = true;
large.Stack = 3;
Check(Configure(rules, "ambiguous-fixture"), "An independent session can authorize supplies");
Fixture.MaskDebit = true;
Check(Tick(20) && Tick(21, canStart: false) && Fixture.Attempts == 5, "An ambiguous debit still owns its native animation");
Check(!Snapshot().GetProperty("pending").GetProperty("debit_verified").GetBoolean(), "A changed stack must leave debit unknown");
farmer.isEating = false;
farmer.CanMove = true;
Check(!Tick(22) && !Tick(23) && Fixture.Attempts == 5, "A missing callback and debit must fence further serving");
Check(Last().GetProperty("status").GetString() == "unknown" && Last().GetProperty("quantity").ValueKind == JsonValueKind.Null,
    "Lost completion cannot manufacture debit evidence");
Console.WriteLine("Mine food permission, reserve, selection, native debit, damage, expiry, takeover, ambiguity and refusal passed");

static void Check(bool valid, string reason)
{
    if (!valid)
        throw new InvalidOperationException(reason);
}

static class Fixture
{
    internal static int Attempts;
    internal static bool Reject;
    internal static bool MaskDebit;

    public static bool Eat(Farmer __instance, SObject __0)
    {
        Attempts++;
        if (!Reject)
        {
            if (MaskDebit)
                __0.Stack++;
            __instance.itemToEat = __0;
            __instance.isEating = true;
        }
        return false;
    }
}
