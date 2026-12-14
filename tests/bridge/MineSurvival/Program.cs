using System.Reflection;

// Load the built protection state machine without starting the game or loading a save.
var bridge = Assembly.LoadFrom(Path.GetFullPath(args.Single()));
var type = bridge.GetType("AgentControl.MineSurvival", throwOnError: true)!;
const BindingFlags Members = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public;
var guard = Activator.CreateInstance(type, nonPublic: true)!;

object? Call(string name, params object?[] values) => type.GetMethod(name, Members)!.Invoke(guard, values);
object? Read(string name) => type.GetProperty(name, Members)!.GetValue(guard);
object? RecoveredEpoch()
{
    var snapshot = Call("Snapshot", 1L, null)!;
    return snapshot.GetType().GetProperty("recovered_epoch")!.GetValue(snapshot);
}
string Select(int health, bool nearby, bool clear = false, bool weapon = true, long now = 0)
    => Call("Select", health, nearby, clear, weapon, now)!.ToString()!;
void Check(bool valid, string reason)
{
    if (!valid)
        throw new InvalidOperationException(reason);
}

Check(Select(100, true) == "Watch", "High threat alone cannot activate protection");
Call("Enable", "owner", "session", 42L, 30, 40, 0L, null);
Check(Equals(Call("Owns", "owner", "session", 42L), true), "Original control identity must match");
Check(Equals(Call("Owns", "other", "session", 42L), false), "Owner fencing failed");
Check(Equals(Call("Owns", "owner", "new-session", 42L), false), "Session fencing failed");
Check(Equals(Call("Owns", "owner", "session", 43L), false), "Farmer fencing failed");

bool Track(long now, bool progressed = false) => Call("TrackEngagement", now, progressed) is true;
Check(!Track(0) && !Track(2499) && Track(2500),
    "A stalled engagement should offer a reposition without relying on the host.");
Call("MarkRepositioned");
Check(!Track(2501), "A committed reposition may not repeat without progress.");
Check(!Track(6000, progressed: true) && !Track(8499) && Track(8500),
    "Verified progress postpones repositioning.");
Check(!Track(14000) && Select(100, true, now: 14000) == "Retreat",
    "A stalled encounter still withdraws from an active threat.");
Call("Interrupt", null as string);
Check(Select(77, false, now: 13999) == "Hold" && Select(30, false, now: 13999) == "Retreat",
    "The buffer alone is not a stalled threat, and cannot veto a low-health retreat.");
Check(Select(77, false, clear: true, now: 14000) == "Hold" && Select(77, false, clear: true, now: 14450) == "Watch",
    "An expired chase after clearing the immediate threats must allow a fresh plan, not a forced exit.");
Check(Select(30, false, clear: true, now: 14500) == "Retreat", "The hard health floor always wins.");
Call("Calm", 1);
Call("Enable", "owner", "session", 42L, 30, 40, 0L, null);
Call("ResetEngagement");
Check(!Track(0) && !Track(6000, true) && !Track(12000, true) && !Track(18000, true)
    && !Track(22000, true) && Select(100, true, now: 22000) == "Retreat",
    "Even confirmed progress must not create an unbounded pursuit.");
Call("ResetEngagement");
long Advance(int milliseconds, bool frozen = false)
    => (long)Call("AdvanceCombatTime", TimeSpan.FromMilliseconds(milliseconds), frozen)!;
Check(!Track(Advance(100)) && !Track(Advance(19000, frozen: true)),
    "A frozen world must spend none of its combat clock.");
Check(Call("Expired", 41000L) is true, "Freezing the world must not pause the wall-clock lease.");
Check(Select(30, true, now: 19000) == "Retreat", "The original hard health floor still requests retreat.");
Check(Track(Advance(2500)) && !Track(Advance(5500)) && Select(100, true, now: 27100) == "Retreat",
    "Active updates still advance the no-progress retreat deadline.");
Call("ResetEngagement");
Track(Advance(1));
Track(Advance(2400));
Call("Set", "rechecking", "waiting_for_clearance");
Advance(6200);
Call("Set", "defending", null);
Track(Advance(200));
Check(Select(83, true, now: 8801) == "Fight",
    "Time spent holding after knockback cannot consume the next contact's active stall window.");
Call("Set", "rechecking", "waiting_for_clearance");
Track(Advance(13200));
Check(Select(83, true, now: 22001) == "Retreat",
    "Holding must never extend the total pursuit limit.");
