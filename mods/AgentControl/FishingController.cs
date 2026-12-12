using HarmonyLib;
using Microsoft.Xna.Framework;
using Microsoft.Xna.Framework.Input;
using StardewValley;
using StardewModdingAPI;
using StardewValley.ItemTypeDefinitions;
using StardewValley.Menus;
using StardewValley.Objects;
using StardewValley.Tools;

namespace AgentControl;

/// <summary>Owns one rod until the native cast has settled or control is revoked.</summary>
internal sealed class FishingController(Farmer player, FishingRod rod, int power, int biteTimeout, BackpackPickup? pickup)
{
    internal static readonly string[] Commands =
        ["fish_once", "fishing_attach", "fishing_detach", "crab_pot_place", "crab_pot_bait", "crab_pot_collect"];

    private static FishingController? current;
    [ThreadStatic]
    private static bool inRodTick;
    private static readonly AccessTools.FieldRef<BobberBar, float> BarPosition =
        AccessTools.FieldRefAccess<BobberBar, float>("bobberBarPos");
    private static readonly AccessTools.FieldRef<BobberBar, float> BarSpeed =
        AccessTools.FieldRefAccess<BobberBar, float>("bobberBarSpeed");
    private static readonly AccessTools.FieldRef<BobberBar, int> BarHeight =
        AccessTools.FieldRefAccess<BobberBar, int>("bobberBarHeight");
    private static readonly AccessTools.FieldRef<BobberBar, float> FishPosition =
        AccessTools.FieldRefAccess<BobberBar, float>("bobberPosition");
    private static readonly AccessTools.FieldRef<BobberBar, bool> FadeOut =
        AccessTools.FieldRefAccess<BobberBar, bool>("fadeOut");
    private static readonly AccessTools.FieldRef<BobberBar, float> Progress =
        AccessTools.FieldRefAccess<BobberBar, float>("distanceFromCatching");
    private static readonly AccessTools.FieldRef<FishingRod, bool> LastCatchWasJunk =
        AccessTools.FieldRefAccess<FishingRod, bool>("lastCatchWasJunk");
    private static readonly AccessTools.FieldRef<FishingRod, ItemMetadata> CatchMetadata =
        AccessTools.FieldRefAccess<FishingRod, ItemMetadata>("whichFish");
    private static readonly AccessTools.FieldRef<FishingRod, int> CatchQuality =
        AccessTools.FieldRefAccess<FishingRod, int>("fishQuality");
    private static readonly AccessTools.FieldRef<FishingRod, int> CatchCount =
        AccessTools.FieldRefAccess<FishingRod, int>("numberOfFishCaught");
    private static readonly Func<FishingRod, Vector2> BobberTile =
        AccessTools.MethodDelegate<Func<FishingRod, Vector2>>(
            AccessTools.DeclaredMethod(typeof(FishingRod), "calculateBobberTile"));
    private static readonly Lazy<Func<FishingRod, Farmer, int>> AddedCastDistance = new(() =>
        AccessTools.MethodDelegate<Func<FishingRod, Farmer, int>>(
            AccessTools.DeclaredMethod(typeof(FishingRod), "getAddedDistance")));

    private static readonly Func<FishingRod, StardewValley.Object, int, bool> CanAttach =
        AccessTools.MethodDelegate<Func<FishingRod, StardewValley.Object, int, bool>>(
            AccessTools.DeclaredMethod(typeof(FishingRod), "canThisBeAttached", [typeof(StardewValley.Object), typeof(int)]));

    private readonly Farmer farmer = player;
    private readonly FishingRod tool = rod;
    private readonly Dictionary<(string Id, int Quality), int> before = Inventory(player);
    private long biteDeadline;
    private BobberBar? bobberBar;
    private bool junk;
    private bool treasure;
    private bool submittedCatch;
    private bool fishWon;
    private Point? landed;
    private string? catchId;
    private int catchQuality;
    private int catchCount;
    private ItemGrabMenu? catchMenu;
    private readonly Dictionary<(string Id, int Quality), int> treasureItems = new();

