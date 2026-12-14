using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Objects;

namespace AgentControl;

internal sealed partial class Control
{
    internal static object? MineRewardApproach(MineShaft mine, Farmer player, Point tile)
        => FindRoute(mine, player, tile, adjacent: true) is { } path
            ? Navigation.Reference(mine.NameOrUniqueName, path.Count > 0 ? path.Last() : player.TilePoint) : null;

    private sealed class RewardClaim(MineShaft mine, Farmer player, string visit, MineRewards.Target target, Item item)
    {
        internal int Before { get; } = MineRewards.Count(player, item);
        internal int Expected { get; } = item.Stack;
        internal int StaminaBefore { get; } = player.maxStamina.Value;
        internal bool KeyBefore { get; } = player.hasSkullKey;
        internal bool FruitBefore { get; } = player.mailReceived.Contains("CF_Mines");
        internal Dictionary<Guid, Debris> Drops { get; } = new();
        internal int DirectPickup { get; set; }
        internal long CollectAfter { get; set; }
        internal bool Invoked { get; set; }
        internal bool PromptContinued { get; set; }
        internal string? Special { get; } = MineRewards.SpecialKind(mine.mineLevel, item);

        internal string? State(GameLocation location, Farmer farmer)
            => ReferenceEquals(location, mine) && MineWorld.Visit(location) == visit
                && farmer.UniqueMultiplayerID == player.UniqueMultiplayerID ? target.State(mine, farmer) : null;

        internal bool NativeReward(Farmer farmer) => Special switch
        {
            "skull_key" => !KeyBefore && farmer.hasSkullKey,
            "stardrop" => !FruitBefore && farmer.mailReceived.Contains("CF_Mines") && farmer.maxStamina.Value == StaminaBefore + 34,
            _ => false,
        };

        internal bool NeedsPickupPrompt => target.Chest is not null;
        internal DialogueBox? PickupPrompt() => MineRewards.RewardDialogue(item, player, visit, Expected);

        internal int Quantity(GameLocation location, Farmer farmer)
        {
            if (!Invoked || State(location, farmer) != "consumed" || Special is not null)
                return 0;
            int attributed = target.Chest is { } chest
                ? DirectPickup + MineRewards.ChestQuantity(chest, visit, farmer, item)
                : Drops.Where(pair => !location.debris.ContainsGuid(pair.Key))
                    .Sum(pair => MineWorld.Collected(pair.Value, pair.Key, visit, farmer.UniqueMultiplayerID)?.Quantity ?? 0);
            if (target.Chest is null && Drops.Count != Expected)
                return 0;
            return MineRewards.ProvedPickup(Expected, MineRewards.Count(farmer, item) - Before, attributed);
        }

        internal object Evidence(GameLocation location, Farmer farmer)
        {
            string? state = State(location, farmer);
            int net = state is null ? 0 : MineRewards.Count(farmer, item) - Before;
            int proved = Quantity(location, farmer);
            return new
            {
                floor = MineWorld.Floor(location), visit_id = MineWorld.Visit(location), target_id = target.Id,
                position = Navigation.Reference(location.NameOrUniqueName, farmer.TilePoint),
                target = Navigation.Reference(mine.NameOrUniqueName, target.Tile), reward_kind = target.Kind, reward_state = state,
                expected = new { item_id = item.QualifiedItemId, quality = item.Quality, quantity = Expected },
                inventory_gain = state is null ? (int?)null : net,
                picked_up = proved > 0 ? new[] { new { item_id = item.QualifiedItemId, quality = item.Quality, quantity = proved } } : [],
                native_reward = Invoked && state == "consumed" && NativeReward(farmer) ? Special : null,
                special_reward = Special is not null && state is not null ? MineRewards.SpecialSnapshot(location, farmer) : null,
                drop_ids = Drops.Keys.Select(id => id.ToString("N")).ToArray(),
            };
        }
    }

