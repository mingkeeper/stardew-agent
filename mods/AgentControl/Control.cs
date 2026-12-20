using System.Diagnostics;
using Microsoft.Xna.Framework;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Menus;
using StardewValley.Locations;
using StardewValley.Pathfinding;
using StardewValley.TerrainFeatures;
using StardewValley.Tools;

namespace AgentControl;

/// <summary>Game-thread ownership, movement, and single-tile vanilla farming actions.</summary>
internal sealed partial class Control
{
    private const int MaxReceipts = 4096;
    private static readonly Point[] Directions = Navigation.Directions;
    internal static readonly string[] MultiplayerActions =
        ["move_to", "stop", "travel_to", "fish_once", "fishing_attach", "fishing_detach", "interact", "menu_close",
         "chest_transfer", "storage_configure", "storage_label", "storage_expand", FarmOperations.Command,
         "island_depart", IslandWalnuts.ActionCommand];
    private static readonly string[] MultiplayerMineActions = MultiplayerActions.Concat(MineWorld.Commands)
        .Append(MineSurvival.Command).ToArray();
    internal static readonly string[] StorageActions = ["storage_configure", "storage_label", "storage_expand"];
    private readonly Dictionary<(string Owner, string Id), (Request Request, Receipt Receipt)> receipts = new();
    private Job? active;
    private bool pickupUncertain;
    private long? awaitingTransitionSince;
    internal IMonitor? Monitor { get; set; }
    internal MenuState Menus { get; } = new();
    public int Epoch { get; private set; }
    internal object? FishingActivity => active?.Fishing?.Evidence();
    internal bool HasUnfinishedAction => active is not null || mineSurvival.Active
        || receipts.Values.Any(entry => entry.Receipt.status == "unknown");
    internal bool HasReceipt(string owner, string id) => receipts.ContainsKey((owner, id));

    internal static bool Supports(string? command)
        => command is not null && (command is "move_to" or "stop" or "farm_till" or "farm_plant" or "farm_water" or FarmOperations.Command or IslandWalnuts.ActionCommand
            || Navigation.Commands.Contains(command) || Economy.Commands.Contains(command) || Homestead.Commands.Contains(command)
            || FishingController.Commands.Contains(command) || StorageActions.Contains(command) || MineWorld.Commands.Contains(command)
            || SocialWorld.Commands.Contains(command) || SpecialWorld.Commands.Contains(command) || command == MineSurvival.Command);

    public void Reset()
    {
        Cancel("save_changed");
        mineSurvival.Reset();
        coopMine = null;
        survivalCombat.Reset();
        receipts.Clear();
        Menus.Reset();
        Special.Reset();
        Epoch = 0;
        pickupUncertain = false;
        awaitingTransitionSince = null;
    }

    public void Cancel(string reason, bool invalidateIdle = false, bool keepMineSurvival = false)
    {
        if (active is null && !mineSurvival.Active && !invalidateIdle)
            return;
        var guarded = mineSurvival.Active;
        Epoch++;
        ArcadeInput.Release();
        if (!keepMineSurvival)
            StopMineSurvival(reason);
        if (active is not null)
            Finish(active, MayHaveEffect(active) || guarded && active.RouteAttempts != 0 ? "unknown" : "cancelled", reason,
                SpecialWorld.Commands.Contains(active.Request.Command) && Context.IsWorldReady
                    && Game1.currentLocation is { } location ? SpecialWorld.Position(location, Game1.player) : null,
                guarded ? active.Request.Epoch : null);
    }

    public object Handle(JObject raw, string session)
    {
        string command = (string)raw["op"]!;
        string? owner = ReadId(raw["owner"]);
        string? id = ReadId(raw["operation_id"]);
        string? requestedSession = ReadId(raw["session_id"]);
        if (owner is null || id is null || requestedSession is null
            || !ReadInt(raw["control_epoch"], out int epoch) || epoch < 0
            || raw["poll"]?.Type != JTokenType.Boolean)
            return new SampleFailure("invalid_request", "缺少有效的操作编号、所有者、会话或控制代次");

        string? map = null;
        Point target = default;
        if (SpecialWorld.Commands.Contains(command) ? SpecialWorld.NeedsTarget(command)
            : SocialWorld.Commands.Contains(command) ? SocialWorld.NeedsTarget(command)
            : !Economy.Commands.Contains(command) && !StorageActions.Contains(command) && Homestead.NeedsTarget(command)
              && command != MineSurvival.Command && command is not ("stop" or "menu_choose" or "menu_close" or "fishing_attach" or "fishing_detach")
              || command is "chest_transfer" or "storage_label")
        {
            if (raw["target"] is not JObject tile || ReadId(tile["map_id"]) is not { } mapId
                || !ReadInt(tile["x"], out int x) || !ReadInt(tile["y"], out int y))
                return new SampleFailure("invalid_request", "缺少有效的目标格");
            map = mapId;
            target = new Point(x, y);
        }

