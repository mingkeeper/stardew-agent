using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Objects;
using StardewValley.TerrainFeatures;
using StardewValley.Tools;
using xTile.Dimensions;

namespace AgentControl;

internal sealed partial class Control
{
    private sealed class WalnutJob
    {
        public string Task { get; init; } = "";
        public string? TrackerKey { get; init; }
        public string? PerchId { get; init; }
        public string? ExtraKey { get; init; }
        public int FoundBefore { get; init; }
        public int BalanceBefore { get; init; }
        public int Stage { get; set; }
        public int SubIndex { get; set; }
        public Point ActiveTarget { get; set; }
        public bool WalkExact { get; set; }
        public long PhaseDeadline { get; set; }
        public List<Point> MermaidTiles { get; } =
        [
            new(20, 21), new(22, 21), new(24, 21), new(26, 21), new(28, 21),
        ];
        public int[] MermaidPitches { get; } = [2, 11, 9, 5, 7];
    }

    private void TickWalnutAction(Job job, GameLocation location, Farmer player)
    {
        if (job.Elapsed.ElapsedMilliseconds >= 45000)
        {
            Finish(job, "failed", "walnut_action_timeout", WalnutAfter(job));
            return;
        }
        if (location.NameOrUniqueName != job.Request.Map)
        {
            Cancel("map_changed");
            return;
        }

        if (job.Walnut is null)
        {
            var args = JObject.Parse(job.Request.ActionArgs!);
            string? task = ReadId(args["task"]);
            if (task is null || !IslandWalnuts.Tasks.Contains(task))
            {
                Finish(job, "failed", "invalid_walnut_task");
                return;
            }
            job.Walnut = new WalnutJob
            {
                Task = task,
                TrackerKey = ReadId(args["tracker_key"]),
                PerchId = ReadId(args["perch_id"]),
                ExtraKey = ReadId(args["extra"]),
                FoundBefore = Game1.netWorldState.Value.GoldenWalnutsFound,
                BalanceBefore = Game1.netWorldState.Value.GoldenWalnuts,
                ActiveTarget = job.Request.Target,
            };
            job.NavigationBefore = new
            {
                task,
                golden_walnuts_found = job.Walnut.FoundBefore,
                golden_walnuts_balance = job.Walnut.BalanceBefore,
            };
        }

        var w = job.Walnut;
        switch (w.Task)
        {
            case "bush":
                TickWalnutBush(job, w, location, player);
                return;
            case "dig":
            case "journal_dig":
                TickWalnutDig(job, w, location, player);
                return;
            case "hut_tree":
                TickWalnutHutTree(job, w, location, player);
                return;
            case "slingshot":
                TickWalnutSlingshot(job, w, location, player);
                return;
            case "whack_mole":
                TickWalnutWhackMole(job, w, location, player);
                return;
            case "parrot_unlock":
                TickWalnutParrotUnlock(job, w, location, player);
                return;
            case "banana_shrine":
                TickWalnutBananaShrine(job, w, location, player);
                return;
            case "gem_shrine":
                TickWalnutGemShrine(job, w, location, player);
                return;
            case "crystal_cave":
                TickWalnutCrystalCave(job, w, location, player);
                return;
            case "bomb_boulder":
                TickWalnutBombBoulder(job, w, location, player);
                return;
            case "field_office_survey":
                TickWalnutFieldOfficeSurvey(job, w, location, player);
                return;
            case "field_office_fossil":
                TickWalnutFieldOfficeFossil(job, w, location, player);
                return;
            case "gourmand_frog":
                TickWalnutGourmand(job, w, location, player);
                return;
            case "mermaid_song":
                TickWalnutMermaid(job, w, location, player);
                return;
            case "mussel_nodes":
                TickWalnutMusselNode(job, w, location, player);
                return;
            case "pirate_darts":
                TickWalnutDarts(job, w, location, player);
                return;
            default:
                Finish(job, "failed", "invalid_walnut_task");
                return;
        }
    }

