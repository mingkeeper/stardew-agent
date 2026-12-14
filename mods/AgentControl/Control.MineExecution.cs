using Newtonsoft.Json.Linq;
using StardewValley;

namespace AgentControl;

internal sealed partial class Control
{
    // The caller has at most one outstanding command. Local survival jobs do
    // not advance this sequence and cannot overwrite the caller's receipt.
    private int mineCommandSerial;
    private object? lastMineCommand;

    private void RecordMineCommand(Request request, Receipt result, bool invoked, int hits = 0)
    {
        if (!mineSurvival.Active || mineSurvival.Owner != request.Owner || mineSurvival.Session != request.Session)
            return;
        mineCommandSerial++;
        lastMineCommand = new { tool = request.Command, request_epoch = request.Epoch, invoked, hits, receipt = result };
    }

    private static bool MineFrozen(bool? focused)
        => Game1.otherFarmers is { Count: > 0 } ? Game1.NetTimePaused
            : Game1.paused || focused == false && Game1.options?.pauseWhenOutOfFocus == true;

    private bool MineReady(Farmer player, bool? focused)
        => active is null && survivalJob is null && !mineSurvival.Intervening && mineSurvival.State == "watching"
            && ladderDefense?.Pending != true && artifactHold is null && !MineFrozen(focused)
            && !SpecialWorld.Transitioning && !Game1.globalFade && Game1.fadeToBlackAlpha <= 0 && Game1.afterFade is null
            && Game1.locationRequest is null && Game1.activeClickableMenu is null && Game1.overlayMenu is null
            && !Game1.eventUp && Game1.CurrentEvent is null && !Game1.dialogueUp && Game1.currentMinigame is null
            && player.CanMove && !player.UsingTool && !player.isEating && player.controller is null;

    internal object? ObserveMineSurvival(GameLocation location, Farmer player, bool? focused)
    {
        if (coopMine is not null && MineWorld.Floor(location) is null)
            return null;
        var snapshot = (JObject)MineSurvivalActivity;
        if (coopMine is not null)
            snapshot["coop"] = JObject.FromObject(new { block = coopMine.Block, occupied_floors = coopMine.Occupied });
        snapshot["execution_supported"] = coopMine?.Block is null;
        if (mineSurvival.Active && mineSurvival.Farmer == player.UniqueMultiplayerID && MineWorld.Floor(location) is > 0)
        {
            bool ready = MineReady(player, focused);
            snapshot["execution"] = JObject.FromObject(new
            {
                authorization_id = mineSurvival.AuthorizationId, serial = mineCommandSerial,
                ready, visit_id = MineWorld.Visit(location), control_epoch = Epoch,
                last = lastMineCommand, goal_steps = ready ? MineGoalSteps(location, player) : [],
            });
        }
        return snapshot;
    }
}
