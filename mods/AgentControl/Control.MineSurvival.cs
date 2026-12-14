using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Monsters;
using StardewValley.Tools;

namespace AgentControl;

internal sealed partial class Control
{
    private readonly MineSurvival mineSurvival = new();
    private Job? survivalJob;
    private GameLocation? survivalLocation;
    private long survivalRetryAt;
    private MeleeWeapon? survivalWeapon;
    private long survivalRetrySwingAt;
    private readonly MineSurvivalCombat survivalCombat = new();
    private readonly MineShellPickaxe survivalShellPickaxe = new();
    private bool survivalShellAuthorized;
    private readonly HashSet<Monster> survivalUnreachedShells = new(ReferenceEqualityComparer.Instance);
    private long survivalSampleAt;
    private Dictionary<Monster, MineSurvivalSpacing.Threat> survivalActors = new();
    private MineSurvivalSpacing.Threat[] survivalThreats = [];
    private object? survivalStrikeProbe;
    private string? survivalRejectedExit;
    private readonly MineSurvivalPursuit survivalPursuit = new();
    private (Monster Target, Point? Next, int Distance)? survivalApproach;
    private Point? survivalPreviousTile;
    private Point survivalPlanFrom;
    private long survivalPlanAt;
    private bool survivalLadderStep;

    partial void ConfigureMineSurvivalFood(JToken? allowlist, string session, long farmer, ref bool accepted);
    partial void TickMineSurvivalFood(GameLocation location, Farmer player, TimeSpan activeElapsed, int epoch, int targetHealth,
        bool canStart, ref bool handling);
    partial void CancelMineSurvivalFood(Farmer? player, string reason);
    partial void SnapshotMineSurvivalFood(ref object? evidence);

    internal object MineSurvivalActivity
    {
        get
        {
            var snapshot = mineSurvival.Snapshot(Environment.TickCount64, survivalCombat.Snapshot());
            object? food = null;
            SnapshotMineSurvivalFood(ref food);
            var evidence = JObject.FromObject(snapshot);
            if (food is not null)
                evidence["food"] = JToken.FromObject(food);
            evidence["shell_pickaxe"] = JToken.FromObject(survivalShellPickaxe.Snapshot());
            evidence["ladder_defense_supported"] = true;
            if (artifactHold is not null)
                evidence["artifact_prompt"] = true;
            if (engagementProbe is not null)
                evidence["engagement_probe"] = JToken.FromObject(engagementProbe);
            if (survivalStrikeProbe is not null)
                evidence["strike_probe"] = JToken.FromObject(survivalStrikeProbe);
            if (ladderDefense is not null)
                evidence["ladder_defense"] = JToken.FromObject(ladderDefense.Snapshot());
            return evidence;
        }
    }

    private Receipt HandleMineSurvival(Request request, Farmer player, GameLocation location)
    {
        engagementProbe = null;
        var args = request.ActionArgs is { } json ? JObject.Parse(json) : new JObject();
        string? mode = ReadId(args["mode"]);
        var staminaOption = args["food_stamina_threshold"];
        var allowlist = args["food_allowlist"];
        var shellOption = args["shell_pickaxe"];
        if (shellOption is not null && mode != "enable")
            return Result(request, "failed", "invalid_mine_shell_pickaxe");
        int? foodStaminaThreshold = null;
        if (staminaOption is not null)
        {
            if (mode != "enable" || allowlist is not JArray { Count: > 0 }
                || !ReadInt(staminaOption, out int threshold) || threshold is < 1 or > 24)
                return Result(request, "failed", "invalid_mine_food_stamina_threshold");
            foodStaminaThreshold = threshold;
        }
        bool current = mineSurvival.Owns(request.Owner, request.Session, player.UniqueMultiplayerID);
        long now = Environment.TickCount64;
        if (mode == "defend_ladder")
            return RequestLadderDefense(request, location, current, args);
        if (mode == "disable")
        {
            if (!current)
                return Result(request, "failed", "mine_survival_not_enabled");
            Cancel("mine_survival_disabled", invalidateIdle: true);
        }
        else
        {
            if (mode is not ("enable" or "renew") || !ReadInt(args["lease_seconds"], out int seconds)
                || seconds is < 1 or > 120)
                return Result(request, "failed", "invalid_mine_survival_limits");
            if (MineWorld.Floor(location) is not > 0 || player.health <= 0)
                return Result(request, "failed", "mine_survival_floor_required");
            if (mode == "renew")
            {
                if (allowlist is not null)
                    return Result(request, "failed", "invalid_mine_food_allowlist");
                if (!current)
                    return Result(request, "failed", "mine_survival_not_enabled");
                mineSurvival.Renew(seconds, now);
            }
            else
            {
                if (mineSurvival.Active || active is not null)
                    return Result(request, "failed", "control_busy");
                if (!ReadInt(args["min_health"], out int minHealth) || minHealth is < 1 or > 999 || minHealth >= player.maxHealth)
                    return Result(request, "failed", "invalid_mine_survival_limits");
                bool accepted = allowlist is null or JArray { Count: 0 };
                ConfigureMineSurvivalFood(allowlist, request.Session, player.UniqueMultiplayerID, ref accepted);
                if (!accepted)
                    return Result(request, "failed", "invalid_mine_food_allowlist");
                if (!survivalShellPickaxe.TryConfigure(shellOption))
                    return Result(request, "failed", "invalid_mine_shell_pickaxe");
                survivalShellAuthorized = shellOption is JObject;
                mineSurvival.Enable(request.Owner, request.Session, player.UniqueMultiplayerID, minHealth, seconds, now,
                    foodStaminaThreshold);
                survivalRetryAt = 0;
                survivalCombat.Reset(player.health);
                mineCommandSerial = 0;
                lastMineCommand = null;
            }
        }
        string reason = mode switch { "enable" => "mine_survival_enabled", "renew" => "mine_survival_renewed", _ => "mine_survival_disabled" };
        var receipt = Result(request, "succeeded", reason, after: MineSurvivalActivity)
            with { control_epoch = request.Epoch };
        receipts.Add(request.Key, (request, receipt));
        if (mode == "renew")
            RecordMineCommand(request, receipt, true);
        return receipt;
    }

