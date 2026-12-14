using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Monsters;

namespace AgentControl;

internal sealed partial class Control
{
    private sealed class LadderDefense(Request request, GameLocation location, string visit, MineWorld.Transition ladder)
    {
        internal GameLocation Location { get; } = location;
        internal string Visit { get; } = visit;
        internal MineWorld.Transition Ladder { get; } = ladder;
        internal int Epoch { get; set; } = request.Epoch;
        internal string State { get; private set; } = "armed";
        internal string? Reason { get; private set; }
        internal bool Pending => State is "armed" or "engaging";
        internal Monster[] Blockers { get; set; } = [];
        internal Point? Approach { get; set; }
        internal int ApproachSteps { get; set; }
        internal long ApproachUntil { get; } = Environment.TickCount64 + 20000;
        internal long CheckAt { get; set; }

        internal void Set(string state, string? reason)
        {
            State = state;
            Reason = reason;
            if (!Pending)
            {
                Blockers = [];
                Approach = null;
            }
        }

        internal object Snapshot() => new
        {
            operation_id = request.Id, visit_id = Visit, target_id = Ladder.Id,
            target = Navigation.Reference(Location.NameOrUniqueName, Ladder.Tile), destination_level = Ladder.Destination,
            requested_epoch = request.Epoch, state = State, reason = Reason,
        };
    }

    private LadderDefense? ladderDefense;

    private Receipt RequestLadderDefense(Request request, GameLocation location, bool owns, JObject args)
    {
        if (!owns || mineSurvival.Expired(Environment.TickCount64))
            return Result(request, "failed", "mine_survival_not_enabled");
        if (active is not null || mineSurvival.Intervening || survivalJob is not null)
            return Result(request, "failed", "control_busy");
        if (MineWorld.Visit(location) is not { } visit || ReadId(args["visit_id"]) != visit
            || MineWorld.Floor(location) is not > 0 || args["target"] is not JObject tile
            || ReadId(tile["map_id"]) != location.NameOrUniqueName
            || !ReadInt(tile["x"], out int x) || !ReadInt(tile["y"], out int y)
            || !ReadInt(args["destination_level"], out int floor) || floor != MineWorld.Floor(location) + 1
            || ReadId(args["target_id"]) is not { } id)
            return Result(request, "failed", "mine_ladder_defense_invalid_target");
        if (ladderDefense?.Visit == visit)
            return Result(request, "failed", "mine_ladder_defense_already_requested");
        var ladder = MineWorld.Transitions(location).FirstOrDefault(entry =>
            entry.Kind == "ladder_down" && entry.Id == id && entry.Destination == floor && entry.Tile == new Point(x, y));
        if (ladder is null)
            return Result(request, "failed", "mine_ladder_defense_invalid_target");

        ladderDefense = new(request, location, visit, ladder);
        survivalPlanAt = 0;
        var receipt = Result(request, "succeeded", "mine_ladder_defense_armed", after: MineSurvivalActivity)
            with { control_epoch = request.Epoch };
        receipts.Add(request.Key, (request, receipt));
        RecordMineCommand(request, receipt, true);
        return receipt;
    }

    private void RefreshLadderDefense(GameLocation location, Point start, Func<Point, Rectangle?> passable, long now, bool canSample)
    {
        if (ladderDefense is not { Pending: true } defense)
            return;
        if (!ReferenceEquals(location, defense.Location) || MineWorld.Visit(location) != defense.Visit
            || Epoch != defense.Epoch || active is not null || !canSample)
        {
            defense.Set("ended", "ladder_context_changed");
            return;
        }
        if (now < defense.CheckAt || survivalJob?.IsLadderApproach == true)
            return;
        defense.CheckAt = now + 125;
        if (!MineWorld.SameDownLadder(location, defense.Ladder))
        {
            defense.Set("ended", "ladder_changed");
            return;
        }

        var monsters = survivalActors.Keys.ToArray();
        var blockers = MineSurvivalSpacing.LadderBlockers(start, defense.Ladder.Tile, Directions,
            tile => passable(tile) is not null, monsters.Select(monster => monster.TilePoint).ToArray(), MineSurvivalPursuit.StepLimit);
        defense.Approach = null;
        // The long route can supply a walk-only staging prefix. It cannot
        // increase the separate local combat pursuit budget.
        if (blockers is null && Game1.player is { } player && PlanLadderRoute(location, player, defense.Ladder) is { } remote)
        {
            if (remote.Status is "clear" or "clearance")
                blockers = [];
            else if (remote.Status == "threat_blocked")
            {
                blockers = Enumerable.Range(0, monsters.Length)
                    .Where(index => remote.LeadBlockers.Contains(MineWorld.Id(monsters[index]))).ToArray();
                if (blockers.Length == 0)
                    blockers = null;
                else if (location.projectiles.Count == 0 && remote.DefensePrefix.Length > 0 && now < defense.ApproachUntil
                    && defense.ApproachSteps < MineLadderRoutes.MaxPrefix)
                    defense.Approach = remote.DefensePrefix[0];
            }
        }
        if (blockers is null)
            defense.Set("blocked", "ladder_route_unknown");
        else if (blockers.Length == 0)
            defense.Set("cleared", null);
        else
        {
            var scopedMonsters = blockers.Select(index => monsters[index]).ToArray();
            if (!scopedMonsters.SequenceEqual(defense.Blockers))
                survivalPlanAt = 0;
            defense.Blockers = scopedMonsters;
        }
    }
}
