using System.Reflection;
using System.Runtime.CompilerServices;
using HarmonyLib;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;

namespace AgentControl;

internal static partial class MineRewards
{
    private static readonly ConditionalWeakTable<Item, StardropSource> stardrops = new();
    private static readonly ConditionalWeakTable<DelayedAction, StardropSource> stardropPrompts = new();
    private static readonly MethodInfo ApplyDialogue =
        typeof(DelayedAction).GetMethod("ApplyDialogue", BindingFlags.Instance | BindingFlags.NonPublic)!;

    private sealed record StardropSource(MineShaft Mine, Farmer Farmer, string Visit, Item Item)
    {
        internal bool Current => ReferenceEquals(Mine, Game1.currentLocation) && ReferenceEquals(Farmer, Game1.player)
            && MineWorld.Visit(Mine) == Visit;
    }

    private sealed record StardropEating(StardropSource Source, DelayedAction[] PreviouslyQueued, int Stamina);

    private static void InstallStardropPrompt(Harmony harmony)
    {
        harmony.Patch(AccessTools.DeclaredMethod(typeof(Farmer), nameof(Farmer.doneEating)),
            prefix: new HarmonyMethod(typeof(MineRewards), nameof(BeforeStardropEating)),
            postfix: new HarmonyMethod(typeof(MineRewards), nameof(AfterStardropEating)));
        harmony.Patch(ApplyDialogue,
            prefix: new HarmonyMethod(typeof(MineRewards), nameof(BeforeStardropDialogue)),
            postfix: new HarmonyMethod(typeof(MineRewards), nameof(AfterStardropDialogue)));
    }

    private static void BindStardropSource(MineShaft mine, Farmer farmer, ChestPickup pickup)
    {
        if (SpecialKind(mine.mineLevel, pickup.Item) != "stardrop"
            || !ReferenceEquals(farmer.itemToEat, pickup.Item) || farmer.UniqueMultiplayerID != pickup.FarmerId
            || MineWorld.Visit(mine) != pickup.Visit)
            return;
        stardrops.Remove(pickup.Item);
        stardrops.Add(pickup.Item, new(mine, farmer, pickup.Visit, pickup.Item));
    }

    private static void BeforeStardropEating(Farmer __instance, out StardropEating? __state)
    {
        __state = null;
        if (__instance.itemToEat is not { } item || !stardrops.TryGetValue(item, out var source)
            || !ReferenceEquals(__instance, source.Farmer) || !source.Current)
            return;
        stardrops.Remove(item);
        __state = new(source, Game1.delayedActions.ToArray(), __instance.maxStamina.Value);
    }

    private static void AfterStardropEating(StardropEating? __state)
    {
        // doneEating adds one native object dialogue to the queue for this exact fruit.
        if (__state is not { } eating || !eating.Source.Current
            || eating.Source.Farmer.maxStamina.Value != eating.Stamina + 34)
            return;
        var candidates = Game1.delayedActions.Where(action => !eating.PreviouslyQueued.Contains(action)
            && action.behavior is { } callback && callback.Method == ApplyDialogue && ReferenceEquals(callback.Target, action)).ToArray();
        if (candidates is [var dialogue])
            stardropPrompts.Add(dialogue, eating.Source);
    }

    private static void BeforeStardropDialogue(DelayedAction __instance, out StardropSource? __state)
    {
        __state = null;
        if (stardropPrompts.TryGetValue(__instance, out var source) && source.Current
            && Game1.activeClickableMenu is null && !Game1.eventUp && Game1.CurrentEvent is null)
            __state = source;
    }

    private static void AfterStardropDialogue(StardropSource? __state)
    {
        if (__state is not { } source || !source.Current || Game1.activeClickableMenu is not DialogueBox dialogue)
            return;
        prompts.Remove(source.Item);
        prompts.Add(source.Item, new(source.Farmer.UniqueMultiplayerID, source.Visit, 1, dialogue));
    }
}