    private static object WalnutAfter(Job job, string? note = null) => new
    {
        task = job.Walnut?.Task,
        golden_walnuts_found = Game1.netWorldState.Value.GoldenWalnutsFound,
        golden_walnuts_balance = Game1.netWorldState.Value.GoldenWalnuts,
        delta = Game1.netWorldState.Value.GoldenWalnutsFound - (job.Walnut?.FoundBefore ?? 0),
        note,
    };

    private bool ApproachWalnutTarget(Job job, GameLocation location, Farmer player, Point target, bool exact = false)
    {
        if (FollowRoute(job, player))
            return false;
        if (exact ? player.TilePoint == target : Array.IndexOf(Directions, target - player.TilePoint) >= 0)
            return true;
        if (++job.RouteAttempts > 4 || FindRoute(location, player, target, adjacent: !exact) is not { } path)
        {
            Finish(job, "failed", "unreachable", WalnutAfter(job));
            return false;
        }
        StartRoute(job, location, player, path);
        return false;
    }

    private static int FindToolSlot<T>(Farmer player) where T : Tool
    {
        for (int i = 0; i < player.Items.Count; i++)
            if (player.Items[i] is T)
                return i;
        return -1;
    }

    private static int FindItemSlot(Farmer player, params string[] qualifiedIds)
    {
        for (int i = 0; i < player.Items.Count; i++)
        {
            var item = player.Items[i];
            if (item is null || item.Stack <= 0)
                continue;
            foreach (var id in qualifiedIds)
                if (ItemRegistry.HasItemId(item, id))
                    return i;
        }
        return -1;
    }