    private void ClaimMineReward(Job job, MiningJob action, GameLocation location, Farmer player, JObject args)
    {
        if (location is not MineShaft mine)
        {
            Finish(job, "failed", "mine_floor_required");
            return;
        }
        if (job.Invoked && action.Reward is { } claim)
        {
            bool consumed = claim.State(mine, player) == "consumed";
            if (consumed && (claim.Quantity(mine, player) == claim.Expected || claim.NativeReward(player)))
            {
                if (claim.NeedsPickupPrompt)
                    CompleteChestReward(job, claim, player);
                else
                    Finish(job, "succeeded", "mine_reward_collected");
            }
            else if (Game1.activeClickableMenu is ItemGrabMenu)
                Finish(job, "unknown", "mine_reward_menu_open");
            else if (consumed && claim.Drops.Count > 0 && Game1.activeClickableMenu is null
                && !Game1.eventUp && player.CanMove && !player.UsingTool && player.controller is null)
                ApproachCoalDrop(job, claim, mine, player);
            return;
        }

        if (Game1.activeClickableMenu is not null || Game1.eventUp || player.controller is not null)
        {
            Finish(job, "failed", "player_busy");
            return;
        }
        if (!player.CanMove || player.UsingTool)
            return;

        var tile = job.Request.Target;
        var target = MineRewards.Find(mine, action.Visit, action.TargetId, tile);
        switch (target?.State(mine, player))
        {
            case "consumed":
                Finish(job, "failed", "mine_reward_already_consumed");
                return;
            case "available":
                break;
            default:
                Finish(job, "failed", "mine_reward_changed");
                return;
        }
        if (target!.Chest is { frameCounter.Value: >= 0 })
        {
            Finish(job, "failed", "mine_reward_in_progress");
            return;
        }
        if (target.Item() is not { Stack: > 0 } item)
        {
            Finish(job, "failed", "mine_reward_changed");
            return;
        }
        var reward = new RewardClaim(mine, player, action.Visit, target, item);
        if (reward.Special is null && AvailableSpace(player.Items, player.maxItems.Value, item) < item.Stack)
        {
            Finish(job, "failed", "inventory_full");
            return;
        }
        if (args["target_route"] is { } proof
                ? !ApproachTargetRoute(job, action, mine, player, proof, null)
                : !ApproachMine(job, action, mine, player, tile, adjacent: true))
            return;
        if (reward.Special == "skull_key" && reward.KeyBefore || reward.Special == "stardrop" && reward.FruitBefore)
        {
            Finish(job, "failed", "mine_reward_already_consumed");
            return;
        }

        action.Reward = reward;
        job.NavigationBefore = reward.Evidence(mine, player);
        FaceTile(player, tile);
        var oldDrops = target.Chest is null ? mine.debris.Select(mine.debris.GuidOf).ToHashSet() : null;
        job.Invoked = reward.Invoked = true;
        if (target.Chest is { } chest)
        {
            chest.checkForAction(player);
            // An already-open chest can transfer synchronously from the native click.
            if (target.State(mine, player) == "consumed")
                reward.DirectPickup = MineRewards.Count(player, item) - reward.Before;
        }
        else
        {
            mine.checkAction(new xTile.Dimensions.Location(tile.X, tile.Y), Game1.viewport, player);
            foreach (var drop in mine.debris)
            {
                Guid id = mine.debris.GuidOf(drop);
                if (id != Guid.Empty && !oldDrops!.Contains(id)
                    && MineWorld.PickupItem(drop) is { QualifiedItemId: MineRewards.CoalId, Quality: 0, Stack: 1 })
                    reward.Drops[id] = drop;
            }
            reward.CollectAfter = Environment.TickCount64 + 1000;
        }
    }

    private sealed record ArtifactHold(Item Item, string Visit, int Epoch, long Until)
    {
        public bool Continued { get; set; }
    }

    private ArtifactHold? artifactHold;