    // Only a local handoff can carry an unfinished route across an epoch.
    // A takeover, warp or lost lease still invalidates it in the usual way.
    private void AdvanceSurvivalEpoch()
    {
        if (ladderDefense is { Pending: true } defense && defense.Epoch == Epoch)
        {
            defense.Epoch++;
            defense.Approach = null;
            defense.CheckAt = 0;
        }
        Epoch++;
    }

    private void StopMineSurvival(string reason)
    {
        if (ladderDefense is { Pending: true } pending)
            pending.Set("ended", reason);
        artifactHold = null;
        lastMineCommand = null;
        survivalShellAuthorized = false;
        survivalShellPickaxe.Disable();
        CancelMineSurvivalFood(Game1.player, reason);
        if (survivalJob is { } response)
            Finish(response, response.Invoked ? "unknown" : "cancelled", reason);
        if (mineSurvival.Active)
            mineSurvival.Disable(reason);
        ResetSurvivalSpacing();
        survivalLocation = null;
        survivalRetryAt = 0;
        survivalRejectedExit = null;
    }

    internal void MineSurvivalWarped(GameLocation newLocation)
    {
        if (!mineSurvival.Active || MineWorld.Floor(newLocation) is > 0)
            return;
        StopMineSurvival(survivalJob is { Request.Command: "mine_transition", Mining.DestinationLevel: 0 }
            && MineWorld.Floor(newLocation) == 0 ? "mine_survival_retreated" : "left_mine");
        // An explicit non-emergency exit still needs to write its own arrival receipt.
        if (active is null)
            Epoch++;
    }

    private static bool OrdinaryMineSword(MeleeWeapon? blade)
        => blade is not null && blade.GetType() == typeof(MeleeWeapon)
            && blade.type.Value is MeleeWeapon.stabbingSword or MeleeWeapon.defenseSword && blade.addedAreaOfEffect.Value == 0;

    private void ReleaseSurvivalWeapon()
    {
        if (survivalWeapon is { } weapon && Game1.player is { UsingTool: true } player
            && player.UniqueMultiplayerID == mineSurvival.Farmer && ReferenceEquals(player.CurrentTool, weapon)
            && ReferenceEquals(survivalLocation, Game1.currentLocation))
            player.completelyStopAnimatingOrDoingAction();
        survivalWeapon = null;
        survivalCombat.End("interrupted");
    }

    private void ResetSurvivalSpacing()
    {
        ReleaseSurvivalWeapon();
        survivalRetrySwingAt = 0;
        survivalSampleAt = 0;
        survivalPreviousTile = null;
        survivalActors.Clear();
        survivalUnreachedShells.Clear();
        isolationSamples.Clear();
        survivalThreats = [];
        ResetSurvivalEngagement();
    }

    private void ResetSurvivalEngagement()
    {
        survivalApproach = null;
        survivalStrikeProbe = null;
        survivalPursuit.Reset();
        survivalCombat.ResetMisses();
        survivalPlanAt = 0;
        survivalLadderStep = false;
        mineSurvival.ResetEngagement();
    }

    private void SampleSurvivalThreats(GameLocation location, long now)
    {
        var current = new Dictionary<Monster, MineSurvivalSpacing.Threat>();
        foreach (var monster in location.characters.OfType<Monster>())
        {
            if (monster.Health <= 0)
                continue;
            var body = monster.GetBoundingBox();
            bool known = survivalActors.TryGetValue(monster, out var last);
            long elapsed = now - survivalSampleAt;
            var threat = MineSurvivalSpacing.Predict(body, known ? last.Body : body, elapsed, monster.isGlider.Value);
            current.Add(monster, threat with
            {
                StillSince = known && last.Flying == threat.Flying && last.Body == body && elapsed is >= 0 and <= 120
                    ? last.StillSince : now,
            });
        }
        survivalActors = current;
        SampleIsolationMonsters(current.Keys, now);
        survivalThreats = current.Values.ToArray();
        survivalSampleAt = now;
    }

    private bool SurvivalTileOccupied(Farmer player, Point tile)
    {
        var bounds = RouteBounds(player, tile);
        return survivalThreats.Any(threat => bounds.Intersects(threat.Sweep));
    }

    private bool MineRouteThreat(Farmer player, MineSurvivalSpacing.Threat threat)
        => active is { Request.Command: "mine_node" or "mine_transition" or "mine_scythe" or "mine_pickup",
                Route.pathToEndPoint: { } path }
            && path.Take(6).Any(tile => RouteBounds(player, tile).Intersects(threat.Sweep));

    private static bool WithinEngagementRange(Point origin, Point target)
        => MineSurvivalPursuit.WithinRange(origin, target);