        string? seed = command == "farm_plant" ? ReadId(raw["seed_id"]) : null;
        var objectId = ReadId(raw["object_id"]);
        var menuId = ReadId(raw["menu_id"]);
        var optionId = ReadId(raw["option_id"]);
        if (command == "interact" && objectId is null
            || command is "menu_choose" or "menu_close" && menuId is null
            || command == "menu_choose" && optionId is null)
            return new SampleFailure("invalid_request", "缺少有效的交互对象、菜单或选项标识");
        string? actionArgs = raw["action_args"] is JObject args ? args.ToString(Newtonsoft.Json.Formatting.None) : null;
        if (command is "move_to" or "fish_once" && !BackpackPickup.Valid((raw["action_args"] as JObject)?["pickup"]))
            return new SampleFailure("invalid_request", "无效的拾取清单");
        if ((Economy.Commands.Contains(command) || Homestead.Commands.Contains(command) || FishingController.Commands.Contains(command) || StorageActions.Contains(command) || MineWorld.Commands.Contains(command) || SocialWorld.Commands.Contains(command) || SpecialWorld.Commands.Contains(command) || command == IslandWalnuts.ActionCommand) && actionArgs is null)
            return new SampleFailure("invalid_request", "缺少物品操作参数");
        var request = new Request(owner, id, session, epoch, command, map, target, seed, objectId, menuId, optionId, actionArgs);
        if (command == FarmOperations.Command)
        {
            if (raw["action_args"] is not JObject work || ReadId(work["task"]) is not { } task
                || !FarmOperations.Tasks.Contains(task) || !ReadInt(work["day"], out _))
                return new SampleFailure("invalid_request", "缺少有效的农场作业或日期");
            request = request with { Command = task, Seed = ReadId(work["seed_id"]), FarmWork = true };
        }
        bool poll = (bool)raw["poll"]!;
        if (requestedSession != session)
            return Result(request, "failed", "stale_session");
        if (receipts.TryGetValue(request.Key, out var cached))
            return cached.Request == request ? cached.Receipt : Result(request, "failed", "operation_conflict");
        if (active is not null && active.Request.Key == request.Key)
        {
            if (active.Request != request)
                return Result(request, "failed", "operation_conflict");
            active.Lease = Environment.TickCount64 + 2500;
            return Result(request, "running", "in_progress", after: active.Fishing?.Evidence());
        }
        if (request.Epoch != Epoch)
            return Result(request, "failed", "stale_control");
        if (poll)
            return Result(request, "unknown", "operation_missing");

        if (Context.IsMultiplayer && !(AllowedActions ?? MultiplayerActions).Contains(command))
            return Result(request, "failed", MineCommand(command) && coopMine?.Block is { } reason
                ? reason : "multiplayer_unsupported");
        if (command is IslandWalnuts.ActionCommand or "island_depart")
        {
            if (Context.IsSplitScreen)
                return Result(request, "failed", "multiplayer_unsupported");
            if (Game1.IsClient && !IslandWalnuts.IsHostAvailable())
                return Result(request, "failed", "multiplayer_host_unavailable");
        }
        if (Context.IsMultiplayer && command is "interact" or "chest_transfer" or "menu_close"
            && !StorageInteractionAllowed(request, Game1.currentLocation))
            return Result(request, "failed", "multiplayer_unsupported");
        if (mineSurvival.Active && mineSurvival.Owner != owner)
            return Result(request, "failed", "control_busy");
        if (command == MineSurvival.Command)
            return receipts.Count + (active is null ? 0 : 1) >= MaxReceipts ? Result(request, "failed", "receipt_limit")
                : HandleMineSurvival(request, Game1.player, Game1.currentLocation);
        if ((mineSurvival.Intervening || ladderDefense is { Pending: true, ApproachSteps: > 0 }) && command != "stop")
            return Result(request, "failed", "mine_survival_active");
        if (active is not null && (command != "stop" || active.Request.Owner != owner))
            return Result(request, "failed", "control_busy");
        if (command == "stop")
        {
            Cancel("stopped", invalidateIdle: true);
            var stopped = Result(request, "succeeded", "stopped");
            if (receipts.Count < MaxReceipts)
                receipts.Add(request.Key, (request, stopped));
            return stopped;
        }
        if (receipts.Count >= MaxReceipts)
            return Result(request, "failed", "receipt_limit");
        if (request.Map is not null && command != "travel_to" && request.Map != Game1.currentLocation.NameOrUniqueName && command != "farm_build_order"
            && !MineWorld.Commands.Contains(command))
            return Result(request, "failed", "wrong_map");
        if (request.FarmWork && FarmWorkBlock(request, Game1.currentLocation, Game1.player) is { } block)
            return Result(request, "failed", block);
        active = new Job(request);
        if (SocialWorld.NeedsTarget(command))
            active.SocialOrigin = Game1.currentLocation;
        if (!pickupUncertain && (command is "move_to" or "fish_once"))
            active.Pickup = new BackpackPickup(Game1.player, Game1.currentLocation, (raw["action_args"] as JObject)?["pickup"] as JObject);
        return Result(request, "running", "in_progress");
    }

    internal bool AwaitingTransitionMap(bool hasSession, bool titleExitBlocking)
    {
        if (Context.IsWorldReady && Game1.currentLocation is not null)
        {
            awaitingTransitionSince = null;
            return false;
        }
        if (!hasSession || titleExitBlocking || Game1.exitToTitle || Game1.quit
            || Game1.gameMode != Game1.playingGameMode)
        {
            awaitingTransitionSince = null;
            return false;
        }
        if (Game1.IsClient && Game1.client is not { readyToPlay: true, timedOut: false })
        {
            awaitingTransitionSince = null;
            return false;
        }
        if (Game1.locationRequest is not { } warp)
            return false;

        bool expected = active is null && !mineSurvival.Active
            || active is { Request.Command: "travel_to", NavigationInvoked: true, Exit: { } exit }
                && warp.Name == exit.Destination
            || active is { Request.Command: "obelisk_use", Invoked: true, Request.FarmWork: true } travel
                && warp.Name == (string?)JObject.Parse(travel.Request.ActionArgs!)["destination"]
            || active is { Request.Command: "island_depart", Social.TicketPaid: true }
                && warp.Name == "IslandSouth"
            || active is { Request.Command: IslandWalnuts.ActionCommand, Walnut: { Task:
                "boat_return" or "bus_to_desert" or "island_ledge_warp"
                or "volcano_enter" or "volcano_exit" or "volcano_west_exit" or "volcano_dungeon"
                or "gourmand_frog" or "sleep_bed" } };
        if (!expected)
            return false;

        long now = Environment.TickCount64;
        awaitingTransitionSince ??= now;
        if (now - awaitingTransitionSince.Value >= 4500)
            return false;
        if (active is not null)
            active.Lease = Math.Max(active.Lease, now + 2500);
        return true;
    }