    private void TickWalnutBush(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (w.TrackerKey is not null && Game1.player.team.collectedNutTracker.Contains(w.TrackerKey))
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        var bush = location.largeTerrainFeatures
            .OfType<Bush>()
            .FirstOrDefault(b => b.size.Value == Bush.walnutBush
                && Math.Abs((int)b.Tile.X - job.Request.Target.X) <= 1
                && Math.Abs((int)b.Tile.Y - job.Request.Target.Y) <= 1);
        if (bush is null || bush.tileSheetOffset.Value == 0)
        {
            Finish(job, w.Stage > 0 ? "succeeded" : "failed",
                w.Stage > 0 ? "walnut_collected" : "bush_not_found", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
                return;
            var bushTile = bush.Tile.ToPoint();
            if (!ApproachWalnutTarget(job, location, player, bushTile))
                return;
            int dir = Array.IndexOf(Directions, bushTile - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            bush.performUseAction(bush.Tile);
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 1800;
            return;
        }
        if (Game1.netWorldState.Value.GoldenWalnutsFound > w.FoundBefore || bush.tileSheetOffset.Value == 0)
            Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
        else if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "unknown", "walnut_unverified", WalnutAfter(job));
    }

    private void TickWalnutDig(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (w.TrackerKey is not null && Game1.player.team.collectedNutTracker.Contains(w.TrackerKey))
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            int hoeSlot = FindToolSlot<Hoe>(player);
            if (hoeSlot < 0)
            {
                Finish(job, "failed", "tool_missing", WalnutAfter(job, "hoe"));
                return;
            }
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || player.UsingTool)
                return;
            if (!ApproachWalnutTarget(job, location, player, job.Request.Target))
                return;
            int dir = Array.IndexOf(Directions, job.Request.Target - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            player.CurrentToolIndex = hoeSlot;
            var hoe = (Hoe)player.Items[hoeSlot]!;
            int px = job.Request.Target.X * Game1.tileSize + Game1.tileSize / 2;
            int py = job.Request.Target.Y * Game1.tileSize + Game1.tileSize / 2;
            hoe.DoFunction(location, px, py, 1, player);
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 2000;
            return;
        }
        if (Game1.netWorldState.Value.GoldenWalnutsFound > w.FoundBefore
            || (w.TrackerKey is not null && Game1.player.team.collectedNutTracker.Contains(w.TrackerKey)))
            Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
        else if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "failed", "dig_no_walnut", WalnutAfter(job));
    }

    private void TickWalnutHutTree(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandHut hut)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (hut.treeNutObtained.Value)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            int axeSlot = FindToolSlot<Axe>(player);
            if (axeSlot < 0)
            {
                Finish(job, "failed", "tool_missing", WalnutAfter(job, "axe"));
                return;
            }
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || player.UsingTool)
                return;
            var treeTile = new Point(10, 6);
            if (!ApproachWalnutTarget(job, location, player, treeTile))
                return;
            int dir = Array.IndexOf(Directions, treeTile - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            player.CurrentToolIndex = axeSlot;
            var axe = (Axe)player.Items[axeSlot]!;
            axe.DoFunction(location, treeTile.X * Game1.tileSize + 32, treeTile.Y * Game1.tileSize + 32, 1, player);
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 2500;
            return;
        }
        if (hut.treeNutObtained.Value || Game1.netWorldState.Value.GoldenWalnutsFound > w.FoundBefore)
            Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
        else if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "unknown", "walnut_unverified", WalnutAfter(job));
    }

    private void TickWalnutSlingshot(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandNorth north)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (north.treeNutShot.Value)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            int slingSlot = FindToolSlot<Slingshot>(player);
            if (slingSlot < 0)
            {
                Finish(job, "failed", "tool_missing", WalnutAfter(job, "slingshot"));
                return;
            }
            var slingshot = (Slingshot)player.Items[slingSlot]!;
            if (slingshot.attachments[0] is null)
            {
                int ammoSlot = FindItemSlot(player, "(O)390", "(O)378", "(O)380", "(O)384", "(O)386", "(O)382", "(O)441", "(O)768");
                if (ammoSlot < 0 || player.Items[ammoSlot] is not StardewValley.Object ammo)
                {
                    Finish(job, "failed", "ammo_missing", WalnutAfter(job, "slingshot_ammo"));
                    return;
                }
                slingshot.attachments[0] = ammo;
                player.Items[ammoSlot] = null;
            }
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || player.UsingTool)
                return;
            // 火山口左侧大树核桃位于 (58, 12)，站到同列南侧可通行格朝上发射
            var vantage = new Point(58, 17);
            if (!ApproachWalnutTarget(job, location, player, vantage, exact: true))
                return;
            player.CurrentToolIndex = slingSlot;
            player.faceDirection(0);
            slingshot.aimPos.Value = new Vector2(58 * Game1.tileSize + 32, 12 * Game1.tileSize + 32);
            slingshot.PerformFire(location, player);
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 3000;
            return;
        }
        if (north.treeNutShot.Value || Game1.netWorldState.Value.GoldenWalnutsFound > w.FoundBefore)
            Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
        else if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "failed", "slingshot_missed", WalnutAfter(job));
    }

    private void TickWalnutWhackMole(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandWest west)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (Game1.player.team.collectedNutTracker.Contains("SandDuggy"))
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        var duggy = west.sandDuggy.Value;
        if (duggy is null || duggy.whacked.Value || duggy.currentHoleIndex < 0 || duggy.currentHoleIndex >= duggy.holeLocations.Count)
        {
            Finish(job, "failed", "sand_duggy_unavailable", WalnutAfter(job));
            return;
        }
        int canSlot = FindToolSlot<WateringCan>(player);
        if (canSlot < 0)
        {
            Finish(job, "failed", "tool_missing", WalnutAfter(job, "watering_can"));
            return;
        }
        var can = (WateringCan)player.Items[canSlot]!;
        if (can.WaterLeft <= 0)
        {
            Finish(job, "failed", "water_empty", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || player.UsingTool)
                return;
            var hole = duggy.holeLocations[duggy.currentHoleIndex];
            if (!ApproachWalnutTarget(job, location, player, hole))
                return;
            int dir = Array.IndexOf(Directions, hole - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            player.CurrentToolIndex = canSlot;
            can.DoFunction(location, hole.X * Game1.tileSize + 32, hole.Y * Game1.tileSize + 32, 1, player);
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 2200;
            return;
        }
        if (Game1.player.team.collectedNutTracker.Contains("SandDuggy") || duggy.whacked.Value)
            Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
        else if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "failed", "mole_evaded", WalnutAfter(job));
    }

    private void TickWalnutParrotUnlock(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandLocation island)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        var perch = island.parrotUpgradePerches.FirstOrDefault(p =>
            string.Equals(p.upgradeName.Value, w.PerchId, StringComparison.OrdinalIgnoreCase)
            || p.tilePosition.Value == job.Request.Target);
        if (perch is null)
        {
            Finish(job, "failed", "parrot_not_found", WalnutAfter(job));
            return;
        }
        if (!perch.IsAvailable())
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_unlocked" : "parrot_unlocked", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            if (Game1.netWorldState.Value.GoldenWalnuts < perch.requiredNuts.Value)
            {
                Finish(job, "failed", "insufficient_walnuts", WalnutAfter(job));
                return;
            }
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
                return;
            var perchTile = perch.tilePosition.Value;
            if (!ApproachWalnutTarget(job, location, player, perchTile))
                return;
            int dir = Array.IndexOf(Directions, perchTile - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            perch.CheckAction(perchTile, player);
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 3000;
            return;
        }
        if (w.Stage == 1 && Game1.activeClickableMenu is DialogueBox box && box.isQuestion)
        {
            var menu = Menus.Read();
            var yes = menu?.options.FirstOrDefault(o =>
                string.Equals(o.key, "Yes", StringComparison.OrdinalIgnoreCase) || o.id == "response:0");
            if (yes is { available: true })
            {
                Menus.Choose(yes.id, useSelectedResponse: true);
                w.Stage = 2;
                w.PhaseDeadline = Environment.TickCount64 + 8000;
            }
            return;
        }
        if (!perch.IsAvailable() || Game1.netWorldState.Value.GoldenWalnuts < w.BalanceBefore)
        {
            if (!Game1.eventUp && Game1.activeClickableMenu is null)
                Finish(job, "succeeded", "parrot_unlocked", WalnutAfter(job));
            return;
        }
        if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "unknown", "parrot_unlock_unverified", WalnutAfter(job));
    }

    private void TickWalnutBananaShrine(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandEast east)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (east.bananaShrineComplete.Value)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            int bananaSlot = FindItemSlot(player, "(O)91");
            if (bananaSlot < 0)
            {
                Finish(job, "failed", "item_missing", WalnutAfter(job, "banana"));
                return;
            }
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
                return;
            var shrineTile = new Point(16, 26);
            if (!ApproachWalnutTarget(job, location, player, shrineTile))
                return;
            int dir = Array.IndexOf(Directions, shrineTile - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            player.CurrentToolIndex = bananaSlot;
            location.checkAction(new Location(shrineTile.X, shrineTile.Y), Game1.viewport, player);
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 6000;
            return;
        }
        if (east.bananaShrineComplete.Value && !Game1.eventUp)
            Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
        else if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "unknown", "walnut_unverified", WalnutAfter(job));
    }

    private void TickWalnutGemShrine(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandShrine shrine)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (shrine.puzzleFinished.Value)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
            return;

        var pedestals = new[]
        {
            shrine.northPedestal.Value,
            shrine.southPedestal.Value,
            shrine.eastPedestal.Value,
            shrine.westPedestal.Value,
        };
        var next = pedestals.FirstOrDefault(p => p is not null && !p.match.Value);
        if (next is null)
        {
            Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
            return;
        }
        string? reqId = next.requiredItem.Value?.QualifiedItemId;
        if (string.IsNullOrWhiteSpace(reqId))
        {
            Finish(job, "failed", "gem_shrine_unknown_gem", WalnutAfter(job));
            return;
        }
        int gemSlot = FindItemSlot(player, reqId);
        if (gemSlot < 0)
        {
            Finish(job, "failed", "item_missing", WalnutAfter(job, reqId));
            return;
        }
        var tile = next.TileLocation.ToPoint();
        if (!ApproachWalnutTarget(job, location, player, tile))
            return;
        int dir = Array.IndexOf(Directions, tile - player.TilePoint);
        if (dir >= 0)
            player.faceDirection(dir);
        player.CurrentToolIndex = gemSlot;
        next.checkForAction(player);
        job.RouteAttempts = 0;
        w.Stage = 1;
    }

    private void TickWalnutCrystalCave(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandWestCave1 cave)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (cave.completed.Value)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
            return;

        // 阶段 0：激活狮子雕像开始记忆游戏
        if (!cave.isActivated.Value)
        {
            var statue = new Point(6, 7);
            if (!ApproachWalnutTarget(job, location, player, statue))
                return;
            int dir = Array.IndexOf(Directions, statue - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            location.performAction("CrystalCaveActivate", player, new Location(statue.X, statue.Y));
            job.RouteAttempts = 0;
            w.Stage = 1;
            return;
        }
        // 等待本轮音符演示播放完成
        if (cave.currentPlaybackCrystalSequenceIndex >= 0 || cave.betweenNotesTimer > 0f)
            return;
        if (cave.currentCrystalSequenceIndex < 0 || cave.currentCrystalSequenceIndex >= cave.currentCrystalSequence.Count)
            return;

        int crystalIdx = cave.currentCrystalSequence[cave.currentCrystalSequenceIndex];
        if (crystalIdx < 0 || crystalIdx >= cave.crystals.Count)
            return;
        var crystal = cave.crystals[crystalIdx];
        var target = crystal.tileLocation;
        if (!ApproachWalnutTarget(job, location, player, target))
            return;
        int cdir = Array.IndexOf(Directions, target - player.TilePoint);
        if (cdir >= 0)
            player.faceDirection(cdir);
        location.performAction($"Crystal {crystalIdx + 1}", player, new Location(target.X, target.Y));
        job.RouteAttempts = 0;
        w.Stage = 2;
    }

    private void TickWalnutBombBoulder(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandNorth north)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (north.caveOpened.Value)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_unlocked" : "boulder_cleared", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            int bombSlot = FindItemSlot(player, "(O)287", "(O)286", "(O)288");
            if (bombSlot < 0 || player.Items[bombSlot] is not StardewValley.Object bomb)
            {
                Finish(job, "failed", "item_missing", WalnutAfter(job, "bomb"));
                return;
            }
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
                return;
            var boulder = new Point(21, 47);
            if (!ApproachWalnutTarget(job, location, player, boulder))
                return;
            player.CurrentToolIndex = bombSlot;
            var placeTile = player.TilePoint;
            if (bomb.placementAction(location, placeTile.X * Game1.tileSize, placeTile.Y * Game1.tileSize, player))
                player.reduceActiveItemByOne();
            job.RouteAttempts = 0;
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 6000;
            return;
        }
        if (w.Stage == 1)
        {
            // 后撤避开爆炸伤害
            var safeTile = new Point(21, 52);
            if (ApproachWalnutTarget(job, location, player, safeTile, exact: true))
                w.Stage = 2;
            return;
        }
        if (north.caveOpened.Value)
            Finish(job, "succeeded", "boulder_cleared", WalnutAfter(job));
        else if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "unknown", "boulder_unverified", WalnutAfter(job));
    }

    private void TickWalnutFieldOfficeSurvey(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandFieldOffice office)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        bool isFlowers = !string.Equals(w.ExtraKey, "purple_starfish", StringComparison.OrdinalIgnoreCase);
        bool done = isFlowers ? office.plantsRestoredLeft.Value : office.plantsRestoredRight.Value;
        if (done)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
                return;
            var desk = new Point(4, 7);
            if (!ApproachWalnutTarget(job, location, player, desk))
                return;
            int dir = Array.IndexOf(Directions, desk - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            location.performAction("FieldOfficeDesk", player, new Location(desk.X, desk.Y));
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 6000;
            return;
        }
        if (Game1.activeClickableMenu is DialogueBox box)
        {
            var menu = Menus.Read();
            if (menu is not null && menu.options.Length > 0)
            {
                string wantAnswer = isFlowers ? "22" : "18";
                var pick = menu.options.FirstOrDefault(o =>
                    string.Equals(o.key, "Survey", StringComparison.OrdinalIgnoreCase)
                    || string.Equals(o.key, "Yes", StringComparison.OrdinalIgnoreCase)
                    || string.Equals(o.key, isFlowers ? "PurpleFlowerSurvey" : "PurpleStarfishSurvey", StringComparison.OrdinalIgnoreCase)
                    || o.label.Contains(wantAnswer, StringComparison.Ordinal))
                    ?? menu.options.FirstOrDefault(o => o.id == "continue");
                if (pick is { available: true })
                    Menus.Choose(pick.id, useSelectedResponse: true);
            }
            return;
        }
        if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "unknown", "survey_unverified", WalnutAfter(job));
    }

    private void TickWalnutFieldOfficeFossil(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandFieldOffice office)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
            return;
        var desk = new Point(4, 7);
        if (!ApproachWalnutTarget(job, location, player, desk))
            return;

        // 按原版 11 个化石槽位逐件核对背包并调用原版 donatePiece
        string[] slotItems =
        [
            "(O)820", "(O)821", "(O)821", "(O)822", "(O)823", "(O)824",
            "(O)825", "(O)826", "(O)826", "(O)827", "(O)828",
        ];
        int donatedNow = 0;
        for (int idx = 0; idx < Math.Min(office.piecesDonated.Count, slotItems.Length); idx++)
        {
            if (office.piecesDonated[idx])
                continue;
            int bagSlot = FindItemSlot(player, slotItems[idx]);
            if (bagSlot < 0)
                continue;
            var item = player.Items[bagSlot]!;
            item.Stack--;
            if (item.Stack <= 0)
                player.Items[bagSlot] = null;
            office.donatePiece(idx);
            donatedNow++;
        }
        if (donatedNow == 0)
        {
            Finish(job, "failed", "item_missing", WalnutAfter(job, "fossils"));
            return;
        }
        Finish(job, "succeeded", "fossil_donated", WalnutAfter(job, $"donated:{donatedNow}"));
    }

    private void TickWalnutGourmand(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandFarmCave cave)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        int targetStage = int.TryParse(w.ExtraKey, out int parsed) ? parsed : 1;
        if (cave.gourmandRequestsFulfilled.Value >= targetStage)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
                return;
            var frog = new Point(4, 5);
            if (!ApproachWalnutTarget(job, location, player, frog))
                return;
            location.performAction("Gourmand", player, new Location(frog.X, frog.Y));
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 12000;
            return;
        }
        if (Game1.activeClickableMenu is DialogueBox)
        {
            var menu = Menus.Read(eventOptions: true);
            var pick = menu?.options.FirstOrDefault(o =>
                string.Equals(o.key, "Yes", StringComparison.OrdinalIgnoreCase) || o.id == "continue");
            if (pick is { available: true })
                Menus.Choose(pick.id, useSelectedResponse: true);
            return;
        }
        if (cave.gourmandRequestsFulfilled.Value >= targetStage && !Game1.eventUp)
            Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
        else if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "failed", "gourmand_crop_not_ready", WalnutAfter(job));
    }

    private void TickWalnutMermaid(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandSouthEast southEast)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (southEast.mermaidPuzzleFinished.Value)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (!Game1.IsRainingHere(southEast))
        {
            Finish(job, "failed", "weather_not_rainy", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
            return;

        // 阶段 0：在 5 个石子柱下方放置并调音 5 个长笛块（2, 11, 9, 5, 7）
        if (w.SubIndex < w.MermaidTiles.Count)
        {
            var tile = w.MermaidTiles[w.SubIndex];
            var vec = tile.ToVector2();
            if (!location.Objects.TryGetValue(vec, out var existing) || !ItemRegistry.HasItemId(existing, "(BC)464"))
            {
                int slot = FindItemSlot(player, "(BC)464", "(O)464");
                if (slot < 0 || player.Items[slot] is not StardewValley.Object flute)
                {
                    Finish(job, "failed", "item_missing", WalnutAfter(job, "flute_block"));
                    return;
                }
                if (!ApproachWalnutTarget(job, location, player, tile))
                    return;
                player.CurrentToolIndex = slot;
                if (flute.placementAction(location, tile.X * Game1.tileSize, tile.Y * Game1.tileSize, player))
                    player.reduceActiveItemByOne();
                job.RouteAttempts = 0;
                return;
            }
            // 原版长笛块初始音高为 1（preservedParentSheetIndex / scale 调音：右键点击 pitch - 1 次）
            int desiredPitch = w.MermaidPitches[w.SubIndex] * 100;
            if (existing.preservedParentSheetIndex.Value != desiredPitch.ToString())
            {
                if (!ApproachWalnutTarget(job, location, player, tile))
                    return;
                existing.checkForAction(player);
                job.RouteAttempts = 0;
                return;
            }
            w.SubIndex++;
            job.RouteAttempts = 0;
            return;
        }
        // 阶段 1：从左到右依次走过 5 块长笛块触发演奏
        if (w.Stage == 0)
        {
            if (ApproachWalnutTarget(job, location, player, new Point(19, 21), exact: true))
            {
                w.Stage = 1;
                job.RouteAttempts = 0;
            }
            return;
        }
        if (w.Stage == 1)
        {
            if (ApproachWalnutTarget(job, location, player, new Point(29, 21), exact: true))
            {
                w.Stage = 2;
                w.PhaseDeadline = Environment.TickCount64 + 4000;
            }
            return;
        }
        if (southEast.mermaidPuzzleFinished.Value)
            Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
        else if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "unknown", "mermaid_unverified", WalnutAfter(job));
    }

    private void TickWalnutMusselNode(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || player.UsingTool)
            return;
        int pickSlot = FindToolSlot<Pickaxe>(player);
        if (pickSlot < 0)
        {
            Finish(job, "failed", "tool_missing", WalnutAfter(job, "pickaxe"));
            return;
        }
        var targetVec = job.Request.Target.ToVector2();
        if (!location.Objects.TryGetValue(targetVec, out var node) || node.QualifiedItemId != "(O)25")
        {
            var nearest = location.Objects.Pairs
                .Where(pair => pair.Value.QualifiedItemId == "(O)25")
                .OrderBy(pair => Vector2.DistanceSquared(pair.Key, player.Tile))
                .FirstOrDefault();
            if (nearest.Value is null)
            {
                Finish(job, w.Stage > 0 ? "succeeded" : "failed",
                    w.Stage > 0 ? "mussel_cleared" : "no_mussel_nodes", WalnutAfter(job));
                return;
            }
            targetVec = nearest.Key;
        }
        var tile = targetVec.ToPoint();
        if (!ApproachWalnutTarget(job, location, player, tile))
            return;
        int dir = Array.IndexOf(Directions, tile - player.TilePoint);
        if (dir >= 0)
            player.faceDirection(dir);
        player.CurrentToolIndex = pickSlot;
        var pick = (Pickaxe)player.Items[pickSlot]!;
        pick.DoFunction(location, tile.X * Game1.tileSize + 32, tile.Y * Game1.tileSize + 32, 1, player);
        w.Stage++;
        if (!location.Objects.ContainsKey(targetVec) || w.Stage >= 6)
            Finish(job, "succeeded", "mussel_mined", WalnutAfter(job));
    }

    private void TickWalnutDarts(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandSouthEastCave)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
                return;
            var board = new Point(24, 15);
            if (!ApproachWalnutTarget(job, location, player, board))
                return;
            location.performAction("DartsGame", player, new Location(board.X, board.Y));
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 3000;
            return;
        }
        if (Game1.activeClickableMenu is DialogueBox)
        {
            var menu = Menus.Read();
            var yes = menu?.options.FirstOrDefault(o =>
                string.Equals(o.key, "Yes", StringComparison.OrdinalIgnoreCase) || o.id == "response:0");
            if (yes is { available: true })
                Menus.Choose(yes.id, useSelectedResponse: true);
            return;
        }
        if (Game1.currentMinigame is not null)
            Finish(job, "succeeded", "darts_started", WalnutAfter(job));
        else if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "failed", "darts_unavailable", WalnutAfter(job));
    }
}
