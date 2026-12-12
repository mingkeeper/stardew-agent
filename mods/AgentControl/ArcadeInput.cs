using HarmonyLib;
using Microsoft.Xna.Framework.Input;
using StardewModdingAPI;
using StardewValley;
using StardewValley.Minigames;

namespace AgentControl;

/// <summary>Applies virtual keys only while the bound arcade instance reads its own input.</summary>
internal static class ArcadeInput
{
    private static IMinigame? heldGame;
    private static IMinigame? pausedGame;
    private static Keys heldKey;
    private static long deadline;
    internal static int AppliedFrames { get; private set; }
    [ThreadStatic] private static IMinigame? ticking;
    [ThreadStatic] private static bool sampled;

    internal static void Install(string modId)
    {
        var harmony = new Harmony(modId);
        foreach (var type in new[] { typeof(AbigailGame), typeof(MineCart) })
            harmony.Patch(AccessTools.DeclaredMethod(type, nameof(IMinigame.tick)),
                prefix: new HarmonyMethod(typeof(ArcadeInput), nameof(BeforeTick)),
                finalizer: new HarmonyMethod(typeof(ArcadeInput), nameof(AfterTick)));
        harmony.Patch(AccessTools.Method(Game1.input.GetType(), nameof(InputState.GetKeyboardState)),
            postfix: new HarmonyMethod(typeof(ArcadeInput), nameof(ReadKeys)));
    }

    private static bool BeforeTick(IMinigame __instance)
    {
        if (Context.ScreenId != 0 || !ReferenceEquals(__instance, Game1.currentMinigame))
            return true;
        ticking = __instance;
        sampled = false;
        return __instance is not AbigailGame || !ReferenceEquals(__instance, pausedGame);
    }

    private static Exception? AfterTick(Exception? __exception)
    {
        ticking = null;
        return __exception;
    }

    private static void ReadKeys(ref KeyboardState __result)
    {
        if (heldGame is not null && ReferenceEquals(ticking, heldGame) && Environment.TickCount64 < deadline)
        {
            __result = new KeyboardState([.. __result.GetPressedKeys(), heldKey]);
            if (!sampled)
                AppliedFrames++;
            sampled = true;
        }
    }

    internal static Keys Key(IMinigame game, string action)
    {
        if (game is MineCart)
            return action is "jump" or "start" ? Keys.Space : Keys.None;
        var prairie = (AbigailGame)game;
        return action switch
        {
            "up" => prairie.GetBoundKey(Game1.options.moveUpButton),
            "down" => prairie.GetBoundKey(Game1.options.moveDownButton),
            "left" => prairie.GetBoundKey(Game1.options.moveLeftButton),
            "right" => prairie.GetBoundKey(Game1.options.moveRightButton),
            "fire_up" => Keys.Up, "fire_down" => Keys.Down,
            "fire_left" => Keys.Left, "fire_right" => Keys.Right,
            _ => Keys.None,
        };
    }

    internal static void Hold(IMinigame game, Keys key, long until)
    {
        (heldGame, heldKey, deadline) = (game, key, until);
        AppliedFrames = 0;
    }

    internal static bool Paused(IMinigame game)
        => game is MineCart cart ? cart.gamePaused : ReferenceEquals(game, pausedGame);

    internal static bool SetPaused(IMinigame game, bool pause)
    {
        if (game is MineCart cart)
        {
            if (pause && !cart.CanPause())
                return false;
            cart.gamePaused = pause;
        }
        pausedGame = pause ? game : null;
        return true;
    }

    internal static void ReleaseKey() => heldGame = null;

    internal static void Release()
    {
        ReleaseKey();
        if (pausedGame is MineCart cart)
            cart.gamePaused = false;
        pausedGame = null;
    }
}
