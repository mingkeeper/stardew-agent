using HarmonyLib;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Quests;
using SObject = StardewValley.Object;

namespace AgentControl;

/// <summary>One owner-authorized serving at a time, with synchronous debit and native completion evidence.</summary>
internal sealed class MineFood
{
    private const int HistoryLimit = 128;
    private static readonly TimeSpan ServingTimeout = TimeSpan.FromSeconds(10);
    private readonly List<Receipt> history = [];
    private Dictionary<string, int> allowances = new(StringComparer.Ordinal);
    private string? session;
    private long farmerId;
    private string? fencedSession;
    private long fencedFarmer;
    private string? reason;
    private Serving? pending;
    private static Serving? nativeServing;
    private static bool installed;

    private sealed record Choice(int Slot, SObject Food, int Heal);
    private sealed record Receipt(string id, string session_id, int control_epoch, string visit_id, string farmer_id,
        int slot, string item_id, int quality, string status, string? reason, bool debit_verified, int? quantity,
        long inventory_before, long? inventory_after, int slot_before, int? slot_after,
        int health_before, int? health_after, int? native_health_before, int? native_health_after,
        string trigger, float stamina_before, float? stamina_after, float? native_stamina_before, float? native_stamina_after);

    private sealed class Serving(Farmer player, GameLocation location, Choice choice, Receipt receipt)
    {
        internal Farmer Player { get; } = player;
        internal GameLocation Location { get; } = location;
        internal Choice Choice { get; } = choice;
        internal TimeSpan ActiveWait { get; set; }
        internal Receipt Evidence { get; set; } = receipt;
        internal (int HealthBefore, int HealthAfter, float StaminaBefore, float StaminaAfter)? NativeEffect { get; set; }
    }

    internal bool TryConfigure(JToken? foodAllowlist, string sessionId, long farmerId)
    {
        if (pending is not null || string.IsNullOrWhiteSpace(sessionId))
            return false;
        var parsed = new Dictionary<string, int>(StringComparer.Ordinal);
        if (foodAllowlist is not null && foodAllowlist.Type != JTokenType.Null)
        {
            if (foodAllowlist is not JArray { Count: <= 32 } rows)
                return false;
            foreach (var row in rows)
                if (row is not JObject { Count: 2 } fields || fields["item_id"]?.Type != JTokenType.String
                    || (string?)fields["item_id"] is not { Length: > 3 and <= 128 } id
                    || !id.StartsWith("(O)", StringComparison.Ordinal) || string.IsNullOrWhiteSpace(id[3..])
                    || fields["reserve"] is not JValue { Type: JTokenType.Integer, Value: long reserve }
                    || reserve is < 0 or > 99999 || !parsed.TryAdd(id, (int)reserve))
                    return false;
        }
        if (parsed.Count > 0 && fencedSession == sessionId && fencedFarmer == farmerId)
            return false;
        if (fencedSession != sessionId || fencedFarmer != farmerId)
            fencedSession = null;
        allowances = parsed;
        session = sessionId;
        this.farmerId = farmerId;
        history.Clear();
        reason = null;
        return true;
    }

    internal object Snapshot(int? staminaThreshold) => new
    {
        food_allowlist = allowances.Select(pair => new { item_id = pair.Key, reserve = pair.Value }).ToArray(),
        food_stamina_threshold = staminaThreshold,
        reason,
        pending = pending?.Evidence,
        consumption = history.ToArray(),
    };

    internal bool Tick(GameLocation location, Farmer player, TimeSpan activeElapsed, int controlEpoch, int targetHealth, int minHealth,
        bool canStart, int? staminaThreshold)
    {
        if (pending is { } serving)
        {
            if (!ReferenceEquals(player, serving.Player) || !ReferenceEquals(location, serving.Location)
                || controlEpoch != serving.Evidence.control_epoch
                || MineWorld.Visit(location) != serving.Evidence.visit_id)
            {
                Finish(serving, player, "unknown", "food_context_changed");
                return false;
            }
            // Vanilla may finish this serving before the bridge gets this frame.
            // Charge only the active time spent waiting for an unfinished animation.
            if (player.isEating)
            {
                serving.ActiveWait += activeElapsed;
                if (serving.ActiveWait < ServingTimeout)
                    return true;
                Finish(serving, player, "unknown", "food_effect_unverified");
                return false;
            }
            bool verified = serving.Evidence.debit_verified && serving.NativeEffect is { } effect
                && (serving.Evidence.trigger != "stamina" || effect.StaminaAfter > effect.StaminaBefore);
            Finish(serving, player, verified ? "succeeded" : "unknown",
                verified ? "food_consumed" : "food_effect_unverified");
            // Consume the settlement frame too. The scheduler reassesses on the next tick.
            return verified;
        }

        if (session is null || player.UniqueMultiplayerID != farmerId || allowances.Count == 0)
            return Block("food_not_authorized");
        if (fencedSession == session && fencedFarmer == farmerId)
            return Block("food_effect_unverified");
        if (history.Count >= HistoryLimit)
            return Block("food_history_full");
        if (Trigger(player, staminaThreshold) is null)
            return Block("food_target_met");
        if (!canStart || !SafeWindow(location, player, minHealth))
            return Block("food_no_safe_window");
        if (history.LastOrDefault() is { status: "failed", reason: { } refusal })
            return Block(refusal);
        if (Select(player, Math.Max(0, Math.Min(targetHealth, player.maxHealth) - player.health)) is not { } choice)
            return Block("food_unavailable");
        return Start(player, location, choice, controlEpoch, minHealth, staminaThreshold);
    }

