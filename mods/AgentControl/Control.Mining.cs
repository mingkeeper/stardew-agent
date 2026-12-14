using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Monsters;
using StardewValley.Tools;

namespace AgentControl;

internal sealed partial class Control
{
    private sealed class MiningJob(GameLocation location, Farmer player, string visit, string targetId)
    {
        public GameLocation Location { get; } = location;
        public string Visit { get; } = visit;
        public long FarmerId { get; } = player.UniqueMultiplayerID;
        public string TargetId { get; } = targetId;
        public Dictionary<(string Id, int Quality), int> Before { get; } = MiningInventory(player);
        public HashSet<Guid> OriginalDrops { get; } = location.debris.Select(location.debris.GuidOf).ToHashSet();
        public Dictionary<Debris, Guid> NodeDrops { get; } = new();
        public StardewValley.Object? Node { get; set; }
        public bool NodeBroken { get; set; }
        public Monster? Monster { get; set; }
        public MeleeWeapon? ActiveWeapon { get; set; }
        public Debris? Drop { get; set; }
        public Guid DropId { get; set; }
        public Item? ExpectedDrop { get; set; }
        public int DropQuantity { get; set; }
        public int DropBaseline { get; set; }
        public int RemainingChunks { get; set; }
        public bool DropIsBatch { get; set; }
        public Point? DestinationTile { get; set; }
        public Point EffectTile { get; set; }
        public int Hits { get; set; }
        public int Dodges { get; set; }
        public long NextAction { get; set; }
        public long NextPathAttempt { get; set; }
        public long? SettlingUntil { get; set; }
        public MineWorld.Transition? ApproachedDownLadder { get; set; }
        public NativeLadderWarp? LadderWarp { get; set; }
        public LocationRequest? PendingWarp { get; set; }
        public IsolationRoute? IsolatedRoute { get; set; }
        public EngagementNodeRoute? EngagementRoute { get; set; }
        public LadderRoute? LadderRoute { get; set; }
        public MineTargetRoute? TargetRoute { get; set; }
        public bool NodeApproachVerified { get; set; }
        public int? DestinationLevel { get; set; }
        public IClickableMenu? TransitionMenu { get; set; }
        public RewardClaim? Reward { get; set; }

        public void ReleaseWeapon(GameLocation location, Farmer player)
        {
            if (ActiveWeapon is not null && ReferenceEquals(location, Location)
                && ReferenceEquals(player.CurrentTool, ActiveWeapon) && player.UsingTool)
                player.completelyStopAnimatingOrDoingAction();
        }

        public object Evidence(GameLocation current, Farmer player)
        {
            if (Reward is not null)
                return Reward.Evidence(current, player);
            var gains = MiningInventory(player)
                .Select(pair => new { item_id = pair.Key.Id, quality = pair.Key.Quality, quantity = pair.Value - Before.GetValueOrDefault(pair.Key) })
                .Where(item => item.quantity > 0).ToArray();
            var currentVisit = MineWorld.Visit(current);
            IEnumerable<KeyValuePair<Debris, Guid>> tracked = Drop is { } target ? [new(target, DropId)] : NodeDrops;
            if (!ReferenceEquals(current, Location) || currentVisit != Visit || player.UniqueMultiplayerID != FarmerId)
                tracked = [];
            var batches = tracked
                .Select(pair => (Id: pair.Value, Pickup: Collected(pair.Key, pair.Value)))
                .Where(entry => entry.Pickup is not null)
                .Select(entry => new { drop_id = entry.Id.ToString("N"), item_id = entry.Pickup!.ItemId,
                    quality = entry.Pickup.Quality, quantity = entry.Pickup.Quantity }).ToArray();
            var verified = batches.GroupBy(item => (item.item_id, item.quality))
                .Select(group => new { group.Key.item_id, group.Key.quality, quantity = group.Sum(item => item.quantity) }).ToArray();
            bool? nodePresent = Node is null ? null : ReferenceEquals(MineWorld.Node(Location, EffectTile), Node);
            return new
            {
                floor = MineWorld.Floor(current), visit_id = currentVisit,
                position = Navigation.Reference(current.NameOrUniqueName, player.TilePoint),
                health = player.health, stamina = player.Stamina, hits = Hits, dodges = Dodges,
                target_id = TargetId,
                node_present = nodePresent,
                remaining_durability = nodePresent == true ? Math.Max(0, Node!.MinutesUntilReady) : nodePresent == false && NodeBroken ? 0 : (int?)null,
                drop_present = Drop is null ? (bool?)null : current.debris.Contains(Drop),
                monster = Monster is null ? null : new { id = TargetId, health = Math.Max(0, Monster.Health), present = current.characters.Contains(Monster) },
                picked_up = verified, pickup_batches = batches, inventory_gains = gains,
                ground = ReferenceEquals(current, Location) ? BackpackPickup.ObserveDrops(current, player)
                    .Where(entry => Drop is not null ? entry.DropId.ToString("N") == TargetId
                        : Node is not null ? NodeDrops.ContainsValue(entry.DropId)
                        : !OriginalDrops.Contains(entry.DropId) && Vector2.DistanceSquared(entry.Tile.ToVector2(), EffectTile.ToVector2()) <= 16)
                    .Select(entry => entry.Snapshot(current)).ToArray() : [],
            };
        }