    public void ExpireLease()
    {
        long now = Environment.TickCount64;
        if (mineSurvival.Expired(now))
            Cancel("mine_survival_lease_expired", invalidateIdle: true);
        else if (active is not null && now >= active.Lease)
            Cancel("control_expired", keepMineSurvival: true);
    }

    public void Tick(string? session)
    {
        if (active is { Request.Command: "mine_transition" } && Context.IsWorldReady && coopMine?.Block is null)
            SettleMineLadderArrival(session);
        if (TickMineSurvival() || active is not { } job)
            return;
        var player = Game1.player;
        var location = Game1.currentLocation;
        var request = job.Request;
        if (!Context.IsWorldReady || location is null)
        {
            Cancel("map_changed");
            return;
        }
        if (Context.IsMultiplayer && !(AllowedActions ?? MultiplayerActions).Contains(request.FarmWork ? FarmOperations.Command : request.Command))
        {
            Cancel("multiplayer_unsupported");
            return;
        }
        if (request.FarmWork)
        {
            if (job.VerifySpecial is not null || request.Command == "horse_dismount")
                TickSpecial(job, location, player);
            else if (job.FarmLockPending)
            {
                if (Environment.TickCount64 >= job.WaitUntil)
                    Finish(job, "failed", "container_locked");
            }
            else if (job.Invoked && request.Command is "farm_till" or "farm_water" or "farm_plant")
            {
                if (location.NameOrUniqueName != request.Map)
                    Cancel("map_changed");
                else
                    VerifyFarming(job, location, player);
            }
            else
                TickHomestead(job, location, player);
            return;
        }
        if (request.Command == IslandWalnuts.ActionCommand)
        {
            TickWalnutAction(job, location, player);
            return;
        }
        if (StorageActions.Contains(request.Command))
        {
            TickStorage(job, location, player);
            return;
        }
        if (SocialWorld.Commands.Contains(request.Command))
        {
            TickSocial(job, location, player);
            return;
        }
        if (SpecialWorld.Commands.Contains(request.Command))
        {
            TickSpecial(job, location, player);
            return;
        }
        if (MineWorld.Commands.Contains(request.Command))
        {
            TickMining(job, location, player);
            return;
        }
        if (FishingController.Commands.Contains(request.Command))
        {
            TickFishing(job, location, player);
            return;
        }
        if (Economy.Commands.Contains(request.Command))
        {
            TickEconomy(job, location, player);
            return;
        }
        if (Homestead.Commands.Contains(request.Command))
        {
            TickHomestead(job, location, player);
            return;
        }
        if (Navigation.Commands.Contains(request.Command))
        {
            TickNavigation(job, location, player);
            return;
        }
        if (location.NameOrUniqueName != request.Map)
        {
            Cancel("map_changed");
            return;
        }
        if (job.Invoked)
        {
            VerifyFarming(job, location, player);
            return;
        }
        bool festivalMovement = request.Command == "move_to" && SpecialWorld.CanMoveAtFestival(location)
            && Game1.currentMinigame is null && !Game1.dialogueUp;
        if (Game1.activeClickableMenu is not null || Game1.eventUp && !festivalMovement
            || !Context.IsPlayerFree && !player.UsingTool && !festivalMovement)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (job.Elapsed.ElapsedMilliseconds >= 25000)
        {
            Finish(job, "failed", player.UsingTool ? "tool_busy" : "movement_timeout");
            return;
        }
        if (player.UsingTool || !player.CanMove)
            return;
        if (player.controller is not null)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (!InBounds(location, request.Target))
        {
            Finish(job, "failed", "out_of_bounds");
            return;
        }
        bool farming = request.Command != "move_to";
        if (farming && !CheckFarming(job, location, player, out _))
            return;
        bool waitingForPickup = false;
        if (job.Pickup is { } pickup)
        {
            waitingForPickup = pickup.Ground();
            if (pickup.Unknown)
            {
                Finish(job, "unknown", "pickup_unverified");
                return;
            }
        }

        if (FollowRoute(job, player))
            return;

        if (!farming && player.TilePoint == request.Target)
        {
            if (!waitingForPickup)
                Finish(job, "succeeded", "arrived");
            return;
        }
        if (farming && Array.IndexOf(Directions, request.Target - player.TilePoint) >= 0)
        {
            InvokeFarming(job, location, player);
            return;
        }
        if (++job.RouteAttempts > 3 || FindRoute(location, player, request.Target, farming) is not { } path)
        {
            Finish(job, "failed", "unreachable");
            return;
        }
        StartRoute(job, location, player, path);
    }

    private static bool FollowRoute(Job job, Farmer player)
    {
        if (job.Route is null)
            return false;
        if (job.Route.update(Game1.currentGameTime))
            ReleaseRoute(job);
        else if (player.Position != job.LastPosition)
        {
            job.LastPosition = player.Position;
            job.LastProgress = Environment.TickCount64;
        }
        else if (Environment.TickCount64 - job.LastProgress >= 650)
            ReleaseRoute(job);
        return true;
    }

    private static void StartRoute(Job job, GameLocation location, Farmer player, Stack<Point> path)
    {
        job.Route = new PathFindController(path, location, player, path.Last());
        job.LastPosition = player.Position;
        job.LastProgress = Environment.TickCount64;
    }

