using System.Collections.Concurrent;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewModdingAPI.Events;
using StardewValley;

namespace AgentControl;

/// <summary>
/// 只读观测模组的入口。
///
/// * 载入存档时生成新的 <c>session_id</c>，返回标题时清空；每个采样序号 <c>seq</c>
///   在会话内单调递增。字段、会话与序号都来自同一次 <c>UpdateTicked</c>。
/// * 网络与 JSON 在后台任务里；游戏线程只在更新回调里取一条待处理请求并采样。
/// * 不含任何写入通道：没有移动、使用道具、菜单操作或存档写入的代码路径。
/// </summary>
public sealed class ModEntry : Mod
{
    private readonly ConcurrentQueue<PendingSample> pending = new();
    private readonly Queue<int> recentSeq = new();

    private BridgeServer? server;
    private string? sessionId;
    private int seq;
    private string bridgeBuild = "AgentControl 0.1.0";

    /// <inheritdoc />
    public override void Entry(IModHelper helper)
    {
        ModConfig config = helper.ReadConfig<ModConfig>();

        helper.Events.GameLoop.SaveLoaded += this.OnSaveLoaded;
        helper.Events.GameLoop.ReturnedToTitle += this.OnReturnedToTitle;
        helper.Events.GameLoop.UpdateTicked += this.OnUpdateTicked;

        try
        {
            this.server = new BridgeServer(this.Monitor, config.Port, config.MaxTargets, this.EnqueueAsync);
            this.bridgeBuild = this.server.Build;
        }
        catch (Exception error)
        {
            // 端口被占用等情况：只记录，不阻止游戏启动，也不尝试其它端口。
            this.Monitor.Log($"AgentControl 只读桥未启动：{error.Message}", LogLevel.Error);
        }
    }

    /// <inheritdoc />
    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            this.Helper.Events.GameLoop.SaveLoaded -= this.OnSaveLoaded;
            this.Helper.Events.GameLoop.ReturnedToTitle -= this.OnReturnedToTitle;
            this.Helper.Events.GameLoop.UpdateTicked -= this.OnUpdateTicked;
            this.server?.Dispose();
        }

        base.Dispose(disposing);
    }

    private void OnSaveLoaded(object? sender, SaveLoadedEventArgs e)
    {
        // 每次载入存档都是新会话：旧会话的响应不能被当成当前存档的证据。
        this.sessionId = Guid.NewGuid().ToString("N");
        this.seq = 0;
        lock (this.recentSeq)
            this.recentSeq.Clear();
        this.Monitor.Log($"AgentControl 会话 {this.sessionId} 开始（存档 {Game1.uniqueIDForThisGame}）", LogLevel.Info);
    }

    private void OnReturnedToTitle(object? sender, ReturnedToTitleEventArgs e)
    {
        this.Monitor.Log($"AgentControl 会话 {this.sessionId ?? "(无)"} 结束（返回标题）", LogLevel.Info);
        this.sessionId = null;
        this.seq = 0;
        lock (this.recentSeq)
            this.recentSeq.Clear();
        this.FailPending("save_not_loaded", "已返回标题，没有载入中的存档");
    }

    private void OnUpdateTicked(object? sender, UpdateTickedEventArgs e)
    {
        while (this.pending.TryDequeue(out var request))
        {
            if (!Context.IsWorldReady || Game1.player is null || Game1.currentLocation is null || this.sessionId is null)
            {
                request.Completion.TrySetResult(new SampleFailure(
                    "save_not_loaded",
                    "游戏运行中，但尚未载入可观测的存档（标题画面或正在载入）"
                ));
                continue;
            }

            try
            {
                int sequence = ++this.seq;
                lock (this.recentSeq)
                {
                    this.recentSeq.Enqueue(sequence);
                    while (this.recentSeq.Count > 3)
                        this.recentSeq.Dequeue();
                }

                object payload = Sampler.Sample(
                    Game1.currentLocation,
                    Game1.player,
                    request.Request,
                    this.bridgeBuild,
                    this.sessionId,
                    sequence
                );
                request.Completion.TrySetResult(payload);
            }
            catch (Exception error)
            {
                this.Monitor.Log($"AgentControl 采样失败：{error}", LogLevel.Error);
                request.Completion.TrySetResult(new SampleFailure("sample_error", $"采样失败：{error.GetType().Name}"));
            }
        }
    }

    private async Task<object> EnqueueAsync(JObject request)
    {
        var item = new PendingSample(request);
        this.pending.Enqueue(item);
        Task finished = await Task.WhenAny(item.Completion.Task, Task.Delay(TimeSpan.FromSeconds(5))).ConfigureAwait(false);
        if (finished != item.Completion.Task)
            throw new TimeoutException("游戏线程没有在 5 秒内取走采样请求");
        return await item.Completion.Task.ConfigureAwait(false);
    }

    private void FailPending(string reason, string message)
    {
        while (this.pending.TryDequeue(out var request))
            request.Completion.TrySetResult(new SampleFailure(reason, message));
    }

    private sealed class PendingSample
    {
        public PendingSample(JObject request) => this.Request = request;

        public JObject Request { get; }

        public TaskCompletionSource<object> Completion { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
    }
}