    private readonly List<string> phases = ["charging"];
    public string Phase => phases[^1];

    private void SetPhase(string phase)
    {
        if (Phase != phase)
            phases.Add(phase);
    }

    public static void Install(string modId)
    {
        var harmony = new Harmony(modId);
        harmony.Patch(AccessTools.DeclaredMethod(typeof(FishingRod), nameof(FishingRod.tickUpdate)),
            prefix: new HarmonyMethod(typeof(FishingController), nameof(BeforeRodTick)),
            finalizer: new HarmonyMethod(typeof(FishingController), nameof(AfterRodTick)));
        // SMAPI overrides the base getter. Scope the synthetic click to this rod's tick.
        var smapiInput = typeof(Context).Assembly.GetType("StardewModdingAPI.Framework.Input.SInputState", throwOnError: true);
        harmony.Patch(AccessTools.DeclaredMethod(smapiInput, nameof(InputState.GetMouseState)),
            postfix: new HarmonyMethod(typeof(FishingController), nameof(RodMouse)));
        harmony.Patch(AccessTools.DeclaredMethod(typeof(BobberBar), nameof(BobberBar.update)),
            prefix: new HarmonyMethod(typeof(FishingController), nameof(BeforeBobberUpdate)),
            finalizer: new HarmonyMethod(typeof(FishingController), nameof(AfterBobberUpdate)));
    }

    public void Start(GameLocation location, int facing)
    {
        current = this;
        farmer.Halt();
        farmer.faceDirection(facing);
        tool.beginUsing(location, farmer.StandingPixel.X, farmer.StandingPixel.Y, farmer);
    }

    public (string Status, string Reason)? Tick(GameLocation location, Point target)
    {
        if (!ReferenceEquals(farmer.CurrentTool, tool))
            return ("cancelled", "rod_changed");

        if (Game1.activeClickableMenu is BobberBar bar && Phase is "hooking" or "minigame")
        {
            bobberBar = bar;
            SetPhase("minigame");
            fishWon |= FadeOut(bar) && Progress(bar) >= 0.9f;
            return null;
        }
        if (Game1.activeClickableMenu is ItemGrabMenu items && submittedCatch)
        {
            catchMenu = items;
            if (treasure && items.source == ItemGrabMenu.source_fishingChest && ReferenceEquals(items.context, tool))
                return CollectTreasure(items);
            if (!treasure && TryReplacePending(items, treasureMenu: false))
                return pickup?.Unknown == true ? ("unknown", "pickup_unverified") : null;
            int pending = PendingItems().Where(item => item.QualifiedItemId == catchId && item.Quality == catchQuality)
                .Sum(item => item.Stack);
            if (!treasure && pending == 0 && AddedQuantity() == catchCount && !PendingItems().Any() && items.readyToClose())
            {
                items.exitThisMenu();
                return ReferenceEquals(Game1.activeClickableMenu, items) ? ("unknown", "items_pending") : CatchResult();
            }
            return (pending + AddedQuantity() == catchCount || treasure ? "succeeded" : "unknown", "items_pending");
        }

        if (Game1.activeClickableMenu is not null)
            return ("cancelled", "menu_changed");

        if (tool.fishCaught && Phase is "hooking" or "minigame" or "landing")
        {
            junk = LastCatchWasJunk(tool);
            treasure = tool.treasureCaught;
            catchId = CatchMetadata(tool)?.QualifiedItemId;
            catchQuality = CatchQuality(tool);
            catchCount = Math.Max(1, CatchCount(tool));
            SetPhase("landing");
            // tickUpdate uses the native click path to put this catch into the bag or item menu.
            submittedCatch = true;
        }
        if (submittedCatch && !tool.fishCaught && !tool.showingTreasure && !farmer.UsingTool)
            return CatchResult();

        switch (Phase)
        {
            case "charging" when tool.isCasting || tool.castedButBobberStillInAir || tool.isFishing:
                SetPhase("casting");
                break;
            case "casting" when !tool.castedButBobberStillInAir && !tool.isCasting:
                landed = BobberTile(tool).ToPoint();
                if (landed != target || !location.isTileFishable(landed.Value.X, landed.Value.Y) || !tool.isFishing)
                    return ("failed", "wrong_landing");
                SetPhase("waiting_for_bite");
                biteDeadline = Environment.TickCount64 + biteTimeout * 1000L;
                break;
            case "waiting_for_bite" when tool.isNibbling:
                SetPhase("hooking");
                tool.DoFunction(location, tool.bobber.Value.ToPoint().X, tool.bobber.Value.ToPoint().Y, 1, farmer);
                break;
            case "waiting_for_bite" when Environment.TickCount64 >= biteDeadline:
                return ("failed", "bite_timeout");
            case "hooking" or "minigame" when !farmer.UsingTool && !tool.pullingOutOfWater && !tool.hit:
                return fishWon ? ("unknown", "catch_not_verified") : ("failed", "fish_escaped");
        }
        return null;
    }