    private void TickNavigation(Job job, GameLocation location, Farmer player)
    {
        var request = job.Request;
        if (request.Command is "menu_choose" or "menu_close")
        {
            TickMenu(job);
            return;
        }

        if (request.Command == "travel_to" && job.Exit is { } previous
            && location.NameOrUniqueName != previous.Location.NameOrUniqueName)
        {
            if (!job.NavigationInvoked || location.NameOrUniqueName != previous.Destination)
            {
                Finish(job, "failed", "unexpected_destination");
                return;
            }
            LogExit(job, previous, location, player, "destination_observed");
            ReleaseRoute(job);
            job.Traversed.Add(previous.Snapshot());
            job.Itinerary!.Dequeue();
            job.Exit = null;
            job.RejectedExits.Clear();
            job.WaitUntil = null;
            job.RouteAttempts = 0;
            job.NavigationInvoked = false;
        }

        if (request.Command == "interact")
        {
            if (location.NameOrUniqueName != request.Map)
            {
                bool expected = job.NavigationInvoked && job.Interaction?.Destination == location.NameOrUniqueName;
                Finish(job, expected ? "succeeded" : "failed",
                    expected ? "location_changed" : "unexpected_destination");
                return;
            }
            if (job.NavigationInvoked)
            {
                var menu = Menus.Read(request.ObjectId);
                bool expectedMenu = job.Interaction?.Chest is not { } chest
                    || Economy.OpenChest(Game1.activeClickableMenu, location) is { } opened && ReferenceEquals(opened.Chest, chest);
                if (menu is not null && expectedMenu)
                    Finish(job, "succeeded", "menu_opened", menu);
                else if (Environment.TickCount64 >= job.WaitUntil)
                    Finish(job, "unknown", "interaction_unverified");
                return;
            }
        }

        if (job.Exit is not null && job.WaitUntil is { } transitionDeadline)
        {
            if (Game1.activeClickableMenu is DialogueBox && job.Exit.IsDoor)
                Finish(job, "failed", "exit_closed", job.Exit.Snapshot());
            else if (Environment.TickCount64 >= transitionDeadline)
            {
                LogExit(job, job.Exit, location, player, "transition_timeout");
                Finish(job, "failed", "exit_blocked", job.Exit.Snapshot());
            }
            return;
        }

        if (Game1.activeClickableMenu is not null || Game1.eventUp || player.controller is not null)
        {
            if (request.Command == "travel_to" && job.Traversed.Count > 0 && job.Itinerary is { Count: 0 }
                && (location.NameOrUniqueName != request.Map || player.TilePoint != request.Target)
                && Game1.eventUp && SpecialWorld.Festival(location) is { } festival)
            {
                Finish(job, "failed", "festival_redirected", new
                {
                    festival_id = festival.id,
                    position = Navigation.Reference(location.NameOrUniqueName, player.TilePoint),
                });
                return;
            }
            Finish(job, "failed", "player_busy");
            return;
        }
        if (job.Elapsed.ElapsedMilliseconds >= (request.Command == "travel_to" ? 115000 : 25000))
        {
            Finish(job, "failed", "movement_timeout", job.Exit?.Snapshot());
            return;
        }
        if (player.UsingTool || !player.CanMove || !Context.IsPlayerFree || Game1.isWarping)
            return;

        if (request.Command == "travel_to" && job.Itinerary is null)
        {
            var destination = Game1.getLocationFromName(request.Map!);
            if (destination is null || destination.NameOrUniqueName != request.Map)
            {
                Finish(job, "failed", "route_unavailable");
                return;
            }
            if (!InBounds(destination, request.Target))
            {
                Finish(job, "failed", "out_of_bounds");
                return;
            }
            var route = Navigation.Route(location, request.Map!, onlyAvailable: true)
                ?? Navigation.Route(location, request.Map!, onlyAvailable: false);
            if (route is null)
            {
                Finish(job, "failed", "route_unavailable");
                return;
            }
            job.Itinerary = new Queue<Navigation.Exit>(route);
        }
        if (job.Exit is null && job.Itinerary?.TryPeek(out var next) == true)
            job.Exit = next;

        Navigation.Interaction? interaction = null;
        Point target = job.Exit?.Tile ?? request.Target;
        bool adjacent = job.Exit is not null || request.Command == "interact";
        if (request.Command == "interact")
        {
            interaction = job.Interaction ??= Navigation.Interactions(location)
                .FirstOrDefault(entry => entry.Id == request.ObjectId && entry.Tile == target);
            if (interaction is null)
            {
                Finish(job, "failed", "interaction_changed");
                return;
            }
        }

        if (job.Exit is null && !InBounds(location, target))
        {
            Finish(job, "failed", "out_of_bounds");
            return;
        }
        if (FollowRoute(job, player))
            return;

        int direction = Array.IndexOf(Directions, target - player.TilePoint);
        if (adjacent ? direction >= 0 : player.TilePoint == target)
        {
            if (job.Exit is { } exit)
                InvokeExit(job, location, player, exit, direction);
            else if (interaction is not null)
                InvokeInteraction(job, location, player, interaction);
            else
                Finish(job, "succeeded", "arrived");
            return;
        }
        if (++job.RouteAttempts <= 3)
        {
            if (FindRoute(location, player, target, adjacent) is { } path)
            {
                StartRoute(job, location, player, path);
                return;
            }
            if (job.Exit is { } blocked && TryAlternateExit(job, location, player, blocked))
                return;
        }
        if (job.Exit is { } unreached)
            LogExit(job, unreached, location, player, "approach_unreachable");
        Finish(job, "failed", job.Exit is null ? "unreachable" : "exit_blocked", job.Exit?.Snapshot());
    }