    private static string? Trigger(Farmer player, int? staminaThreshold)
        => MineSurvival.LowFoodStamina(player.Stamina, staminaThreshold) ? "stamina"
            : MineSurvival.BelowHalfHealth(player.health, player.maxHealth) ? "health" : null;

    private static bool SafeWindow(GameLocation location, Farmer player, int minHealth)
        => location is MineShaft && MineWorld.Floor(location) is > 0
            && ReferenceEquals(location, player.currentLocation) && ReferenceEquals(player, Game1.player)
            && player.health > minHealth && player.CanMove && !player.UsingTool && !player.isEating && player.controller is null
            && !player.netItemStowed.Value && player.TemporaryItem is null && !Game1.isWarping && !Game1.fadeToBlack
            && !Game1.eventUp && Game1.CurrentEvent is null && !Game1.dialogueUp && Game1.activeClickableMenu is null
            && Game1.currentMinigame is null;

    internal void Cancel(Farmer? player, string reason)
    {
        if (pending is { } serving)
            Finish(serving, player, "unknown", reason);
        session = null;
        this.reason = reason;
    }

    private bool Block(string why)
    {
        reason = why;
        return false;
    }

    private Choice? Select(Farmer player, int needed)
    {
        var keep = Storage.Keep(player).ToHashSet(StringComparer.Ordinal);
        foreach (var delivery in player.questLog.OfType<ItemDeliveryQuest>())
            if (!delivery.completed.Value && !delivery.destroy.Value && delivery.ItemId.Value is { Length: > 0 } id)
                keep.Add(id);
        var candidates = new List<Choice>();
        for (int slot = 0; slot < Math.Min(player.maxItems.Value, player.Items.Count); slot++)
        {
            if (player.Items[slot] is not SObject food || food.Stack <= 0 || food.bigCraftable.Value
                || food.questItem.Value || food.IsRecipe || food.isLostItem || food.Edibility <= 0
                || food.QualifiedItemId == "(O)434" || keep.Contains(food.QualifiedItemId)
                || !allowances.TryGetValue(food.QualifiedItemId, out int reserve)
                || Count(player, food.QualifiedItemId, null) <= reserve)
                continue;
            int heal = food.healthRecoveredOnConsumption();
            if (heal > 0)
                candidates.Add(new Choice(slot, food, heal));
        }
        return candidates.OrderBy(choice => choice.Heal < needed)
            .ThenBy(choice => choice.Heal >= needed ? choice.Heal : -choice.Heal)
            .ThenBy(choice => choice.Food.Quality).ThenBy(choice => choice.Slot).FirstOrDefault();
    }