        public bool WaitingForNodeDrops(long now, bool guarded)
        {
            SettlingUntil ??= now + 1200;
            if (!guarded || now < NextAction)
                return now < SettlingUntil;
            return now < SettlingUntil && Location.debris.Any(drop =>
                NodeDrops.TryGetValue(drop, out var id) && drop.Chunks.Count > 0 && Location.debris.GuidOf(drop) == id
                && drop.debrisType.Value is Debris.DebrisType.OBJECT or Debris.DebrisType.RESOURCE);
        }

        public MineWorld.Pickup? Collected(Debris drop, Guid id)
        {
            var pickup = MineWorld.Collected(drop, id, Visit, FarmerId);
            if (Drop != drop)
                return pickup;
            return pickup is not null && ExpectedDrop is { } expected && pickup.ItemId == expected.QualifiedItemId
                && pickup.Quality == expected.Quality && pickup.Quantity > DropBaseline
                ? pickup with { Quantity = pickup.Quantity - DropBaseline } : null;
        }
    }

    private sealed class NativeLadderWarp(LocationRequest request, GameLocation? destination, int level, Farmer farmer)
    {
        public GameLocation? Destination { get; private set; } = destination;
        public Farmer Farmer { get; } = farmer;
        public string? ArrivalVisit { get; private set; }

        public void Capture()
        {
            Release();
            // Vanilla calls OnWarp after assigning both locations, before clearing its request.
            if (ReferenceEquals(Game1.locationRequest, request) && request.Location is MineShaft arrived
                && (Destination is null ? Game1.IsClient && request.Name == MineShaft.GetLevelName(level)
                    : ReferenceEquals(arrived, Destination))
                && request.IsRequestFor(arrived) && MineWorld.Floor(arrived) == level
                && ReferenceEquals(Game1.currentLocation, arrived) && ReferenceEquals(Game1.player, Farmer)
                && ReferenceEquals(Farmer.currentLocation, arrived) && !Game1.isWarping)
            {
                Destination = arrived;
                ArrivalVisit = MineWorld.Visit(arrived);
            }
        }

        public void Release() => request.OnWarp -= Capture;
    }

    private static void BindNativeLadder(MiningJob action, Farmer player)
    {
        if (!Game1.isWarping || Game1.locationRequest is not { } request || action.DestinationLevel is not int level
            || !ReferenceEquals(Game1.currentLocation, action.Location) || MineWorld.Visit(action.Location) != action.Visit)
            return;
        // A farmhand's local placeholder may be absent or replaced by the
        // server. Bind the exact native request now and its map in OnWarp.
        if (Game1.IsClient
                ? request.IsStructure || request.Name != MineShaft.GetLevelName(level)
                : request.Location is not MineShaft destination || ReferenceEquals(action.Location, destination)
                    || MineWorld.Floor(destination) != level || !request.IsRequestFor(destination))
            return;

        action.PendingWarp = request;
        action.LadderWarp = new NativeLadderWarp(request, Game1.IsClient ? null : request.Location, level, player);
        request.OnWarp += action.LadderWarp.Capture;
    }

    private void SettleMineLadderArrival(string? session)
    {
        if (active is not { Invoked: true, Request.Command: "mine_transition",
                Mining: { ApproachedDownLadder: { Kind: "ladder_down" } ladder,
                    LadderWarp: { ArrivalVisit: { } visit } warp } action } job
            || job.Request.Session != session || job.Request.Epoch != Epoch
            || Game1.isWarping || Game1.locationRequest is not null
            || Game1.currentLocation is not { } location || !ReferenceEquals(location, warp.Destination)
            || Game1.player is not { } player || !ReferenceEquals(player, warp.Farmer)
            || player.UniqueMultiplayerID != action.FarmerId || !ReferenceEquals(player.currentLocation, location)
            || !InBounds(location, player.TilePoint)
            || mineSurvival.Active && !mineSurvival.Owns(job.Request.Owner, job.Request.Session, action.FarmerId)
            || MineWorld.Floor(location) != ladder.Destination || visit == action.Visit || visit != MineWorld.Visit(location))
            return;

        Finish(job, "succeeded", "mine_arrived", receiptEpoch: job.Request.Epoch);
    }

    private static Dictionary<(string Id, int Quality), int> MiningInventory(Farmer player)
        => player.Items.Where(item => item is not null).GroupBy(item => (item.QualifiedItemId, item.Quality))
            .ToDictionary(group => group.Key, group => group.Sum(item => item.Stack));