    private bool TryAlternateExit(Job job, GameLocation location, Farmer player, Navigation.Exit blocked)
    {
        job.RejectedExits.Add(blocked);
        foreach (var exit in Navigation.Exits(location))
        {
            if (exit.Destination != blocked.Destination || job.RejectedExits.Contains(exit)
                || !exit.Available || FindRoute(location, player, exit.Tile, adjacent: true) is not { } path)
                continue;

            job.Exit = exit;
            if (path.Count > 0)
                StartRoute(job, location, player, path);
            return true;
        }
        return false;
    }

    private void InvokeExit(Job job, GameLocation location, Farmer player, Navigation.Exit planned, int direction)
    {
        var exit = Navigation.Exits(location).FirstOrDefault(entry => entry == planned);
        if (exit is null || !exit.Available)
        {
            if (!TryAlternateExit(job, location, player, planned))
                Finish(job, "failed", exit is null ? "exit_changed" : "exit_closed", (exit ?? planned).Snapshot());
            return;
        }

        LogExit(job, exit, location, player, "before_exit", direction);
        job.NavigationInvoked = true;
        if (exit.IsDoor)
        {
            player.faceDirection(direction);
            if (exit.Building is { } building)
                building.doAction(exit.Tile.ToVector2(), player);
            else
                Navigation.PerformAction(location, player, exit.Tile, exit.Action!);
        }
        else if (!Navigation.EnterWarp(location, player, exit, direction))
        {
            job.NavigationInvoked = false;
            LogExit(job, exit, location, player, "warp_collision_rejected", direction);
            if (!TryAlternateExit(job, location, player, exit))
                Finish(job, "failed", "exit_blocked", exit.Snapshot());
            return;
        }
        job.WaitUntil = Environment.TickCount64 + 6000;
        LogExit(job, exit, location, player, "exit_invoked", direction);
    }

    private void LogExit(Job job, Navigation.Exit exit, GameLocation location, Farmer player, string stage,
                         int? direction = null)
    {
        var pending = Game1.locationRequest;
        Monitor?.Log("Travel exit " + JsonConvert.SerializeObject(new
        {
            stage,
            session_id = job.Request.Session,
            operation_id = job.Request.Id,
            control_epoch = Epoch,
            position = Navigation.Reference(location.NameOrUniqueName, player.TilePoint),
            exit = Navigation.Reference(exit.Location.NameOrUniqueName, exit.Tile),
            destination = Navigation.Reference(exit.Destination, exit.Entry),
            kind = exit.IsDoor ? "door" : "warp",
            facing = player.FacingDirection,
            exit_direction = direction,
            game_time = Game1.timeOfDay,
            active_no_overlay = Game1.game1?.IsActiveNoOverlay,
            paused = Game1.paused,
            pause_when_out_of_focus = Game1.options?.pauseWhenOutOfFocus,
            multiplayer_mode = Game1.multiplayerMode,
            fade_to_black = Game1.fadeToBlack,
            fade_alpha = Game1.fadeToBlackAlpha,
            is_warping = Game1.isWarping,
            location_request = pending?.Name,
            request_has_location = pending?.Location is not null,
            game_mode = Game1.gameMode,
            loader_present = Game1.currentLoader is not null,
        }), LogLevel.Trace);
    }

    private void InvokeInteraction(Job job, GameLocation location, Farmer player, Navigation.Interaction planned)
    {
        var interaction = Navigation.Interactions(location).FirstOrDefault(entry =>
            entry.Id == planned.Id && entry.Tile == planned.Tile && entry.Kind == planned.Kind
            && entry.NativeAction == planned.NativeAction && ReferenceEquals(entry.Npc, planned.Npc)
            && ReferenceEquals(entry.Chest, planned.Chest) && ReferenceEquals(entry.Building, planned.Building));
        if (interaction is null)
        {
            Finish(job, "failed", "interaction_changed");
            return;
        }
        if (!interaction.Available)
        {
            Finish(job, "failed", "interaction_unavailable");
            return;
        }

        job.NavigationInvoked = true;
        if (interaction.Chest is { } chest)
        {
            if (interaction.Kind == Navigation.StarterGift)
            {
                ClaimStarterGift(job, location, player, interaction.Tile, chest);
                return;
            }
            job.WaitUntil = Environment.TickCount64 + 1500;
            bool queued = Economy.ShowChest(chest, () => ReferenceEquals(active, job)
                && ReferenceEquals(Game1.currentLocation, location) && Game1.activeClickableMenu is null
                && Environment.TickCount64 < job.Lease && Environment.TickCount64 < job.WaitUntil
                && location.Objects.TryGetValue(interaction.Tile.ToVector2(), out var item) && ReferenceEquals(item, chest), () =>
                {
                    if (ReferenceEquals(active, job))
                        Finish(job, "failed", "container_locked");
                });
            if (!queued)
                Finish(job, "failed", "container_locked");
            return;
        }
        if (!Navigation.Interact(location, player, interaction))
        {
            Finish(job, "failed", "interaction_rejected");
            return;
        }
        var menu = Menus.Read(interaction.Id);
        if (menu is not null)
            Finish(job, "succeeded", "menu_opened", menu);
        else
            job.WaitUntil = Environment.TickCount64 + 1500;
    }

