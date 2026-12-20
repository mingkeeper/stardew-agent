using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Minigames;
using StardewValley.Monsters;
using StardewValley.Objects;
using StardewValley.TerrainFeatures;
using StardewValley.Tools;
using xTile.Dimensions;

namespace AgentControl;

internal sealed partial class Control
{
    private static readonly int[] DartBoardOrder =
        [20, 1, 18, 4, 13, 6, 10, 15, 2, 17, 3, 19, 7, 16, 8, 11, 14, 9, 12, 5];

    private static void DriveDartsMinigame(Darts darts)
    {
        if (darts.currentGameState == Darts.GameState.GameOver)
        {
            darts.QuitGame();
            return;
        }
        if (darts.currentGameState != Darts.GameState.Aiming)
            return;

        // 选择当前剩余分数下最稳妥的落点（>=50 打牛眼 50，25..49 打外牛眼 25，1..20 打单倍区，21..24 打单倍 20）
        Vector2 target = ComputeDartAimOffset(darts.points);
        darts.aimPosition = darts.dartBoardCenter + target;
        darts.chargeTime = 0f;
        darts.dartCount--;
        darts.throwsCount++;
        darts.FireDart(0f);
    }

    private static Vector2 ComputeDartAimOffset(int points)
    {
        if (points >= 50)
            return Vector2.Zero; // Bullseye = 50
        if (points >= 25)
            return new Vector2(8f, 0f); // Outer bull = 25
        int want = points <= 20 ? points : 20;
        int idx = Array.IndexOf(DartBoardOrder, want);
        if (idx < 0)
            return Vector2.Zero;
        // 原版 Darts.GetPointsForAim 角度映射：每个扇区 18 度，0 号 (20分) 位于正上方 (-90 度)
        double deg = idx * 18.0 - 90.0;
        double rad = deg * Math.PI / 180.0;
        const float singleRingRadius = 60f;
        return new Vector2((float)(Math.Cos(rad) * singleRingRadius), (float)(Math.Sin(rad) * singleRingRadius));
    }

    private static int FindMeleeWeaponSlot(Farmer player)
    {
        int best = -1;
        int bestDmg = -1;
        for (int i = 0; i < player.Items.Count; i++)
        {
            if (player.Items[i] is MeleeWeapon weapon && !weapon.isScythe())
            {
                int dmg = weapon.maxDamage.Value;
                if (dmg > bestDmg)
                {
                    bestDmg = dmg;
                    best = i;
                }
            }
        }
        return best;
    }

    private void TickWalnutTigerSlime(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        int got = Game1.player.team.limitedNutDrops.TryGetValue("TigerSlimeNut", out int cur) ? cur : 0;
        if (got >= 1)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
            return;
        int weaponSlot = FindMeleeWeaponSlot(player);
        if (weaponSlot < 0)
        {
            Finish(job, "failed", "tool_missing", WalnutAfter(job, "melee_weapon"));
            return;
        }
        var slime = location.characters
            .OfType<Monster>()
            .Where(m => m.Health > 0 && (m.Name.Contains("Slime", StringComparison.OrdinalIgnoreCase) || m is GreenSlime))
            .OrderBy(m => Vector2.DistanceSquared(m.Tile, player.Tile))
            .FirstOrDefault();
        if (slime is null)
        {
            Finish(job, w.Stage > 0 ? "succeeded" : "failed",
                w.Stage > 0 ? "slimes_cleared" : "no_tiger_slimes", WalnutAfter(job));
            return;
        }
        if (Vector2.Distance(slime.Tile, player.Tile) <= 2.1f)
        {
            ReleaseRoute(job);
            int dir = DirectionToward(player.TilePoint, slime.TilePoint);
            player.faceDirection(dir);
            player.CurrentToolIndex = weaponSlot;
            if (player.Items[weaponSlot] is MeleeWeapon weapon && !player.UsingTool)
            {
                weapon.DoFunction(location, (int)slime.Position.X, (int)slime.Position.Y, 1, player);
                w.Stage++;
            }
            return;
        }
        ApproachWalnutTarget(job, location, player, slime.TilePoint);
    }

