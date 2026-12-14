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

    private bool MineReady(Farmer player)
        => active is null && survivalJob is null && !mineSurvival.Intervening && mineSurvival.State == "watching"
            && ladderDefense?.Pending != true && artifactHold is null && !Game1.paused
            && !SpecialWorld.Transitioning && !Game1.globalFade && Game1.fadeToBlackAlpha <= 0 && Game1.afterFade is null
            && Game1.locationRequest is null && Game1.activeClickableMenu is null && Game1.overlayMenu is null
            && !Game1.eventUp && Game1.CurrentEvent is null && !Game1.dialogueUp && Game1.currentMinigame is null
            && player.CanMove && !player.UsingTool && !player.isEating && player.controller is null;

    internal object ObserveMineSurvival(GameLocation location, Farmer player)
    {
        var snapshot = (JObject)MineSurvivalActivity;
        snapshot["execution_supported"] = true;
        if (mineSurvival.Active && mineSurvival.Farmer == player.UniqueMultiplayerID && MineWorld.Floor(location) is > 0)
            snapshot["execution"] = JObject.FromObject(new
            {
                authorization_id = mineSurvival.AuthorizationId, serial = mineCommandSerial,
                ready = MineReady(player), visit_id = MineWorld.Visit(location), control_epoch = Epoch,
                last = lastMineCommand,
            });
        return snapshot;
    }
}