    private (string Status, string Reason)? CollectTreasure(ItemGrabMenu menu)
    {
        SetPhase("looting_treasure");
        if (menu.heldItem is null && menu.ItemsToGrabMenu is { } inventory)
        {
            foreach (var slot in inventory.inventory)
            {
                var point = slot.bounds.Center;
                if (inventory.getItemAt(point.X, point.Y) is not { } item || !farmer.couldInventoryAcceptThisItem(item))
                    continue;

                var key = (item.QualifiedItemId, item.Quality);
                int countBefore = InventoryCount(key.QualifiedItemId, key.Quality);
                // Use the native transfer to keep game-specific handling for books and other rewards.
                menu.receiveLeftClick(point.X, point.Y);
                int received = InventoryCount(key.QualifiedItemId, key.Quality) - countBefore;
                if (received > 0)
                    treasureItems[key] = treasureItems.GetValueOrDefault(key) + received;
                if (menu.heldItem is not null || ReferenceEquals(inventory.getItemAt(point.X, point.Y), item))
                    return ("unknown", "items_pending");
                return null;
            }
        }

        if (TryReplacePending(menu, treasureMenu: true))
            return pickup?.Unknown == true ? ("unknown", "pickup_unverified") : null;

        if (PendingItems().Any() || !menu.readyToClose())
            return ("succeeded", "items_pending");
        menu.exitThisMenu();
        return ReferenceEquals(Game1.activeClickableMenu, menu) ? ("unknown", "items_pending") : CatchResult();
    }

    private (string Status, string Reason) CatchResult()
        => catchId is not null && AddedQuantity() == catchCount
            ? ("succeeded", treasure ? "treasure_caught" : junk ? "junk_caught" : "fish_caught")
            : ("unknown", "catch_not_verified");

