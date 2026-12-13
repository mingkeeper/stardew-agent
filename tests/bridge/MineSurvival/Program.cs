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
Call("Enable", "owner", "session", 42L, 30, 40, 0L);
Check(Equals(Call("Owns", "owner", "session", 42L), true), "Original control identity must match");
Check(Equals(Call("Owns", "other", "session", 42L), false), "Owner fencing failed");
Check(Equals(Call("Owns", "owner", "new-session", 42L), false), "Session fencing failed");
Check(Equals(Call("Owns", "owner", "session", 43L), false), "Farmer fencing failed");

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
Check(Select(100, false, now: 200) == "Dodge", "Crossing only the entry boundary must not resume mining");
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
    Check(Equals(Read("Reason"), reason), "Revocation reason is missing");
    Check(RecoveredEpoch() is null, "Revocation must clear the last recovery epoch");
    Call("Enable", "owner", "session", 42L, 30, 5, 50_000L);
    Check(Read("Interrupted") is null, "An explicit new lease must not inherit old interruption evidence");
    Check(RecoveredEpoch() is null, "Re-enabling must not look like recovery from an intervention");
}

Call("Interrupt", "old-save-operation");
Call("Reset");
Check(Equals(Read("Active"), false) && Read("Interrupted") is null, "Loading a save must clear the old lease and its evidence");

Console.WriteLine("Mine-survival lease, idle-threat, intervention and revocation checks passed.");
