using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.TerrainFeatures;
using StardewValley.Tools;

namespace WalnutFixture;

public sealed class Fixture : Mod
{
    private const string PlayerName = "WalnutTest";
    private readonly string? request = Environment.GetEnvironmentVariable("STARDEW_WALNUT_FIXTURE_REQUEST");

    public override void Entry(IModHelper helper)
    {
        helper.Events.GameLoop.UpdateTicked += (_, _) => Tick();
    }

    private void Tick()
    {
        if (request is null || !File.Exists(request) || Game1.isWarping)
            return;
        string action = File.ReadAllText(request).Trim();
        if (!Context.IsWorldReady)
        {
            if (action == "create" && Game1.activeClickableMenu is TitleMenu title)
            {
                File.Delete(request);
                Game1.player.Name = PlayerName;
                Game1.player.farmName.Value = PlayerName;
                Game1.player.favoriteThing.Value = "Walnuts";
                Game1.whichFarm = 0;
                title.createdNewCharacter(true);
                Game1.options.pauseWhenOutOfFocus = false;
            }
            return;
        }
        if (Game1.player.Name != PlayerName)
            return;
        File.Delete(request);
        Game1.options.pauseWhenOutOfFocus = false;

        var player = Game1.player;
        if (Game1.currentMinigame is { } mini && mini.forceQuit())
            Game1.currentMinigame = null;
        if (Game1.currentLocation?.currentEvent is { isFestival: false } ev)
            ev.skipEvent();
        Game1.exitActiveMenu();
        Game1.dialogueUp = false;
        Game1.afterDialogues = null;
        Game1.currentObjectDialogue.Clear();
        player.forceCanMove();

        // 跳过首次上岛过场避免卡死自动化测试
        foreach (string map in new[] { "IslandSouth", "IslandEast", "IslandHut", "IslandNorth", "IslandWest", "IslandFieldOffice", "IslandFarmCave", "IslandSouthEast" })
        {
            string asset = $"Data/Events/{map}";
            if (Helper.GameContent.DoesAssetExist<Dictionary<string, string>>(Helper.GameContent.ParseAssetName(asset)))
                foreach (string key in Game1.content.Load<Dictionary<string, string>>(asset).Keys)
                    player.eventsSeen.Add(key.Split('/')[0]);
        }

        switch (action)
        {
            case "prepare_missing":
                UnlockBoat(player);
                player.maxItems.Value = 36;
                while (player.Items.Count < 36)
                    player.Items.Add(null);
                for (int i = 0; i < player.Items.Count; i++)
                    player.Items[i] = null;
                player.Items[0] = ItemRegistry.Create("(T)Hoe");
                var can0 = ItemRegistry.Create<WateringCan>("(T)WateringCan");
                can0.WaterLeft = can0.waterCanMax;
                player.Items[1] = can0;
                Game1.timeOfDay = 900;
                Game1.warpFarmer("IslandSouth", 21, 35, false);
                break;

            case "prepare_fresh_full":
                UnlockBoat(player);
                player.mailReceived.Add("ccVault"); // 沙漠巴士已修复（用于伯迪任务找桑迪）
                Game1.year = 2; // 第 2 年使肯特回村（用于伯迪任务）
                GiveFullKit(player);
                SetupIslandConditions(player, rainy: true, eveningDarts: false);
                // 补充 36 株单次收获成熟大蒜用于测试 IslandFarming 随机池，不触碰任何金核桃进度或鹦鹉解锁
                if (Game1.getLocationFromName("IslandWest") is IslandWest westFull)
                {
                    for (int i = 0; i < 36; i++)
                    {
                        int cx = 74 + (i % 9);
                        int cy = 54 + (i / 9);
                        var cv = new Vector2(cx, cy);
                        westFull.objects.Remove(cv);
                        var dirt = new HoeDirt(1, new Crop("476", cx, cy, westFull));
                        dirt.crop.growCompletely();
                        westFull.terrainFeatures[cv] = dirt;
                    }
                }
                // 0 颗起步，无任何预解锁鹦鹉，无任何跳转；从 IslandSouth (21, 35) 06:00 开始完整连续收集
                Game1.netWorldState.Value.GoldenWalnutsFound = 0;
                Game1.netWorldState.Value.GoldenWalnuts = 0;
                Game1.timeOfDay = 600;
                Game1.warpFarmer("IslandSouth", 21, 35, false);
                break;

            case "prepare_island":
                UnlockBoat(player);
                GiveFullKit(player);
                SetupIslandConditions(player, rainy: true, eveningDarts: false);
                // 预置 1 颗已收集核桃验证跳过逻辑
                player.team.MarkCollectedNut("Bush_IslandSouth_31_5");
                Game1.netWorldState.Value.GoldenWalnutsFound = 1;
                Game1.netWorldState.Value.GoldenWalnuts = 1;
                Game1.timeOfDay = 900;
                Game1.warpFarmer("IslandSouth", 21, 35, false);
                break;

            case "prepare_stage2":
                UnlockBoat(player);
                GiveFullKit(player);
                SetupIslandConditions(player, rainy: true, eveningDarts: false);
                foreach (string mail in new[] { "Island_FirstParrot", "Island_Turtle", "Island_UpgradeBridge", "Island_UpgradeHouse", "Island_Resort" })
                    player.mailReceived.Add(mail);
                if (Game1.getLocationFromName("IslandHut") is IslandHut hut)
                    hut.firstParrotDone.Value = true;
                if (Game1.getLocationFromName("IslandSouth") is IslandSouth south)
                {
                    south.westernTurtleMoved.Value = true;
                    south.resortRestored.Value = true;
                    south.MakeMapModifications(force: true);
                }
                if (Game1.getLocationFromName("IslandNorth") is IslandNorth north)
                {
                    north.bridgeFixed.Value = true;
                    north.ApplyFixedBridge();
                    north.MakeMapModifications(force: true);
                }
                if (Game1.getLocationFromName("IslandWest") is IslandWest westLoc)
                {
                    westLoc.farmhouseRestored.Value = true;
                    westLoc.MakeMapModifications(force: true);
                }
                Game1.timeOfDay = 900;
                Game1.warpFarmer("IslandNorth", 21, 51, false);
                break;

            case "prepare_field_and_crystal":
                UnlockBoat(player);
                GiveFullKit(player);
                SetupIslandConditions(player, rainy: false, eveningDarts: false);
                foreach (string mail in new[] { "Island_FirstParrot", "Island_Turtle", "Island_UpgradeBridge", "Island_UpgradeHouse", "Island_Resort", "islandNorthCaveOpened" })
                    player.mailReceived.Add(mail);
                if (Game1.getLocationFromName("IslandNorth") is IslandNorth northFo)
                {
                    northFo.bridgeFixed.Value = true;
                    northFo.caveOpened.Value = true;
                }
                if (Game1.getLocationFromName("IslandSouth") is IslandSouth southFo)
                {
                    southFo.westernTurtleMoved.Value = true;
                    southFo.resortRestored.Value = true;
                }
                Game1.timeOfDay = 900;
                Game1.warpFarmer("IslandFieldOffice", 4, 10, false);
                break;

            case "prepare_crystal":
                Game1.warpFarmer("IslandWestCave1", 6, 11, false);
                break;

            case "prepare_activities":
                UnlockBoat(player);
                GiveFullKit(player);
                SetupIslandConditions(player, rainy: false, eveningDarts: false);
                foreach (string mail in new[] { "Island_FirstParrot", "Island_Turtle", "Island_UpgradeBridge", "Island_UpgradeHouse", "Island_Resort", "islandNorthCaveOpened" })
                    player.mailReceived.Add(mail);
                if (Game1.getLocationFromName("IslandSouth") is IslandSouth southAct)
                {
                    southAct.westernTurtleMoved.Value = true;
                    southAct.resortRestored.Value = true;
                    southAct.MakeMapModifications(force: true);
                }
                if (Game1.getLocationFromName("IslandWest") is IslandWest westAct)
                {
                    westAct.farmhouseRestored.Value = true;
                    westAct.MakeMapModifications(force: true);
                    // 在西部干沙滩 (45..54, 75) 放置 10 块贻贝矿石 (O)25 与农田 12 株成熟单次收获大蒜 (476)，便于实测掉落池
                    for (int i = 0; i < 10; i++)
                    {
                        var mv = new Vector2(45 + i, 75);
                        westAct.objects[mv] = ItemRegistry.Create<StardewValley.Object>("(O)25");
                    }
                    for (int i = 0; i < 12; i++)
                    {
                        int cx = 76 + (i % 6);
                        int cy = 54 + (i / 6);
                        var cv = new Vector2(cx, cy);
                        westAct.objects.Remove(cv);
                        var dirt = new HoeDirt(1, new Crop("476", cx, cy, westAct));
                        dirt.crop.growCompletely();
                        westAct.terrainFeatures[cv] = dirt;
                    }
                }
                Game1.timeOfDay = 1000;
                Game1.warpFarmer("IslandWest", 76, 50, false);
                break;

            case "prepare_volcano":
                UnlockBoat(player);
                GiveFullKit(player);
                SetupIslandConditions(player, rainy: false, eveningDarts: false);
                foreach (string mail in new[] { "Island_FirstParrot", "Island_Turtle", "Island_UpgradeBridge", "Island_UpgradeHouse", "Island_Resort" })
                    player.mailReceived.Add(mail);
                if (Game1.getLocationFromName("IslandHut") is IslandHut hutVol)
                    hutVol.firstParrotDone.Value = true;
                if (Game1.getLocationFromName("IslandSouth") is IslandSouth southVol)
                {
                    southVol.westernTurtleMoved.Value = true;
                    southVol.resortRestored.Value = true;
                }
                Game1.timeOfDay = 900;
                Game1.warpFarmer("VolcanoDungeon0", 30, 42, false);
                break;

            case "prepare_caldera":
                player.mailReceived.Add("reachedCaldera");
                if (Game1.getLocationFromName("IslandHut") is IslandHut hutCal)
                    hutCal.firstParrotDone.Value = true;
                Game1.warpFarmer("Caldera", 21, 38, false);
                break;

            case "prepare_blacksmith":
                Game1.timeOfDay = 1000;
                Game1.warpFarmer("Blacksmith", 5, 16, false);
                break;

            case "prepare_darts":
                UnlockBoat(player);
                GiveFullKit(player);
                SetupIslandConditions(player, rainy: false, eveningDarts: true);
                foreach (string mail in new[] { "Island_FirstParrot", "Island_Turtle", "Island_UpgradeHouse", "Island_Resort" })
                    player.mailReceived.Add(mail);
                if (Game1.getLocationFromName("IslandSouth") is IslandSouth southDarts)
                {
                    southDarts.westernTurtleMoved.Value = true;
                    southDarts.resortRestored.Value = true;
                }
                Game1.dayOfMonth = 2;
                Game1.timeOfDay = 2010;
                if (Game1.getLocationFromName("IslandSouthEastCave") is IslandSouthEastCave caveDarts)
                {
                    caveDarts.updateMap();
                    caveDarts.MakeMapModifications(force: true);
                }
                Game1.warpFarmer("IslandSouthEastCave", 28, 10, false);
                break;
        }
    }