    private void ClaimStarterGift(Job job, GameLocation location, Farmer player, Point tile, StardewValley.Objects.Chest gift)
    {
        const string seedId = "(O)472";
        const int amount = 15;
        if (gift.Items.Count != 1 || gift.Items[0] is not { QualifiedItemId: seedId, Stack: amount, Quality: 0 } seeds)
        {
            Finish(job, "failed", "starter_gift_contents_changed");
            return;
        }
        if (AvailableSpace(player.Items, player.maxItems.Value, seeds) < amount)
        {
            Finish(job, "failed", "inventory_full");
            return;
        }

        int before = Total(player.Items, seedId, quality: 0);
        job.NavigationBefore = new { item_id = seedId, quantity = before, gift_present = true };
        player.faceDirection(Array.IndexOf(Directions, tile - player.TilePoint));
        gift.checkForAction(player);
        int after = Total(player.Items, seedId, quality: 0);
        bool present = location.Objects.TryGetValue(tile.ToVector2(), out var item) && ReferenceEquals(item, gift);
        bool verified = !present && after - before == amount;
        Finish(job, verified ? "succeeded" : "unknown",
            verified ? "starter_gift_claimed" : "starter_gift_unverified",
            new { item_id = seedId, quantity = after, gift_present = present });
    }

    private void TickMenu(Job job)
    {
        var previous = job.NavigationBefore as MenuState.Snapshot;
        var current = Menus.Read(job.Request.Command == "menu_choose" ? previous?.object_id : null);
        var request = job.Request;
        if (job.NavigationInvoked)
        {
            if (current?.id != request.MenuId)
                Finish(job, "succeeded", current is null ? "menu_closed" : "menu_changed", current);
            else if (Environment.TickCount64 >= job.WaitUntil)
                Finish(job, "unknown", "menu_effect_unverified", current);
            return;
        }
        if (Game1.eventUp)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (current is null || current.id != request.MenuId)
        {
            Finish(job, "failed", "stale_menu");
            return;
        }
        if (request.Command == "menu_choose")
        {
            var option = current.options.FirstOrDefault(entry => entry.id == request.OptionId);
            if (option is null)
            {
                Finish(job, "failed", "invalid_option");
                return;
            }
            if (!option.available)
            {
                Finish(job, "failed", "menu_not_ready");
                return;
            }
            job.NavigationBefore = current;
            job.NavigationInvoked = true;
            if (!Menus.Choose(option.id))
            {
                Finish(job, "failed", "menu_not_ready");
                return;
            }
            Menus.Read(current.object_id);
        }
        else if (!current.closable)
        {
            Finish(job, "failed", "menu_not_ready");
            return;
        }
        else
        {
            job.NavigationBefore = current;
            job.NavigationInvoked = true;
            Menus.Close();
        }

        job.WaitUntil = Environment.TickCount64 + 1500;
    }

    private static Stack<Point>? FindRoute(GameLocation location, Farmer player, Point target, bool adjacent, Point? blocked = null,
        Func<Point, bool>? blockedByThreat = null, bool preferRoads = false)
    {
        var start = player.TilePoint;
        var visited = new Dictionary<Point, Point> { [start] = start };
        var frontier = new Queue<Point>();
        frontier.Enqueue(start);
        while (frontier.TryDequeue(out Point point) && visited.Count <= 16384)
        {
            if (adjacent ? Array.IndexOf(Directions, target - point) >= 0 : point == target)
            {
                var path = new Stack<Point>();
                for (Point step = point; step != start; step = visited[step])
                    path.Push(step);
                return path;
            }
            IEnumerable<Point> directions = preferRoads && location is Farm
                ? Directions.OrderByDescending(offset => FarmLayout.Roads.Contains(point + offset)) : Directions;
            foreach (Point offset in directions)
            {
                Point next = point + offset;
                if (visited.ContainsKey(next) || next == blocked || adjacent && next == target || !InBounds(location, next))
                    continue;
                if (blockedByThreat?.Invoke(next) == true || !RoutePassable(location, player, next))
                    continue;
                visited.Add(next, point);
                frontier.Enqueue(next);
            }
        }
        return null;
    }

    internal static Rectangle RouteBounds(Farmer player, Point tile)
    {
        var bounds = player.GetBoundingBox();
        bounds.Offset(tile.X * 64 + 32 - bounds.Center.X, tile.Y * 64 + 40 - bounds.Center.Y);
        return bounds;
    }

    internal static bool RoutePassable(GameLocation location, Farmer player, Point tile)
    {
        var bounds = RouteBounds(player, tile);
        return location.isCollidingWithWarpOrDoor(bounds, player) is null
            && !location.isCollidingPosition(bounds, Game1.viewport, true, 0, false, player,
                pathfinding: false, projectile: false, ignoreCharacterRequirement: false, skipCollisionEffects: true);
    }

    internal static bool? ObserveRoutePassable(GameLocation location, Farmer player, Point tile, StardewValley.Object? obj)
    {
        // Native collision squeezes mounted horses at fences and repairs stale object bounds.
        // Leave those cells unknown while sampling.
        if (Game1.eventUp || location.currentEvent is not null || player.isRidingHorse())
            return null;
        if (obj is not null && (obj.TileLocation != tile.ToVector2()
            || obj.boundingBox.Value.Location != new Point(tile.X * 64, tile.Y * 64)))
            return null;
        return RoutePassable(location, player, tile);
    }

