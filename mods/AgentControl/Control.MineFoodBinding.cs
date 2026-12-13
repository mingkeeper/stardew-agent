using Newtonsoft.Json.Linq;
using StardewValley;

namespace AgentControl;

internal sealed partial class Control
{
    private readonly MineFood survivalFood = new();

    partial void ConfigureMineSurvivalFood(JToken? allowlist, string session, long farmer, ref bool accepted)
        => accepted = survivalFood.TryConfigure(allowlist, session, farmer);

    partial void TickMineSurvivalFood(GameLocation location, Farmer player, long now, int epoch, int targetHealth,
        bool canStart, ref bool handling)
        => handling = survivalFood.Tick(location, player, now, epoch, targetHealth, mineSurvival.MinHealth, canStart,
            mineSurvival.FoodStaminaThreshold);

    partial void CancelMineSurvivalFood(Farmer? player, string reason) => survivalFood.Cancel(player, reason);

    partial void SnapshotMineSurvivalFood(ref object? evidence) => evidence = survivalFood.Snapshot(mineSurvival.FoodStaminaThreshold);
}
