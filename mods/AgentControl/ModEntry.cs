using System.Collections.Concurrent;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewModdingAPI.Events;
using StardewValley;
using StardewValley.Menus;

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
    private readonly TitleExit titleExit = new();
    private ModConfig config = new();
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
        MineSurvivalCombat.Install(this.ModManifest.UniqueID);
        ArcadeInput.Install(this.ModManifest.UniqueID);
        PickupCoordination.SetUp(helper.Multiplayer, this.Monitor, this.ModManifest.UniqueID);
        ExpansionCoordination.SetUp(helper.Multiplayer, this.ModManifest.UniqueID);
        this.config = helper.ReadConfig<ModConfig>();
        this.takeoverButton = this.config.TakeoverButton;
        helper.Events.Input.ButtonPressed += this.OnButtonPressed;
        helper.Events.Player.Warped += this.OnWarped;

        helper.Events.GameLoop.SaveLoaded += this.OnSaveLoaded;
        helper.Events.GameLoop.ReturnedToTitle += this.OnReturnedToTitle;
        helper.Events.GameLoop.UpdateTicked += this.OnUpdateTicked;
        helper.Events.Display.RenderedWorld += this.OnRenderedWorld;
        helper.Events.Multiplayer.ModMessageReceived += this.OnModMessageReceived;

        try
        {
            this.server = new BridgeServer(this.Monitor, this.config.Port, this.config.MaxTargets, this.EnqueueAsync);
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
        this.titleExit.SaveLoaded();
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
        this.titleExit.ReturnedToTitle();
        this.control.Reset();
        MineWorld.Reset();
        WoodProvenance.Reset();
        PickupCoordination.Reset();
        ExpansionCoordination.Reset();
        // Keep queued exit polls so they can read the receipt from the title screen.
        if (!this.titleExit.BlocksWorld)
            this.FailPending("save_not_loaded", "已返回标题，没有载入中的存档");
    }

    private void OnWarped(object? sender, WarpedEventArgs e)
    {
        if (Context.ScreenId == 0 && e.IsLocalPlayer)
        {
            MineWorld.Visit(e.NewLocation);
            this.control.MineSurvivalWarped(e.NewLocation);
        }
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

        this.titleExit.ObserveTitle(this.sessionId is null && !Context.IsWorldReady
            && Game1.gameMode == Game1.titleScreenGameMode && Game1.activeClickableMenu is TitleMenu
            && TitleMenu.subMenu is null && !Game1.quit, Environment.TickCount64);
        Economy.ReleaseClosedChest();
        PickupCoordination.Expire();
        ExpansionCoordination.Tick();
        if (this.control.AwaitingTransitionMap(this.sessionId is not null, this.titleExit.BlocksWorld))
            return;
        this.control.ExpireLease();
        if (this.control.AwaitingMineMap())
            return;
        if (Context.IsWorldReady && Game1.currentLocation is { } current)
            this.control.ApplyMineAccess(Context.IsMultiplayer ? CoopMineAccess.Read(current) : null);
        for (int i = 0; i < 64 && this.pending.TryDequeue(out var request); i++)
        {
            if (Environment.TickCount64 >= request.ExpiresAt)
                continue;

            string? op = (string?)request.Request["op"];
            try
            {
                if (op == "exit_to_title")
                {
                    request.Completion.TrySetResult(this.HandleTitleExit(request.Request));
                    continue;
                }
                if (!Context.IsWorldReady || Game1.player is null || Game1.currentLocation is null || this.sessionId is null)
                {
                    request.Completion.TrySetResult(new SampleFailure(
                        "save_not_loaded",
                        "游戏运行中，但尚未载入可观测的存档（标题画面或正在载入）"
                    ));
                    continue;
                }
                if (this.titleExit.BlocksWorld)
                {
                    request.Completion.TrySetResult(new SampleFailure("exit_in_progress", "返回标题的操作尚待确认"));
                    continue;
                }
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
                if (op == "farm_details" && (string?)request.Request["section"] is "layout" or "operations")
                {
                    request.Completion.TrySetResult(FarmOperations.Sample(Game1.currentLocation, Game1.player,
                        (string)request.Request["section"]!, this.sessionId, this.control.Epoch, ++this.seq));
                    continue;
                }
                if (op == IslandWalnuts.ObserveOp)
                {
                    request.Completion.TrySetResult(IslandWalnuts.Sample(Game1.currentLocation, Game1.player,
                        this.sessionId, this.control.Epoch, ++this.seq));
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

                var engagementRoutes = this.control.ObserveEngagementNodeRoutes(Game1.currentLocation, Game1.player, this.sessionId);
                int radius = request.Request.Value<int?>("radius") ?? 2;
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
                    this.control.Special,
                    this.control.ObserveMineSurvival(Game1.currentLocation, Game1.player, Game1.game1?.IsActiveNoOverlay),
                    this.control.ObserveIsolatedNodeRoutes(Game1.currentLocation, Game1.player, this.sessionId),
                    engagementRoutes,
                    this.control.ObserveLadderRoutes(Game1.currentLocation, Game1.player, this.sessionId, radius),
                    this.control.ObserveMineTargetRoutes(Game1.currentLocation, Game1.player, this.sessionId, radius),
                    this.control.AllowedActions
                );
                request.Completion.TrySetResult(payload);
            }
            catch (Exception error)
            {
                this.Monitor.Log($"AgentControl 采样失败：{error}", LogLevel.Error);
                request.Completion.TrySetResult(op == "exit_to_title"
                    ? new SampleFailure("bridge_error", "桥未能确认返回标题的结果")
                    : new SampleFailure("sample_error", $"采样失败：{error.GetType().Name}"));
            }
        }
        try
        {
            this.control.Tick(this.sessionId);
        }
        catch (Exception error)
        {
            this.control.Cancel("action_error");
            this.Monitor.Log($"AgentControl 动作异常：{error}", LogLevel.Error);
        }
    }

    private object HandleTitleExit(JObject raw)
    {
        if (Control.ReadId(raw["owner"]) is not { } owner
            || Control.ReadId(raw["operation_id"]) is not { } id
            || Control.ReadId(raw["session_id"]) is not { } session
            || !Control.ReadInt(raw["control_epoch"], out int epoch) || epoch < 0
            || raw["poll"]?.Type != JTokenType.Boolean || raw["action_args"] is not JObject args
            || Control.ReadId(args["save_key"]) is not { } saveKey
            || Control.ReadId(args["farmer_id"]) is not { } farmer
            || Control.ReadId(args["map_id"]) is not { } map)
            return new SampleFailure("invalid_request", "缺少有效的操作、控制权、存档身份或地图");
        if (args["confirm_discard_unsaved"]?.Type != JTokenType.Boolean || !(bool)args["confirm_discard_unsaved"]!)
            return new SampleFailure("confirmation_required", "必须明确确认丢弃未保存的进度");
        if (this.config.ExitToTitleSavePath is not { Length: > 0 } || this.config.ExitToTitleControlOwner is not { Length: 32 })
            return new SampleFailure("exit_disabled", "桥未配置专用隔离档和控制所有者");
        if (owner != this.config.ExitToTitleControlOwner)
            return new SampleFailure("control_owner_mismatch", "调用方不持有隔离测试控制权");
        return this.titleExit.Handle(new TitleExit.Request(owner, id, session, epoch, saveKey, farmer, map),
            this.sessionId, (bool)raw["poll"]!, Environment.TickCount64, this.CheckTitleExit, Game1.ExitToTitle,
            error => this.Monitor.Log($"AgentControl 原版返回标题调用异常：{error}", LogLevel.Error));
    }

    private string? CheckTitleExit(TitleExit.Request request)
    {
        if (request.Epoch != this.control.Epoch)
            return "stale_control";
        if (this.control.HasReceipt(request.Owner, request.Id))
            return "operation_conflict";
        if (this.control.HasUnfinishedAction)
            return "control_busy";
        if (Game1.gameMode != Game1.playingGameMode || !Context.IsWorldReady || !Game1.hasStartedDay
            || Game1.game1.IsSaving || SaveGame.IsProcessing || Game1.newDay || Game1.newDaySync.hasInstance()
            || Game1.exitToTitle || Game1.quit)
            return "world_transition";
        if (Context.IsMultiplayer || Game1.multiplayerMode != Game1.singlePlayer
            || !Context.IsMainPlayer || !Game1.game1.IsMainInstance)
            return "multiplayer_unsupported";
        if (Game1.player is not { } player || Game1.currentLocation is not { } location)
            return "world_transition";
        if (Game1.locationRequest is not null || SpecialWorld.Transitioning || Game1.globalFade
            || request.MapId != location.NameOrUniqueName || player.currentLocation != location)
            return "map_transition";
        if (!Context.IsPlayerFree || !player.CanMove || player.UsingTool || player.controller is not null
            || Game1.paused || Game1.freezeControls
            || Game1.activeClickableMenu is not null || Game1.overlayMenu is not null || Game1.nextClickableMenu.Count > 0
            || Game1.eventUp || Game1.farmEvent is not null || Game1.dialogueUp || Game1.currentMinigame is not null)
            return "player_busy";
        string configuredPath = this.config.ExitToTitleSavePath!;
        if (!Path.IsPathFullyQualified(configuredPath) || Constants.CurrentSavePath is not { } savePath
            || Path.TrimEndingDirectorySeparator(configuredPath) != Path.TrimEndingDirectorySeparator(savePath))
            return "isolated_save_required";
        if (request.SaveKey != Game1.uniqueIDForThisGame.ToString() || request.FarmerId != player.Name)
            return "save_identity_mismatch";
        return null;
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