Call("Set", "watching", null);
Call("ResetEngagement");
bool Food(int health, int max = 100) => Call("ObserveFoodNeed", health, max, 0f) is true;
Check(!Food(50), "Exactly half health must not cause a serving.");
Check(!Food(55) && !Food(52), "The previously observed above-half values must not cause food consumption.");
Check(Food(49) && Equals(Read("FoodTrigger"), 49) && Equals(Read("FoodTarget"), 50),
    "An even maximum needs a strict below-half trigger and the first integer at half as its target.");
Check(!Food(50) && !Food(51), "A serving must stop as soon as health reaches half.");
Check(Food(50, 101) && !Food(51, 101) && Equals(Read("FoodTrigger"), 50) && Equals(Read("FoodTarget"), 51)
    && Food(49, 99) && !Food(50, 99), "Odd maximums must distinguish the two integers on either side of half.");
Check(!Food(30), "Food cannot replace the explicit hard retreat floor.");

// Same initial layout as the reported floor-81 incident. Intermediate frames are
// synthetic; the protection must react before the next host request, not at zero HP.
Check(Select(100, false, clear: true) == "Watch", "A distant monster must not seize movement");
Check(Select(100, true) == "Fight", "A closing monster must trigger on the first threatening frame");
Check(Select(100, true, weapon: false) == "Dodge", "An unarmed farmer should evade");
Check(Select(30, true) == "Retreat" && Select(18, false, clear: true) == "Retreat",
    "Low health must prefer leaving even after contact is lost");
Check(Select(0, true) == "Watch", "No new action is allowed once incapacitated");

Check(Equals(Call("Interrupt", "existing-operation"), true), "Initial danger must fence existing work");
Check(Equals(Call("Interrupt", "other-operation"), false), "Repeated danger must not replay interruption");
Check(Equals(Read("Interrupted"), "existing-operation"), "Original operation evidence must survive");
Check(RecoveredEpoch() is null, "Intervention must not claim recovery");
Check(Select(100, false, now: 200) == "Hold", "The outer band must neither resume mining nor initiate evasive motion.");
Check(Select(100, false, clear: true, now: 300) == "Hold", "The first clear frame must not resume mining");
Check(Select(100, true, now: 700) == "Fight", "An approaching monster must reset the clearance wait");
Check(Select(100, false, clear: true, now: 750) == "Hold"
    && Select(100, false, clear: true, now: 1199) == "Hold"
    && Select(100, false, clear: true, now: 1200) == "Watch", "Only a continuous clear period permits recovery");
Check(Equals(Call("Calm", 2), true) && Equals(Call("Calm", 3), false), "Only the first safe frame releases control");
Check(Equals(RecoveredEpoch(), 2), "Only native recovery attests the new control epoch");
Check(Equals(Read("Interrupted"), "existing-operation"), "Re-reading must preserve original interruption evidence");
Check(Equals(Call("Expired", 39_999L), false) && Equals(Call("Expired", 40_000L), true),
    "Model silence must not refresh the lease");
Call("Renew", 20, 25_000L);
Check(Equals(Call("Expired", 44_999L), false) && Equals(Call("Expired", 45_000L), true),
    "An authorized renewal must have a finite deadline");

foreach (string reason in new[] { "player_takeover", "left_mine", "mine_survival_disabled", "mine_survival_lease_expired" })
{
    Call("Disable", reason);
    Check(Equals(Read("Active"), false) && Equals(Read("Intervening"), false), "Revocation must release ownership");
    Check(Select(18, true) == "Watch", "A revoked lease cannot attack or retreat");
    Check(!Food(49), "A revoked lease cannot eat even below half health");
    Check(Equals(Read("Reason"), reason), "Revocation reason is missing");
    Check(RecoveredEpoch() is null, "Revocation must clear the last recovery epoch");
    Call("Enable", "owner", "session", 42L, 30, 5, 50_000L, null);
    Check(Read("Interrupted") is null, "An explicit new lease must not inherit old interruption evidence");
    Check(RecoveredEpoch() is null, "Re-enabling must not look like recovery from an intervention");
}

Call("Interrupt", "old-save-operation");
Call("Reset");
Check(Equals(Read("Active"), false) && Read("Interrupted") is null, "Loading a save must clear the old lease and its evidence");

Console.WriteLine("Mine-survival lease, idle-threat, intervention and revocation checks passed.");
