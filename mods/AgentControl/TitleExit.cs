namespace AgentControl;

/// <summary>One native exit attempt per loaded session, with a receipt that survives the title boundary.</summary>
internal sealed class TitleExit
{
    internal sealed record Request(string Owner, string Id, string Session, int Epoch,
        string SaveKey, string FarmerId, string MapId);

    internal sealed record Receipt(int schema, string operation_id, string session_id, int control_epoch,
        string status, string reason, object? after);

    private sealed class Attempt(Request request, long now)
    {
        internal Request Request { get; } = request;
        internal long Deadline { get; } = now + 10_000;
        internal bool NativeCompleted { get; set; }
        internal bool Returned { get; set; }
        internal string? UnconfirmedReason { get; set; }
        internal bool Succeeded { get; set; }
    }

    private Attempt? attempt;

    internal bool BlocksWorld => this.attempt is not null;

    internal void SaveLoaded() => this.attempt = null;

    internal void ReturnedToTitle()
    {
        if (this.attempt is { } current)
            current.Returned = true;
    }

    internal void ObserveTitle(bool titleMenu, long now)
    {
        if (this.attempt is not { } current || current.Succeeded)
            return;
        if (current.Returned && current.NativeCompleted && titleMenu)
            current.Succeeded = true;
        else if (now >= current.Deadline)
            current.UnconfirmedReason ??= "title_unconfirmed";
    }

    internal Receipt Handle(Request request, string? session, bool poll, long now,
        Func<Request, string?> reject, Action<Action> exit, Action<Exception> log)
    {
        if (this.attempt is { } current && current.Request.Session == request.Session)
        {
            if (current.Request.Owner != request.Owner || current.Request.Id != request.Id)
                return Result(request, "failed", current.Succeeded ? "save_not_loaded" : "exit_in_progress");
            if (current.Request != request)
                return Result(request, "failed", "operation_conflict");
            if (current.Succeeded)
                return Result(request, "succeeded", "returned_to_title", new { title_reached = true, session_invalidated = true });
            if (current.UnconfirmedReason is { } reason)
                return Result(request, "unknown", reason);
            return Result(request, "running", "exit_in_progress");
        }
        if (session is null)
            return Result(request, "failed", "save_not_loaded");
        if (request.Session != session)
            return Result(request, "failed", "stale_session");
        if (poll)
            return Result(request, "unknown", "operation_missing");
        if (reject(request) is { } denied)
            return Result(request, "failed", denied);

        var started = new Attempt(request, now);
        this.attempt = started;
        try
        {
            exit(() => started.NativeCompleted = true);
        }
        catch (Exception error)
        {
            started.UnconfirmedReason = "native_exit_error";
            log(error);
            return Result(request, "unknown", started.UnconfirmedReason);
        }
        return Result(request, "running", "exit_in_progress");
    }

    private static Receipt Result(Request request, string status, string reason, object? after = null)
        => new(Protocol.SchemaVersion, request.Id, request.Session, request.Epoch, status, reason, after);
}