    private bool TickMineSurvival()
    {
        if (!mineSurvival.Active)
            return false;
        if (mineSurvival.Expired(Environment.TickCount64))
        {
            Cancel("mine_survival_lease_expired", invalidateIdle: true);
            return true;
        }
        if (!Context.IsWorldReady || Game1.currentLocation is not { } location || Game1.player is not { } player
            || player.UniqueMultiplayerID != mineSurvival.Farmer || coopMine?.Block is not null)
        {
            Cancel("mine_survival_context_changed", invalidateIdle: true);
            return true;
        }
        if (MineWorld.Floor(location) is not > 0)
        {
            MineSurvivalWarped(location);
            return false;
        }
        survivalCombat.ObserveHealth(player.health);
        if (player.health <= 0)
        {
            Cancel("mine_survival_incapacitated", invalidateIdle: true);
            return true;
        }
        if (Game1.isWarping || !InBounds(location, player.TilePoint))
            return false;
        long now = Environment.TickCount64;
        bool wantsFood = mineSurvival.ObserveFoodNeed(player.health, player.maxHealth, player.Stamina);
        if (!ReferenceEquals(survivalLocation, location))
        {
            if (survivalJob is { } old)
                Finish(old, old.Invoked ? "unknown" : "cancelled", "stale_mine_visit");
            ResetSurvivalSpacing();
            survivalLocation = location;
            survivalRetryAt = 0;
            survivalRejectedExit = null;
        }

        // SMAPI can still call the bridge when vanilla has paused its world update.
        bool frozen = MineFrozen(Game1.game1?.IsActiveNoOverlay);
        var elapsed = Game1.currentGameTime?.ElapsedGameTime ?? TimeSpan.Zero;
        long combatNow = mineSurvival.AdvanceCombatTime(elapsed, frozen);
        if (frozen || ContinueMineArtifact(location, player))
            return true;

        survivalStrikeProbe = null;
        if (survivalJob is { IsSurvivalClearance: true })
            survivalPursuit.ObserveClearanceTile(player.TilePoint);
        SampleSurvivalThreats(location, now);
        var previousTile = survivalPreviousTile;
        var playerTile = player.TilePoint;
        survivalPreviousTile = playerTile;
        var body = player.GetBoundingBox();
        int slot = Enumerable.Range(0, player.Items.Count).FirstOrDefault(
            i => At(player.Items, i) is MeleeWeapon weapon && !weapon.isScythe(), -1);
        var passability = new Dictionary<Point, Rectangle?>();
        Rectangle? Passable(Point tile)
        {
            if (!passability.TryGetValue(tile, out var bounds))
            {
                bounds = InBounds(location, tile) && RoutePassable(location, player, tile) ? RouteBounds(player, tile) : null;
                passability.Add(tile, bounds);
            }
            return bounds;
        }
        // Native collision sampling can change horse movement during a fence check.
        bool canSampleLadder = !Game1.eventUp && location.currentEvent is null && Game1.activeClickableMenu is null
            && player.controller is null && !player.isRidingHorse();
        Rectangle? AttackPassable(Point tile) => EngagementTerrainKnown(location, tile) ? Passable(tile) : null;
        RefreshLadderDefense(location, player.TilePoint, Passable, now, canSampleLadder);
        bool OnLadderRoute(Monster monster) => ladderDefense is { Pending: true } defense && defense.Blockers.Contains(monster);
        // Settle a naturally completed swing before choosing this frame's action.
        if (survivalWeapon is { } usedWeapon && !player.UsingTool)
        {
            bool completed = ReferenceEquals(player.CurrentTool, usedWeapon)
                && !Game1.eventUp && Game1.activeClickableMenu is null;
            survivalWeapon = null;
            survivalCombat.End(completed ? "finished" : "interrupted");
        }
        Monster? returnedThreat = null;
        if (survivalPursuit.BoundaryTarget is Monster boundaryTarget)
        {
            if (survivalActors.TryGetValue(boundaryTarget, out var boundaryActor))
            {
                if (survivalPursuit.RetainBoundary(MineWorld.Visit(location), playerTile, boundaryTarget.TilePoint, boundaryActor))
                    returnedThreat = boundaryTarget;
            }
            else
                survivalPursuit.ForgetBoundary();
        }
        bool Retain(Monster monster)
            => ReferenceEquals(monster, returnedThreat) || ReferenceEquals(monster, survivalPursuit.Target);
        var candidates = survivalActors.Select(row =>
            (Target: row.Key, Body: row.Value.Body, Threat: row.Value,
                Blocking: MineRouteThreat(player, row.Value), Ladder: OnLadderRoute(row.Key),
                Ranged: row.Key is ShadowShaman or SquidKid or Skeleton,
                Guarded: MineSurvivalCombat.ShellGuarding(row.Key),
                Gap: MineSurvivalSpacing.GapSquared(body, row.Value.Sweep)))
            .Select(row => (row.Target, row.Body, row.Threat, row.Blocking, row.Ladder, row.Ranged, row.Guarded, row.Gap,
                Ordinary: row.Blocking || ReferenceEquals(row.Target, returnedThreat) || WithinEngagementRange(playerTile, row.Target.TilePoint)
                    || MineSurvivalSpacing.Nearby(body, row.Threat, clearing: false),
                Urgency: MineSurvivalSpacing.ContactUrgency(body, row.Threat,
                    row.Threat.Flying || row.Gap <= 64 * 64 && MineSurvivalSpacing.LineOpen(body, row.Body, Passable),
                    row.Target is GreenSlime slime ? slime.readyToJump : -1)))
            .Where(row => row.Ordinary || row.Ladder)
            .OrderBy(row => MineSurvivalPursuit.TargetPriority(row.Urgency, Retain(row.Target),
                row.Blocking || row.Ladder, row.Threat.Flying || row.Ranged, steps: 0))
            .ThenBy(row => row.Gap).ToArray();
        foreach (var row in candidates)
            if (row.Guarded)
                survivalCombat.ClearMisses(row.Target);
        var attackable = candidates.Where(row => MineSurvivalCombat.CanFight(row.Target) && !row.Target.isInvincible()).ToArray();
        var ready = attackable.Where(row => !survivalCombat.StalledAt(row.Target, player.TilePoint)).ToArray();
        bool playerFree = !Game1.eventUp && Game1.activeClickableMenu is null && player.controller is null
            && !player.UsingTool && player.CanMove && Context.IsPlayerFree;
        var bladeInBag = slot >= 0 ? At(player.Items, slot) as MeleeWeapon : null;
        bool ordinarySword = OrdinaryMineSword(bladeInBag);
        var visitId = MineWorld.Visit(location);
        bool FollowingUp(Monster target) => mineSurvival.Intervening && survivalCombat.LastHitOn(target, visitId);
        // History informs target selection. Physical reach depends on the
        // current pose and equipped tool, including after an unsuccessful swing.
        int? FacingFrom(Rectangle from, Rectangle targetBody)
            => MineSurvivalSpacing.CurrentStrikeFacing(from, targetBody, AttackPassable, ordinarySword);
        bool guardedContact = candidates.Any(row => row.Guarded && body.Intersects(row.Threat.Sweep));
        var currentStrike = bladeInBag is not null && playerFree && now >= survivalRetrySwingAt
            ? ready.Where(row => !guardedContact || row.Gap <= 24 * 24 && row.Urgency == 0)
                .Select(row => (row.Target, row.Body, row.Urgency, Facing: FacingFrom(body, row.Body)))
                .FirstOrDefault(row => row.Facing is not null)
            : default;
        var followUp = candidates.FirstOrDefault(row => FollowingUp(row.Target));
        bool waitForInvulnerability = currentStrike.Facing is null && bladeInBag is not null && playerFree && !guardedContact
            && followUp.Target is { invincibleCountdown: > 0 and <= Monster.defaultInvincibleCountdown } immune
            && immune.isInvincible() && !followUp.Guarded && !survivalCombat.StalledAt(immune, playerTile)
            && FacingFrom(body, followUp.Body) is not null
            && !candidates.Any(row => !ReferenceEquals(row.Target, immune) && row.Urgency <= 1);
        var ordinary = candidates.Where(row => row.Ordinary);
        // Armor blocks our attack, not the crab's contact, closing or route hazard.
        bool MovesAwayFromShell(MineSurvivalSpacing.Threat threat)
            => active is { Request.Command: "mine_node" or "mine_scythe" or "mine_transition" or "mine_pickup",
                    Route.pathToEndPoint: { Count: > 0 } route }
                && Passable(route.Peek()) is { } next && MineSurvivalSpacing.SafeStep(body, next, survivalThreats)
                && MineSurvivalSpacing.GapSquared(next, threat.Sweep) > MineSurvivalSpacing.GapSquared(body, threat.Sweep);
        bool immediate = ordinary.Any(row => row.Gap <= (row.Guarded ? 24 * 24 : 96 * 96)
            && MineSurvivalSpacing.LineOpen(body, row.Body, Passable) && (!row.Guarded || !MovesAwayFromShell(row.Threat)));
        var ranged = ordinary.Where(row => row.Ranged && MineSurvivalSpacing.LineOpen(body, row.Body, AttackPassable));
        bool rangedExposure = ranged.Any(row => !CanStageAgainst(location, row.Target, row.Threat, body, AttackPassable, now));
        bool FlightDanger(Monster target, MineSurvivalSpacing.Threat threat) => threat.Flying
            && !CanStageAgainst(location, target, threat, body, AttackPassable, now);
        bool flyingExposure = ordinary.Any(row => FlightDanger(row.Target, row.Threat));
        bool closing = ordinary.Any(row => Math.Sqrt(row.Gap) + 16 < Math.Sqrt(MineSurvivalSpacing.GapSquared(body, row.Body))
            && MineSurvivalSpacing.LineOpen(body, row.Body, Passable));
        bool unarmedExposure = slot < 0 && ordinary.Any(row => !row.Guarded && MineSurvivalSpacing.Nearby(body, row.Threat, clearing: false)
            && MineSurvivalSpacing.LineOpen(body, row.Body, Passable));
        bool exposed = immediate || rangedExposure || flyingExposure || closing || unarmedExposure
            || candidates.Any(row => row.Blocking);
        bool plan = player.health > mineSurvival.MinHealth && !mineSurvival.EngagementExhausted && slot >= 0
            && !Game1.eventUp && Game1.activeClickableMenu is null && player.controller is null && !player.isRidingHorse();
        var pursuitReady = ready.Where(row => !MineSurvivalSpacing.MovingAway(body, row.Threat)
            && (currentStrike.Facing is null || currentStrike.Urgency != 0 && row.Urgency == 0)).ToArray();
        bool urgentPursuit = currentStrike.Facing is not null && pursuitReady.Length > 0;
        bool needsApproach = plan && (currentStrike.Facing is null || urgentPursuit) && !waitForInvulnerability;
        bool newImminent = pursuitReady.Any(row => row.Urgency == 0)
            && !pursuitReady.Any(row => row.Urgency == 0 && ReferenceEquals(row.Target, survivalApproach?.Target));
        bool progressed = survivalPursuit.Target is Monster tracked && survivalPursuit.ObserveHealth(tracked.Health);
        bool replan = needsApproach && (progressed || now >= survivalPlanAt || survivalPlanFrom != player.TilePoint
            || newImminent
            || survivalApproach is { } cached && !pursuitReady.Any(row => ReferenceEquals(row.Target, cached.Target)));
        if (replan)
        {
            survivalPlanFrom = player.TilePoint;
            survivalPlanAt = now + 125;
            survivalApproach = null;
            // A step already charged to the budget can still finish from its starting tile.
            int availableSteps = survivalPursuit.Remaining;
            if (survivalJob is { IsSurvivalApproach: true } moving && player.TilePoint != moving.Request.Target)
                availableSteps++;
            (int, int, int, int, int, int)? best = null;
            foreach (var row in pursuitReady)
            {
                int lookahead = EngagementLookahead(player.TilePoint, row.Target, availableSteps, row.Ladder);
                var route = MineSurvivalSpacing.EngagementRoute(player.TilePoint, body, Directions, AttackPassable,
                    row.Body, survivalThreats, lookahead, survivalPursuit.Visited, EngagementGround(row.Target), ordinarySword);
                if (route is null)
                    continue;
                var rank = MineSurvivalPursuit.TargetPriority(row.Urgency, Retain(row.Target),
                    row.Blocking || row.Ladder, row.Threat.Flying || row.Ranged, route.Count);
                if (best is { } previous && rank.CompareTo(previous) >= 0)
                    continue;
                best = rank;
                survivalApproach = (row.Target, route.Count > 0 ? route.Peek() : null, route.Count);
            }
        }
        if (plan && currentStrike.Facing is not null && Retain(currentStrike.Target))
            progressed |= survivalPursuit.ObserveStep(currentStrike.Target, player.TilePoint, 0);
        else if (plan && survivalPlanFrom == player.TilePoint && survivalJob is not { IsShellApproach: true })
            progressed |= survivalPursuit.ObserveStep(survivalApproach?.Target, player.TilePoint,
                survivalApproach?.Distance ?? int.MaxValue);
        bool approach = needsApproach && survivalApproach is { Next: Point nextTile } nextApproach
            && survivalPlanFrom == player.TilePoint
            && pursuitReady.Any(row => ReferenceEquals(row.Target, nextApproach.Target))
            && AttackPassable(nextTile) is { } nextBody && survivalActors.TryGetValue(nextApproach.Target, out var approachThreat)
            && MineSurvivalSpacing.SafeEngagementStep(body, nextBody, approachThreat.Body, survivalThreats, AttackPassable,
                EngagementGround(nextApproach.Target), ordinarySword);

        var shellReady = survivalShellAuthorized && canSampleLadder && player.health > mineSurvival.MinHealth
            && !mineSurvival.EngagementExhausted && currentStrike.Facing is null && !waitForInvulnerability
            ? candidates.Where(row => row.Guarded && !survivalUnreachedShells.Contains(row.Target)
                && !MineSurvivalSpacing.MovingAway(body, row.Threat) && survivalShellPickaxe.CanApproach(location, player, row.Target)
                && !candidates.Any(other => !ReferenceEquals(other.Target, row.Target)
                    && (other.Urgency == 0 || !other.Guarded && other.Gap <= 96 * 96
                        && MineSurvivalSpacing.LineOpen(body, other.Body, Passable)
                        || other.Threat.Flying && MineSurvivalSpacing.Nearby(body, other.Threat, clearing: false))))
                .Select(row => row.Target).ToArray() : [];
        var shellAtHand = MineSurvivalSpacing.SafeStep(body, body, survivalThreats)
            ? shellReady.FirstOrDefault(target => MineShellPickaxe.Adjacent(player, target)) : null;
        var shellApproach = shellAtHand is null && !approach && !waitForInvulnerability && survivalPursuit.Remaining > 0
            ? shellReady.Select(target => (Target: target, Path: MineSurvivalSpacing.ShellApproach(playerTile, body, Directions,
                AttackPassable, target.TilePoint, survivalThreats, survivalPursuit.Remaining, survivalPursuit.Visited)))
                .Where(row => row.Path is { Count: > 0 }).OrderBy(row => row.Path!.Count)
                .ThenByDescending(row => ReferenceEquals(row.Target, survivalPursuit.Target)).FirstOrDefault() : default;
        bool shellAction = shellAtHand is not null || shellApproach.Path is not null
            || survivalJob is { IsShellApproach: true } && shellReady.Any(target => ReferenceEquals(target, survivalPursuit.Target));
        if (shellAtHand is not null || shellApproach.Path is { Count: > 0 })
            progressed |= survivalPursuit.ObserveStep(shellAtHand ?? shellApproach.Target, playerTile, shellApproach.Path?.Count ?? 0);
        bool reposition = mineSurvival.Intervening
            && (exposed || shellAction || survivalApproach is { Next: not null } || survivalPursuit.Target is not null)
            && mineSurvival.TrackEngagement(combatNow, progressed);
        if (ladderDefense is { Pending: true, Blockers.Length: > 0 } guarded && !shellAction
            && (slot < 0 || replan && !exposed && survivalWeapon is null && survivalJob is null
                && survivalApproach is null && guarded.Approach is null && guarded.Blockers.All(actor => !actor.isInvincible())))
            guarded.Set("blocked", slot < 0 ? "ladder_weapon_missing" : "ladder_engagement_unreachable");
        bool nearby = exposed || approach || shellAction || currentStrike.Facing is not null || waitForInvulnerability;
        bool clear = !nearby && !survivalActors.Any(row => MineSurvivalSpacing.Nearby(body, row.Value, clearing: true)
            && FlightDanger(row.Key, row.Value));
        var response = mineSurvival.Select(player.health,
            nearby, clear, slot >= 0 || shellAction, now);
        if (response == MineSurvival.Response.Retreat && ladderDefense is { Pending: true } withdrawing)
            withdrawing.Set("ended", mineSurvival.EngagementExhausted ? "combat_stalled" : "mine_health_floor");
        if (survivalWeapon is not null)
        {
            if (response == MineSurvival.Response.Retreat)
                ReleaseSurvivalWeapon();
            else if (player.UsingTool)
                return true; // Let vanilla finish its subsequent damage frames before moving again.
        }

        var strike = response == MineSurvival.Response.Fight && !(urgentPursuit && approach) ? currentStrike : default;
        if (response == MineSurvival.Response.Fight && strike.Facing is null)
        {
            var observed = followUp.Target is null ? candidates.FirstOrDefault() : followUp;
            if (observed.Target is { } blockedTarget)
            {
                static object Box(Rectangle rect) => new { x = rect.X, y = rect.Y, width = rect.Width, height = rect.Height };
                survivalStrikeProbe = new
                {
                    visit_id = visitId, control_epoch = Epoch,
                    target_id = MineWorld.Id(blockedTarget), player_bounds = Box(body), target_bounds = Box(observed.Body),
                    gap_squared = MineSurvivalSpacing.GapSquared(body, observed.Body),
                    line_open = MineSurvivalSpacing.LineOpen(body, observed.Body, AttackPassable),
                    facing = FacingFrom(body, observed.Body), invincible_ms = blockedTarget.invincibleCountdown,
                    miss_fenced = survivalCombat.StalledAt(blockedTarget, playerTile), guarded = observed.Guarded,
                    guarded_contact = guardedContact, player_free = playerFree,
                    steps_left = survivalPursuit.Remaining, visited = survivalPursuit.Visited.Count,
                    can_approach = needsApproach && pursuitReady.Any(row => ReferenceEquals(row.Target, blockedTarget)),
                    planned_steps = survivalApproach?.Distance,
                };
            }
        }

        if (survivalJob is { } current)
        {
            bool unavailable = current.Request.Command == "move_to"
                && (Game1.eventUp || Game1.activeClickableMenu is not null || player.controller is not null
                    || current.IsLadderApproach && (response is not (MineSurvival.Response.Watch or MineSurvival.Response.Hold)
                        || ladderDefense is not { Pending: true } movingDefense || now >= movingDefense.ApproachUntil)
                    || current.IsSurvivalApproach && (response != MineSurvival.Response.Fight || !nearby || waitForInvulnerability
                        || survivalLadderStep && survivalPursuit.Target is Monster pursuing && !OnLadderRoute(pursuing)
                        || (current.IsShellApproach
                            ? !shellReady.Any(target => ReferenceEquals(target, survivalPursuit.Target))
                            : !(survivalPursuit.IsSideStep ? attackable : ready)
                                .Any(row => ReferenceEquals(row.Target, survivalPursuit.Target)
                                    && !MineSurvivalSpacing.MovingAway(body, row.Threat)))
                        || approach && survivalApproach is { } selected
                            && !ReferenceEquals(selected.Target, survivalPursuit.Target)
                            && candidates.Any(row => ReferenceEquals(row.Target, selected.Target) && row.Urgency == 0)
                            && !candidates.Any(row => ReferenceEquals(row.Target, survivalPursuit.Target) && row.Urgency == 0))
                    || current.IsSurvivalClearance && (response != MineSurvival.Response.Fight || approach || current.Elapsed.ElapsedMilliseconds >= 4000));
            bool blocked = false;
            if (!unavailable && current.Route?.pathToEndPoint is { Count: > 0 } path)
            {
                var next = path.Peek();
                var nextBounds = RouteBounds(player, next);
                if (current.IsLadderApproach)
                    blocked = !SafeLadderApproachStep(location, player, next);
                else if (current.IsShellApproach)
                    blocked = AttackPassable(next) is null || !MineSurvivalSpacing.SafeStep(body, nextBounds, survivalThreats);
                else if (current.IsSurvivalApproach && !survivalPursuit.IsSideStep)
                    blocked = AttackPassable(next) is null || survivalPursuit.Target is not Monster approachActor
                        || !survivalActors.TryGetValue(approachActor, out var movingThreat)
                        || !MineSurvivalSpacing.SafeEngagementStep(body, nextBounds, movingThreat.Body, survivalThreats, AttackPassable,
                            EngagementGround(approachActor), ordinarySword);
                else
                    blocked = !RoutePassable(location, player, next) || (current.IsSurvivalClearance
                        ? !MineSurvivalSpacing.SafeClearanceStep(body, nextBounds, survivalThreats)
                        : !MineSurvivalSpacing.SafeStep(body, nextBounds, survivalThreats));
            }
            bool yieldToStrike = strike.Facing is not null;
            if (current.Request.Command == "move_to" && (yieldToStrike || unavailable || blocked))
            {
                if (current.IsSurvivalApproach)
                    survivalPursuit.FinishStep(player.TilePoint == current.Request.Target);
                Finish(current, !yieldToStrike && current.Invoked ? "unknown" : "cancelled",
                    yieldToStrike ? "dodge_yielded_to_strike" : "mine_survival_route_changed");
            }
            else if (current.Request.Command == "move_to")
            {
                FollowRoute(current, player);
                if (current.Route is not null)
                    return true;
                bool arrived = player.TilePoint == current.Request.Target;
                if (current.IsShellApproach && survivalPursuit.Target is Monster unreached
                    && (!arrived || survivalPursuit.Remaining <= 0 && !MineShellPickaxe.Adjacent(player, unreached)))
                    survivalUnreachedShells.Add(unreached);
                if (current.IsSurvivalApproach)
                    survivalPursuit.FinishStep(arrived);
                Finish(current, arrived ? "succeeded" : "failed", "dodge_finished");
            }
            else
            {
                TickMining(current, location, player);
                return true;
            }
        }
        bool foodHandling = false;
        bool canStartFood = wantsFood && !exposed && !ranged.Any()
            && response != MineSurvival.Response.Retreat && playerFree && active is null;
        TickMineSurvivalFood(location, player, elapsed, canStartFood && !mineSurvival.Intervening ? Epoch + 1 : Epoch,
            mineSurvival.FoodTarget, canStartFood, ref foodHandling);
        if (foodHandling)
        {
            if (mineSurvival.Interrupt(null))
                AdvanceSurvivalEpoch();
            mineSurvival.Set("recovering", "mine_survival_food");
            return true;
        }

        if (response is MineSurvival.Response.Watch or MineSurvival.Response.Hold && playerFree && active is null
            && ladderDefense is { Pending: true, Approach: Point staging } stagingDefense
            && now < stagingDefense.ApproachUntil && stagingDefense.ApproachSteps < MineLadderRoutes.MaxPrefix
            && MineLadderRoutes.Distance(playerTile, staging) == 1 && SafeLadderApproachStep(location, player, staging))
        {
            stagingDefense.ApproachSteps++;
            stagingDefense.Approach = null;
            stagingDefense.CheckAt = 0;
            stagingDefense.Set("engaging", null);
            StartSurvivalMove(location, player, new Stack<Point>([staging]), clearance: false, ladderApproach: true);
            return true;
        }
        if (response == MineSurvival.Response.Watch && (!mineSurvival.Intervening || !player.UsingTool))
        {
            survivalWeapon = null;
            if (mineSurvival.Calm(Epoch + 1))
            {
                AdvanceSurvivalEpoch();
                survivalRejectedExit = null;
                ResetSurvivalEngagement();
            }
            return false;
        }

        // A confirmed, already-requested exit is also a survival action. Let it settle.
        if (active is { Request.Command: "mine_transition", Mining.DestinationLevel: 0 })
            return false;
        if (mineSurvival.Interrupt(active?.Request.Id))
        {
            if (active is { } interrupted)
            {
                // A path controller can cross the tile threshold before its
                // waypoint is reached. Keep the selected threat if halting the
                // uninvoked mining approach leaves us on the previous tile.
                if (response == MineSurvival.Response.Fight && approach && survivalApproach is { Target: { } engagedThreat }
                    && previousTile is Point from
                    && !engagedThreat.isGlider.Value && interrupted.Mining is { } mining
                    && interrupted.Route?.pathToEndPoint is { Count: > 0 } path && path.Peek() == playerTile
                    && UninvokedMiningField(interrupted, "unknown", "mine_survival_interrupted") == "node_strike")
                    survivalPursuit.RememberBoundary(engagedThreat, mining.Visit, from, playerTile, engagedThreat.TilePoint,
                        body, engagedThreat.GetBoundingBox());
                Finish(interrupted, MayHaveEffect(interrupted) || interrupted.RouteAttempts != 0
                    ? "unknown" : "cancelled", "mine_survival_interrupted");
            }
            AdvanceSurvivalEpoch();
        }
        if (response == MineSurvival.Response.Fight && survivalPursuit.Target is null)
            mineSurvival.TrackEngagement(combatNow, progressed: false);

        if (response is MineSurvival.Response.Watch or MineSurvival.Response.Hold)
        {
            mineSurvival.Set("rechecking", "waiting_for_clearance");
            return true;
        }
        if (!playerFree)
        {
            mineSurvival.Set("blocked", "player_busy");
            return true;
        }
        if (response == MineSurvival.Response.Fight && waitForInvulnerability)
        {
            mineSurvival.Set("defending", "waiting_for_target_invulnerability");
            return true;
        }

        if (response == MineSurvival.Response.Retreat && now >= survivalRetryAt && MineWorld.Visit(location) is { } visit)
        {
            var exit = MineWorld.Transitions(location)
                .Where(entry => entry.Kind == "exit" && entry.Destination == 0 && entry.Id != survivalRejectedExit)
                .Select(entry => (Entry: entry, Path: FindRoute(location, player, entry.Tile, adjacent: true,
                    blockedByThreat: tile => SurvivalTileOccupied(player, tile))))
                .Where(candidate => candidate.Path is not null).OrderBy(candidate => candidate.Path!.Count).FirstOrDefault();
            if (exit.Entry is { } portal)
            {
                StartSurvivalRetreat(location, player, visit, portal);
                return true;
            }
            survivalRetryAt = now + 150;
        }

        var close = survivalThreats.Any(threat => MineSurvivalSpacing.GapSquared(body, threat.Sweep) <= 24 * 24);
        var stalled = response == MineSurvival.Response.Fight && strike.Target is null && !approach
            ? attackable.FirstOrDefault(row => survivalCombat.StalledAt(row.Target, player.TilePoint)
                && !MineSurvivalSpacing.MovingAway(body, row.Threat)
                && FacingFrom(body, row.Body) is not null)
            : default;
        Monster? sidestepTarget = stalled.Target;
        Rectangle sidestepBody = stalled.Body;
        if (sidestepTarget is null && response == MineSurvival.Response.Fight && strike.Target is null && !approach
            && followUp.Target is { } missedTarget && !followUp.Guarded && !missedTarget.isInvincible()
            && !MineSurvivalSpacing.MovingAway(body, followUp.Threat)
            && !candidates.Any(row => !ReferenceEquals(row.Target, missedTarget) && row.Urgency <= 1))
        {
            sidestepTarget = missedTarget;
            sidestepBody = followUp.Body;
        }
        if (sidestepTarget is { } movingTarget && survivalPursuit.Remaining > 0
            && !survivalThreats.Any(threat => body.Intersects(threat.Sweep))
            && MineSurvivalSpacing.LateralStand(player.TilePoint, body, Directions, AttackPassable,
                sidestepBody, survivalThreats, survivalPursuit.Visited,
                from => FacingFrom(from, sidestepBody) is not null) is Point side
            && survivalCombat.CanStrikeAt(movingTarget, side))
        {
            mineSurvival.MarkRepositioned();
            survivalPursuit.Select(movingTarget, movingTarget.Health);
            survivalPursuit.StartStep(player.TilePoint, side, distance: 0);
            survivalPlanAt = 0;
            survivalLadderStep = OnLadderRoute(movingTarget);
            StartSurvivalMove(location, player, new Stack<Point>([side]), clearance: false, approach: true);
            return true;
        }

        if (strike is { Target: { } target, Facing: int facing } && At(player.Items, slot) is MeleeWeapon blade)
        {
            survivalPursuit.Select(target, target.Health);
            if (OnLadderRoute(target))
                ladderDefense!.Set("engaging", null);
            mineSurvival.Set("defending", "native_swing_requested");
            survivalWeapon = blade;
            player.faceDirection(facing);
            player.CurrentToolIndex = slot;
            player.lastClick = strike.Body.Center.ToVector2();
            survivalCombat.Start(location, player, blade, target, now);
            player.BeginUsingTool();
            // Normal local BeginUsingTool invokes the native start synchronously.
            // Back off only if a request fails to start an animation.
            if (!player.UsingTool)
                survivalRetrySwingAt = now + 150;
            return true;
        }
        if (response == MineSurvival.Response.Fight && shellAtHand is { } crab
            && MineSurvivalSpacing.SafeStep(player.GetBoundingBox(), player.GetBoundingBox(), survivalThreats))
        {
            if (survivalShellPickaxe.TryNearbyStrike(location, player, crab, Epoch))
            {
                survivalPursuit.Select(crab, crab.Health);
                if (OnLadderRoute(crab))
                    ladderDefense!.Set("engaging", null);
                mineSurvival.Set("defending", "native_shell_pickaxe_requested");
                return true;
            }
            survivalUnreachedShells.Add(crab);
        }
        if (response == MineSurvival.Response.Fight && approach && survivalPursuit.Remaining > 0
            && survivalApproach is { Next: Point approachTile } pursuit)
        {
            survivalPursuit.Select(pursuit.Target, pursuit.Target.Health);
            survivalPursuit.StartStep(player.TilePoint, approachTile, pursuit.Distance);
            survivalPlanAt = 0;
            survivalLadderStep = OnLadderRoute(pursuit.Target);
            if (survivalLadderStep)
                ladderDefense!.Set("engaging", null);
            StartSurvivalMove(location, player, new Stack<Point>([approachTile]), clearance: false, approach: true);
            return true;
        }
        if (response == MineSurvival.Response.Fight && shellApproach is { Target: { } shell, Path: { Count: > 0 } shellPath }
            && survivalPursuit.Remaining > 0 && Array.IndexOf(Directions, shellPath.Peek() - player.TilePoint) >= 0
            && AttackPassable(shellPath.Peek()) is { } nextPose
            && MineSurvivalSpacing.SafeStep(player.GetBoundingBox(), nextPose, survivalThreats))
        {
            survivalPursuit.Select(shell, shell.Health);
            var next = shellPath.Peek();
            survivalPursuit.StartStep(player.TilePoint, next, shellPath.Count);
            survivalPlanAt = 0;
            survivalLadderStep = OnLadderRoute(shell);
            if (survivalLadderStep)
                ladderDefense!.Set("engaging", null);
            StartSurvivalMove(location, player, new Stack<Point>([next]), clearance: false, approach: true, shellApproach: true);
            return true;
        }
        bool evade = close || response == MineSurvival.Response.Dodge
            || response == MineSurvival.Response.Retreat && immediate;
        Point? dodge = evade ? MineSurvivalSpacing.BestStep(body, Directions.Select(direction => player.TilePoint + direction)
            .Where(tile => InBounds(location, tile) && RoutePassable(location, player, tile))
            .Select(tile => (tile, RouteBounds(player, tile))), survivalThreats) : null;
        if (dodge is { } destination)
        {
            StartSurvivalMove(location, player, new Stack<Point>([destination]), clearance: false);
            return true;
        }
        if (!evade && response == MineSurvival.Response.Fight)
        {
            if (reposition && survivalApproach is null)
            {
                var route = MineSurvivalSpacing.ClearanceRoute(player.TilePoint, body, Directions,
                    tile => survivalPursuit.Visited.Contains(tile) ? null : Passable(tile), survivalThreats);
                if (route is { Count: > 0 } && route.Count <= survivalPursuit.Remaining)
                {
                    mineSurvival.MarkRepositioned();
                    survivalPursuit.StartClearance(player.TilePoint, route.Count);
                    survivalPlanAt = 0;
                    StartSurvivalMove(location, player, route, clearance: true);
                    return true;
                }
            }
            mineSurvival.Set("defending", survivalPursuit.Remaining == 0
                ? "engagement_step_limit" : "engagement_route_unavailable");
            return true;
        }
        mineSurvival.Set("blocked", response == MineSurvival.Response.Retreat
            ? mineSurvival.EngagementExhausted ? "combat_stalled_exit_unreachable" : "mine_exit_unreachable"
            : "dodge_unreachable");
        return true;
    }