    private string? UninvokedMiningField(Job job, string status, string reason)
    {
        // Walking may affect inventory even if this job never invoked its native tool.
        bool rejectedNodeRoute = status == "failed" && job.Request.Command == "mine_node"
            && reason is "mine_engagement_route_unverified" or "mine_ladder_route_unverified" or "mine_target_route_unverified";
        if ((!rejectedNodeRoute && reason != "mine_survival_interrupted")
            || job.Request.Command is not ("mine_node" or "mine_scythe" or "mine_transition")
            || job.Invoked || job.NavigationInvoked || job.Mining is not { } mine
            || Game1.isWarping || Game1.currentLocation is not { } location
            || Game1.player is not { UsingTool: false } farmer
            || !ReferenceEquals(mine.Location, location) || mine.FarmerId != farmer.UniqueMultiplayerID
            || mine.Visit != MineWorld.Visit(location))
            return null;
        return job.Request.Command switch
        {
            "mine_node" when mine is { Hits: 0, Node: { } node }
                && ReferenceEquals(node, MineWorld.Node(location, job.Request.Target))
                && (!rejectedNodeRoute || (reason == "mine_engagement_route_unverified"
                    ? SameUnstruckEngagement(job, mine, location, farmer, node)
                    : SameUnstruckCertifiedApproach(job, mine, location, farmer, node, reason))) => "node_strike",
            "mine_scythe" when SameUnswungWeed(job, location, farmer) => "scythe_swing",
            "mine_transition" when status == "unknown"
                && SameUnenteredDownLadder(job, mine, location, farmer) => "ladder_transition",
            _ => null,
        };
    }

    private bool SameUnstruckEngagement(Job job, MiningJob mine, GameLocation location, Farmer farmer, StardewValley.Object node)
    {
        var route = mine.EngagementRoute;
        if (route is null)
        {
            // A moving actor can invalidate a genuine offer before the first step.
            // Bind it for the rejection receipt only, never for walking or striking.
            if (offeredEngagement is not { } offer || farmer.TilePoint != offer.Start
                || job.Route is not null || job.RouteAttempts != 0 || job.Traversed.Count != 0
                || job.Request.ActionArgs is not { } json || JObject.Parse(json) is not { } args
                || !ReadInt(args["max_hits"], out int hits) || hits != 1 || args["isolated_route"] is not null
                || !JToken.DeepEquals(args["engagement_route"], EngagementEvidence(offer)))
                return false;
            route = offer;
        }
        return ReferenceEquals(active, job) && job.Request.Epoch == Epoch && job.Request.Map == location.NameOrUniqueName
            && job.Scythe is null && Game1.locationRequest is null && farmer.controller is null
            && mine is { ActiveWeapon: null, NodeBroken: false, NextAction: 0, SettlingUntil: null }
            && ReferenceEquals(route.Location, location) && route.Visit == mine.Visit && route.Epoch == Epoch
            && route.Plan.Target == job.Request.Target && mine.EffectTile == job.Request.Target
            && route.Stones is [{ } first, ..] && ReferenceEquals(first.Node, node) && first.Durability == node.MinutesUntilReady
            && mine.TargetId == MineWorld.Id(node)
            && MineWorld.FirstPickaxe(farmer) is { } current && ReferenceEquals(current.Tool, route.Tool);
    }

    private bool SameUnstruckCertifiedApproach(Job job, MiningJob mine, GameLocation location, Farmer farmer,
        StardewValley.Object node, string reason)
    {
        var target = job.Request.Target;
        if (!ReferenceEquals(active, job) || job.Request.Epoch != Epoch || job.Request.Map != location.NameOrUniqueName
            || job.Scythe is not null || Game1.locationRequest is not null || SpecialWorld.Transitioning
            || Game1.globalFade || Game1.afterFade is not null
            || farmer.controller is not null || farmer.isEating || Game1.eventUp || Game1.dialogueUp
            || Game1.activeClickableMenu is not null || Game1.overlayMenu is not null || Game1.nextClickableMenu is { Count: > 0 }
            || mine is not { NodeApproachVerified: true, ActiveWeapon: null, NodeBroken: false, NextAction: 0, SettlingUntil: null,
                DestinationLevel: null, TransitionMenu: null, LadderWarp: null }
            || mine.EffectTile != target || mine.TargetId != MineWorld.Id(node)
            || MineWorld.FirstPickaxe(farmer) is not { } current)
            return false;

        bool SameBinding(GameLocation routeLocation, string visit, int epoch, Point tile, StardewValley.Object? stone, int? durability, Item? tool)
            => ReferenceEquals(routeLocation, location) && visit == mine.Visit && epoch == Epoch && tile == target
                && ReferenceEquals(stone, node) && durability == node.MinutesUntilReady && ReferenceEquals(tool, current.Tool);

        return reason switch
        {
            "mine_ladder_route_unverified" when mine.LadderRoute is { Clearance: { Kind: "stone" } first } ladder
                => SameBinding(ladder.Location, ladder.Visit, ladder.Epoch, first.Target, first.Obstacle, first.Durability, first.Tool),
            "mine_target_route_unverified" when mine.TargetRoute is { Clearance: { Kind: "stone" } first } route
                => SameBinding(route.Location, route.Visit, route.Epoch, first.Target, first.Obstacle, first.Durability, first.Tool),
            "mine_target_route_unverified" when mine.TargetRoute is { Clearance: null } route
                => SameBinding(route.Location, route.Visit, route.Epoch, route.Target.Tile, route.Target.Node, route.Target.Durability, route.Tool)
                    && route.Target.ItemId == node.QualifiedItemId,
            _ => false,
        };
    }