    private bool CheckFarming(Job job, GameLocation location, Farmer player, out int slot)
    {
        slot = -1;
        var request = job.Request;
        if (location is not (Farm or IslandWest) && !location.IsGreenhouse)
        {
            Finish(job, "failed", "farm_only");
            return false;
        }
        var target = request.Target.ToVector2();
        var state = FarmingState.Read(location, player, request.Target, request.Seed);
        var terrain = location.terrainFeatures.TryGetValue(target, out var feature) ? feature : null;
        string? reason = null;
        if (request.Command == "farm_plant" && !FarmDetails.TryCrop(request.Seed, out _))
            reason = "unsupported_seed";
        else if (request.Command == "farm_till" && state.has_hoe_dirt || request.Command == "farm_water" && state.watered == true)
        {
            job.Before = state;
            Finish(job, "succeeded", "already_satisfied", state);
            return false;
        }
        else if (location.Objects.ContainsKey(target) || location.getBuildingAt(target) is not null
            || location.largeTerrainFeatures.Any(f => f.Tile == target)
            || location.IsTileOccupiedBy(target, CollisionMask.Characters, CollisionMask.None, true))
            reason = "occupied";
        else if (request.Command == "farm_till" && (terrain is not null
            || location.doesTileHaveProperty(request.Target.X, request.Target.Y, "Diggable", "Back", false) is null))
            reason = "not_tillable";
        else if (request.Command != "farm_till" && !state.has_hoe_dirt)
            reason = "not_tilled";
        else if (request.Command == "farm_plant" && terrain is HoeDirt { crop: not null })
            reason = "occupied";
        else if (request.Command == "farm_plant" && !location.SeedsIgnoreSeasonsHere()
            && FarmDetails.TryCrop(request.Seed, out var data) && !data.Seasons.Contains(location.GetSeason()))
            reason = "wrong_season";
        else if (request.Command != "farm_plant" && player.Stamina < Math.Max(0, 2 - player.FarmingLevel * 0.1f))
            reason = "energy_low";
        if (reason is null)
        {
            for (int index = 0; index < player.Items.Count; index++)
            {
                Item? item = player.Items[index];
                if (request.Command == "farm_till" && item is Hoe
                    || request.Command == "farm_water" && item is WateringCan
                    || request.Command == "farm_plant" && item is StardewValley.Object && ItemRegistry.HasItemId(item, request.Seed) && item.Stack > 0)
                {
                    slot = index;
                    if (item is WateringCan { WaterLeft: 0 })
                    {
                        reason = "water_empty";
                        continue;
                    }
                    return true;
                }
            }
            reason ??= request.Command == "farm_plant" ? "seed_missing" : "tool_missing";
        }
        job.Before = state;
        Finish(job, "failed", reason, state);
        return false;
    }

    private void InvokeFarming(Job job, GameLocation location, Farmer player)
    {
        if (!CheckFarming(job, location, player, out int slot))
            return;
        if (job.Request.FarmWork && job.Request.Command == "farm_plant")
            slot = (int)JObject.Parse(job.Request.ActionArgs!)["source_slot"]!;
        var target = job.Request.Target;
        player.faceDirection(Array.IndexOf(Directions, target - player.TilePoint));
        player.CurrentToolIndex = slot;
        job.Before = FarmingState.Read(location, player, target, job.Request.Seed);
        job.Invoked = true;
        int x = target.X * 64 + 32;
        int y = target.Y * 64 + 32;
        if (job.Request.Command == "farm_plant")
            job.NativeAccepted = Utility.tryToPlaceItem(location, (StardewValley.Object)player.Items[slot], x, y);
        else
        {
            player.toolPower.Value = 0;
            ((Tool)player.Items[slot]).DoFunction(location, x, y, 1, player);
            job.NativeAccepted = true;
        }
    }

    private void VerifyFarming(Job job, GameLocation location, Farmer player)
    {
        var before = job.Before!;
        var after = FarmingState.Read(location, player, job.Request.Target, job.Request.Seed);
        bool success = job.Request.Command switch
        {
            "farm_till" => after.has_hoe_dirt,
            "farm_plant" => FarmDetails.SeedKey(after.crop_id) == FarmDetails.SeedKey(job.Request.Seed) && before.seeds - after.seeds == 1,
            _ => after.watered == true && before.water - after.water ==
                (job.Request.FarmWork && player.CurrentTool is WateringCan { IsBottomless: true } ? 0 : 1),
        };
        Finish(job, success ? "succeeded" : job.NativeAccepted ? "unknown" : "failed",
            success ? "completed" : job.NativeAccepted ? "effect_unverified" : "placement_rejected", after);
    }

    private static bool MayHaveEffect(Job job) => job.Invoked || job.NavigationInvoked
        || job.Fishing?.HasSubmittedCatch == true || job.Pickup?.Unknown == true;

    private void Finish(Job job, string status, string reason, object? after = null, int? receiptEpoch = null)
    {
        string? uninvokedMiningField = UninvokedMiningField(job, status, reason);
        job.Mining?.LadderWarp?.Release();
        ReleaseRoute(job);
        if (job.SpecialArcade is not null)
            ArcadeInput.ReleaseKey();
        if (job.ExpansionTicket is { } ticket)
            ExpansionCoordination.Finish(ticket, job.ExpansionPlaced, status == "unknown");
        if (job.Pickup?.Unknown == true)
            pickupUncertain = true;
        if (job.Fishing is { } cast)
        {
            cast.Release(abort: status != "succeeded");
            after = cast.Evidence();
        }
        else if (job.Pickup is { } pickup)
            after = pickup.Evidence;
        else if (job.Scythe is { } scythe)
            after = job.MineWeed is null ? scythe.Complete() : MineScytheEvidence(job, scythe);
        else if (job.Mining is { } mining && Game1.currentLocation is { } current && Game1.player is { } farmer)
        {
            mining.ReleaseWeapon(current, farmer);
            if (!job.IsSurvival)
            {
                after = mining.Evidence(current, farmer);
                if (uninvokedMiningField is not null)
                {
                    var evidence = JObject.FromObject(after);
                    evidence[uninvokedMiningField] = "not_invoked";
                    if (uninvokedMiningField == "ladder_transition")
                        evidence["destination_level"] = mining.ApproachedDownLadder!.Destination;
                    after = evidence;
                }
            }
        }
        if (after is null && job.Request.Command == "island_depart" && job.Social is { } trip
            && Game1.currentLocation is { } islandLocation && Game1.player is { } islandPlayer)
            after = TicketEvidence(job, trip, islandLocation, islandPlayer);
        if (job.IsSurvival)
        {
            survivalJob = null;
            if (job.Request.Command == "mine_transition" && status != "succeeded")
            {
                survivalRetryAt = Environment.TickCount64 + 150;
                if (job.Invoked)
                    survivalRejectedExit = job.Mining?.TargetId;
            }
            if (job.IsLadderApproach && !mineSurvival.Intervening)
                mineSurvival.Set("watching", null);
            else
                mineSurvival.Set("rechecking", reason);
            return;
        }
        var result = Result(job.Request, status, reason, job.NavigationBefore ?? job.Before, after, job.Traversed.ToArray());
        if (receiptEpoch is not null || job.Request.Command == "mine_scythe")
            result = result with { control_epoch = receiptEpoch ?? job.Request.Epoch };
        receipts.Add(job.Request.Key, (job.Request, result));
        RecordMineCommand(job.Request, result, MayHaveEffect(job), job.Mining?.Hits ?? 0);
        active = null;
    }

