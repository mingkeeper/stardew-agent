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
Field(typeof(Farmer), "netStamina", farmer, new NetFloat(0));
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
farmer.health = 49;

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
bool Tick(long elapsedMs, int epoch = 7, bool canStart = true)
    => (bool)Call("Tick", shaft, farmer, TimeSpan.FromMilliseconds(elapsedMs), epoch, 50, 30, canStart, null)!;
JsonElement Snapshot() => JsonSerializer.SerializeToElement(Call("Snapshot", (object?)null));
JsonElement Last() => Snapshot().GetProperty("consumption").EnumerateArray().Last();

// Replace only the animation-start body in the offline fixture. The native held-item
// method still selects and debits the real inventory stack. Observe completion separately.
var fixture = new Harmony("stardewagent.AgentControl.MineFood.Test");
fixture.Patch(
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
    && receipt.GetProperty("trigger").GetString() == "health"
    && receipt.GetProperty("health_before").GetInt32() == 49 && receipt.GetProperty("health_after").GetInt32() == 44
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

// Match the intended loadout. An extra edible stack challenges the explicit authorization.
farmer.Items.Clear();
var unlisted = new UnholdProbe { ItemId = "194", Edibility = 34, Stack = 4 };
farmer.Items.Add(unlisted);
var cheese = Stock("424", 50, 10);
farmer.Items.Add(cheese);
Fixture.MaskDebit = false;
Check(Configure(JArray.Parse("[{\"item_id\":\"(O)424\",\"reserve\":0}]"), "cheese-fixture"),
    "The single cheese entry with a zero reserve must be authorized");
fixture.Patch(AccessTools.DeclaredMethod(typeof(Farmer), nameof(Farmer.showNotCarrying)),
    prefix: new HarmonyMethod(typeof(Fixture), nameof(Fixture.SkipVisuals)));

var policyType = type.Assembly.GetType("AgentControl.MineSurvival", true)!;
var policy = Activator.CreateInstance(policyType, nonPublic: true)!;
int? staminaThreshold = null;
void ConfigurePolicy(int? threshold)
{
    staminaThreshold = threshold;
    policyType.GetMethod("Enable", members)!.Invoke(policy, new object?[] { "owner", "cheese-fixture", 1L, 30, 120, 100L, threshold });
}
ConfigurePolicy(null);
void Stamina(float value) => ((NetFloat)typeof(Farmer).GetField("netStamina", members)!.GetValue(farmer)!).Value = value;
bool DecideAndTick(long elapsedMs, bool safe = true)
{
    bool wants = (bool)policyType.GetMethod("ObserveFoodNeed", members)!
        .Invoke(policy, new object[] { farmer.health, farmer.maxHealth, farmer.Stamina })!;
    int target = (int)policyType.GetProperty("FoodTarget", members)!.GetValue(policy)!;
    return (bool)Call("Tick", shaft, farmer, TimeSpan.FromMilliseconds(elapsedMs), 7, target, 30, safe && wants, staminaThreshold)!;
}

int originalAttempts = Fixture.Attempts;
foreach (int health in new[] { 55, 52, 50 })
{
    farmer.health = health;
    Check(farmer.Stamina == 0 && !DecideAndTick(101) && cheese.Stack == 10 && Fixture.Attempts == originalAttempts,
        $"The safe frame at {health}/100 with empty stamina must not start food.");
}
farmer.health = 30;
Check(!DecideAndTick(102), "The hard retreat boundary overrides food need");
farmer.health = 49;
Check(!DecideAndTick(103, safe: false), "A dangerous frame still cannot start food below half");

unlisted.OnUnhold = who => who.health = 50;
Check(!DecideAndTick(104) && farmer.health == 50 && cheese.Stack == 10 && Fixture.Attempts == originalAttempts,
    "Recheck health after changing slots, immediately before the native call");
farmer.health = 49;
unlisted.OnUnhold = who => who.health = 30;
Check(!DecideAndTick(105) && farmer.health == 30 && cheese.Stack == 10 && Fixture.Attempts == originalAttempts,
    "Do not start food if the native slot change reaches the hard retreat floor");
farmer.health = 49;
unlisted.OnUnhold = _ => cheese.Stack = 0;
Check(!DecideAndTick(106) && Fixture.Attempts == originalAttempts,
    "Recheck the authorized slot and remaining stock immediately before the native call");
unlisted.OnUnhold = null;
cheese.Stack = 10;

ConfigurePolicy(24);
farmer.health = 100;
Stamina(24.5f);
Check(!DecideAndTick(107), "Fractional stamina just above threshold cannot trigger");
Stamina(24);
Check(!DecideAndTick(108, safe: false), "Stamina need cannot override an unsafe frame");
farmer.health = 30;
Check(!DecideAndTick(109), "Stamina need cannot override the hard retreat floor");
farmer.health = 100;
unlisted.OnUnhold = _ => Stamina(25);
Check(!DecideAndTick(110) && cheese.Stack == 10 && Fixture.Attempts == originalAttempts,
    "Recheck stamina after native slot selection");
unlisted.OnUnhold = null;

for (int portion = 1; portion <= 10; portion++)
{
    bool staminaTriggered = portion % 2 != 0;
    farmer.health = portion == 1 ? 100 : 49;
    Stamina(staminaTriggered ? 24 : 25);
    Check(DecideAndTick(16) && DecideAndTick(16) && Fixture.Attempts == originalAttempts + portion,
        "A low safe frame starts only one native serving before completion");
    var frame = Snapshot().GetProperty("pending");
    Check(frame.GetProperty("slot_before").GetInt32() == 11 - portion
        && frame.GetProperty("slot_after").GetInt32() == 10 - portion
        && frame.GetProperty("trigger").GetString() == (staminaTriggered ? "stamina" : "health")
        && frame.GetProperty("stamina_before").GetSingle() == (staminaTriggered ? 24 : 25)
        && frame.GetProperty("stamina_after").ValueKind == JsonValueKind.Null, "Exactly one cheese was debited");
    object?[] native = { farmer, null };
    type.GetMethod("BeforeDoneEating", statics)!.Invoke(null, native);
    Check(native[1] is not null, "The completion must bind to this exact cheese");
    farmer.health = Math.Min(farmer.maxHealth, farmer.health + cheese.healthRecoveredOnConsumption());
    Stamina(50);
    type.GetMethod("AfterDoneEating", statics)!.Invoke(null, native);
    farmer.health = portion == 2 ? 49 : 50; // Damage may land after native healing but before the next observation.
    farmer.isEating = false;
    farmer.CanMove = true;
    Check(DecideAndTick(16), "The verified serving owns the settlement frame");
    var settled = Last();
    Check(settled.GetProperty("stamina_after").GetSingle() == 50
        && settled.GetProperty("native_stamina_after").GetSingle() == 50
        && settled.GetProperty("native_stamina_before").GetSingle() == (staminaTriggered ? 24 : 25),
        "Retain observed stamina and native before/after stamina alongside the debit");
    if (farmer.health == 50)
        Check(!DecideAndTick(16), "At half, stop instead of pursuing more recovery or stamina");
}
farmer.health = 49;
Check(!DecideAndTick(201) && Fixture.Attempts == originalAttempts + 10
    && !farmer.Items.Contains(cheese) && unlisted.Stack == 4,
    "The tenth cheese exhausts this authorization; the unlisted edible item cannot substitute");
Check(policyType.GetMethod("Select", members)!.Invoke(policy, new object[] { 49, false, true, true, 201L })!.ToString() == "Watch"
    && policyType.GetMethod("Select", members)!.Invoke(policy, new object[] { 30, true, false, true, 202L })!.ToString() == "Retreat",
    "No food must leave safe control and the hard retreat rule available");
var servings = Snapshot().GetProperty("consumption").EnumerateArray().ToArray();
Check(servings.Length == 10 && servings.All(serving => serving.GetProperty("item_id").GetString() == "(O)424"
    && serving.GetProperty("quality").GetInt32() == 0 && serving.GetProperty("quantity").GetInt32() == 1),
    "Retain ten independent ordinary-cheese debits");
Check(Configure(JArray.Parse("[{\"item_id\":\"(O)424\",\"reserve\":0}]"), "stamina-unverified"), "Authorize a separate fixture session");
var replacement = Stock("424", 50, 2);
farmer.Items[1] = replacement;
farmer.health = 49;
Stamina(24);
Check(DecideAndTick(215) && DecideAndTick(216) && replacement.Stack == 1, "Both triggers share one pending debit");
object?[] missingStamina = { farmer, null };
type.GetMethod("BeforeDoneEating", statics)!.Invoke(null, missingStamina);
Check(missingStamina[1] is not null, "Bind even a completion with incomplete effect evidence");
farmer.health = 100;
type.GetMethod("AfterDoneEating", statics)!.Invoke(null, missingStamina);
farmer.isEating = false;
farmer.CanMove = true;
Check(!DecideAndTick(217) && !DecideAndTick(218) && replacement.Stack == 1,
    "Healing without native stamina gain cannot confirm a stamina serving or retry");
var unknownStamina = Last();
Check(unknownStamina.GetProperty("status").GetString() == "unknown"
    && unknownStamina.GetProperty("reason").GetString() == "food_effect_unverified"
    && unknownStamina.GetProperty("debit_verified").GetBoolean(),
    "An unverified stamina effect retains the observed debit");

// Floor 84 replay, reduced to the native serving: 6.5 stamina and one cheese
// debited before a frozen interval longer than the original wall-clock timeout.
var cheeseOnly = JArray.Parse("[{\"item_id\":\"(O)424\",\"reserve\":0}]");
Check(Configure(cheeseOnly, "after-focus"), "A distinct fixture session may start a serving");
replacement.Stack = 10;
farmer.health = 100;
Stamina(6.5f);
int pauseAttempts = Fixture.Attempts;
Check(DecideAndTick(16) && replacement.Stack == 9, "Start one stamina serving before the pause");
string servingId = Snapshot().GetProperty("pending").GetProperty("id").GetString()!;
// No food tick runs during the frozen world. On the first active frame the
// animation is still running, before doneEating can publish its native effect.
Check(DecideAndTick(16) && Snapshot().GetProperty("pending").GetProperty("id").GetString() == servingId,
    "A frozen interval must not expire a pending native serving on the first active frame");
object?[] resumed = { farmer, null };
type.GetMethod("BeforeDoneEating", statics)!.Invoke(null, resumed);
Check(resumed[1] is not null, "Native completion still binds to the original serving after the pause");
Stamina(131.5f);
type.GetMethod("AfterDoneEating", statics)!.Invoke(null, resumed);
farmer.isEating = false;
farmer.CanMove = true;
Check(DecideAndTick(16) && !DecideAndTick(16) && Fixture.Attempts == pauseAttempts + 1
    && replacement.Stack == 9 && Last().GetProperty("id").GetString() == servingId
    && Last().GetProperty("status").GetString() == "succeeded"
    && Last().GetProperty("native_stamina_before").GetSingle() == 6.5f
    && Last().GetProperty("native_stamina_after").GetSingle() == 131.5f,
    "Only the original native effect may settle the pre-pause debit");

Check(Configure(cheeseOnly, "completion-at-deadline"), "Authorize a separate completion-order fixture");
Stamina(6.5f);
Check(DecideAndTick(16) && replacement.Stack == 8, "Start the deadline serving");
Check(DecideAndTick(9999), "Keep waiting below the active deadline");
object?[] onDeadline = { farmer, null };
type.GetMethod("BeforeDoneEating", statics)!.Invoke(null, onDeadline);
Check(onDeadline[1] is not null, "The completion at the deadline must bind to the pending serving");
Stamina(131.5f);
type.GetMethod("AfterDoneEating", statics)!.Invoke(null, onDeadline);
farmer.isEating = false;
farmer.CanMove = true;
Check(DecideAndTick(1) && Last().GetProperty("status").GetString() == "succeeded",
    "Settle a same-serving native completion received before the deadline tick");

Check(Configure(cheeseOnly, "active-timeout"), "Authorize a fresh serving for the timeout case");
Stamina(6.5f);
Check(DecideAndTick(16) && replacement.Stack == 7, "Start the next fixture serving");
servingId = Snapshot().GetProperty("pending").GetProperty("id").GetString()!;
for (int frame = 0; frame < 624; frame++)
    Check(DecideAndTick(16), "A still-running native animation owns its frame below the active timeout");
Check(DecideAndTick(15) && !DecideAndTick(1)
    && Last().GetProperty("reason").GetString() == "food_effect_unverified"
    && Last().GetProperty("debit_verified").GetBoolean(), "Ten seconds of active time must still expire one serving");
Stamina(131.5f);
farmer.isEating = false;
farmer.CanMove = true;
Check(!DecideAndTick(16) && Last().GetProperty("id").GetString() == servingId
    && Last().GetProperty("status").GetString() == "unknown"
    && Last().GetProperty("native_stamina_after").ValueKind == JsonValueKind.Null
    && replacement.Stack == 7 && Fixture.Attempts == pauseAttempts + 3,
    "A later stamina increase must not relabel the expired native serving or trigger a repeat debit");

Console.WriteLine("Mine food permission, reserve, selection, native debit, damage, expiry, takeover, ambiguity and refusal passed");
Console.WriteLine("Strict half-health food threshold, per-serving reassessment and ten-cheese limit passed");
Console.WriteLine("Stamina threshold, shared debits, native stamina evidence and unknown-effect fence passed");
Console.WriteLine("Floor 84 focus-loss replay preserves pending debit and native completion, with active deadline intact");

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

    public static bool SkipVisuals() => false;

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

sealed class UnholdProbe : SObject
{
    internal Action<Farmer>? OnUnhold { get; set; }
    public override void actionWhenStopBeingHeld(Farmer who) => OnUnhold?.Invoke(who);
}