    private static bool SameUnenteredDownLadder(Job job, MiningJob mine, GameLocation location, Farmer farmer)
        => mine is { ApproachedDownLadder: { Kind: "ladder_down" } ladder, DestinationLevel: null, TransitionMenu: null }
            && ladder.Id == mine.TargetId && ladder.Tile == job.Request.Target
            && MineWorld.Floor(location) is int floor && floor is > 0 and < 120 && ladder.Destination == floor + 1
            && job.Request.ActionArgs is { } raw && ReadInt(JObject.Parse(raw)["destination_level"], out int destination)
            && destination == ladder.Destination
            && Game1.locationRequest is null && !SpecialWorld.Transitioning && !Game1.globalFade
            && Game1.fadeToBlackAlpha <= 0 && Game1.afterFade is null
            && !Game1.eventUp && !Game1.dialogueUp && farmer.controller is null
            && Game1.activeClickableMenu is null && Game1.overlayMenu is null && Game1.nextClickableMenu is { Count: 0 }
            && MineWorld.Transitions(location).Contains(ladder);

    private void TickMining(Job job, GameLocation location, Farmer player)
    {
        var request = job.Request;
        var args = JObject.Parse(request.ActionArgs!);
        if (args["target_route"] is not null && (request.Command is not ("mine_node" or "mine_scythe" or "mine_reward")
            || args["ladder_route"] is not null || args["engagement_route"] is not null || args["isolated_route"] is not null))
        {
            Finish(job, "failed", "mine_target_route_unverified");
            return;
        }
        int minHealth = 0, timeout = 25;
        if (request.Command == "mine_engage" && (!ReadInt(args["min_health"], out minHealth) || minHealth is < 1 or > 999
            || !ReadInt(args["timeout_seconds"], out timeout) || timeout is < 1 or > 25))
        {
            Finish(job, "failed", "invalid_combat_limits");
            return;
        }
        if (Game1.isWarping || !InBounds(location, player.TilePoint))
        {
            if (job.Elapsed.Elapsed.TotalSeconds >= timeout)
                Finish(job, job.Invoked ? "unknown" : "failed", request.Command == "mine_engage" ? "combat_timeout" : "mine_action_timeout");
            return;
        }
        if (job.Mining is null)
        {
            if (ReadId(args["visit_id"]) is not { } visit || ReadId(args["target_id"]) is not { } id
                || visit != MineWorld.Visit(location) || request.Map != location.NameOrUniqueName)
            {
                Finish(job, "failed", "stale_mine_visit");
                return;
            }
            if (MineWorld.Floor(location) is not { } floor || request.Command != "mine_transition" && floor == 0)
            {
                Finish(job, "failed", "mine_floor_required");
                return;
            }
            job.Mining = new MiningJob(location, player, visit, id) { EffectTile = request.Target };
            job.NavigationBefore = job.Mining.Evidence(location, player);
        }
        var action = job.Mining;
        if (action.DestinationLevel is { } destination
            && (!ReferenceEquals(location, action.Location) || MineWorld.Visit(location) != action.Visit))
        {
            bool expectedFloor = MineWorld.Floor(location) == destination;
            bool arrived = expectedFloor && action.ApproachedDownLadder is null;
            Finish(job, arrived ? "succeeded" : "unknown",
                arrived ? "mine_arrived" : expectedFloor ? "mine_arrival_unverified" : "unexpected_floor");
            return;
        }

        if (!ReferenceEquals(location, action.Location) || MineWorld.Visit(location) != action.Visit
            || player.UniqueMultiplayerID != action.FarmerId)
        {
            Finish(job, job.Invoked ? "unknown" : "failed", "stale_mine_visit");
            return;
        }

        if (request.Command == "mine_engage")
        {
            EngageMineMonster(job, action, location, player, minHealth, timeout);
            return;
        }

        if (job.Scythe is { } swing && !player.UsingTool)
        {
            FinishMineScythe(job, location, swing);
            return;
        }

        if (job.Elapsed.ElapsedMilliseconds >= 25000)
        {
            if (action.Drop is not null && Guid.TryParseExact(action.TargetId, "N", out Guid id))
                FinishMinePickup(job, action, location, player, id, "mine_action_timeout");
            else
                Finish(job, job.Invoked ? "unknown" : "failed", "mine_action_timeout");
            return;
        }
        if (action.DestinationLevel is not null)
        {
            CompleteMineTransition(job, action, location);
            return;
        }
        if (request.Command == "mine_reward")
        {
            ClaimMineReward(job, action, location, player, args);
            return;
        }
        if (Game1.activeClickableMenu is not null || Game1.eventUp || player.controller is not null)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (!player.CanMove || player.UsingTool || Game1.isWarping)
            return;

        switch (request.Command)
        {
            case "mine_node":
                MineNode(job, action, location, player, args);
                break;
            case "mine_pickup":
                MinePickup(job, action, location, player);
                break;
            case "mine_transition":
                MineTransition(job, action, location, player, args);
                break;
            case "mine_scythe":
                MineScythe(job, action, location, player, args);
                break;
        }
    }