    private static void ReleaseRoute(Job job)
    {
        if (job.Route is null)
            return;
        Game1.player?.Halt();
        job.Route = null;
    }

    private Receipt Result(Request request, string status, string reason, object? before = null, object? after = null, object[]? route = null)
    {
        var point = Game1.player?.TilePoint;
        return new Receipt(Protocol.SchemaVersion, request.Id, request.Session, Epoch,
            status, reason, request.Map is null ? null : new { map_id = request.Map, x = request.Target.X, y = request.Target.Y },
            point is null ? null : new { map_id = Game1.currentLocation?.NameOrUniqueName, x = point.Value.X, y = point.Value.Y },
            before, after, route);
    }

    private static bool InBounds(GameLocation location, Point point)
        => point.X >= 0 && point.Y >= 0 && point.X < location.Map.Layers[0].LayerWidth && point.Y < location.Map.Layers[0].LayerHeight;

    internal static bool ReadInt(JToken? token, out int value)
    {
        value = 0;
        return token?.Type == JTokenType.Integer && int.TryParse(token.ToString(), out value);
    }

    internal static string? ReadId(JToken? token)
        => token?.Type == JTokenType.String && (string?)token is { Length: > 0 and <= 128 } value ? value : null;

    private sealed record Request(string Owner, string Id, string Session, int Epoch, string Command, string? Map, Point Target, string? Seed, string? ObjectId, string? MenuId, string? OptionId, string? ActionArgs)
    {
        public bool FarmWork { get; init; }
        public (string, string) Key => (Owner, Id);
    }

    private sealed class Job(Request request)
    {
        public bool IsSurvival { get; init; }
        public bool IsSurvivalClearance { get; init; }
        public bool IsSurvivalApproach { get; init; }
        public bool IsShellApproach { get; init; }
        public bool IsLadderApproach { get; init; }
        public BackpackPickup? Pickup { get; set; }
        public WalnutJob? Walnut { get; set; }
        public SocialJob? Social { get; set; }
        public GameLocation? SocialOrigin { get; set; }
        public MiningJob? Mining { get; set; }
        public ScytheSwing? Scythe { get; set; }
        public MineWeedSwing? MineWeed { get; set; }
        public StardewValley.Minigames.IMinigame? SpecialArcade { get; set; }
        public Func<GameLocation, Farmer, bool>? VerifySpecial { get; set; }
        public string? ExpansionTicket { get; set; }
        public ExpansionCoordination.LayoutChest? ExpansionPlaced { get; set; }
        public Request Request { get; } = request;
        public long Lease { get; set; } = Environment.TickCount64 + 2500;
        public Stopwatch Elapsed { get; } = Stopwatch.StartNew();
        public PathFindController? Route { get; set; }
        public int RouteAttempts { get; set; }
        public Vector2 LastPosition { get; set; }
        public long LastProgress { get; set; }
        public FarmingState? Before { get; set; }
        public bool Invoked { get; set; }
        public bool FarmLockPending { get; set; }
        public Queue<Navigation.Exit>? Itinerary { get; set; }
        public List<object> Traversed { get; } = new();
        public Navigation.Exit? Exit { get; set; }
        public HashSet<Navigation.Exit> RejectedExits { get; } = new();
        public Navigation.Interaction? Interaction { get; set; }
        public long? WaitUntil { get; set; }
        public object? NavigationBefore { get; set; }
        public bool NavigationInvoked { get; set; }
        public FishingController? Fishing { get; set; }
        public bool NativeAccepted { get; set; }
        public FarmAnimal? TargetAnimal { get; set; }
        public string? HarvestOutput { get; set; }
        public int HarvestBefore { get; set; }
    }

    private sealed record Receipt(int schema, string operation_id, string session_id, int control_epoch,
        string status, string reason, object? target, object? position, object? before, object? after, object[]? route);

    private sealed record FarmingState(bool has_hoe_dirt, bool? watered, string? crop_id, int seeds, int? water, int slot)
    {
        public static FarmingState Read(GameLocation location, Farmer player, Point point, string? seed = null)
        {
            var dirt = location.terrainFeatures.TryGetValue(point.ToVector2(), out var feature) ? feature as HoeDirt : null;
            return new FarmingState(dirt is not null, dirt?.isWatered(), dirt?.crop?.netSeedIndex.Value,
                player.Items.Where(item => item is not null && ItemRegistry.HasItemId(item, seed ?? "(O)472")).Sum(item => item.Stack),
                (player.CurrentTool as WateringCan)?.WaterLeft
                    ?? player.Items.OfType<WateringCan>().FirstOrDefault()?.WaterLeft,
                player.CurrentToolIndex);
        }
    }
}
