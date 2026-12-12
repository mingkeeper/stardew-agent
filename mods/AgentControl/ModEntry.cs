using System.Collections.Concurrent;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewModdingAPI.Events;
using StardewValley;

namespace AgentControl;

/// <summary>
/// 游戏线程上的观测与控制入口。
///
/// * 载入存档时生成新的 <c>session_id</c>，返回标题时清空；每个采样序号 <c>seq</c>
///   在会话内单调递增。字段、会话与序号都来自同一次 <c>UpdateTicked</c>。
/// * 网络与 JSON 在后台任务里；游戏线程只在更新回调里取一条待处理请求并采样。
/// </summary>
public sealed class ModEntry : Mod
{
    private readonly ConcurrentQueue<PendingSample> pending = new();
    private readonly Control control = new();
    private SButton takeoverButton;

    private BridgeServer? server;
    private string? sessionId;
    private int seq;
    private string bridgeBuild = "AgentControl 0.1.0";

    /// <inheritdoc />
    public override void Entry(IModHelper helper)
    {
        this.control.Monitor = this.Monitor;
        FishingController.Install(this.ModManifest.UniqueID);
        MineWorld.Install(this.ModManifest.UniqueID);
        WoodProvenance.Install(this.ModManifest.UniqueID);
        Control.InstallScythe(this.ModManifest.UniqueID);
        ArcadeInput.Install(this.ModManifest.UniqueID);
        PickupCoordination.SetUp(helper.Multiplayer, this.Monitor, this.ModManifest.UniqueID);
        ExpansionCoordination.SetUp(helper.Multiplayer, this.ModManifest.UniqueID);
        ModConfig config = helper.ReadConfig<ModConfig>();
        this.takeoverButton = config.TakeoverButton;
        helper.Events.Input.ButtonPressed += this.OnButtonPressed;
        helper.Events.Player.Warped += this.OnWarped;

        helper.Events.GameLoop.SaveLoaded += this.OnSaveLoaded;
        helper.Events.GameLoop.ReturnedToTitle += this.OnReturnedToTitle;
        helper.Events.GameLoop.UpdateTicked += this.OnUpdateTicked;
        helper.Events.Display.RenderedWorld += this.OnRenderedWorld;
        helper.Events.Multiplayer.ModMessageReceived += this.OnModMessageReceived;

        try
        {
            this.server = new BridgeServer(this.Monitor, config.Port, config.MaxTargets, this.EnqueueAsync);
            this.bridgeBuild = this.server.Build;
        }
        catch (Exception error)
        {
            // 端口被占用等情况：只记录，不阻止游戏启动，也不尝试其它端口。
            this.Monitor.Log($"AgentControl 桥未启动：{error.Message}", LogLevel.Error);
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
            this.Helper.Events.Display.RenderedWorld -= this.OnRenderedWorld;
            this.Helper.Events.Multiplayer.ModMessageReceived -= this.OnModMessageReceived;
            this.Helper.Events.Input.ButtonPressed -= this.OnButtonPressed;
            this.Helper.Events.Player.Warped -= this.OnWarped;
            this.server?.Dispose();
        }

        base.Dispose(disposing);
    }

    private void OnSaveLoaded(object? sender, SaveLoadedEventArgs e)
    {
        if (Context.ScreenId != 0)
            return;
        // 每次载入存档都是新会话：旧会话的响应不能被当成当前存档的证据。
        this.sessionId = Guid.NewGuid().ToString("N");
        this.seq = 0;
        this.control.Reset();
        MineWorld.Reset();
        WoodProvenance.Reset();
        PickupCoordination.Reset();
        ExpansionCoordination.Reset();
        this.Monitor.Log($"AgentControl 会话 {this.sessionId} 开始（存档 {Game1.uniqueIDForThisGame}）", LogLevel.Info);
    }

    private void OnReturnedToTitle(object? sender, ReturnedToTitleEventArgs e)
    {
        if (Context.ScreenId != 0)
            return;
        this.Monitor.Log($"AgentControl 会话 {this.sessionId ?? "(无)"} 结束（返回标题）", LogLevel.Info);
        this.sessionId = null;
        this.seq = 0;
        this.control.Reset();
        MineWorld.Reset();
        WoodProvenance.Reset();
        PickupCoordination.Reset();
        ExpansionCoordination.Reset();
        this.FailPending("save_not_loaded", "已返回标题，没有载入中的存档");
    }

    private void OnWarped(object? sender, WarpedEventArgs e)
    {
        if (Context.ScreenId == 0 && e.IsLocalPlayer)
            MineWorld.Visit(e.NewLocation);
    }

    private void OnButtonPressed(object? sender, ButtonPressedEventArgs e)
    {
        if (Context.ScreenId == 0 && e.Button == this.takeoverButton && Context.IsWorldReady)
            this.control.Cancel("player_takeover", invalidateIdle: true);
    }

    private void OnRenderedWorld(object? sender, RenderedWorldEventArgs e) => Storage.Draw(e.SpriteBatch);

    private void OnModMessageReceived(object? sender, ModMessageReceivedEventArgs e)
    {
        if (Context.ScreenId == 0)
        {
            PickupCoordination.Receive(e);
            ExpansionCoordination.Receive(e);
        }
    }

    private void OnUpdateTicked(object? sender, UpdateTickedEventArgs e)
    {
        // SMAPI raises the same events for each local split-screen viewport.
        if (Context.ScreenId != 0)
            return;

        Economy.ReleaseClosedChest();
        PickupCoordination.Expire();
        ExpansionCoordination.Tick();
        this.control.ExpireLease();
        for (int i = 0; i < 64 && this.pending.TryDequeue(out var request); i++)
        {
            if (Environment.TickCount64 >= request.ExpiresAt)
                continue;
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
                string? op = (string?)request.Request["op"];
                if (op == "farm_snapshot")
                {
                    request.Completion.TrySetResult(FarmSnapshot.Sample(request.Request, this.sessionId, ++this.seq));
                    continue;
                }
                if (op == "npc_info")
                {
                    request.Completion.TrySetResult(SocialWorld.NpcInfo(request.Request));
                    continue;
                }
                if (op is "farm_details" or "crop_info")
                {
                    object details = op == "crop_info"
                        ? FarmDetails.Crop(request.Request)
                        : FarmDetails.Sample(Game1.currentLocation, Game1.player, request.Request, this.control.Menus);
                    request.Completion.TrySetResult(details);
                    continue;
                }
                if (op != "observe")
                {
                    request.Completion.TrySetResult(this.control.Handle(request.Request, this.sessionId));
                    continue;
                }

                object payload = Sampler.Sample(
                    Game1.currentLocation,
                    Game1.player,
                    request.Request,
                    this.bridgeBuild,
                    this.sessionId,
                    ++this.seq,
                    this.control.Epoch,
                    this.control.Menus,
                    this.control.FishingActivity,
                    this.control.Special
                );
                request.Completion.TrySetResult(payload);
            }
            catch (Exception error)
            {
                this.Monitor.Log($"AgentControl 采样失败：{error}", LogLevel.Error);
                request.Completion.TrySetResult(new SampleFailure("sample_error", $"采样失败：{error.GetType().Name}"));
            }
        }
        try
        {
            this.control.Tick();
        }
        catch (Exception error)
        {
            this.control.Cancel("action_error");
            this.Monitor.Log($"AgentControl 动作异常：{error}", LogLevel.Error);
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

        public long ExpiresAt { get; } = Environment.TickCount64 + 5000;

        public TaskCompletionSource<object> Completion { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
    }
}