    private bool ApproachMine(Job job, MiningJob action, GameLocation location, Farmer player, Point tile, bool adjacent)
    {
        if (action.DestinationTile != tile)
        {
            ReleaseRoute(job);
            job.RouteAttempts = 0;
            action.DestinationTile = tile;
        }
        if (FollowRoute(job, player))
            return false;
        if (action.EngagementRoute is { } engagementRoute
            ? player.TilePoint == (engagementRoute.Plan.Path.Length == 0 ? engagementRoute.Start : engagementRoute.Plan.Path[^1])
            : adjacent ? Array.IndexOf(Directions, tile - player.TilePoint) >= 0 : tile == player.TilePoint)
            return true;
        bool combat = action.Monster is not null;
        if (combat && Environment.TickCount64 < action.NextPathAttempt)
            return false;
        if (++job.RouteAttempts > 3 || (action.EngagementRoute is { } engagement
                ? new Stack<Point>(engagement.Plan.Path.Skip(Array.IndexOf(engagement.Plan.Path, player.TilePoint) + 1).Reverse())
                : FindRoute(location, player, tile, adjacent, blockedByThreat: job.IsSurvival ? next => SurvivalTileOccupied(player, next) : null))
            is not { Count: > 0 } path)
        {
            if (combat)
            {
                job.RouteAttempts = 0;
                action.NextPathAttempt = Environment.TickCount64 + 200;
            }
            else
                Finish(job, "failed", "unreachable");
            return false;
        }
        StartRoute(job, location, player, path);
        return false;
    }

    private static int FaceTile(Farmer player, Point tile)
    {
        Point delta = tile - player.TilePoint;
        int facing = Math.Abs(delta.X) > Math.Abs(delta.Y) ? (delta.X > 0 ? 1 : 3) : (delta.Y > 0 ? 2 : 0);
        player.faceDirection(facing);
        return facing;
    }

    private void MineNode(Job job, MiningJob action, GameLocation location, Farmer player, JObject args)
    {
        if (!ReadInt(args["max_hits"], out int limit) || limit is < 1 or > 12)
        {
            Finish(job, "failed", "invalid_hit_limit");
            return;
        }
        var tile = job.Request.Target;
        var node = MineWorld.Node(location, tile);
        if (node is null && action.NodeBroken)
        {
            if (!action.WaitingForNodeDrops(Environment.TickCount64, mineSurvival.Active))
                Finish(job, "succeeded", "node_broken");
            return;
        }
        if (node is null || MineWorld.Id(node) != action.TargetId || action.Node is { } original && !ReferenceEquals(node, original))
        {
            Finish(job, job.Invoked ? "unknown" : "failed", "node_changed");
            return;
        }
        if (action.Node is null)
        {
            action.Node = node;
            job.NavigationBefore = action.Evidence(location, player);
        }
        if (action.Hits >= limit)
        {
            Finish(job, "partial", "hit_limit");
            return;
        }
        if (Environment.TickCount64 < action.NextAction)
            return;
        if (MineWorld.FirstPickaxe(player) is not { } selected)
        {
            Finish(job, "failed", "pickaxe_missing");
            return;
        }
        var (slot, pickaxe) = selected;
        if (args["isolated_route"] is { } proof && (!NativeIsolationObject(node)
                || pickaxe.GetType() != typeof(Pickaxe) || !VerifyIsolatedNodeRoute(job, action, location, player, proof)))
        {
            Finish(job, job.Invoked ? "unknown" : "failed", "mine_isolated_route_unverified");
            return;
        }
        var engagement = args["engagement_route"];
        if (engagement is not null && (limit != 1 || args["isolated_route"] is not null
                || !VerifyEngagementNodeRoute(job, action, location, player, engagement)))
        {
            Finish(job, job.Invoked ? "unknown" : "failed", "mine_engagement_route_unverified");
            return;
        }
        if (!pickaxe.isEfficient.Value && player.Stamina < Math.Max(0, 2 - player.MiningLevel * 0.1f))
        {
            Finish(job, "failed", "energy_low");
            return;
        }
        if (args["ladder_route"] is { } ladderProof)
        {
            if (limit != 1 || args["engagement_route"] is not null || args["isolated_route"] is not null)
            {
                Finish(job, "failed", "mine_ladder_route_unverified");
                return;
            }
            if (!ApproachLadderRoute(job, action, location, player, ladderProof, null, pickaxe))
                return;
        }
        else if (args["target_route"] is { } targetProof
                ? !ApproachTargetRoute(job, action, location, player, targetProof, pickaxe, limit)
                : !ApproachMine(job, action, location, player, tile, adjacent: true))
            return;
        FaceTile(player, tile);
        player.CurrentToolIndex = slot;
        if (args["target_route"] is { } finalProof)
        {
            if (!ApproachTargetRoute(job, action, location, player, finalProof, player.CurrentTool, limit))
                return;
            if (!pickaxe.isEfficient.Value && player.Stamina < Math.Max(0, 2 - player.MiningLevel * 0.1f))
            {
                Finish(job, "failed", "energy_low");
                return;
            }
        }
        if (action.EngagementRoute is { } bound && (bound.GuardedApproach.Length > 0 || bound.UsesRangeDetour)
            && (player.TilePoint != (bound.Plan.Path.Length == 0 ? bound.Start : bound.Plan.Path[^1])
                || !ReferenceEquals(player.CurrentTool, pickaxe)
                || !VerifyEngagementNodeRoute(job, action, location, player, engagement!)))
        {
            Finish(job, "failed", "mine_engagement_route_unverified");
            return;
        }
        player.toolPower.Value = 0;
        var beforeDrops = location.debris.Select(location.debris.GuidOf).ToHashSet();
        int durabilityBefore = node.MinutesUntilReady;
        action.Hits++;
        action.NextAction = Environment.TickCount64 + 300;
        // MineNode never queues a tool-use event. Consume the offered route even if the native effect is unknown.
        if (action.EngagementRoute is not null)
            offeredEngagement = null;
        job.Invoked = true;
        pickaxe.DoFunction(location, tile.X * 64 + 32, tile.Y * 64 + 32, 1, player);
        action.NodeBroken = !location.Objects.ContainsKey(tile.ToVector2());
        foreach (var drop in location.debris)
        {
            Guid dropId = location.debris.GuidOf(drop);
            if (!beforeDrops.Contains(dropId))
                action.NodeDrops[drop] = dropId;
        }
        if (action.TargetRoute is { Clearance: null } direct && !action.NodeBroken)
        {
            if (!ReferenceEquals(MineWorld.Node(location, tile), node) || node.MinutesUntilReady >= durabilityBefore)
            {
                Finish(job, "unknown", "mine_target_strike_unverified");
                return;
            }
            direct.Target.Durability = node.MinutesUntilReady;
        }
        if (action.EngagementRoute is not null || action.LadderRoute is not null || action.TargetRoute?.Clearance is not null)
        {
            if (action.NodeBroken)
                Finish(job, "succeeded", "node_broken");
            else if (ReferenceEquals(MineWorld.Node(location, tile), node) && node.MinutesUntilReady < durabilityBefore)
                Finish(job, "partial", "hit_limit");
            else
                Finish(job, "unknown", action.TargetRoute is not null ? "mine_target_strike_unverified"
                    : action.LadderRoute is null ? "mine_engagement_strike_unverified" : "mine_ladder_strike_unverified");
        }
    }