    private void StartSurvivalMove(GameLocation location, Farmer player, Stack<Point> path, bool clearance, bool approach = false,
        bool ladderApproach = false, bool shellApproach = false)
    {
        var move = new Job(SurvivalRequest(location, path.Last(), "move_to", null))
            { IsSurvival = true, IsSurvivalClearance = clearance, IsSurvivalApproach = approach,
                IsLadderApproach = ladderApproach, IsShellApproach = shellApproach };
        survivalJob = move;
        mineSurvival.Set(ladderApproach && !mineSurvival.Intervening ? "watching" : approach || ladderApproach ? "defending" : "evading",
            approach ? "approaching_threat" : clearance ? "making_space" : null);
        if (!approach && !ladderApproach)
            survivalCombat.Evade();
        StartRoute(move, location, player, path);
    }

    private Request SurvivalRequest(GameLocation location, Point target, string command, string? args)
        => new(mineSurvival.Owner!, Guid.NewGuid().ToString("N"), mineSurvival.Session!, Epoch,
            command, location.NameOrUniqueName, target, null, null, null, null, args);

    private void StartSurvivalRetreat(GameLocation location, Farmer player, string visit, MineWorld.Transition portal)
    {
        var args = new JObject { ["destination_level"] = 0, ["visit_id"] = visit, ["target_id"] = portal.Id };
        var job = new Job(SurvivalRequest(location, portal.Tile, "mine_transition", args.ToString(Newtonsoft.Json.Formatting.None)))
            { IsSurvival = true };
        survivalJob = job;
        mineSurvival.Set("retreating", mineSurvival.EngagementExhausted ? "combat_stalled" : null);
        TickMining(job, location, player);
    }
}
