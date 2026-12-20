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
        public int StartDay { get; init; }
        public int Stage { get; set; }
        public int SubIndex { get; set; }
        public Point ActiveTarget { get; set; }
        public bool WalkExact { get; set; }
        public long PhaseDeadline { get; set; }
        public bool MutexRequested { get; set; }
        public int InitialDarts { get; set; }
        public ItemPedestal? PendingPedestal { get; set; }
        public List<Point> MermaidTiles { get; } =
        [
            new(18, 28), new(20, 28), new(22, 28), new(24, 28), new(26, 28),
        ];
        public int[] MermaidPitches { get; } = [2, 11, 9, 5, 7];
    }

    private void TickWalnutAction(Job job, GameLocation location, Farmer player)
    {
        if (Context.IsSplitScreen)
        {
            Finish(job, "failed", "multiplayer_unsupported", WalnutAfter(job));
            return;
        }
        if (Game1.IsClient && !IslandWalnuts.IsHostAvailable())
        {
            Finish(job, "failed", "multiplayer_host_unavailable", WalnutAfter(job));
            return;
        }
        long timeoutMs = job.Walnut?.Task is "crystal_cave" or "gourmand_frog" or "sleep_bed" ? 120000
            : job.Walnut?.Task is "volcano_dungeon" or "volcano_west_exit" or "volcano_exit" ? 75000 : 35000;
        if (job.Elapsed.ElapsedMilliseconds >= timeoutMs)
        {
            Finish(job, "failed", "walnut_action_timeout", WalnutAfter(job));
            return;
        }
        if (job.Walnut is { Task: "sleep_bed" })
        {
            TickWalnutSleepBed(job, job.Walnut, location, player);
            return;
        }
        if (location.NameOrUniqueName != job.Request.Map)
        {
            // 饕餮青蛙验收、乘船/巴士、孤岛传送口与火山切层均会正常切图
            if (job.Walnut is { Task: "gourmand_frog", Stage: >= 1 })
                return;
            if (job.Walnut is { Task: "boat_return", Stage: >= 1 })
            {
                if (!Game1.isWarping && !Game1.eventUp && Context.IsPlayerFree)
                    Finish(job, "succeeded", "returned_from_island", WalnutAfter(job));
                return;
            }
            if (job.Walnut is { Task: "bus_to_desert", Stage: >= 1 })
            {
                if (!Game1.isWarping && !Game1.eventUp && Context.IsPlayerFree)
                    Finish(job, "succeeded", "arrived_desert", WalnutAfter(job, location.NameOrUniqueName));
                return;
            }
            if (job.Walnut is { Task: "island_ledge_warp", Stage: >= 1 })
            {
                if (!Game1.isWarping && !Game1.eventUp && Context.IsPlayerFree)
                    Finish(job, "succeeded", "ledge_warped", WalnutAfter(job, location.NameOrUniqueName));
                return;
            }
            if (job.Walnut is { Task: "volcano_enter" or "volcano_exit" or "volcano_dungeon" or "volcano_west_exit" })
            {
                if (!Game1.isWarping && Context.IsPlayerFree)
                    Finish(job, "succeeded", "volcano_floor_changed", WalnutAfter(job, location.NameOrUniqueName));
                return;
            }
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
                StartDay = Game1.Date.TotalDays,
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
        // 若恰好处于可跳过的非节日姜岛过场（如雷欧树屋鹦鹉过场），在启动动作前自动跳过避免卡死
        if (w.Stage == 0 && w.Task is not ("gourmand_frog" or "birdie_quest" or "sleep_bed")
            && Game1.eventUp && location.currentEvent is { isFestival: false } ev)
        {
            ev.skipEvent();
            return;
        }
        // 若恰好弹出非问答单页提示框（如首次获得金核桃弹窗），在启动动作前自动点“继续”避免卡住超时
        if (w.Stage == 0 && !Game1.eventUp && Game1.activeClickableMenu is DialogueBox popup && !popup.isQuestion)
        {
            popup.finishTyping();
            popup.receiveLeftClick(popup.x + 16, popup.y + 16);
            return;
        }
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
            case "tiger_slime":
                TickWalnutTigerSlime(job, w, location, player);
                return;
            case "island_farming":
                TickWalnutIslandFarming(job, w, location, player);
                return;
            case "golden_coconut":
                TickWalnutGoldenCoconut(job, w, location, player);
                return;
            case "birdie_quest":
                TickWalnutBirdie(job, w, location, player);
                return;
            case "volcano_enter":
                TickWalnutVolcanoEnter(job, w, location, player);
                return;
            case "volcano_exit":
                TickWalnutVolcanoExit(job, w, location, player);
                return;
            case "volcano_dungeon":
                TickWalnutVolcano(job, w, location, player);
                return;
            case "volcano_west_exit":
                TickWalnutVolcanoWestExit(job, w, location, player);
                return;
            case "island_ledge_warp":
                TickWalnutIslandLedgeWarp(job, w, location, player);
                return;
            case "north_bridge_cross":
                TickWalnutNorthBridgeCross(job, w, location, player);
                return;
            case "refill_can":
                TickWalnutRefillCan(job, w, location, player);
                return;
            case "eat_food":
                TickWalnutEatFood(job, w, location, player);
                return;
            case "bus_to_desert":
                TickWalnutBusToDesert(job, w, location, player);
                return;
            case "sleep_bed":
                TickWalnutSleepBed(job, w, location, player);
                return;
            case "boat_return":
                TickWalnutBoatReturn(job, w, location, player);
                return;
            case "dismiss_popup":
                TickWalnutDismissPopup(job, w, location, player);
                return;
            default:
                Finish(job, "failed", "invalid_walnut_task");
                return;
        }
    }

    private void TickWalnutDismissPopup(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (w.Stage == 0)
        {
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 3000;
        }
        if (Game1.eventUp && location.currentEvent is { isFestival: false } ev)
        {
            ev.skipEvent();
            if (Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, "failed", "player_busy", WalnutAfter(job, "event_skip_timeout"));
            return;
        }
        if (!Game1.eventUp && Game1.activeClickableMenu is DialogueBox popup && !popup.isQuestion)
        {
            popup.finishTyping();
            popup.receiveLeftClick(popup.x + 16, popup.y + 16);
            if (Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, "failed", "player_busy", WalnutAfter(job, "dialogue_dismiss_timeout"));
            return;
        }
        if (!Game1.eventUp && Game1.activeClickableMenu is null && Context.IsPlayerFree && player.CanMove && !player.UsingTool)
        {
            Finish(job, "succeeded", "popup_dismissed", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || Game1.eventUp || Game1.currentMinigame is not null)
        {
            Finish(job, "failed", "player_busy", WalnutAfter(job, "non_dismissible_busy"));
            return;
        }
        if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "failed", "player_busy", WalnutAfter(job));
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
        if (FindRoute(location, player, target, adjacent: !exact) is { } path)
        {
            if (++job.RouteAttempts > 8)
            {
                Finish(job, "failed", "unreachable", WalnutAfter(job));
                return false;
            }
            StartRoute(job, location, player, path);
            return false;
        }
        // 直达路径被杂草/树枝/石块/骨头矿点挡住时，自动寻找路径上首个可清除障碍并清除
        if (TryClearBlockingObstacle(job, location, player, target, adjacent: !exact))
            return false;
        Finish(job, "failed", "unreachable", WalnutAfter(job));
        return false;
    }

    private static bool IsClearableIslandObstacle(StardewValley.Object obj)
        => obj.IsWeeds() || obj.IsTwig() || obj.IsBreakableStone()
            || (obj.IsSpawnedObject && obj.isForage())
            || obj.QualifiedItemId is "(O)25" or "(O)816" or "(O)817" or "(O)818" or "(O)819";

    private static bool IsClearableAt(GameLocation location, Point tile)
    {
        var v = tile.ToVector2();
        if (location.Objects.TryGetValue(v, out var obj) && IsClearableIslandObstacle(obj))
            return true;
        if (location.terrainFeatures.TryGetValue(v, out var tf) && tf is Tree)
            return true;
        if (location.resourceClumps.Any(c => c.occupiesTile(tile.X, tile.Y)))
            return true;
        return false;
    }

    private bool TryClearTileBlocker(GameLocation location, Farmer player, Point blocker)
    {
        // 清理障碍前若体力偏低，自动吃背包安全补给避免空挥耗尽
        if (player.Stamina < 30f)
        {
            int foodSlot = FindItemSlot(player, "(O)424", "(O)196", "(O)226", "(O)227", "(O)832");
            if (foodSlot >= 0 && player.Items[foodSlot] is StardewValley.Object food)
            {
                player.eatObject(food);
                food.Stack--;
                if (food.Stack <= 0)
                    player.Items[foodSlot] = null;
            }
        }
        var v = blocker.ToVector2();
        int dir = Array.IndexOf(Directions, blocker - player.TilePoint);
        if (dir >= 0)
            player.faceDirection(dir);
        int px = blocker.X * Game1.tileSize + 32;
        int py = blocker.Y * Game1.tileSize + 32;

        if (location.Objects.TryGetValue(v, out var blockerObj) && IsClearableIslandObstacle(blockerObj))
        {
            if (blockerObj.IsSpawnedObject && blockerObj.isForage())
            {
                location.checkAction(new Location(blocker.X, blocker.Y), Game1.viewport, player);
                return true;
            }
            if (blockerObj.IsWeeds())
            {
                int slot = FindMeleeWeaponSlot(player) is >= 0 and var m ? m : FindToolSlot<Axe>(player);
                if (slot < 0 || player.Items[slot] is not Tool weedTool)
                    return false;
                player.CurrentToolIndex = slot;
                if (weedTool is MeleeWeapon weapon)
                    weapon.lastUser = player;
                if (blockerObj.performToolAction(weedTool))
                    location.Objects.Remove(v);
                return true;
            }
            int toolSlot = blockerObj.IsTwig() ? FindToolSlot<Axe>(player) : FindToolSlot<Pickaxe>(player);
            if (toolSlot < 0 || player.Items[toolSlot] is not Tool tool)
                return false;
            player.CurrentToolIndex = toolSlot;
            player.toolPower.Value = 0;
            tool.swingTicker++;
            tool.DoFunction(location, px, py, 1, player);
            return true;
        }
        if (location.resourceClumps.FirstOrDefault(c => c.occupiesTile(blocker.X, blocker.Y)) is { } clump)
        {
            bool isWood = clump.parentSheetIndex.Value is 600 or 602;
            int toolSlot = isWood ? FindToolSlot<Axe>(player) : FindToolSlot<Pickaxe>(player);
            if (toolSlot < 0 || player.Items[toolSlot] is not Tool tool)
                return false;
            player.CurrentToolIndex = toolSlot;
            player.toolPower.Value = 0;
            tool.swingTicker++;
            if (clump.performToolAction(tool, 1, clump.Tile))
                location.resourceClumps.Remove(clump);
            else
                player.Stamina = Math.Max(0f, player.Stamina - 2f);
            return true;
        }
        if (location.terrainFeatures.TryGetValue(v, out var tf) && tf is Tree)
        {
            int axeSlot = FindToolSlot<Axe>(player);
            if (axeSlot < 0 || player.Items[axeSlot] is not Tool axe)
                return false;
            player.CurrentToolIndex = axeSlot;
            player.toolPower.Value = 0;
            axe.swingTicker++;
            axe.DoFunction(location, px, py, 1, player);
            return true;
        }
        return false;
    }

    private bool TryClearBlockingObstacle(Job job, GameLocation location, Farmer player, Point target, bool adjacent)
    {
        var start = player.TilePoint;
        var dist = new Dictionary<Point, int> { [start] = 0 };
        var parent = new Dictionary<Point, Point> { [start] = start };
        var pq = new PriorityQueue<Point, int>();
        pq.Enqueue(start, 0);
        Point? goalReached = null;

        while (pq.TryDequeue(out Point cur, out int d) && dist.Count <= 20000)
        {
            if (d > dist[cur])
                continue;
            if (adjacent ? Array.IndexOf(Directions, target - cur) >= 0 : cur == target)
            {
                goalReached = cur;
                break;
            }
            foreach (var offset in Directions)
            {
                Point next = cur + offset;
                if ((adjacent && next == target) || !InBounds(location, next))
                    continue;
                int stepCost;
                if (RoutePassable(location, player, next))
                    stepCost = 1;
                else if (IsClearableAt(location, next))
                    stepCost = 12;
                else
                    continue;
                int nd = d + stepCost;
                if (!dist.TryGetValue(next, out int prev) || nd < prev)
                {
                    dist[next] = nd;
                    parent[next] = cur;
                    pq.Enqueue(next, nd);
                }
            }
        }
        if (goalReached is null)
            return false;

        // 沿最短路径找到第一个可清除的障碍格
        var chain = new List<Point>();
        for (Point p = goalReached.Value; p != start; p = parent[p])
            chain.Add(p);
        chain.Reverse();
        Point blocker = default;
        bool hasBlocker = false;
        foreach (var p in chain)
        {
            if (IsClearableAt(location, p))
            {
                blocker = p;
                hasBlocker = true;
                break;
            }
        }
        if (!hasBlocker)
            return false;

        if (Array.IndexOf(Directions, blocker - player.TilePoint) >= 0)
        {
            if (!TryClearTileBlocker(location, player, blocker))
                return false;
            job.RouteAttempts = 0;
            return true;
        }
        if (FindRoute(location, player, blocker, adjacent: true) is { } toBlocker)
        {
            StartRoute(job, location, player, toBlocker);
            return true;
        }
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
            var rightTile = new Point(bushTile.X + 1, bushTile.Y); // walnutBush (size=4) 占 2 格宽
            // 先检查当前是否已站在树丛左右两格的四邻或对角位置
            bool nearBush = (Math.Abs(player.TilePoint.X - bushTile.X) <= 1 && Math.Abs(player.TilePoint.Y - bushTile.Y) <= 1)
                || (Math.Abs(player.TilePoint.X - rightTile.X) <= 1 && Math.Abs(player.TilePoint.Y - rightTile.Y) <= 1);
            if (!nearBush)
            {
                if (FollowRoute(job, player))
                    return;
                // 候选站位：先四邻（左右两格），再对角（如 IslandWest (15, 3) 仅 (14, 4) 可站）
                var candidates = new List<Point>
                {
                    new(bushTile.X, bushTile.Y - 1), new(bushTile.X, bushTile.Y + 1), new(bushTile.X - 1, bushTile.Y),
                    new(rightTile.X, rightTile.Y - 1), new(rightTile.X, rightTile.Y + 1), new(rightTile.X + 1, rightTile.Y),
                    new(bushTile.X - 1, bushTile.Y + 1), new(bushTile.X - 1, bushTile.Y - 1),
                    new(rightTile.X + 1, rightTile.Y + 1), new(rightTile.X + 1, rightTile.Y - 1),
                };
                Point? chosen = null;
                Stack<Point>? bestPath = null;
                foreach (var c in candidates)
                {
                    if (!InBounds(location, c) || !RoutePassable(location, player, c))
                        continue;
                    if (FindRoute(location, player, c, adjacent: false) is { } p && (bestPath is null || p.Count < bestPath.Count))
                    {
                        bestPath = p;
                        chosen = c;
                    }
                }
                if (bestPath is not null)
                {
                    if (++job.RouteAttempts > 8)
                    {
                        Finish(job, "failed", "unreachable", WalnutAfter(job));
                        return;
                    }
                    StartRoute(job, location, player, bestPath);
                    return;
                }
                // 直达被杂草/石块/树挡住时，尝试向任一候选站位自动清障
                foreach (var c in candidates)
                {
                    if (InBounds(location, c) && TryClearBlockingObstacle(job, location, player, c, adjacent: false))
                        return;
                }
                Finish(job, "failed", "unreachable", WalnutAfter(job));
                return;
            }
            player.faceDirection(DirectionToward(player.TilePoint, bushTile));
            bush.performUseAction(bush.Tile);
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + (Game1.IsClient ? 2500 : 1800);
            return;
        }
        bool tracked = w.TrackerKey is not null && Game1.player.team.collectedNutTracker.Contains(w.TrackerKey);
        if (tracked || Game1.netWorldState.Value.GoldenWalnutsFound > w.FoundBefore
            || (!Game1.IsClient && bush.tileSheetOffset.Value == 0))
            Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
        else if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, bush.tileSheetOffset.Value == 0 ? "succeeded" : "unknown",
                bush.tileSheetOffset.Value == 0 ? "walnut_collected" : "walnut_unverified", WalnutAfter(job));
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
            // 若目标格上恰好刷出了巨石(ResourceClump)、树木、杂草/石块/可拾取物或已有耕地，先清理再锄地
            var vec = job.Request.Target.ToVector2();
            if (IsClearableAt(location, job.Request.Target))
            {
                if (TryClearTileBlocker(location, player, job.Request.Target))
                    return;
            }
            if (location.terrainFeatures.TryGetValue(vec, out var existingTf) && existingTf is HoeDirt)
            {
                int pickSlot = FindToolSlot<Pickaxe>(player);
                if (pickSlot >= 0 && player.Items[pickSlot] is Tool pick)
                {
                    player.CurrentToolIndex = pickSlot;
                    pick.DoFunction(location, job.Request.Target.X * 64 + 32, job.Request.Target.Y * 64 + 32, 1, player);
                    return;
                }
            }
            player.CurrentToolIndex = hoeSlot;
            var hoe = (Hoe)player.Items[hoeSlot]!;
            int px = job.Request.Target.X * Game1.tileSize + Game1.tileSize / 2;
            int py = job.Request.Target.Y * Game1.tileSize + Game1.tileSize / 2;
            hoe.DoFunction(location, px, py, 1, player);
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + (Game1.IsClient ? 3500 : 2500);
            return;
        }
        bool dug = w.TrackerKey is not null
            && (Game1.player.team.collectedNutTracker.Contains(w.TrackerKey)
                || Game1.player.team.limitedNutDrops.TryGetValue(w.TrackerKey, out int cnt) && cnt > 0);
        if (dug)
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
            int toolSlot = FindToolSlot<Axe>(player);
            if (toolSlot < 0)
                toolSlot = FindToolSlot<Pickaxe>(player);
            if (toolSlot < 0)
            {
                Finish(job, "failed", "tool_missing", WalnutAfter(job, "axe"));
                return;
            }
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || player.UsingTool)
                return;
            var treeTile = new Point(10, 8);
            if (!ApproachWalnutTarget(job, location, player, treeTile))
                return;
            int dir = Array.IndexOf(Directions, treeTile - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            player.CurrentToolIndex = toolSlot;
            var tool = (Tool)player.Items[toolSlot]!;
            location.performToolAction(tool, treeTile.X, treeTile.Y);
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + (Game1.IsClient ? 3500 : 2500);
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
            // 火山口左侧大树核桃命中区域为 x=57..60, y=9，站到同列南侧可通行格朝上发射
            var vantage = new Point(58, 16);
            if (!ApproachWalnutTarget(job, location, player, vantage, exact: true))
                return;
            player.CurrentToolIndex = slingSlot;
            player.faceDirection(0);
            var ammoObj = slingshot.attachments[0]!;
            var firedAmmo = (StardewValley.Object)ammoObj.getOne();
            if (ammoObj.ConsumeStack(1) is null)
                slingshot.attachments[0] = null;
            Vector2 origin = slingshot.GetShootOrigin(player);
            Vector2 targetPx = new(58 * Game1.tileSize + 32, 9 * Game1.tileSize + 32);
            Vector2 vel = Utility.getVelocityTowardPoint(origin, targetPx, 18f);
            location.projectiles.Add(new StardewValley.Projectiles.BasicProjectile(
                slingshot.GetAmmoDamage(firedAmmo), -1, 0, 0, 0f,
                vel.X, vel.Y, origin - new Vector2(32f, 32f),
                slingshot.GetAmmoCollisionSound(firedAmmo), null, null,
                explode: false, damagesMonsters: true, location, player,
                slingshot.GetAmmoCollisionBehavior(firedAmmo), firedAmmo.ItemId));
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + (Game1.IsClient ? 4500 : 3500);
            return;
        }
        if (north.treeNutShot.Value)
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
        if (w.Stage == 1)
        {
            if (Game1.player.team.collectedNutTracker.Contains("SandDuggy")
                || Game1.netWorldState.Value.GoldenWalnutsFound > w.FoundBefore)
                Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
            else if (Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, duggy is null || duggy.whacked.Value ? "succeeded" : "unknown",
                    duggy is null || duggy.whacked.Value ? "walnut_collected" : "walnut_unverified", WalnutAfter(job));
            return;
        }
        if (duggy is null || duggy.whacked.Value)
        {
            Finish(job, "succeeded", "already_collected", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || player.UsingTool)
            return;

        // 优先策略：持有铜级及以上水壶时，站在沙地鼠当前洞口正上方/下方 3 格处（超出 NearFarmer 逃逸半径）蓄力浇水直接命中！
        int canSlot = FindToolSlot<WateringCan>(player);
        int holeIdx = duggy.currentHoleIndex.Value;
        if (canSlot >= 0 && player.Items[canSlot] is WateringCan can && can.UpgradeLevel >= 1 && can.WaterLeft > 0
            && holeIdx >= 0 && holeIdx < duggy.holeLocations.Count)
        {
            var hole = duggy.holeLocations[holeIdx];
            var stand = new Point(hole.X, hole.Y - 3);
            if (!ApproachWalnutTarget(job, location, player, stand, exact: true))
                return;
            // 到达站位后确认沙地鼠仍在当前洞口并朝洞口方向使用升级水壶
            int curIdx = duggy.currentHoleIndex.Value;
            if (curIdx >= 0 && curIdx < duggy.holeLocations.Count)
            {
                var curHole = duggy.holeLocations[curIdx];
                if (Math.Abs(curHole.X - player.TilePoint.X) <= 1 && Math.Abs(curHole.Y - player.TilePoint.Y) <= 5)
                {
                    player.faceDirection(curHole.Y >= player.TilePoint.Y ? 2 : 0);
                    player.CurrentToolIndex = canSlot;
                    location.performToolAction(can, curHole.X, curHole.Y);
                    can.WaterLeft = Math.Max(0, can.WaterLeft - 1);
                    if (duggy.whacked.Value || Game1.player.team.collectedNutTracker.Contains("SandDuggy"))
                    {
                        if (!Game1.IsClient || Game1.player.team.collectedNutTracker.Contains("SandDuggy"))
                            Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
                        else
                        {
                            w.Stage = 1;
                            w.PhaseDeadline = Environment.TickCount64 + 2500;
                        }
                        return;
                    }
                }
            }
            job.RouteAttempts = 0;
            return;
        }

        // 备选策略（无升级水壶）：先用锄头锄开前 3 个空洞口，迫使 SandDuggy 锁定在最后 1 个洞口后再命中
        int hoeSlot = FindToolSlot<Hoe>(player);
        if (hoeSlot < 0)
        {
            Finish(job, "failed", "tool_missing", WalnutAfter(job, "hoe"));
            return;
        }
        var openHoles = new List<Point>();
        foreach (var hole in duggy.holeLocations)
        {
            if (!location.terrainFeatures.ContainsKey(hole.ToVector2()) && !location.Objects.ContainsKey(hole.ToVector2()))
                openHoles.Add(hole);
        }
        if (openHoles.Count > 1)
        {
            Point activeHole = holeIdx >= 0 && holeIdx < duggy.holeLocations.Count ? duggy.holeLocations[holeIdx] : openHoles[0];
            Point toBlock = openHoles.FirstOrDefault(h => h != activeHole);
            if (toBlock == default)
                toBlock = openHoles[0];
            if (!ApproachWalnutTarget(job, location, player, toBlock))
                return;
            int bdir = Array.IndexOf(Directions, toBlock - player.TilePoint);
            if (bdir >= 0)
                player.faceDirection(bdir);
            player.CurrentToolIndex = hoeSlot;
            ((Hoe)player.Items[hoeSlot]!).DoFunction(location, toBlock.X * Game1.tileSize + 32, toBlock.Y * Game1.tileSize + 32, 1, player);
            job.RouteAttempts = 0;
            return;
        }
        if (holeIdx < 0 || holeIdx >= duggy.holeLocations.Count)
            return;
        var finalHole = duggy.holeLocations[holeIdx];
        if (!ApproachWalnutTarget(job, location, player, finalHole))
            return;
        int dir = Array.IndexOf(Directions, finalHole - player.TilePoint);
        if (dir >= 0)
            player.faceDirection(dir);
        player.CurrentToolIndex = hoeSlot;
        location.performToolAction((Tool)player.Items[hoeSlot]!, finalHole.X, finalHole.Y);
        if (duggy.whacked.Value || Game1.player.team.collectedNutTracker.Contains("SandDuggy"))
        {
            if (!Game1.IsClient || Game1.player.team.collectedNutTracker.Contains("SandDuggy"))
                Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
            else
            {
                w.Stage = 1;
                w.PhaseDeadline = Environment.TickCount64 + 2500;
            }
        }
        return;
    }

    private void TickWalnutParrotUnlock(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandLocation island)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        // 严格优先按 upgradeName 匹配，避免 IslandWest (81, 40) 处的 House_Mailbox 遮蔽 House
        var perch = !string.IsNullOrWhiteSpace(w.PerchId)
            ? island.parrotUpgradePerches.FirstOrDefault(p =>
                string.Equals(p.upgradeName.Value, w.PerchId, StringComparison.OrdinalIgnoreCase))
            : island.parrotUpgradePerches.FirstOrDefault(p => p.tilePosition.Value == job.Request.Target);
        if (perch is null)
        {
            Finish(job, "failed", "parrot_not_found", WalnutAfter(job));
            return;
        }
        if (perch.currentState.Value == StardewValley.BellsAndWhistles.ParrotUpgradePerch.UpgradeState.Complete)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_unlocked" : "parrot_unlocked", WalnutAfter(job));
            return;
        }
        if (!perch.IsAvailable())
        {
            Finish(job, "failed", "parrot_not_available", WalnutAfter(job));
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
            perch.CheckAction(new Location(perchTile.X, perchTile.Y), player);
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
                w.PhaseDeadline = Environment.TickCount64 + 15000;
            }
            return;
        }
        // 等待鹦鹉飞入动画完成（UpgradeState.Complete），并额外等待 600ms 让 parrotBoyEvent 等后置过场触发并跳过
        if (perch.currentState.Value == StardewValley.BellsAndWhistles.ParrotUpgradePerch.UpgradeState.Complete)
        {
            if (Game1.eventUp && location.currentEvent is { isFestival: false } ev)
            {
                ev.skipEvent();
                return;
            }
            if (w.Stage < 3)
            {
                w.Stage = 3;
                w.PhaseDeadline = Environment.TickCount64 + 600;
                return;
            }
            if (Environment.TickCount64 >= w.PhaseDeadline && !Game1.eventUp && Game1.activeClickableMenu is null && Context.IsPlayerFree)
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
            w.PhaseDeadline = Environment.TickCount64 + (Game1.IsClient ? 8000 : 6000);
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

        // 联机客机上 performObjectDropInAction 通过异步 itemModifyMutex 同步基座，放置后先等待同步回执，避免重复扣宝石
        if (w.Stage == 1 && w.PendingPedestal is { } pending)
        {
            if (pending.match.Value)
            {
                w.PendingPedestal = null;
                w.Stage = 3;
            }
            else if (Environment.TickCount64 < w.PhaseDeadline)
                return;
            else
            {
                w.PendingPedestal = null;
                w.Stage = 3;
            }
        }
        if (w.Stage == 2)
        {
            if (Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, "unknown", "gem_shrine_unverified", WalnutAfter(job));
            return;
        }

        var pedestals = IslandWalnuts.ReadShrinePedestals(shrine);
        if (pedestals.Count == 0)
        {
            Finish(job, "failed", "gem_shrine_pedestals_missing", WalnutAfter(job));
            return;
        }
        var next = pedestals.FirstOrDefault(p => !p.match.Value);
        if (next is null)
        {
            if (!Game1.IsClient)
            {
                Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
                return;
            }
            w.Stage = 2;
            w.PhaseDeadline = Environment.TickCount64 + 4000;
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
        var gemItem = player.Items[gemSlot]!;
        if (next.performObjectDropInAction(gemItem, probe: false, player))
        {
            player.reduceActiveItemByOne();
            w.PendingPedestal = next;
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + (Game1.IsClient ? 2500 : 500);
        }
        else if (next.heldObject.Value is not null)
        {
            // 若基座上原本摆了错误宝石，原版先弹出旧宝石；稍等一帧再放入正确宝石
            w.PendingPedestal = next;
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 800;
        }
        job.RouteAttempts = 0;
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

        // 阶段 0：定位并激活狮子雕像开始记忆游戏
        if (!cave.isActivated.Value)
        {
            if (w.Stage == 10 && Environment.TickCount64 < w.PhaseDeadline)
                return;
            Point statue = FindBuildingActionTile(location, "CrystalCaveActivate") ?? new Point(6, 4);
            if (!ApproachWalnutTarget(job, location, player, statue))
                return;
            int dir = Array.IndexOf(Directions, statue - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            location.performAction("CrystalCaveActivate", player, new Location(statue.X, statue.Y));
            job.RouteAttempts = 0;
            w.Stage = 10;
            w.PhaseDeadline = Environment.TickCount64 + (Game1.IsClient ? 2000 : 500);
            return;
        }
        // 等待进入玩家输入阶段（netPhase == 2）
        if (cave.netPhase.Value != 2)
        {
            if (w.Stage == 2)
                w.Stage = 1;
            return;
        }
        int seqIdx = cave.currentCrystalSequenceIndex.Value;
        // 联机客机点击水晶后，由房主校验并递增 currentCrystalSequenceIndex；等待同步后再敲下一颗，避免重复敲击重置谜题
        if (w.Stage == 2)
        {
            if (seqIdx != w.SubIndex)
                w.Stage = 1;
            else if (Environment.TickCount64 < w.PhaseDeadline)
                return;
            else
                w.Stage = 1;
        }
        if (seqIdx < 0 || seqIdx >= cave.currentCrystalSequence.Count)
            return;

        int crystalIdx = cave.currentCrystalSequence[seqIdx];
        Point[] crystalTiles = [new(3, 4), new(4, 6), new(6, 7), new(8, 6), new(9, 4)];
        if (crystalIdx < 0 || crystalIdx >= crystalTiles.Length)
            return;
        var target = crystalTiles[crystalIdx];
        if (!ApproachWalnutTarget(job, location, player, target))
            return;
        int cdir = Array.IndexOf(Directions, target - player.TilePoint);
        if (cdir >= 0)
            player.faceDirection(cdir);
        location.performAction($"Crystal {crystalIdx + 1}", player, new Location(target.X, target.Y));
        job.RouteAttempts = 0;
        w.SubIndex = seqIdx;
        w.Stage = 2;
        w.PhaseDeadline = Environment.TickCount64 + (Game1.IsClient ? 2500 : 500);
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
            var standInFront = new Point(21, 48);
            if (!ApproachWalnutTarget(job, location, player, standInFront, exact: true))
                return;
            player.CurrentToolIndex = bombSlot;
            var placeTile = player.TilePoint;
            if (bomb.placementAction(location, placeTile.X * Game1.tileSize, placeTile.Y * Game1.tileSize, player))
                player.reduceActiveItemByOne();
            job.RouteAttempts = 0;
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 8000;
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
        if (office.getSafariGuy() is null)
        {
            Finish(job, "failed", "professor_snail_missing", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0 && office.hasFailedSurveyToday.Value)
        {
            Finish(job, "failed", "survey_failed_today", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
                return;
            Point surveyTile = FindBuildingActionTile(location, "FieldOfficeSurvey") ?? new Point(4, 7);
            if (!ApproachWalnutTarget(job, location, player, surveyTile))
                return;
            int dir = Array.IndexOf(Directions, surveyTile - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            location.performAction("FieldOfficeSurvey", player, new Location(surveyTile.X, surveyTile.Y));
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 8000;
            return;
        }
        if (Game1.activeClickableMenu is DialogueBox)
        {
            var menu = Menus.Read();
            if (menu is not null && menu.options.Length > 0)
            {
                string wantAnswer = isFlowers ? "22" : "18";
                var pick = menu.options.FirstOrDefault(o =>
                    string.Equals(o.key, "Correct", StringComparison.OrdinalIgnoreCase)
                    || string.Equals(o.key, "Yes", StringComparison.OrdinalIgnoreCase)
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
        if (office.getSafariGuy() is null)
        {
            Finish(job, "failed", "professor_snail_missing", WalnutAfter(job));
            return;
        }
        if (w.MutexRequested)
        {
            if (Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, "failed", "field_office_locked", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
            return;
        Point desk = FindBuildingActionTile(location, "FieldOfficeDesk") ?? new Point(4, 7);
        if (!ApproachWalnutTarget(job, location, player, desk))
            return;

        // 遵循原版联机互斥锁 safariGuyMutex，避免多名玩家并发捐赠化石或重复领取奖励
        w.MutexRequested = true;
        w.PhaseDeadline = Environment.TickCount64 + 4000;
        office.safariGuyMutex.RequestLock(() =>
        {
            try
            {
                if (!ReferenceEquals(active, job) || !ReferenceEquals(Game1.currentLocation, office))
                    return;
                // 按原版 FieldOfficeMenu.getDonationPieceIndexNeededForSpot 11 个槽位核对并捐赠
                string[] slotItems =
                [
                    "(O)823", "(O)824", "(O)823", "(O)822", "(O)821", "(O)820",
                    "(O)826", "(O)826", "(O)825", "(O)827", "(O)828",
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
                // 同步领取 uncollectedRewards 中的金核桃及道具奖励
                int claimedNuts = 0;
                for (int i = office.uncollectedRewards.Count - 1; i >= 0; i--)
                {
                    var reward = office.uncollectedRewards[i];
                    if (reward is null)
                        continue;
                    if (reward.QualifiedItemId == "(O)73")
                    {
                        player.foundWalnut(reward.Stack);
                        claimedNuts += reward.Stack;
                        office.uncollectedRewards.RemoveAt(i);
                    }
                    else if (player.addItemToInventoryBool(reward))
                    {
                        office.uncollectedRewards.RemoveAt(i);
                    }
                }
                if (donatedNow == 0 && claimedNuts == 0)
                    Finish(job, "failed", "item_missing", WalnutAfter(job, "fossils"));
                else
                    Finish(job, "succeeded", "fossil_donated", WalnutAfter(job, $"donated:{donatedNow},nuts:{claimedNuts}"));
            }
            finally
            {
                if (office.safariGuyMutex.IsLockHeld())
                    office.safariGuyMutex.ReleaseLock();
            }
        }, () =>
        {
            if (ReferenceEquals(active, job))
                Finish(job, "failed", "field_office_locked", WalnutAfter(job));
        });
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
            w.PhaseDeadline = Environment.TickCount64 + 45000;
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

        // 阶段 0：在 5 个石子柱下方放置并调音 5 个长笛块（(O)464，音高 200, 1100, 900, 500, 700）
        if (w.SubIndex < w.MermaidTiles.Count)
        {
            var tile = w.MermaidTiles[w.SubIndex];
            var vec = tile.ToVector2();
            if (!location.Objects.TryGetValue(vec, out var existing) || !ItemRegistry.HasItemId(existing, "(O)464"))
            {
                int slot = FindItemSlot(player, "(O)464", "(BC)464");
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
            int desiredPitch = w.MermaidPitches[w.SubIndex] * 100;
            int currentPitch = int.TryParse(existing.preservedParentSheetIndex.Value, out int parsed) ? parsed : 0;
            if (currentPitch != desiredPitch)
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
            if (ApproachWalnutTarget(job, location, player, new Point(17, 28), exact: true))
            {
                w.Stage = 1;
                job.RouteAttempts = 0;
            }
            return;
        }
        if (w.Stage == 1)
        {
            if (ApproachWalnutTarget(job, location, player, new Point(27, 28), exact: true))
            {
                w.Stage = 2;
                w.PhaseDeadline = Environment.TickCount64 + (Game1.IsClient ? 5500 : 4000);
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
        int dartsWon = Game1.player.team.limitedNutDrops.TryGetValue("Darts", out int curDarts) ? curDarts : 0;
        if (dartsWon >= 3)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
            w.InitialDarts = dartsWon;
        if (Game1.currentMinigame is StardewValley.Minigames.Darts darts)
        {
            DriveDartsMinigame(darts);
            w.Stage = 2;
            w.PhaseDeadline = Environment.TickCount64 + 10000;
            return;
        }
        if (w.Stage == 2 && Game1.currentMinigame is null)
        {
            // 一局结束，等待联机 RequestLimitedNutDrops 回包同步后再判定胜负
            if (Game1.netWorldState.Value.GoldenWalnutsFound > w.FoundBefore || dartsWon > w.InitialDarts)
            {
                Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
                return;
            }
            w.Stage = 3;
            w.PhaseDeadline = Environment.TickCount64 + (Game1.IsClient ? 2500 : 600);
            return;
        }
        if (w.Stage == 3)
        {
            if (Game1.netWorldState.Value.GoldenWalnutsFound > w.FoundBefore || dartsWon > w.InitialDarts)
                Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
            else if (Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, "failed", "darts_lost", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
                return;
            Point board = FindBuildingActionTile(location, "DartsGame") ?? new Point(30, 8);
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
        if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "failed", "darts_unavailable", WalnutAfter(job));
    }

    private static Point? FindBuildingActionTile(GameLocation location, string actionPrefix)
    {
        var layer = location.Map?.GetLayer("Buildings");
        if (layer is null)
            return null;
        for (int y = 0; y < layer.LayerHeight; y++)
        for (int x = 0; x < layer.LayerWidth; x++)
        {
            string? prop = location.doesTileHaveProperty(x, y, "Action", "Buildings");
            if (prop is not null && prop.StartsWith(actionPrefix, StringComparison.OrdinalIgnoreCase))
                return new Point(x, y);
        }
        return null;
    }
}