    private static bool WithinMinePickupReach(Vector2 offset, int magneticRadius)
    {
        int reach = Math.Max(64, magneticRadius);
        return Math.Abs(offset.X) <= reach && Math.Abs(offset.Y) <= reach;
    }

    private void MinePickup(Job job, MiningJob action, GameLocation location, Farmer player)
    {
        if (!Guid.TryParseExact(action.TargetId, "N", out var id))
        {
            Finish(job, "failed", "invalid_drop");
            return;
        }
        if (!location.debris.TryGetValue(id, out var drop))
        {
            FinishMinePickup(job, action, location, player, id, "drop_gone");
            return;
        }
        if (MineWorld.PickupItem(drop) is not { } item
            || action.Drop is { } original && !ReferenceEquals(drop, original))
        {
            FinishMinePickup(job, action, location, player, id, "drop_changed");
            return;
        }
        if (action.ExpectedDrop is null)
        {
            action.Drop = drop;
            action.DropId = id;
            action.ExpectedDrop = item.getOne();
            action.ExpectedDrop.Stack = item.Stack;
            action.DropIsBatch = drop.Chunks.Count > 1;
            action.RemainingChunks = drop.Chunks.Count;
            action.DropQuantity = action.DropIsBatch ? drop.Chunks.Count : item.Stack;
            var prior = MineWorld.Collected(drop, id, action.Visit, action.FarmerId);
            action.DropBaseline = prior?.ItemId == item.QualifiedItemId && prior.Quality == item.Quality ? prior.Quantity : 0;
            job.NavigationBefore = action.Evidence(location, player);
            // Native collection can occur between ticks once the batch is tracked.
            job.Invoked |= action.DropIsBatch;
        }
        else if (item.QualifiedItemId != action.ExpectedDrop.QualifiedItemId || item.Quality != action.ExpectedDrop.Quality
            || item.Stack != action.ExpectedDrop.Stack || drop.Chunks.Count > action.RemainingChunks)
        {
            FinishMinePickup(job, action, location, player, id, "drop_changed");
            return;
        }
        if (drop.Chunks.Count != action.RemainingChunks)
        {
            action.RemainingChunks = drop.Chunks.Count;
            action.SettlingUntil = null;
        }
        if (!drop.chunksMoveTowardPlayer)
            return;
        if (AvailableSpace(player.Items, player.maxItems.Value, item) < item.Stack)
        {
            FinishMinePickup(job, action, location, player, id, "inventory_full");
            return;
        }
        var foot = player.StandingPixel.ToVector2();
        var position = drop.Chunks.Select(BackpackPickup.GroundPosition)
            .MinBy(point => Vector2.DistanceSquared(point, foot));
        var tile = (position / 64).ToPoint();
        action.EffectTile = tile;
        var offset = position - foot;
        if (Math.Abs(offset.X) > 64 || Math.Abs(offset.Y) > 64)
        {
            if (drop.player.Value == player)
            {
                action.SettlingUntil ??= Environment.TickCount64 + 850;
                if (Environment.TickCount64 < action.SettlingUntil)
                    return;
            }
            if (FollowRoute(job, player))
                return;
            Vector2 footOffset = foot - player.TilePoint.ToVector2() * 64;
            // Walking into magnetic range is enough at an impassable edge.
            // Direct collection below still requires the original 64 pixels.
            int magneticRadius = player.GetAppliedMagneticRadius();
            if (WithinMinePickupReach(offset, magneticRadius))
            {
                action.SettlingUntil ??= Environment.TickCount64 + 850;
                if (Environment.TickCount64 < action.SettlingUntil)
                    return;
            }
            var route = Directions.Select(offset => tile + offset).Prepend(tile)
                .Where(point => InBounds(location, point))
                .Where(point =>
                {
                    Vector2 delta = point.ToVector2() * 64 + footOffset - position;
                    return WithinMinePickupReach(delta, magneticRadius);
                })
                .Select(point => FindRoute(location, player, point, adjacent: false))
                .OfType<Stack<Point>>().Where(path => path.Count > 0).OrderBy(path => path.Count).FirstOrDefault();
            if (route is null || ++job.RouteAttempts > 3)
                FinishMinePickup(job, action, location, player, id, "unreachable");
            else
            {
                action.SettlingUntil = null;
                StartRoute(job, location, player, route);
            }
            return;
        }
        ReleaseRoute(job);
        job.Invoked = true;
        if (action.DropIsBatch)
        {
            // Let the native debris update choose the recipient and collect each resource chunk.
            action.SettlingUntil ??= Environment.TickCount64 + 850;
            if (Environment.TickCount64 >= action.SettlingUntil)
                FinishMinePickup(job, action, location, player, id, "pickup_unverified");
            return;
        }
        if (drop.collect(player, drop.Chunks[0]))
        {
            drop.Chunks.RemoveAt(0);
            location.debris.Remove(id);
        }
        FinishMinePickup(job, action, location, player, id, "pickup_unverified");
    }