    private bool TryReplacePending(ItemGrabMenu menu, bool treasureMenu)
    {
        if (pickup is null || menu.heldItem is not null || menu.ItemsToGrabMenu is not { } inventory)
            return false;
        var pending = inventory.inventory.Select((slot, index) => (Point: slot.bounds.Center, Index: index))
            .Select(slot => (slot.Point, slot.Index, Item: inventory.getItemAt(slot.Point.X, slot.Point.Y)))
            .Where(slot => slot.Item is not null).OrderByDescending(slot => pickup.Wants(slot.Item!));
        foreach (var (point, index, source) in pending)
        {
            var item = source!;
            if (!treasureMenu && (item.QualifiedItemId != catchId || item.Quality != catchQuality))
                continue;
            var key = (item.QualifiedItemId, item.Quality);
            int expected = item.Stack;
            int before = InventoryCount(key.QualifiedItemId, key.Quality);
            if (pickup.Replace(item, () =>
            {
                if (!ReferenceEquals(Game1.activeClickableMenu, menu) || !ReferenceEquals(inventory.getItemAt(point.X, point.Y), item))
                    return BackpackPickup.Acquisition.Rejected;
                menu.receiveLeftClick(point.X, point.Y);
                var sourceAfter = inventory.getItemAt(point.X, point.Y);
                if (menu.heldItem is not null)
                    return BackpackPickup.Acquisition.Unverified;
                if (!ReferenceEquals(sourceAfter, item))
                    return BackpackPickup.Acquisition.Acquired;
                return item.Stack == expected ? BackpackPickup.Acquisition.Rejected : BackpackPickup.Acquisition.Unverified;
            }, treasureMenu ? "fishing_treasure" : "fishing_catch", $"{index}:{key.QualifiedItemId}:{key.Quality}"))
            {
                if (treasureMenu)
                    treasureItems[key] = treasureItems.GetValueOrDefault(key) + InventoryCount(key.QualifiedItemId, key.Quality) - before;
                return true;
            }
            if (pickup.Unknown)
                return true;
        }
        return false;
    }

    public bool HasSubmittedCatch => submittedCatch;

    public object Evidence() => new
    {
        phase = Phase,
        phases = phases.ToArray(),
        landed = landed is { } point ? new { x = point.X, y = point.Y } : null,
        items = AddedQuantity() is > 0 and var quantity
            ? new[] { new { item_id = catchId, quality = catchQuality, quantity } } : [],
        treasure_items = treasureItems.Select(pair => new
            { item_id = pair.Key.Id, quality = pair.Key.Quality, quantity = pair.Value }).ToArray(),
        pending_items = catchMenu is null ? null : PendingItems().Select(DescribeItem).ToArray(),
        pickup = pickup?.Evidence,
        catch_kind = submittedCatch ? junk ? "junk" : "fish" : null,
        treasure,
        menu = Game1.activeClickableMenu?.GetType().Name,
        player_can_move = farmer.CanMove,
        using_tool = farmer.UsingTool,
    };

    public void Release(bool abort)
    {
        if (ReferenceEquals(current, this))
            current = null;
        if (!abort || !ReferenceEquals(Game1.player, farmer))
            return;
        if (Game1.activeClickableMenu is BobberBar bar && (ReferenceEquals(bar, bobberBar) || Phase == "hooking"))
            Game1.exitActiveMenu();
        // An awarded item menu may still contain items. Leave it open for the player.
        if (submittedCatch && (tool.showingTreasure || Game1.activeClickableMenu is ItemGrabMenu))
            return;
        tool.doneFishing(farmer, false);
        tool.resetState();
        farmer.UsingTool = false;
        farmer.CanMove = Game1.activeClickableMenu is null && !Game1.eventUp;
        farmer.armOffset = Vector2.Zero;
        farmer.jitterStrength = 0;
        farmer.completelyStopAnimatingOrDoingAction();
        farmer.Halt();
    }

    public static bool IsCompatible(FishingRod rod, StardewValley.Object item, int slot) => CanAttach(rod, item, slot);

    public static object DescribeRod(FishingRod tool) => new
    {
        full_cast = Context.IsWorldReady ? DescribeFullCast(tool, Game1.player) : null,
        attachments = Enumerable.Range(0, tool.AttachmentSlotsCount).Select(slot => new
        {
            slot,
            kind = slot == 0 ? "bait" : "tackle",
            item = DescribeItem(tool.attachments[slot]),
        }).ToArray(),
    };

    private static object? DescribeFullCast(FishingRod tool, Farmer farmer)
    {
        // A dirty buff read would refresh HUD and stamina state, which sampling must not do.
        if (typeof(FishingRod).Assembly.GetName().Version?.ToString() != "1.6.15.24356"
            || tool.QualifiedItemId != "(T)BambooPole" || farmer.buffs.Dirty)
            return null;

