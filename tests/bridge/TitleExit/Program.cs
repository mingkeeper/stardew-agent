using System.Reflection;

// Test the Release bridge state machine without loading or starting Stardew Valley.
var bridge = Assembly.LoadFrom(Path.GetFullPath(args.Single()));
var exitType = bridge.GetType("AgentControl.TitleExit", throwOnError: true)!;
const BindingFlags Members = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public;
var requestType = exitType.GetNestedType("Request", Members)!;
var operation = Activator.CreateInstance(exitType, nonPublic: true)!;
const string Session = "old-session";
const string NewSession = "new-session";
var request = MakeRequest();
int invocations = 0;
int errors = 0;
Action? finishNative = null;
bool throwOnNative = false;
string? deny = null;

object MakeRequest(string session = Session, string id = "exit-once", string farmer = "Lab")
    => Activator.CreateInstance(requestType, "owner", id, session, 2, "test-save", farmer, "Farm")!;

object? Call(string name, params object?[] parameters)
    => exitType.GetMethod(name, Members)!.Invoke(operation, parameters);

void Expect(object input, string? session, string status, string reason, bool poll = false)
{
    var receipt = Call("Handle", input, session, poll, 0L, (Func<object, string?>)(_ => deny),
        (Action<Action>)(completed =>
        {
            invocations++;
            if (throwOnNative)
                throw new InvalidOperationException("native failure");
            finishNative = completed;
        }), (Action<Exception>)(_ => errors++))!;
    Assert(Equals(receipt.GetType().GetProperty("status")!.GetValue(receipt), status), $"Expected status {status}");
    Assert(Equals(receipt.GetType().GetProperty("reason")!.GetValue(receipt), reason), $"Expected reason {reason}");
    if (status == "succeeded")
    {
        var after = receipt.GetType().GetProperty("after")!.GetValue(receipt)!;
        Assert(Equals(after.GetType().GetProperty("title_reached")!.GetValue(after), true), "Missing title evidence");
        Assert(Equals(after.GetType().GetProperty("session_invalidated")!.GetValue(after), true), "Missing session evidence");
    }
}

bool BlocksWorld() => (bool)exitType.GetProperty("BlocksWorld", Members)!.GetValue(operation)!;

Expect(request, null, "failed", "save_not_loaded");
Expect(request, NewSession, "failed", "stale_session");
Expect(request, Session, "unknown", "operation_missing", poll: true);
deny = "control_busy";
Expect(request, Session, "failed", "control_busy");
Assert(invocations == 0 && !BlocksWorld(), "Rejected requests must leave the world and native exit alone");
deny = null;

Expect(request, Session, "running", "exit_in_progress");
Assert(BlocksWorld(), "Accepted request must fence world operations immediately");
Expect(request, Session, "running", "exit_in_progress");
Expect(MakeRequest(farmer: "Different"), Session, "failed", "operation_conflict");
Expect(MakeRequest(id: "other-id"), Session, "failed", "exit_in_progress");
Assert(invocations == 1, "Repeated and competing requests must invoke the native exit once");

Call("ReturnedToTitle");
Call("ObserveTitle", true, 1L);
Expect(request, null, "running", "exit_in_progress", poll: true);
finishNative!();
Call("ObserveTitle", false, 2L);
Expect(request, null, "running", "exit_in_progress", poll: true);
Call("ObserveTitle", false, 10_000L);
Expect(request, null, "unknown", "title_unconfirmed");
Call("ObserveTitle", true, 10_001L);
Expect(request, null, "succeeded", "returned_to_title", poll: true);
Expect(request, null, "succeeded", "returned_to_title");
Expect(MakeRequest(id: "other-id"), null, "failed", "save_not_loaded");
Assert(invocations == 1, "The title receipt must survive a fresh request");

Call("SaveLoaded");
Assert(!BlocksWorld(), "Reload must unblock the new world");
Expect(request, NewSession, "failed", "stale_session");
Expect(MakeRequest(NewSession), NewSession, "running", "exit_in_progress");
finishNative!();
Call("ObserveTitle", true, 12_000L);
Expect(MakeRequest(NewSession), NewSession, "unknown", "title_unconfirmed");
Assert(invocations == 2, "A fresh session can invoke a new exit and needs its own title event");

Call("SaveLoaded");
throwOnNative = true;
Expect(request, Session, "unknown", "native_exit_error");
Expect(request, Session, "unknown", "native_exit_error", poll: true);
Assert(invocations == 3 && errors == 1 && BlocksWorld(), "Native exceptions must fail closed without invoking again");
Console.WriteLine("Production title exit lifecycle passed");

static void Assert(bool condition, string message)
{
    if (!condition)
        throw new InvalidOperationException(message);
}