    // Collection is bound to the requested debris GUID. Same-item drops can
    // arrive during the walk, but no net gain can replace a missing GUID.
    private static bool MinePickupBalanced(int collected, int gained, int requested)
        => collected == 0 ? gained == 0 : collected > 0 && collected <= requested && collected <= gained;

    private void FinishMinePickup(Job job, MiningJob action, GameLocation location, Farmer player, Guid id, string reason)
    {
        var pickup = action.Drop is { } drop ? action.Collected(drop, id) : null;
        if (action.ExpectedDrop is { } item)
        {
            var key = (item.QualifiedItemId, item.Quality);
            int gained = MiningInventory(player).GetValueOrDefault(key) - action.Before.GetValueOrDefault(key);
            int collected = pickup?.Quantity ?? 0;
            if (!MinePickupBalanced(collected, gained, action.DropQuantity)
                || collected > 0 && collected < action.DropQuantity && !location.debris.ContainsGuid(id))
            {
                Finish(job, "unknown", "pickup_unverified");
                return;
            }
            if (collected > 0)
            {
                bool complete = collected == action.DropQuantity && !location.debris.ContainsGuid(id);
                Finish(job, complete ? "succeeded" : "partial", complete ? "picked_up" : "pickup_partial");
                return;
            }
        }
        bool uncertain = job.Invoked || action.Drop is { } original
            && (!location.debris.TryGetValue(id, out var current) || !ReferenceEquals(original, current));
        Finish(job, uncertain ? "unknown" : "failed", reason);
    }