        var standing = farmer.StandingPixel;
        int extra = AddedCastDistance.Value(tool, farmer);
        // Vanilla tickUpdate's straight throw at castingPower == 1, before airborne adjustments.
        return new
        {
            game_version = Game1.version, standing_x = standing.X, standing_y = standing.Y,
            horizontal_pixels = (extra + 4) * 64 - 8, vertical_pixels = (extra + 3) * 64,
        };
    }

    public static object DescribePot(CrabPot pot) => new
    {
        bait = DescribeItem(pot.bait.Value),
        held_item = DescribeItem(pot.heldObject.Value),
        ready = pot.readyForHarvest.Value,
    };

    public static object? DescribeItem(Item? item)
        => item is null ? null : new { item_id = item.QualifiedItemId, quantity = item.Stack, quality = item.Quality };

    private static Dictionary<(string Id, int Quality), int> Inventory(Farmer who)
        => who.Items.Where(item => item is not null)
            .GroupBy(item => (item.QualifiedItemId, item.Quality))
            .ToDictionary(group => group.Key, group => group.Sum(item => item.Stack));

    private IEnumerable<Item> PendingItems()
        => (catchMenu?.ItemsToGrabMenu?.actualInventory.AsEnumerable() ?? Enumerable.Empty<Item>())
            .Append(catchMenu?.heldItem).OfType<Item>();

    private int InventoryCount(string id, int quality)
        => farmer.Items.Where(item => item is not null && item.QualifiedItemId == id && item.Quality == quality)
            .Sum(item => item.Stack);

    private int AddedQuantity()
        => catchId is null ? 0 : InventoryCount(catchId, catchQuality) - before.GetValueOrDefault((catchId, catchQuality));

    private static void BeforeRodTick(FishingRod __instance, Farmer who, out bool __state)
    {
        __state = inRodTick;
        inRodTick = current is { } job && ReferenceEquals(job.tool, __instance) && ReferenceEquals(job.farmer, who);
    }

    private static void AfterRodTick(bool __state) => inRodTick = __state;

    private static void RodMouse(ref MouseState __result)
    {
        if (!inRodTick || current is not { } job)
            return;
        if (job.Phase == "charging" && job.tool.isTimingCast)
            __result = WithLeft(__result, job.tool.castingPower < job.CastPower);
        else if (job.Phase == "landing" && job.tool.fishCaught)
            __result = WithLeft(__result, true);
    }

    private float CastPower { get; } = power / 100f;

    private readonly record struct InputSnapshot(MouseState Mouse, KeyboardState Keyboard, GamePadState Pad);

    private static void BeforeBobberUpdate(BobberBar __instance, out InputSnapshot? __state)
    {
        __state = null;
        if (current?.bobberBar != __instance || FadeOut(__instance))
            return;

        // Estimate where the bar will be after decelerating. Coordinates increase downwards.
        float error = BarPosition(__instance) + BarHeight(__instance) / 2f - FishPosition(__instance);
        float speed = BarSpeed(__instance);
        bool hold = error + speed * 7 > 0;
        __state = new InputSnapshot(Game1.oldMouseState, Game1.oldKBState, Game1.oldPadState);
        Game1.oldMouseState = WithLeft(Game1.oldMouseState, hold);
        Game1.oldKBState = default;
        Game1.oldPadState = default;
    }

    private static void AfterBobberUpdate(InputSnapshot? __state)
    {
        if (__state is not { } input)
            return;
        Game1.oldMouseState = input.Mouse;
        Game1.oldKBState = input.Keyboard;
        Game1.oldPadState = input.Pad;
    }

    private static MouseState WithLeft(MouseState state, bool held)
        => new(state.X, state.Y, state.ScrollWheelValue, held ? ButtonState.Pressed : ButtonState.Released,
            state.MiddleButton, state.RightButton, state.XButton1, state.XButton2);
}