    private static void UnlockBoat(Farmer player)
    {
        player.Money = 50000;
        player.maxHealth = 200;
        player.health = 200;
        player.Stamina = player.MaxStamina;
        foreach (string mail in new[]
        {
            "willyBackRoomInvitation", "willyBoatTicketMachine", "willyBoatHull",
            "willyBoatAnchor", "willyBoatFixed", "seenBoatJourney",
            "safariGuyIntro",
        })
            player.mailReceived.Add(mail);
    }

    private static void GiveFullKit(Farmer player)
    {
        player.maxItems.Value = 36;
        while (player.Items.Count < 36)
            player.Items.Add(null);
        for (int i = 0; i < player.Items.Count; i++)
            player.Items[i] = null;

        var iridiumCan = ItemRegistry.Create<WateringCan>("(T)IridiumWateringCan");
        iridiumCan.WaterLeft = iridiumCan.waterCanMax;

        Item[] kit =
        [
            ItemRegistry.Create("(T)IridiumHoe"),
            ItemRegistry.Create("(T)IridiumAxe"),
            iridiumCan,
            ItemRegistry.Create("(T)IridiumPickaxe"),
            ItemRegistry.Create("(T)IridiumRod"),
            ItemRegistry.Create("(W)33"),         // 高级弹弓
            ItemRegistry.Create("(O)390", 50),    // 石头弹药
            ItemRegistry.Create("(W)4"),          // 银河剑
            ItemRegistry.Create("(O)287", 5),     // 炸弹
            ItemRegistry.Create("(O)91", 2),      // 香蕉
            ItemRegistry.Create("(O)60", 2),      // 绿宝石
            ItemRegistry.Create("(O)62", 2),      // 海蓝宝石
            ItemRegistry.Create("(O)64", 2),      // 红宝石
            ItemRegistry.Create("(O)66", 2),      // 紫水晶
            ItemRegistry.Create("(O)68", 2),      // 黄水晶
            ItemRegistry.Create("(O)464", 5),     // 长笛块 x5
            ItemRegistry.Create("(O)820", 1),     // 化石头骨
            ItemRegistry.Create("(O)821", 1),     // 化石脊椎
            ItemRegistry.Create("(O)822", 1),     // 化石尾巴
            ItemRegistry.Create("(O)823", 2),     // 化石腿 x2
            ItemRegistry.Create("(O)824", 1),     // 化石肋骨
            ItemRegistry.Create("(O)825", 1),     // 蛇头骨
            ItemRegistry.Create("(O)826", 2),     // 蛇脊椎骨 x2
            ItemRegistry.Create("(O)827", 1),     // 木乃伊蝙蝠
            ItemRegistry.Create("(O)828", 1),     // 木乃伊青蛙
            ItemRegistry.Create("(O)791", 2),     // 金色椰子
            ItemRegistry.Create("(O)424", 50),    // 奶酪（自动体力/生命补给）
        ];
        for (int i = 0; i < kit.Length; i++)
            player.Items[i] = kit[i];
    }

    private static void SetupIslandConditions(Farmer player, bool rainy, bool eveningDarts)
    {
        player.secretNotesSeen.Add(1004);
        player.secretNotesSeen.Add(1006);
        player.secretNotesSeen.Add(1010);

        var ctx = Game1.netWorldState.Value.GetWeatherForLocation("Island");
        ctx.IsRaining = rainy && !eveningDarts;
        ctx.IsLightning = false;

        // 在姜岛西部农田种好 3 株已成熟作物（甜瓜 479、小麦 483、大蒜 476）供饕餮青蛙验收
        if (Game1.getLocationFromName("IslandWest") is IslandWest west)
        {
            (int X, int Y, string Seed)[] crops = [(80, 52, "479"), (81, 52, "483"), (82, 52, "476")];
            foreach (var (x, y, seed) in crops)
            {
                var vec = new Vector2(x, y);
                west.objects.Remove(vec);
                var dirt = new HoeDirt(1, new Crop(seed, x, y, west));
                dirt.crop.growCompletely();
                west.terrainFeatures[vec] = dirt;
            }
        }
    }
}