    private void EngageMineMonster(Job job, MiningJob action, GameLocation location, Farmer player, int minHealth, int timeout)
    {
        if (player.health <= minHealth)
        {
            Finish(job, "failed", "health_limit");
            return;
        }
        if (action.Monster is null)
        {
            action.Monster = location.characters.OfType<Monster>().FirstOrDefault(monster => MineWorld.Id(monster) == action.TargetId && monster.Health > 0);
            if (action.Monster is null)
            {
                Finish(job, "failed", "monster_changed");
                return;
            }
            job.NavigationBefore = action.Evidence(location, player);
        }
        var monster = action.Monster;
        if (monster.Health <= 0)
        {
            if (action.Hits == 0)
            {
                Finish(job, "failed", "monster_gone");
                return;
            }
            action.SettlingUntil ??= Environment.TickCount64 + 850;
            if (Environment.TickCount64 >= action.SettlingUntil || job.Elapsed.Elapsed.TotalSeconds >= timeout)
                Finish(job, "succeeded", "monster_defeated");
            return;
        }
        if (!location.characters.Contains(monster))
        {
            Finish(job, job.Invoked ? "unknown" : "failed", "monster_gone");
            return;
        }
        if (job.Elapsed.Elapsed.TotalSeconds >= timeout)
        {
            Finish(job, "failed", "combat_timeout");
            return;
        }
        if (Game1.activeClickableMenu is not null || Game1.eventUp || player.controller is not null)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (!player.CanMove || player.UsingTool)
            return;
        action.ActiveWeapon = null;
        int slot = Enumerable.Range(0, player.Items.Count).FirstOrDefault(i => At(player.Items, i) is MeleeWeapon weapon && !weapon.isScythe(), -1);
        if (At(player.Items, slot) is not MeleeWeapon blade)
        {
            Finish(job, "failed", "weapon_missing");
            return;
        }
        Point tile = monster.TilePoint;
        action.EffectTile = tile;
        Point delta = tile - player.TilePoint;
        if (delta == Point.Zero || Environment.TickCount64 < action.NextAction
            && Math.Abs(delta.X) + Math.Abs(delta.Y) <= 1)
        {
            if (FollowRoute(job, player))
                return;
            foreach (Point offset in Directions)
            {
                Point dodge = player.TilePoint + offset;
                if (dodge == tile || Math.Abs(dodge.X - tile.X) + Math.Abs(dodge.Y - tile.Y) <= Math.Abs(delta.X) + Math.Abs(delta.Y)
                    || FindRoute(location, player, dodge, adjacent: false) is not { Count: 1 } path)
                    continue;
                action.Dodges++;
                StartRoute(job, location, player, path);
                return;
            }
            return;
        }
        if (!ApproachMine(job, action, location, player, tile, adjacent: true)
            || Environment.TickCount64 < action.NextAction)
            return;

        FaceTile(player, tile);
        player.CurrentToolIndex = slot;
        job.Invoked = true;
        action.Hits++;
        action.NextAction = Environment.TickCount64 + 500;
        action.ActiveWeapon = blade;
        player.lastClick = monster.GetBoundingBox().Center.ToVector2();
        player.BeginUsingTool();
    }

    private void MineTransition(Job job, MiningJob action, GameLocation location, Farmer player, JObject args)
    {
        var entry = MineWorld.Transitions(location).FirstOrDefault(candidate => candidate.Tile == job.Request.Target && candidate.Id == action.TargetId);
        if (entry is null)
        {
            Finish(job, "failed", "mine_transition_missing");
            return;
        }
        if (!ReadInt(args["destination_level"], out int destination) || destination is < 0 or > 120
            || entry.Destination is { } expected && destination != expected)
        {
            Finish(job, "failed", "invalid_destination_level");
            return;
        }
        if (coopMine?.Occupied.Contains(destination) == true)
        {
            Finish(job, "failed", "mine_coop_destination_occupied");
            return;
        }
        if (entry.Kind == "elevator" && (destination % 5 != 0 || destination > MineShaft.lowestLevelReached))
        {
            Finish(job, "failed", "elevator_locked");
            return;
        }
        if (MineWorld.Floor(location) == destination)
        {
            Finish(job, "succeeded", "already_on_floor");
            return;
        }
        if (entry.Kind == "ladder_down")
            action.ApproachedDownLadder ??= entry;
        if (args["ladder_route"] is { } proof
                ? !ApproachLadderRoute(job, action, location, player, proof, entry)
                : !ApproachMine(job, action, location, player, entry.Tile, adjacent: true))
            return;
        if (entry.Kind == "ladder_down" && Game1.locationRequest is not null)
            return;
        action.DestinationLevel = destination;
        job.Invoked = true;
        bool accepted = location.checkAction(new xTile.Dimensions.Location(entry.Tile.X, entry.Tile.Y), Game1.viewport, player);
        action.TransitionMenu = Game1.activeClickableMenu;
        if (!accepted)
            Finish(job, "failed", "mine_transition_rejected");
        else if (entry == action.ApproachedDownLadder)
            BindNativeLadder(action, player);
        else
            action.PendingWarp = Game1.locationRequest;
    }

    private void CompleteMineTransition(Job job, MiningJob action, GameLocation location)
    {
        var menu = action.TransitionMenu;
        if (menu is MineElevatorMenu elevator && ReferenceEquals(Game1.activeClickableMenu, menu))
        {
            if (coopMine?.Occupied.Contains(action.DestinationLevel!.Value) == true)
            {
                Finish(job, "failed", "mine_coop_destination_occupied");
                return;
            }
            string level = action.DestinationLevel!.Value.ToString(System.Globalization.CultureInfo.InvariantCulture);
            var button = elevator.elevators.FirstOrDefault(entry => entry.name == level);
            if (button is null)
            {
                Finish(job, "failed", "elevator_locked");
                return;
            }
            var point = button.bounds.Center;
            action.TransitionMenu = null;
            elevator.receiveLeftClick(point.X, point.Y);
            action.PendingWarp = Game1.locationRequest;
            return;
        }
        if (menu is DialogueBox && ReferenceEquals(Game1.activeClickableMenu, menu)
            && action.DestinationLevel == 0 && location.lastQuestionKey == "ExitMine")
        {
            var choice = Menus.Read()?.options.FirstOrDefault(option => option.key == "Leave" && option.available);
            if (choice is not null && Menus.Choose(choice.id))
            {
                action.TransitionMenu = null;
                action.PendingWarp = Game1.locationRequest;
            }
            return;
        }
        if (Game1.activeClickableMenu is not null)
            Finish(job, "unknown", "mine_menu_changed");
    }
}
