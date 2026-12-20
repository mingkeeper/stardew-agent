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
        if (player.health <= player.maxHealth * 0.65f)
        {
            int foodSlot = FindItemSlot(player, "(O)424", "(O)196", "(O)226");
            if (foodSlot >= 0 && player.Items[foodSlot] is StardewValley.Object food)
            {
                player.eatObject(food);
                food.Stack--;
                if (food.Stack <= 0)
                    player.Items[foodSlot] = null;
            }
        }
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
        if (Vector2.Distance(slime.Tile, player.Tile) <= 2.4f)
        {
            ReleaseRoute(job);
            int dir = DirectionToward(player.TilePoint, slime.TilePoint);
            player.faceDirection(dir);
            player.CurrentToolIndex = weaponSlot;
            if (player.Items[weaponSlot] is MeleeWeapon weapon && Environment.TickCount64 >= w.PhaseDeadline)
            {
                var hitbox = slime.GetBoundingBox();
                hitbox.Inflate(24, 24);
                location.damageMonster(hitbox, weapon.minDamage.Value, weapon.maxDamage.Value, false, player);
                w.PhaseDeadline = Environment.TickCount64 + 350;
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
                && (crop.GetData()?.RegrowDays ?? -1) <= 0
                && crop.GetHarvestMethod() != StardewValley.GameData.Crops.HarvestMethod.Scythe)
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
        if (dirt.crop is not null)
        {
            Finish(job, w.Stage > 0 ? "succeeded" : "failed",
                w.Stage > 0 ? "crops_harvested" : "crop_not_harvested", WalnutAfter(job));
            return;
        }
        job.RouteAttempts = 0;
        w.Stage++;
        if (w.Stage >= 8)
            Finish(job, "succeeded", "crops_harvested", WalnutAfter(job));
    }

    private void TickWalnutGoldenCoconut(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (Game1.netWorldState.Value.GoldenCoconutCracked
            || Game1.player.team.collectedNutTracker.Contains("GoldenCoconut"))
        {
            if (Game1.activeClickableMenu is GeodeMenu doneGeode)
            {
                ReturnHeldGeodeItem(doneGeode, player);
                doneGeode.exitThisMenuNoSound();
            }
            Finish(job, "succeeded", w.Stage == 0 ? "already_collected" : "walnut_collected", WalnutAfter(job));
            return;
        }
        if (location.NameOrUniqueName != "Blacksmith")
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
                return;
            int cocoSlot = FindItemSlot(player, "(O)791");
            if (cocoSlot < 0 || player.Items[cocoSlot] is not { } coco)
            {
                Finish(job, "failed", "item_missing", WalnutAfter(job, "golden_coconut"));
                return;
            }
            if (player.Money < 25)
            {
                Finish(job, "failed", "insufficient_funds", WalnutAfter(job));
                return;
            }
            int freeSpots = player.freeSpotsInInventory();
            if (freeSpots < 1 || (freeSpots == 1 && coco.Stack > 1))
            {
                Finish(job, "failed", "inventory_full", WalnutAfter(job));
                return;
            }
            var counter = new Point(3, 15);
            if (!ApproachWalnutTarget(job, location, player, counter))
                return;
            int dir = Array.IndexOf(Directions, counter - player.TilePoint);
            if (dir >= 0)
                player.faceDirection(dir);
            // 走原版铁匠铺柜台交互 -> GeodeMenu -> goldenCoconutMutex，确保单人/联机客机均与主世界同步
            location.performAction("Blacksmith", player, new Location(counter.X, counter.Y));
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 3500;
            return;
        }
        if (w.Stage == 1)
        {
            if (Game1.activeClickableMenu is GeodeMenu)
            {
                w.Stage = 2;
                w.PhaseDeadline = Environment.TickCount64 + 8000;
                return;
            }
            if (Game1.activeClickableMenu is DialogueBox box)
            {
                if (!box.isQuestion)
                {
                    box.finishTyping();
                    box.receiveLeftClick(box.x + 16, box.y + 16);
                    return;
                }
                var menu = Menus.Read();
                var process = menu?.options.FirstOrDefault(o =>
                    string.Equals(o.key, "Process", StringComparison.OrdinalIgnoreCase));
                if (process is { available: true })
                {
                    Menus.Choose(process.id, useSelectedResponse: true);
                    w.PhaseDeadline = Environment.TickCount64 + 3500;
                    return;
                }
                if (menu is not null && menu.options.Length > 0 && process is null)
                {
                    Menus.Close();
                    Finish(job, "failed", "clint_unavailable", WalnutAfter(job));
                }
                return;
            }
            if (Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, "failed", "clint_unavailable", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is GeodeMenu geode)
        {
            if (w.Stage == 2)
            {
                if (geode.waitingForServerResponse || geode.geodeAnimationTimer > 0)
                {
                    w.Stage = 3;
                    w.PhaseDeadline = Environment.TickCount64 + 8000;
                    return;
                }
                if (geode.heldItem is null || !ItemRegistry.HasItemId(geode.heldItem, "(O)791"))
                {
                    ReturnHeldGeodeItem(geode, player);
                    int cocoSlot = FindItemSlot(player, "(O)791");
                    if (cocoSlot < 0 || player.Items[cocoSlot] is not { } cocoItem)
                    {
                        geode.exitThisMenuNoSound();
                        Finish(job, "failed", "item_missing", WalnutAfter(job, "golden_coconut"));
                        return;
                    }
                    geode.heldItem = cocoItem;
                    player.Items[cocoSlot] = null;
                }
                geode.receiveLeftClick(geode.geodeSpot.bounds.Center.X, geode.geodeSpot.bounds.Center.Y);
                w.Stage = 3;
                w.PhaseDeadline = Environment.TickCount64 + 8000;
                return;
            }
            if (w.Stage == 3)
            {
                if (geode.waitingForServerResponse || geode.geodeAnimationTimer > 0)
                    return;
                ReturnHeldGeodeItem(geode, player);
                geode.exitThisMenuNoSound();
                if (Game1.netWorldState.Value.GoldenCoconutCracked
                    || Game1.netWorldState.Value.GoldenWalnutsFound > w.FoundBefore)
                    Finish(job, "succeeded", "walnut_collected", WalnutAfter(job));
                else
                    Finish(job, "unknown", "golden_coconut_unverified", WalnutAfter(job));
                return;
            }
        }
        if (Environment.TickCount64 >= w.PhaseDeadline)
            Finish(job, "unknown", "golden_coconut_unverified", WalnutAfter(job));
    }

    private static void ReturnHeldGeodeItem(GeodeMenu geode, Farmer player)
    {
        if (geode.heldItem is null)
            return;
        var leftover = geode.heldItem;
        geode.heldItem = null;
        if (!player.addItemToInventoryBool(leftover))
        {
            for (int i = 0; i < player.Items.Count; i++)
            {
                if (player.Items[i] is null)
                {
                    player.Items[i] = leftover;
                    return;
                }
            }
        }
    }

    private void TickWalnutBirdie(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (Game1.player.team.collectedNutTracker.Contains("Birdie") || player.mailReceived.Contains("birdieQuestFinished"))
        {
            if (Game1.activeClickableMenu is DialogueBox doneBox && !doneBox.isQuestion)
            {
                doneBox.finishTyping();
                doneBox.receiveLeftClick(doneBox.x + 16, doneBox.y + 16);
                return;
            }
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
        if (w.Stage == 1)
        {
            if (Context.IsPlayerFree && Game1.activeClickableMenu is null)
                Finish(job, "succeeded", "birdie_step_done", WalnutAfter(job));
            else if (Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, "succeeded", "birdie_step_done", WalnutAfter(job));
            return;
        }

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
        w.Stage = 1;
        w.PhaseDeadline = Environment.TickCount64 + 8000;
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

    private void TickWalnutBoatReturn(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location.NameOrUniqueName != "IslandSouth")
        {
            Finish(job, "succeeded", "returned_from_island", WalnutAfter(job));
            return;
        }
        if (w.Stage == 0)
        {
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree)
                return;
            var dock = new Point(21, 43);
            if (!ApproachWalnutTarget(job, location, player, dock, exact: true))
                return;
            location.performTouchAction("LeaveIsland", player.Tile);
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 15000;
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
            Finish(job, "unknown", "boat_return_timeout", WalnutAfter(job));
    }

    private void TickWalnutVolcanoEnter(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is VolcanoDungeon)
        {
            Finish(job, "succeeded", "volcano_entered", WalnutAfter(job, location.NameOrUniqueName));
            return;
        }
        if (location.NameOrUniqueName != "IslandNorth")
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || Game1.isWarping)
            return;
        var volcanoWarp = location.warps.FirstOrDefault(wp => wp.TargetName.StartsWith("VolcanoDungeon", StringComparison.Ordinal));
        Point door = volcanoWarp is not null ? new Point(volcanoWarp.X, volcanoWarp.Y) : new Point(40, 22);
        if (!ApproachWalnutTarget(job, location, player, door))
            return;
        if (volcanoWarp is not null)
        {
            int dir = Array.IndexOf(Directions, door - player.TilePoint);
            player.warpFarmer(volcanoWarp, dir >= 0 ? dir : 0);
        }
        else
        {
            Game1.warpFarmer("VolcanoDungeon0", 31, 52, 0);
        }
        w.Stage = 1;
    }

    private void TickWalnutVolcanoWestExit(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location.NameOrUniqueName == "IslandNorth")
        {
            Finish(job, "succeeded", "volcano_west_exited", WalnutAfter(job));
            return;
        }
        if (location is not VolcanoDungeon dungeon || dungeon.level.Value != 0)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || Game1.isWarping)
            return;
        if (w.Stage == 11)
        {
            if (dungeon.cooledLavaTiles.ContainsKey(w.ActiveTarget.ToVector2()) || Environment.TickCount64 >= w.PhaseDeadline)
                w.Stage = 0;
            else
                return;
        }
        // VolcanoDungeon0 左侧秘密出口 warp 为 (6, 50) -> IslandNorth (12, 31)
        var westWarp = dungeon.warps.FirstOrDefault(wp => wp.TargetName == "IslandNorth" && wp.X < 25);
        Point goal = westWarp is not null ? new Point(westWarp.X, westWarp.Y) : new Point(6, 50);
        if (FindRoute(dungeon, player, goal, adjacent: true) is not null)
        {
            if (!ApproachWalnutTarget(job, dungeon, player, goal))
                return;
            if (westWarp is not null)
            {
                int dir = Array.IndexOf(Directions, goal - player.TilePoint);
                player.warpFarmer(westWarp, dir >= 0 ? dir : 2);
            }
            w.Stage = 1;
            return;
        }
        if (TryCoolFirstLavaToward(job, dungeon, player, goal, finishOnCool: false))
            return;
        Finish(job, "failed", "unreachable", WalnutAfter(job));
    }

    private void TickWalnutVolcanoExit(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location.NameOrUniqueName == "IslandNorth")
        {
            Finish(job, "succeeded", "volcano_exited", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || Game1.isWarping)
            return;
        if (location is Caldera)
        {
            var calWarp = location.warps.FirstOrDefault(wp => wp.TargetName is "IslandNorth" or "VolcanoDungeon0")
                ?? location.warps.FirstOrDefault();
            if (calWarp is null)
            {
                Finish(job, "failed", "no_caldera_exit", WalnutAfter(job));
                return;
            }
            var goal = new Point(calWarp.X, calWarp.Y);
            if (!ApproachWalnutTarget(job, location, player, goal))
                return;
            int dir = Array.IndexOf(Directions, goal - player.TilePoint);
            player.warpFarmer(calWarp, dir >= 0 ? dir : 2);
            w.Stage = 1;
            return;
        }
        if (location is not VolcanoDungeon dungeon)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }

        // 联机客机等待岩浆冷却/宝箱互斥锁/机关按钮回执同步，避免重复消耗体力/水壶或提前结案
        if (w.Stage == 11)
        {
            if (dungeon.cooledLavaTiles.ContainsKey(w.ActiveTarget.ToVector2()) || Environment.TickCount64 >= w.PhaseDeadline)
                w.Stage = 0;
            else
                return;
        }
        if (w.Stage == 12)
        {
            bool opened = !dungeon.Objects.TryGetValue(w.ActiveTarget.ToVector2(), out var cObj)
                || cObj is not Chest ch || ch.Items.Count == 0;
            if (opened || Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, "succeeded", "volcano_chest_opened", WalnutAfter(job));
            return;
        }
        if (w.Stage == 13)
        {
            bool pressed = dungeon.dwarfGates.Any(g => g.opened.Value
                || (g.switches.TryGetValue(w.ActiveTarget, out bool swOn) && swOn));
            if (pressed || Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, "succeeded", "volcano_switch_pressed", WalnutAfter(job));
            return;
        }
        if (dungeon.level.Value == 0)
        {
            var southWarp = dungeon.warps.FirstOrDefault(wp => wp.TargetName == "IslandNorth" && wp.X >= 25);
            Point goal = southWarp is not null ? new Point(southWarp.X, southWarp.Y) : new Point(31, 54);
            if (FindRoute(dungeon, player, goal, adjacent: true) is not null)
            {
                if (!ApproachWalnutTarget(job, dungeon, player, goal))
                    return;
                if (southWarp is not null)
                {
                    int dir = Array.IndexOf(Directions, goal - player.TilePoint);
                    player.warpFarmer(southWarp, dir >= 0 ? dir : 2);
                }
                w.Stage = 1;
                return;
            }
            if (TryCoolFirstLavaToward(job, dungeon, player, goal, finishOnCool: false))
                return;
            Finish(job, "failed", "unreachable", WalnutAfter(job));
            return;
        }
        if (dungeon.level.Value == 5 && Game1.MasterPlayer.hasOrWillReceiveMail("Island_VolcanoShortcutOut"))
        {
            var shortcut = new Point(29, 34);
            if (FindRoute(dungeon, player, shortcut, adjacent: true) is not null)
            {
                if (!ApproachWalnutTarget(job, dungeon, player, shortcut))
                    return;
                location.checkAction(new Location(shortcut.X, shortcut.Y), Game1.viewport, player);
                w.Stage = 1;
                return;
            }
        }
        // 1..9 层无回头门：直接推进到下一层直至 Caldera 再通过捷径返回 VolcanoDungeon0 -> IslandNorth
        TickWalnutVolcanoAdvanceOnly(job, w, dungeon, player);
    }

    private void TickWalnutVolcanoAdvanceOnly(Job job, WalnutJob w, VolcanoDungeon dungeon, Farmer player)
    {
        foreach (var gate in dungeon.dwarfGates)
        {
            if (gate.opened.Value)
                continue;
            foreach (Point sw in gate.switches.Keys)
            {
                if (gate.switches[sw])
                    continue;
                if (FindRoute(dungeon, player, sw, adjacent: false) is not null)
                {
                    if (ApproachWalnutTarget(job, dungeon, player, sw, exact: true))
                    {
                        if (Game1.IsClient && !gate.switches[sw])
                        {
                            w.ActiveTarget = sw;
                            w.Stage = 13;
                            w.PhaseDeadline = Environment.TickCount64 + 1500;
                        }
                        else
                            Finish(job, "succeeded", "volcano_switch_pressed", WalnutAfter(job));
                    }
                    return;
                }
                if (TryCoolFirstLavaToward(job, dungeon, player, sw, finishOnCool: false))
                    return;
            }
        }
        var nextWarp = dungeon.warps.FirstOrDefault(wp =>
            wp.TargetName == "Caldera"
            || (wp.TargetName.StartsWith("VolcanoDungeon", StringComparison.Ordinal)
                && int.TryParse(wp.TargetName.AsSpan("VolcanoDungeon".Length), out int nextLvl)
                && nextLvl > dungeon.level.Value));
        Point? exitTarget = nextWarp is not null ? new Point(nextWarp.X, nextWarp.Y) : dungeon.endPosition;
        if (exitTarget is { } exit)
        {
            if (FindRoute(dungeon, player, exit, adjacent: true) is not null)
            {
                if (!ApproachWalnutTarget(job, dungeon, player, exit))
                    return;
                if (nextWarp is not null)
                {
                    int dir = Array.IndexOf(Directions, exit - player.TilePoint);
                    player.warpFarmer(nextWarp, dir >= 0 ? dir : 0);
                }
                w.Stage = 1;
                return;
            }
            if (TryCoolFirstLavaToward(job, dungeon, player, exit, finishOnCool: false))
                return;
        }
        Finish(job, "failed", "volcano_no_exit", WalnutAfter(job));
    }

    private void TickWalnutIslandLedgeWarp(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || Game1.isWarping)
            return;
        string mode = w.ExtraKey ?? "";
        Warp? warp = mode switch
        {
            "north_to_south_ledge" => location.warps.FirstOrDefault(wp => wp.TargetName == "IslandSouth" && wp.X >= 43),
            "south_ledge_to_north" => location.warps.FirstOrDefault(wp => wp.TargetName == "IslandNorth" && wp.X >= 27),
            "west_bank_to_volcano" => location.warps.FirstOrDefault(wp => wp.TargetName.StartsWith("Volcano", StringComparison.Ordinal) && wp.X <= 15),
            _ => null,
        };
        if (warp is null)
        {
            Finish(job, "failed", "ledge_warp_not_found", WalnutAfter(job, mode));
            return;
        }
        Point stand = mode switch
        {
            "north_to_south_ledge" => new Point(43, 89),
            "south_ledge_to_north" => new Point(27, 0),
            "west_bank_to_volcano" => new Point(12, 31),
            _ => new Point(warp.X, warp.Y),
        };
        if (!ApproachWalnutTarget(job, location, player, stand, exact: true))
            return;
        int dir = mode == "south_ledge_to_north" || mode == "west_bank_to_volcano" ? 0 : 2;
        if (string.Equals(warp.TargetName, "VolcanoEntrance", StringComparison.OrdinalIgnoreCase))
            Game1.warpFarmer("VolcanoDungeon0", warp.TargetX, warp.TargetY, dir);
        else
            player.warpFarmer(warp, dir);
        w.Stage = 1;
    }

    private void TickWalnutNorthBridgeCross(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (location is not IslandNorth)
        {
            Finish(job, "failed", "wrong_map", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || Game1.isWarping)
            return;
        bool goingEast = !string.Equals(w.ExtraKey, "west", StringComparison.OrdinalIgnoreCase);
        Point entry = goingEast ? new Point(37, 39) : new Point(44, 39);
        Point exit = goingEast ? new Point(44, 39) : new Point(37, 39);
        if (player.TilePoint == exit)
        {
            ReleaseRoute(job);
            Finish(job, "succeeded", "bridge_crossed", WalnutAfter(job, goingEast ? "east" : "west"));
            return;
        }
        if (w.Stage == 0)
        {
            if (goingEast && player.TilePoint.X >= 44 && player.TilePoint.Y == 39
                || !goingEast && player.TilePoint.X <= 37 && player.TilePoint.Y == 39)
            {
                Finish(job, "succeeded", "bridge_crossed", WalnutAfter(job, goingEast ? "east" : "west"));
                return;
            }
            if (!ApproachWalnutTarget(job, location, player, entry, exact: true))
                return;
            w.Stage = 1;
            // 构建悬索桥直线 7 步路径：(37,39) <-> (44,39)
            var bridgePath = new Stack<Point>();
            if (goingEast)
            {
                for (int x = 44; x >= 38; x--)
                    bridgePath.Push(new Point(x, 39));
            }
            else
            {
                for (int x = 37; x <= 43; x++)
                    bridgePath.Push(new Point(x, 39));
            }
            StartRoute(job, location, player, bridgePath);
            return;
        }
        if (!FollowRoute(job, player))
        {
            if (goingEast ? player.TilePoint.X >= 44 : player.TilePoint.X <= 37)
                Finish(job, "succeeded", "bridge_crossed", WalnutAfter(job, goingEast ? "east" : "west"));
            else
                Finish(job, "failed", "bridge_cross_stalled", WalnutAfter(job, $"{player.TilePoint.X},{player.TilePoint.Y}"));
        }
    }

    private void TickWalnutRefillCan(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        int canSlot = FindToolSlot<WateringCan>(player);
        if (canSlot < 0 || player.Items[canSlot] is not WateringCan can)
        {
            Finish(job, "failed", "tool_missing", WalnutAfter(job, "watering_can"));
            return;
        }
        if (can.WaterLeft >= can.waterCanMax)
        {
            Finish(job, "succeeded", "can_already_full", WalnutAfter(job));
            return;
        }
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || player.UsingTool)
            return;
        // 查找当前地图距离玩家最近的可接水格
        int mw = location.Map.Layers[0].LayerWidth;
        int mh = location.Map.Layers[0].LayerHeight;
        Point? waterTile = null;
        int bestDist = int.MaxValue;
        for (int y = 0; y < mh; y++)
        {
            for (int x = 0; x < mw; x++)
            {
                if (!location.CanRefillWateringCanOnTile(x, y))
                    continue;
                int d = Math.Abs(x - player.TilePoint.X) + Math.Abs(y - player.TilePoint.Y);
                if (d >= bestDist)
                    continue;
                // 确认至少有一个正相邻格可站立
                foreach (var dirOff in Directions)
                {
                    var stand = new Point(x, y) + dirOff;
                    if (InBounds(location, stand) && RoutePassable(location, player, stand))
                    {
                        bestDist = d;
                        waterTile = new Point(x, y);
                        break;
                    }
                }
            }
        }
        if (waterTile is null)
        {
            Finish(job, "failed", "no_water_source", WalnutAfter(job));
            return;
        }
        if (!ApproachWalnutTarget(job, location, player, waterTile.Value))
            return;
        int dir = Array.IndexOf(Directions, waterTile.Value - player.TilePoint);
        if (dir >= 0)
            player.faceDirection(dir);
        player.CurrentToolIndex = canSlot;
        can.DoFunction(location, waterTile.Value.X * 64 + 32, waterTile.Value.Y * 64 + 32, 1, player);
        Finish(job, "succeeded", "can_refilled", WalnutAfter(job, can.WaterLeft.ToString()));
    }

    private void TickWalnutEatFood(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || player.UsingTool)
            return;
        int foodSlot = FindItemSlot(player, "(O)424", "(O)196", "(O)226", "(O)227", "(O)832", "(O)259", "(O)404");
        if (foodSlot < 0 || player.Items[foodSlot] is not StardewValley.Object food)
        {
            Finish(job, "failed", "food_missing", WalnutAfter(job));
            return;
        }
        player.eatObject(food);
        food.Stack--;
        if (food.Stack <= 0)
            player.Items[foodSlot] = null;
        Finish(job, "succeeded", "food_eaten", WalnutAfter(job));
    }

    private void TickWalnutBusToDesert(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        bool returning = string.Equals(w.ExtraKey, "return", StringComparison.OrdinalIgnoreCase);
        if (returning)
        {
            if (location.NameOrUniqueName == "BusStop")
            {
                Finish(job, "succeeded", "returned_from_desert", WalnutAfter(job));
                return;
            }
            if (location is not Desert)
            {
                Finish(job, "failed", "wrong_map", WalnutAfter(job));
                return;
            }
            if (w.Stage == 0)
            {
                if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || Game1.isWarping)
                    return;
                var busDoorTile = new Point(18, 27);
                if (!ApproachWalnutTarget(job, location, player, busDoorTile))
                    return;
                location.createQuestionDialogue(
                    Game1.content.LoadString("Strings\\Locations:Desert_ReturnToValley"),
                    location.createYesNoResponses(),
                    "DesertBus");
                w.Stage = 1;
                w.PhaseDeadline = Environment.TickCount64 + 15000;
                return;
            }
        }
        else
        {
            if (location.NameOrUniqueName == "Desert")
            {
                Finish(job, "succeeded", "arrived_desert", WalnutAfter(job));
                return;
            }
            if (location is not BusStop)
            {
                Finish(job, "failed", "wrong_map", WalnutAfter(job));
                return;
            }
            if (w.Stage == 0)
            {
                if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || Game1.isWarping)
                    return;
                // 巴士售票机在 BusStop (17, 10)
                var machine = new Point(17, 10);
                if (!ApproachWalnutTarget(job, location, player, machine))
                    return;
                int dir = Array.IndexOf(Directions, machine - player.TilePoint);
                if (dir >= 0)
                    player.faceDirection(dir);
                location.checkAction(new Location(machine.X, machine.Y), Game1.viewport, player);
                w.Stage = 1;
                w.PhaseDeadline = Environment.TickCount64 + 15000;
                return;
            }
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
            Finish(job, "failed", "bus_to_desert_timeout", WalnutAfter(job));
    }

    private void TickWalnutSleepBed(Job job, WalnutJob w, GameLocation location, Farmer player)
    {
        // 多人联机下客机或存在其他在线玩家时，原版需要全员上床才能跨日，不能单方面强制过夜
        if (w.Stage == 0 && !IslandWalnuts.CanUnilateralSleep())
        {
            Finish(job, "failed", "multiplayer_sleep_requires_all_players",
                WalnutAfter(job, Context.IsMainPlayer ? "waiting_other_players" : "farmhand_cannot_force_sleep"));
            return;
        }
        if (Game1.Date.TotalDays > w.StartDay)
        {
            // 自动跳过晨间出货/升级/信件单页弹窗
            if (Game1.activeClickableMenu is ShippingMenu ship)
            {
                ship.receiveLeftClick(ship.okButton.bounds.Center.X, ship.okButton.bounds.Center.Y);
                return;
            }
            if (Game1.activeClickableMenu is LevelUpMenu lvl)
            {
                lvl.okButtonClicked();
                return;
            }
            if (Game1.activeClickableMenu is DialogueBox box && !box.isQuestion)
            {
                box.finishTyping();
                box.receiveLeftClick(box.x + 16, box.y + 16);
                return;
            }
            if (!Game1.isWarping && !Game1.eventUp && Game1.activeClickableMenu is null && Context.IsPlayerFree)
                Finish(job, "succeeded", "slept_next_day", WalnutAfter(job, $"day={Game1.Date.TotalDays}"));
            return;
        }
        if (w.Stage == 0)
        {
            if (Game1.activeClickableMenu is not null || !Context.IsPlayerFree || Game1.isWarping)
                return;
            Point bedSpot;
            if (location is IslandFarmHouse ifh)
            {
                var bed = ifh.furniture.OfType<BedFurniture>().FirstOrDefault();
                bedSpot = bed is not null ? bed.GetBedSpot() : new Point(22, 4);
            }
            else if (location is FarmHouse fh)
            {
                bedSpot = fh.GetPlayerBedSpot();
            }
            else
            {
                Finish(job, "failed", "not_farmhouse", WalnutAfter(job));
                return;
            }
            if (!ApproachWalnutTarget(job, location, player, bedSpot, exact: false))
                return;
            location.createQuestionDialogue(
                Game1.content.LoadString("Strings\\Locations:FarmHouse_Bed_GoToSleep"),
                location.createYesNoResponses(),
                "Sleep");
            w.Stage = 1;
            w.PhaseDeadline = Environment.TickCount64 + 15000;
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
        if (Game1.activeClickableMenu is ShippingMenu sm)
        {
            sm.receiveLeftClick(sm.okButton.bounds.Center.X, sm.okButton.bounds.Center.Y);
            return;
        }
        if (Game1.activeClickableMenu is LevelUpMenu lm)
        {
            lm.okButtonClicked();
            return;
        }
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

        // 联机客机等待岩浆冷却/宝箱互斥锁/机关按钮回执同步，避免重复消耗体力/水壶或提前结案
        if (w.Stage == 11)
        {
            if (dungeon.cooledLavaTiles.ContainsKey(w.ActiveTarget.ToVector2()) || Environment.TickCount64 >= w.PhaseDeadline)
                w.Stage = 0;
            else
                return;
        }
        if (w.Stage == 12)
        {
            bool opened = !dungeon.Objects.TryGetValue(w.ActiveTarget.ToVector2(), out var cObj)
                || cObj is not Chest ch || ch.Items.Count == 0;
            if (opened || Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, "succeeded", "volcano_chest_opened", WalnutAfter(job));
            return;
        }
        if (w.Stage == 13)
        {
            bool pressed = dungeon.dwarfGates.Any(g => g.opened.Value
                || (g.switches.TryGetValue(w.ActiveTarget, out bool swOn) && swOn));
            if (pressed || Environment.TickCount64 >= w.PhaseDeadline)
                Finish(job, "succeeded", "volcano_switch_pressed", WalnutAfter(job));
            return;
        }

        // 0) 血量或体力偏低时自动吃背包奶酪保命
        if (player.health < player.maxHealth * 0.65f || player.Stamina < 30f)
        {
            int foodSlot = FindItemSlot(player, "(O)424", "(O)196", "(O)226");
            if (foodSlot >= 0 && player.Items[foodSlot] is StardewValley.Object food)
            {
                player.eatObject(food);
                food.Stack--;
                if (food.Stack <= 0)
                    player.Items[foodSlot] = null;
            }
        }

        // 0.5) 火山入口大厅 (VolcanoDungeon0)：在一次任务内连续冷却岩浆河 (x=30, y=37..34) 并从北门进入第 1 层
        if (dungeon.level.Value == 0)
        {
            int canSlot0 = FindToolSlot<WateringCan>(player);
            if (!Game1.MasterPlayer.hasOrWillReceiveMail("Island_VolcanoBridge"))
            {
                for (int y = 37; y >= 34; y--)
                {
                    var lavaPt = new Point(30, y);
                    if (dungeon.isWaterTile(lavaPt.X, lavaPt.Y) && !dungeon.cooledLavaTiles.ContainsKey(lavaPt.ToVector2()))
                    {
                        if (canSlot0 < 0 || player.Items[canSlot0] is not WateringCan can0 || can0.WaterLeft <= 0)
                        {
                            Finish(job, "failed", "water_empty", WalnutAfter(job));
                            return;
                        }
                        if (!ApproachWalnutTarget(job, dungeon, player, lavaPt))
                            return;
                        int dir = Array.IndexOf(Directions, lavaPt - player.TilePoint);
                        if (dir >= 0)
                            player.faceDirection(dir);
                        player.CurrentToolIndex = canSlot0;
                        can0.DoFunction(dungeon, lavaPt.X * 64 + 32, lavaPt.Y * 64 + 32, 1, player);
                        job.RouteAttempts = 0;
                        if (Game1.IsClient && !dungeon.cooledLavaTiles.ContainsKey(lavaPt.ToVector2()))
                        {
                            w.ActiveTarget = lavaPt;
                            w.Stage = 11;
                            w.PhaseDeadline = Environment.TickCount64 + 1500;
                        }
                        return;
                    }
                }
            }
            var northWarp = dungeon.warps.FirstOrDefault(wp => wp.TargetName.StartsWith("VolcanoDungeon", StringComparison.Ordinal));
            if (northWarp is not null)
            {
                var wpTile = new Point(northWarp.X, northWarp.Y);
                if (!ApproachWalnutTarget(job, dungeon, player, wpTile))
                    return;
                int dir = Array.IndexOf(Directions, wpTile - player.TilePoint);
                if (dir >= 0)
                    player.faceDirection(dir);
                player.warpFarmer(northWarp, dir >= 0 ? dir : 0);
                w.Stage = 1;
                return;
            }
        }

        // 1) 优先处理当前楼层的宝箱（普通/稀有宝箱核桃）
        foreach (var pair in dungeon.Objects.Pairs)
        {
            if (pair.Value is Chest chest && chest.playerChest.Value == false && chest.Items.Count > 0)
            {
                var tile = pair.Key.ToPoint();
                if (FindRoute(dungeon, player, tile, adjacent: true) is not null)
                {
                    if (!ApproachWalnutTarget(job, dungeon, player, tile))
                        return;
                    chest.checkForAction(player);
                    if (Game1.IsClient && chest.Items.Count > 0)
                    {
                        w.ActiveTarget = tile;
                        w.Stage = 12;
                        w.PhaseDeadline = Environment.TickCount64 + 1500;
                    }
                    else
                        Finish(job, "succeeded", "volcano_chest_opened", WalnutAfter(job));
                    return;
                }
            }
        }

        // 2) 检查仍未刷满的火山掉落池：木箱 / 怪物 / 矿石
        int barrels = Game1.player.team.limitedNutDrops.TryGetValue("VolcanoBarrel", out int b) ? b : 0;
        int mining = Game1.player.team.limitedNutDrops.TryGetValue("VolcanoMining", out int m) ? m : 0;
        int monsters = Game1.player.team.limitedNutDrops.TryGetValue("VolcanoMonsterDrop", out int mo) ? mo : 0;

        if (barrels < 5)
        {
            var crate = dungeon.Objects.Pairs
                .Where(p => p.Value is BreakableContainer && FindRoute(dungeon, player, p.Key.ToPoint(), adjacent: true) is not null)
                .OrderBy(p => Vector2.DistanceSquared(p.Key, player.Tile))
                .FirstOrDefault();
            if (crate.Value is BreakableContainer box)
            {
                int weaponSlot = FindMeleeWeaponSlot(player);
                if (weaponSlot >= 0 && player.Items[weaponSlot] is Tool weapon)
                {
                    var tile = crate.Key.ToPoint();
                    if (!ApproachWalnutTarget(job, dungeon, player, tile))
                        return;
                    player.CurrentToolIndex = weaponSlot;
                    if (weapon is MeleeWeapon mw)
                        mw.lastUser = player;
                    weapon.swingTicker++;
                    if (box.performToolAction(weapon))
                        dungeon.Objects.Remove(crate.Key);
                    Finish(job, "succeeded", "volcano_barrel_hit", WalnutAfter(job));
                    return;
                }
            }
        }

        if (monsters < 5)
        {
            var foe = dungeon.characters.OfType<Monster>()
                .Where(x => x.Health > 0 && Vector2.Distance(x.Tile, player.Tile) <= 14f)
                .OrderBy(x => Vector2.DistanceSquared(x.Tile, player.Tile))
                .FirstOrDefault();
            if (foe is not null)
            {
                int weaponSlot = FindMeleeWeaponSlot(player);
                if (weaponSlot >= 0)
                {
                    if (Vector2.Distance(foe.Tile, player.Tile) <= 2.4f)
                    {
                        ReleaseRoute(job);
                        player.faceDirection(DirectionToward(player.TilePoint, foe.TilePoint));
                        player.CurrentToolIndex = weaponSlot;
                        if (player.Items[weaponSlot] is MeleeWeapon mw)
                        {
                            var hitbox = foe.GetBoundingBox();
                            hitbox.Inflate(24, 24);
                            dungeon.damageMonster(hitbox, mw.minDamage.Value, mw.maxDamage.Value, false, player);
                        }
                        Finish(job, "succeeded", "volcano_monster_hit", WalnutAfter(job));
                        return;
                    }
                    if (FindRoute(dungeon, player, foe.TilePoint, adjacent: true) is not null)
                    {
                        ApproachWalnutTarget(job, dungeon, player, foe.TilePoint);
                        return;
                    }
                }
            }
        }

        if (mining < 5)
        {
            var rock = dungeon.Objects.Pairs
                .Where(p => p.Value.IsBreakableStone() && Vector2.Distance(p.Key, player.Tile) <= 12f
                    && FindRoute(dungeon, player, p.Key.ToPoint(), adjacent: true) is not null)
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
                    player.toolPower.Value = 0;
                    var pick = (Pickaxe)player.Items[pickSlot]!;
                    pick.swingTicker++;
                    pick.DoFunction(dungeon, tile.X * 64 + 32, tile.Y * 64 + 32, 1, player);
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
                if (FindRoute(dungeon, player, sw, adjacent: false) is not null)
                {
                    if (ApproachWalnutTarget(job, dungeon, player, sw, exact: true))
                    {
                        if (Game1.IsClient && !gate.switches[sw])
                        {
                            w.ActiveTarget = sw;
                            w.Stage = 13;
                            w.PhaseDeadline = Environment.TickCount64 + 1500;
                        }
                        else
                            Finish(job, "succeeded", "volcano_switch_pressed", WalnutAfter(job));
                    }
                    return;
                }
                if (TryCoolFirstLavaToward(job, dungeon, player, sw))
                    return;
            }
        }

        // 4) 朝当前楼层出口（warps 中指向下一层或 Caldera 的传送点）前进
        var nextWarp = dungeon.warps.FirstOrDefault(wp =>
            wp.TargetName == "Caldera"
            || (wp.TargetName.StartsWith("VolcanoDungeon", StringComparison.Ordinal)
                && int.TryParse(wp.TargetName.AsSpan("VolcanoDungeon".Length), out int nextLvl)
                && nextLvl > dungeon.level.Value));
        Point? exitTarget = nextWarp is not null ? new Point(nextWarp.X, nextWarp.Y) : dungeon.endPosition;
        if (exitTarget is { } exit)
        {
            if (FindRoute(dungeon, player, exit, adjacent: true) is not null)
            {
                if (!ApproachWalnutTarget(job, dungeon, player, exit))
                    return;
                if (nextWarp is not null)
                {
                    int dir = Array.IndexOf(Directions, exit - player.TilePoint);
                    player.warpFarmer(nextWarp, dir >= 0 ? dir : 0);
                    w.Stage = 1;
                    return;
                }
                Finish(job, "succeeded", "volcano_exit_reached", WalnutAfter(job));
                return;
            }
            if (TryCoolFirstLavaToward(job, dungeon, player, exit))
                return;
        }

        Finish(job, "failed", "volcano_no_target", WalnutAfter(job));
    }

    private bool TryCoolFirstLavaToward(Job job, VolcanoDungeon dungeon, Farmer player, Point goal, bool finishOnCool = true)
    {
        // 用可跨岩浆 BFS 找到从当前点到 goal 的路径上第一块未冷却岩浆格
        int canSlot = FindToolSlot<WateringCan>(player);
        if (canSlot < 0 || player.Items[canSlot] is not WateringCan can || can.WaterLeft <= 0)
            return false;
        var start = player.TilePoint;
        var parent = new Dictionary<Point, Point> { [start] = start };
        var queue = new Queue<Point>();
        queue.Enqueue(start);
        Point? reached = null;
        while (queue.Count > 0 && parent.Count < 8192)
        {
            var cur = queue.Dequeue();
            if (cur == goal || Array.IndexOf(Directions, goal - cur) >= 0)
            {
                reached = cur;
                break;
            }
            foreach (var d in Directions)
            {
                var nxt = cur + d;
                if (parent.ContainsKey(nxt) || !InBounds(dungeon, nxt))
                    continue;
                bool isLava = dungeon.isWaterTile(nxt.X, nxt.Y) && !dungeon.cooledLavaTiles.ContainsKey(nxt.ToVector2());
                if (isLava || RoutePassable(dungeon, player, nxt))
                {
                    parent[nxt] = cur;
                    queue.Enqueue(nxt);
                }
            }
        }
        if (reached is null)
            return false;
        var chain = new List<Point>();
        for (var p = reached.Value; p != start; p = parent[p])
            chain.Add(p);
        chain.Reverse();
        Point firstLava = chain.FirstOrDefault(p => dungeon.isWaterTile(p.X, p.Y) && !dungeon.cooledLavaTiles.ContainsKey(p.ToVector2()));
        if (firstLava == default)
            return false;
        if (!ApproachWalnutTarget(job, dungeon, player, firstLava))
            return true;
        int dir = Array.IndexOf(Directions, firstLava - player.TilePoint);
        if (dir >= 0)
            player.faceDirection(dir);
        player.CurrentToolIndex = canSlot;
        can.DoFunction(dungeon, firstLava.X * 64 + 32, firstLava.Y * 64 + 32, 1, player);
        job.RouteAttempts = 0;
        if (finishOnCool)
            Finish(job, "succeeded", "volcano_lava_cooled", WalnutAfter(job));
        else if (Game1.IsClient && job.Walnut is { } w && !dungeon.cooledLavaTiles.ContainsKey(firstLava.ToVector2()))
        {
            w.ActiveTarget = firstLava;
            w.Stage = 11;
            w.PhaseDeadline = Environment.TickCount64 + 1500;
        }
        return true;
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