    private bool Start(Farmer player, GameLocation location, Choice choice, int epoch, int minHealth, int? staminaThreshold)
    {
        if (nativeServing is not null)
            return Block("food_no_safe_window");
        if (!installed)
        {
            new Harmony("stardewagent.AgentControl.MineFood").Patch(
                AccessTools.DeclaredMethod(typeof(Farmer), nameof(Farmer.doneEating)),
                prefix: new HarmonyMethod(typeof(MineFood), nameof(BeforeDoneEating)),
                postfix: new HarmonyMethod(typeof(MineFood), nameof(AfterDoneEating)));
            installed = true;
        }

        var food = choice.Food;
        int previousSlot = player.CurrentToolIndex;
        Item? previousGrab = player.mostRecentlyGrabbedItem;
        Item? previousFood = player.itemToEat;
        player.CurrentToolIndex = choice.Slot;
        if (!ReferenceEquals(player.ActiveItem, food) || food.Stack <= 0
            || !allowances.TryGetValue(food.QualifiedItemId, out int reserve)
            || Count(player, food.QualifiedItemId, null) <= reserve)
        {
            player.CurrentToolIndex = previousSlot;
            return Block("food_slot_changed");
        }
        // Native slot selection may run held-item callbacks before the serving is started.
        if (!SafeWindow(location, player, minHealth))
        {
            player.CurrentToolIndex = previousSlot;
            return Block("food_no_safe_window");
        }
        if (Trigger(player, staminaThreshold) is not { } trigger)
        {
            player.CurrentToolIndex = previousSlot;
            return Block("food_target_met");
        }
        var receipt = new Receipt(Guid.NewGuid().ToString("N"), session!, epoch, MineWorld.Visit(location)!, player.Name,
            choice.Slot, food.QualifiedItemId, food.Quality, "pending", null, false, null,
            Count(player, food.QualifiedItemId, food.Quality), null, food.Stack, null, player.health, null, null, null,
            trigger, player.Stamina, null, null, null);
        var serving = new Serving(player, location, choice, receipt);
        pending = nativeServing = serving;
        reason = null;
        bool threw = false;
        try
        {
            // The native held-item method only takes its direct debit branch for this exact object.
            player.mostRecentlyGrabbedItem = food;
            player.eatHeldObject();
        }
        catch (Exception)
        {
            threw = true;
        }
        finally
        {
            RecordDebit(serving);
            if (!player.isEating)
            {
                if (ReferenceEquals(player.mostRecentlyGrabbedItem, food))
                    player.mostRecentlyGrabbedItem = previousGrab;
                if (ReferenceEquals(player.itemToEat, food))
                    player.itemToEat = previousFood;
            }
            player.CurrentToolIndex = previousSlot;
        }
        if (player.isEating)
            return true;
        bool rejected = !threw && !player.isEating
            && serving.Evidence.slot_after == receipt.slot_before
            && serving.Evidence.inventory_after == receipt.inventory_before;
        Finish(serving, player, rejected ? "failed" : "unknown", rejected ? "food_rejected" : "food_effect_unverified");
        // The scheduler still needs to fence the frame in which native input was issued.
        return true;
    }

    private static void RecordDebit(Serving serving)
    {
        var before = serving.Evidence;
        var player = serving.Player;
        Item? after = before.slot < player.Items.Count ? player.Items[before.slot] : null;
        int? remaining = ReferenceEquals(after, serving.Choice.Food) ? after!.Stack : after is null ? 0 : null;
        long count = Count(player, before.item_id, before.quality);
        bool debit = remaining == before.slot_before - 1 && count == before.inventory_before - 1;
        serving.Evidence = before with
        {
            slot_after = remaining, inventory_after = count, debit_verified = debit, quantity = debit ? 1 : null,
        };
    }

    private void Finish(Serving serving, Farmer? player, string status, string why)
    {
        bool sameFarmerAndLocation = ReferenceEquals(player, serving.Player)
            && ReferenceEquals(player?.currentLocation, serving.Location);
        history.Add(serving.Evidence with
        {
            status = status, reason = why, health_after = sameFarmerAndLocation ? player!.health : null,
            native_health_before = serving.NativeEffect?.HealthBefore, native_health_after = serving.NativeEffect?.HealthAfter,
            stamina_after = sameFarmerAndLocation ? player!.Stamina : null,
            native_stamina_before = serving.NativeEffect?.StaminaBefore, native_stamina_after = serving.NativeEffect?.StaminaAfter,
        });
        if (status == "unknown")
        {
            fencedSession = serving.Evidence.session_id;
            fencedFarmer = serving.Player.UniqueMultiplayerID;
        }
        if (ReferenceEquals(nativeServing, serving))
            nativeServing = null;
        pending = null;
        reason = why;
    }

    private static long Count(Farmer player, string id, int? quality)
        => player.Items.Where(item => item?.QualifiedItemId == id && (quality is null || item.Quality == quality))
            .Sum(item => (long)item.Stack);

    private static void BeforeDoneEating(Farmer __instance, out (Serving Serving, int Health, float Stamina)? __state)
        => __state = nativeServing is { } serving && ReferenceEquals(__instance, serving.Player)
            && ReferenceEquals(__instance.currentLocation, serving.Location)
            && ReferenceEquals(__instance.itemToEat, serving.Choice.Food)
            && ReferenceEquals(__instance.mostRecentlyGrabbedItem, serving.Choice.Food)
            && !serving.NativeEffect.HasValue ? (serving, __instance.health, __instance.Stamina) : null;

    private static void AfterDoneEating(Farmer __instance, (Serving Serving, int Health, float Stamina)? __state)
    {
        if (__state is { } proof && ReferenceEquals(nativeServing, proof.Serving))
            proof.Serving.NativeEffect = (proof.Health, __instance.health, proof.Stamina, __instance.Stamina);
    }
}