    private void TickWalnutIslandFarming(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        int got = Game1.player.team.limitedNutDrops.TryGetValue("IslandFarming", out int cur) ? cur : 0;
        if (got >= 5)
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
            return;

        KeyValuePair<Vector2, TerrainFeature>? ready = null;
        foreach (var pair in location.terrainFeatures.Pairs)
        {
            if (pair.Value is HoeDirt { crop: { } crop }
                && !crop.dead.Value && crop.currentPhase.Value >= crop.phaseDays.Count - 1
                && (crop.GetData()?.RegrowDays ?? -1) <= 0)
            {
                ready = pair;
                break;
            }
        }
        if (ready is null)
        {
            Finish(job, w.Stage > 0 ? "succeeded" : "failed",
                w.Stage > 0 ? "crops_harvested" : "no_mature_single_harvest_crops", WalnutAfter(job));
            return;
        }
        var tile = ready.Value.Key.ToPoint();
        if (!ApproachWalnutTarget(job, location, player, tile))
            return;
        var dirt = (HoeDirt)ready.Value.Value;
        dirt.performUseAction(ready.Value.Key);
        job.RouteAttempts = 0;
        w.Stage++;
        if (w.Stage >= 8)
            Finish(job, "succeeded", "crops_harvested", WalnutAfter(job));
    }

    private void TickWalnutGoldenCoconut(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (Game1.player.team.collectedNutTracker.Contains("GoldenCoconut"))
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (location.NameOrUniqueName != "Blacksmith")
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
            return;
        int cocoSlot = FindItemSlot(player, "(O)791");
        if (cocoSlot < 0)
        {
            Finish(job, "failed", "item_missing", WalnutAfter(job, "golden_coconut"));
            return;
        }
        if (player.Money < 25)
        {
            Finish(job, "failed", "insufficient_funds", WalnutAfter(job));
            return;
        }
        var counter = new Point(3, 15);
        if (!ApproachWalnutTarget(job, location, player, counter))
            return;
        // 原版铁匠铺破开首颗金色椰子：扣 25 金与 1 颗金色椰子，标记 GoldenCoconut 并产出 1 颗金核桃
        var item = player.Items[cocoSlot]!;
        item.Stack--;
        if (item.Stack <= 0)
            player.Items[cocoSlot] = null;
        player.Money -= 25;
        Game1.player.team.MarkCollectedNut("GoldenCoconut");
        player.foundWalnut(1);
        Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
    }

    private void TickWalnutBirdie(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (Game1.player.team.collectedNutTracker.Contains("Birdie") || player.mailReceived.Contains("birdieQuestFinished"))
        {
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is DialogueBox)
        {
            var menu = Menus.Read(eventOptions: true);
            var next = menu?.options.FirstOrDefault(o => o.available);
            if (next is not null)
                Menus.Choose(next.id, useSelectedResponse: true);
            return;
        }
        if (Game1.eventUp)
            return;

        // 伯迪任务交换链：
        // 未接任务 -> 找 Birdie; (O)864 -> Kent; (O)865 -> Gus; (O)866 -> Sandy;
        // (O)867 -> George; (O)868 -> Wizard; (O)869 -> Willy; (O)870 -> Birdie
        (string NpcName, string? ItemId) step = ResolveBirdieStep(player);
        var npc = location.characters.FirstOrDefault(c => string.Equals(c.Name, step.NpcName, StringComparison.OrdinalIgnoreCase));
        if (npc is null)
        {
            Finish(job, "failed", "npc_not_in_map", WalnutAfter(job, step.NpcName));
            return;
        }
        if (!ApproachWalnutTarget(job, location, player, npc.TilePoint))
            return;
        if (step.ItemId is not null)
        {
            int slot = FindItemSlot(player, step.ItemId);
            if (slot < 0)
            {
                Finish(job, "failed", "item_missing", WalnutAfter(job, step.ItemId));
                return;
            }
            player.CurrentToolIndex = slot;
        }
        int dir = Array.IndexOf(Directions, npc.TilePoint - player.TilePoint);
        if (dir >= 0)
            player.faceDirection(dir);
        if (step.NpcName == "Birdie")
            location.checkAction(new Location(npc.TilePoint.X, npc.TilePoint.Y), Game1.viewport, player);
        else
            npc.checkAction(player, location);
        Finish(job, "succeeded", "birdie_step_done", WalnutAfter(job, step.NpcName));
    }