    // foundArtifact starts a hold-up animation. Only its native item callback
    // can identify the eventual dialogue; arbitrary menus never get a click.
    private bool ContinueMineArtifact(GameLocation location, Farmer player)
    {
        if (!mineSurvival.Active || mineSurvival.Farmer != player.UniqueMultiplayerID
            || location is not MineShaft mine || MineWorld.Visit(mine) is not { } visit
            || Game1.eventUp || Game1.CurrentEvent is not null || Game1.currentMinigame is not null
            || Game1.afterDialogues is not null || Game1.currentObjectDialogue is { Count: > 0 }
            || player.controller is not null || active?.Mining?.Reward is { NeedsPickupPrompt: true })
        {
            artifactHold = null;
            return false;
        }
        if (artifactHold is null && Game1.activeClickableMenu is null && !player.CanMove && player.freezePause > 0
            && player.mostRecentlyGrabbedItem is StardewValley.Object { Type: "Arch" } artifact
            && player.Items.Any(item => item?.QualifiedItemId == artifact.QualifiedItemId))
            artifactHold = new(artifact, visit, Epoch, Environment.TickCount64 + 8000);
        if (artifactHold is not { } held)
            return false;
        if (held.Visit != visit || held.Epoch != Epoch || Environment.TickCount64 >= held.Until)
        {
            artifactHold = null;
            return false;
        }
        if (Game1.activeClickableMenu is null)
        {
            if (!player.CanMove || Game1.dialogueUp)
                return true;
            artifactHold = null;
            return false;
        }
        var prompt = MineRewards.RewardDialogue(held.Item, player, visit, 1);
        if (!ReferenceEquals(Game1.activeClickableMenu, prompt)
            || prompt is not { isQuestion: false, characterDialogue: null }
            || !held.Continued && prompt.dialogues?.Count != 1 || prompt.responses is { Length: > 0 })
        {
            artifactHold = null;
            return false;
        }
        if (!held.Continued && Menus.Read() is { closable: true, options: [{ id: "continue", available: true }] })
            held.Continued = Menus.Choose("continue");
        return true;
    }

    private void CompleteChestReward(Job job, RewardClaim claim, Farmer player)
    {
        if (job.Request.Epoch != Epoch || Game1.eventUp || Game1.CurrentEvent is not null
            || Game1.currentMinigame is not null || Game1.afterDialogues is not null || player.controller is not null
            || Game1.currentObjectDialogue is { Count: > 0 })
        {
            Finish(job, "unknown", "mine_reward_prompt_unverified");
            return;
        }
        var prompt = claim.PickupPrompt();
        if (Game1.activeClickableMenu is not { } menu)
        {
            if (prompt is not null && player.CanMove && !player.UsingTool && !Game1.dialogueUp)
                Finish(job, "succeeded", "mine_reward_collected");
            return;
        }
        if (!ReferenceEquals(menu, prompt) || prompt is not { isQuestion: false, characterDialogue: null }
            || (!claim.PromptContinued && prompt.dialogues?.Count != 1)
            || prompt.responses is { Length: > 0 })
        {
            Finish(job, "unknown", "mine_reward_prompt_unverified");
            return;
        }
        if (!claim.PromptContinued && Menus.Read() is { closable: true, options: [{ id: "continue", available: true }] })
            claim.PromptContinued = Menus.Choose("continue");
    }

    private void ApproachCoalDrop(Job job, RewardClaim claim, MineShaft mine, Farmer player)
    {
        // Native debris updates choose the recipient, move the chunks and perform inventory transfer.
        if (Environment.TickCount64 < claim.CollectAfter || FollowRoute(job, player))
            return;
        var foot = player.StandingPixel.ToVector2();
        int radius = player.GetAppliedMagneticRadius();
        var candidates = claim.Drops.Where(pair => mine.debris.ContainsGuid(pair.Key) && pair.Value.Chunks.Count == 1)
            .Select(pair => BackpackPickup.GroundPosition(pair.Value)).ToArray();
        if (candidates.Length == 0 || candidates.Any(point =>
                Math.Abs(point.X - foot.X) <= radius && Math.Abs(point.Y - foot.Y) <= radius))
            return;
        var range = (candidates.MinBy(point => Vector2.DistanceSquared(point, foot)) / 64).ToPoint();
        var path = FindRoute(mine, player, range, adjacent: false) ?? FindRoute(mine, player, range, adjacent: true);
        if (path is not { Count: > 0 } || ++job.RouteAttempts > 3)
        {
            Finish(job, "unknown", "mine_reward_pickup_unreachable");
            return;
        }
        StartRoute(job, mine, player, path);
        claim.CollectAfter = Environment.TickCount64 + 1000;
    }
}
