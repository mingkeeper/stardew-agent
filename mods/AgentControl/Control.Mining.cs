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
        public string TargetId { get; } = targetId;
        public Dictionary<(string Id, int Quality), int> Before { get; } = MiningInventory(player);
        public HashSet<Guid> OriginalDrops { get; } = location.debris.Select(location.debris.GuidOf).ToHashSet();
        public Dictionary<Debris, Guid> NodeDrops { get; } = new();
        public StardewValley.Object? Node { get; set; }
        public bool NodeBroken { get; set; }
        public Monster? Monster { get; set; }
        public MeleeWeapon? ActiveWeapon { get; set; }
        public Debris? Drop { get; set; }
        public Item? ExpectedDrop { get; set; }
        public Point? DestinationTile { get; set; }
        public Point EffectTile { get; set; }
        public int Hits { get; set; }
        public int Dodges { get; set; }
        public long NextAction { get; set; }
        public long NextPathAttempt { get; set; }
        public long? SettlingUntil { get; set; }
        public int? DestinationLevel { get; set; }
        public IClickableMenu? TransitionMenu { get; set; }

        public void ReleaseWeapon(GameLocation location, Farmer player)
        {
            if (ActiveWeapon is not null && ReferenceEquals(location, Location)
                && ReferenceEquals(player.CurrentTool, ActiveWeapon) && player.UsingTool)
                player.completelyStopAnimatingOrDoingAction();
        }

        public object Evidence(GameLocation current, Farmer player)
        {
            var gains = MiningInventory(player)
                .Select(pair => new { item_id = pair.Key.Id, quality = pair.Key.Quality, quantity = pair.Value - Before.GetValueOrDefault(pair.Key) })
                .Where(item => item.quantity > 0).ToArray();
            var pickups = Drop is { } target ? new[] { MineWorld.Collected(target) }
                : NodeDrops.Keys.Select(MineWorld.Collected).ToArray();
            var verified = pickups.OfType<MineWorld.Pickup>().GroupBy(item => (item.ItemId, item.Quality))
                .Select(group => new { item_id = group.Key.ItemId, quality = group.Key.Quality, quantity = group.Sum(item => item.Quantity) }).ToArray();
            return new
            {
                floor = MineWorld.Floor(current), visit_id = MineWorld.Visit(current),
                position = Navigation.Reference(current.NameOrUniqueName, player.TilePoint),
                health = player.health, stamina = player.Stamina, hits = Hits, dodges = Dodges,
                target_id = TargetId,
                node_present = Node is null ? (bool?)null : ReferenceEquals(MineWorld.Node(Location, EffectTile), Node),
                drop_present = Drop is null ? (bool?)null : current.debris.Contains(Drop),
                monster = Monster is null ? null : new { id = TargetId, health = Math.Max(0, Monster.Health), present = current.characters.Contains(Monster) },
                picked_up = verified, inventory_gains = gains,
                ground = ReferenceEquals(current, Location) ? BackpackPickup.ObserveDrops(current, player)
                    .Where(entry => Drop is not null ? entry.DropId.ToString("N") == TargetId
                        : Node is not null ? NodeDrops.ContainsValue(entry.DropId)
                        : !OriginalDrops.Contains(entry.DropId) && Vector2.DistanceSquared(entry.Tile.ToVector2(), EffectTile.ToVector2()) <= 16)
                    .Select(entry => entry.Snapshot(current)).ToArray() : [],
            };
        }
    }

    private static Dictionary<(string Id, int Quality), int> MiningInventory(Farmer player)
        => player.Items.Where(item => item is not null).GroupBy(item => (item.QualifiedItemId, item.Quality))
            .ToDictionary(group => group.Key, group => group.Sum(item => item.Stack));

    private void TickMining(Job job, GameLocation location, Farmer player)
    {
        var request = job.Request;
        var args = JObject.Parse(request.ActionArgs!);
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
            bool arrived = MineWorld.Floor(location) == destination;
            Finish(job, arrived ? "succeeded" : "unknown", arrived ? "mine_arrived" : "unexpected_floor");
            return;
        }

        if (!ReferenceEquals(location, action.Location) || MineWorld.Visit(location) != action.Visit)
        {
            Finish(job, job.Invoked ? "unknown" : "failed", "stale_mine_visit");
            return;
        }

        if (request.Command == "mine_engage")
        {
            EngageMineMonster(job, action, location, player, minHealth, timeout);
            return;
        }

        if (job.Elapsed.ElapsedMilliseconds >= 25000)
        {
            Finish(job, job.Invoked ? "unknown" : "failed", "mine_action_timeout");
            return;
        }
        if (action.DestinationLevel is not null)
        {
            CompleteMineTransition(job, action, location);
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
        if (adjacent ? Array.IndexOf(Directions, tile - player.TilePoint) >= 0 : tile == player.TilePoint)
            return true;
        bool combat = action.Monster is not null;
        if (combat && Environment.TickCount64 < action.NextPathAttempt)
            return false;
        if (++job.RouteAttempts > 3 || FindRoute(location, player, tile, adjacent) is not { Count: > 0 } path)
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
            action.SettlingUntil ??= Environment.TickCount64 + 1200;
            if (Environment.TickCount64 >= action.SettlingUntil)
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
        int slot = Enumerable.Range(0, player.Items.Count).FirstOrDefault(i => At(player.Items, i) is Pickaxe, -1);
        if (At(player.Items, slot) is not Pickaxe pickaxe)
        {
            Finish(job, "failed", "pickaxe_missing");
            return;
        }
        if (!pickaxe.isEfficient.Value && player.Stamina < Math.Max(0, 2 - player.MiningLevel * 0.1f))
        {
            Finish(job, "failed", "energy_low");
            return;
        }
        if (!ApproachMine(job, action, location, player, tile, adjacent: true))
            return;
        FaceTile(player, tile);
        player.CurrentToolIndex = slot;
        player.toolPower.Value = 0;
        job.Invoked = true;
        action.Hits++;
        action.NextAction = Environment.TickCount64 + 300;
        var beforeDrops = location.debris.Select(location.debris.GuidOf).ToHashSet();
        pickaxe.DoFunction(location, tile.X * 64 + 32, tile.Y * 64 + 32, 1, player);
        action.NodeBroken = !location.Objects.ContainsKey(tile.ToVector2());
        foreach (var drop in location.debris)
        {
            Guid dropId = location.debris.GuidOf(drop);
            if (!beforeDrops.Contains(dropId))
                action.NodeDrops[drop] = dropId;
        }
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
            bool received = action.Drop is { } tracked && MineWorld.Collected(tracked) is not null;
            Finish(job, received ? "succeeded" : action.Drop is not null ? "unknown" : "failed",
                received ? "picked_up" : "drop_gone");
            return;
        }
        if (drop.Chunks.Count != 1 || drop.isSinking.Value
            || BackpackPickup.Identify(drop) is not { } item
            || action.Drop is { } original && !ReferenceEquals(drop, original))
        {
            Finish(job, "failed", "drop_changed");
            return;
        }
        action.Drop = drop;
        if (!drop.chunksMoveTowardPlayer)
            return;
        if (action.ExpectedDrop is null)
        {
            action.ExpectedDrop = item.getOne();
            action.ExpectedDrop.Stack = item.Stack;
            job.NavigationBefore = action.Evidence(location, player);
        }
        else if (item.QualifiedItemId != action.ExpectedDrop.QualifiedItemId || item.Quality != action.ExpectedDrop.Quality
            || item.Stack != action.ExpectedDrop.Stack)
        {
            Finish(job, "failed", "drop_changed");
            return;
        }
        if (AvailableSpace(player.Items, player.maxItems.Value, item) < item.Stack)
        {
            Finish(job, "failed", "inventory_full");
            return;
        }
        var tile = (BackpackPickup.GroundPosition(drop) / 64).ToPoint();
        action.EffectTile = tile;
        if (!BackpackPickup.InPickupRange(player, drop))
        {
            if (drop.player.Value == player)
            {
                action.SettlingUntil ??= Environment.TickCount64 + 850;
                if (Environment.TickCount64 < action.SettlingUntil)
                    return;
            }
            if (FollowRoute(job, player))
                return;
            Vector2 position = BackpackPickup.GroundPosition(drop);
            Vector2 footOffset = player.StandingPixel.ToVector2() - player.TilePoint.ToVector2() * 64;
            var route = Directions.Select(offset => tile + offset).Prepend(tile)
                .Where(point => InBounds(location, point))
                .Where(point =>
                {
                    Vector2 delta = point.ToVector2() * 64 + footOffset - position;
                    return Math.Abs(delta.X) <= 64 && Math.Abs(delta.Y) <= 64;
                })
                .Select(point => FindRoute(location, player, point, adjacent: false))
                .OfType<Stack<Point>>().Where(path => path.Count > 0).OrderBy(path => path.Count).FirstOrDefault();
            if (route is null || ++job.RouteAttempts > 3)
                Finish(job, "failed", "unreachable");
            else
                StartRoute(job, location, player, route);
            return;
        }
        ReleaseRoute(job);
        job.Invoked = true;
        int quantity = item.Stack;
        var key = (item.QualifiedItemId, item.Quality);
        var before = MiningInventory(player).GetValueOrDefault(key);
        bool accepted = drop.collect(player, drop.Chunks[0]);
        if (accepted)
        {
            drop.Chunks.RemoveAt(0);
            location.debris.Remove(id);
        }
        bool verified = accepted && !location.debris.ContainsGuid(id)
            && MiningInventory(player).GetValueOrDefault(key) - before == quantity;
        Finish(job, verified ? "succeeded" : "unknown", verified ? "picked_up" : "pickup_unverified");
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
        if (!ApproachMine(job, action, location, player, entry.Tile, adjacent: true))
            return;
        action.DestinationLevel = destination;
        job.Invoked = true;
        bool accepted = location.checkAction(new xTile.Dimensions.Location(entry.Tile.X, entry.Tile.Y), Game1.viewport, player);
        action.TransitionMenu = Game1.activeClickableMenu;
        if (!accepted)
            Finish(job, "failed", "mine_transition_rejected");
    }

    private void CompleteMineTransition(Job job, MiningJob action, GameLocation location)
    {
        var menu = action.TransitionMenu;
        if (menu is MineElevatorMenu elevator && ReferenceEquals(Game1.activeClickableMenu, menu))
        {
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
            return;
        }
        if (menu is DialogueBox && ReferenceEquals(Game1.activeClickableMenu, menu)
            && action.DestinationLevel == 0 && location.lastQuestionKey == "ExitMine")
        {
            var choice = Menus.Read()?.options.FirstOrDefault(option => option.key == "Leave" && option.available);
            if (choice is not null && Menus.Choose(choice.id))
                action.TransitionMenu = null;
            return;
        }
        if (Game1.activeClickableMenu is not null)
            Finish(job, "unknown", "mine_menu_changed");
    }
}