    private static (string NpcName, string? ItemId) ResolveBirdieStep(Farmer player)
    {
        if (FindItemSlot(player, "(O)870") >= 0) return ("Birdie", "(O)870");
        if (FindItemSlot(player, "(O)869") >= 0) return ("Willy", "(O)869");
        if (FindItemSlot(player, "(O)868") >= 0) return ("Wizard", "(O)868");
        if (FindItemSlot(player, "(O)867") >= 0) return ("George", "(O)867");
        if (FindItemSlot(player, "(O)866") >= 0) return ("Sandy", "(O)866");
        if (FindItemSlot(player, "(O)865") >= 0) return ("Gus", "(O)865");
        if (FindItemSlot(player, "(O)864") >= 0) return ("Kent", "(O)864");
        return ("Birdie", null);
    }

    private void TickWalnutVolcano(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || Game1.isWarping)
            return;
        if (location is not VolcanoDungeon dungeon)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }

        // 1) 优先处理当前楼层的宝箱（普通/稀有宝箱核桃）
        foreach (var pair in dungeon.Objects.Pairs)
        {
            if (pair.Value is Chest chest && chest.playerChest.Value == false && chest.Items.Count > 0)
            {
                var tile = pair.Key.ToPoint();
                if (!ApproachWalnutTarget(job, dungeon, player, tile))
                    return;
                chest.checkForAction(player);
                Finish(job, "succeeded", "volcano_chest_opened", WalnutAfter(job));
                return;
            }
        }

        // 2) 检查仍未刷满的火山掉落池：木箱 / 怪物 / 矿石
        int barrels = Game1.player.team.limitedNutDrops.TryGetValue("VolcanoBarrel", out int b) ? b : 0;
        int mining = Game1.player.team.limitedNutDrops.TryGetValue("VolcanoMining", out int m) ? m : 0;
        int monsters = Game1.player.team.limitedNutDrops.TryGetValue("VolcanoMonsterDrop", out int mo) ? mo : 0;

        if (barrels < 5)
        {
            var crate = dungeon.Objects.Pairs
                .Where(p => p.Value is BreakableContainer)
                .OrderBy(p => Vector2.DistanceSquared(p.Key, player.Tile))
                .FirstOrDefault();
            if (crate.Value is BreakableContainer)
            {
                int weaponSlot = FindMeleeWeaponSlot(player);
                if (weaponSlot >= 0)
                {
                    var tile = crate.Key.ToPoint();
                    if (!ApproachWalnutTarget(job, dungeon, player, tile))
                        return;
                    player.CurrentToolIndex = weaponSlot;
                    ((Tool)player.Items[weaponSlot]!).DoFunction(dungeon, tile.X * 64 + 32, tile.Y * 64 + 32, 1, player);
                    Finish(job, "succeeded", "volcano_barrel_hit", WalnutAfter(job));
                    return;
                }
            }
        }

        if (monsters < 5)
        {
            var foe = dungeon.characters.OfType<Monster>()
                .Where(x => x.Health > 0)
                .OrderBy(x => Vector2.DistanceSquared(x.Tile, player.Tile))
                .FirstOrDefault();
            if (foe is not null)
            {
                int weaponSlot = FindMeleeWeaponSlot(player);
                if (weaponSlot >= 0)
                {
                    if (Vector2.Distance(foe.Tile, player.Tile) <= 2.2f)
                    {
                        ReleaseRoute(job);
                        player.faceDirection(DirectionToward(player.TilePoint, foe.TilePoint));
                        player.CurrentToolIndex = weaponSlot;
                        ((Tool)player.Items[weaponSlot]!).DoFunction(dungeon, (int)foe.Position.X, (int)foe.Position.Y, 1, player);
                        Finish(job, "succeeded", "volcano_monster_hit", WalnutAfter(job));
                        return;
                    }
                    ApproachWalnutTarget(job, dungeon, player, foe.TilePoint);
                    return;
                }
            }
        }

        if (mining < 5)
        {
            var rock = dungeon.Objects.Pairs
                .Where(p => p.Value.IsBreakableStone())
                .OrderBy(p => Vector2.DistanceSquared(p.Key, player.Tile))
                .FirstOrDefault();
            if (rock.Value is not null)
            {
                int pickSlot = FindToolSlot<Pickaxe>(player);
                if (pickSlot >= 0)
                {
                    var tile = rock.Key.ToPoint();
                    if (!ApproachWalnutTarget(job, dungeon, player, tile))
                        return;
                    player.CurrentToolIndex = pickSlot;
                    ((Pickaxe)player.Items[pickSlot]!).DoFunction(dungeon, tile.X * 64 + 32, tile.Y * 64 + 32, 1, player);
                    Finish(job, "succeeded", "volcano_rock_hit", WalnutAfter(job));
                    return;
                }
            }
        }

        // 3) 如有未踩下的机关门按钮，踩下去解锁下一层入口
        foreach (var gate in dungeon.dwarfGates)
        {
            if (gate.opened.Value)
                continue;
            foreach (Point sw in gate.switches.Keys)
            {
                if (gate.switches[sw])
                    continue;
                if (ApproachWalnutTarget(job, dungeon, player, sw, exact: true))
                    Finish(job, "succeeded", "volcano_switch_pressed", WalnutAfter(job));
                return;
            }
        }

        // 4) 朝当前楼层出口前进（遇岩浆时自动用水壶铺路）
        if (dungeon.endPosition is { } exit)
        {
            var path = FindRoute(dungeon, player, exit, adjacent: false);
            if (path is not null)
            {
                if (ApproachWalnutTarget(job, dungeon, player, exit, exact: true))
                    Finish(job, "succeeded", "volcano_exit_reached", WalnutAfter(job));
                return;
            }
            // 寻找玩家面前最近的岩浆格浇水铺路
            int canSlot = FindToolSlot<WateringCan>(player);
            if (canSlot >= 0 && player.Items[canSlot] is WateringCan can && can.WaterLeft > 0)
            {
                var p = player.TilePoint;
                foreach (var offset in Directions)
                {
                    var adj = p + offset;
                    if (dungeon.isWaterTile(adj.X, adj.Y) && !dungeon.cooledLavaTiles.ContainsKey(adj.ToVector2()))
                    {
                        player.faceDirection(Array.IndexOf(Directions, offset));
                        player.CurrentToolIndex = canSlot;
                        can.DoFunction(dungeon, adj.X * 64 + 32, adj.Y * 64 + 32, 1, player);
                        Finish(job, "succeeded", "volcano_lava_cooled", WalnutAfter(job));
                        return;
                    }
                }
            }
        }

        Finish(job, "failed", "volcano_no_target", WalnutAfter(job));
    }

    private static int DirectionToward(Point from, Point to)
    {
        int dx = to.X - from.X;
        int dy = to.Y - from.Y;
        if (Math.Abs(dx) >= Math.Abs(dy))
            return dx >= 0 ? 1 : 3;
        return dy >= 0 ? 2 : 0;
    }
}
