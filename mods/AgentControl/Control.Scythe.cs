using HarmonyLib;
using Microsoft.Xna.Framework;
using StardewValley;
using StardewValley.TerrainFeatures;
using StardewValley.Tools;

namespace AgentControl;

internal sealed partial class Control
{
    private void BeginScythe(Job job, GameLocation location, Farmer player)
    {
        int slot = player.CurrentTool is MeleeWeapon held && held.isScythe()
            ? player.CurrentToolIndex
            : Enumerable.Range(0, player.Items.Count).FirstOrDefault(i => At(player.Items, i) is MeleeWeapon weapon && weapon.isScythe(), -1);
        if (At(player.Items, slot) is not MeleeWeapon scythe)
        {
            Finish(job, "failed", "tool_missing");
            return;
        }

        player.CurrentToolIndex = slot;
        job.Scythe = new ScytheSwing(location, player, scythe, job.Request.Target);
        job.Invoked = true;
        player.lastClick = job.Request.Target.ToVector2() * 64f + new Vector2(32f);
        player.BeginUsingTool();
    }

    internal static void InstallScythe(string modId)
        => new Harmony(modId).Patch(AccessTools.DeclaredMethod(typeof(MeleeWeapon), nameof(MeleeWeapon.DoDamage)),
            postfix: new HarmonyMethod(typeof(ScytheSwing), nameof(ScytheSwing.TrackDamage)));

    private sealed class ScytheSwing
    {
        private static ScytheSwing? activeSwing;
        private readonly GameLocation location;
        private readonly Farmer player;
        private readonly MeleeWeapon scythe;
        private readonly Point target;
        private readonly Dictionary<Point, TileState> original;
        private readonly HashSet<Point> swept = [];

        public ScytheSwing(GameLocation location, Farmer player, MeleeWeapon scythe, Point target)
        {
            this.location = location;
            this.player = player;
            this.scythe = scythe;
            this.target = target;
            original = location.Objects.Pairs.Select(pair => pair.Key)
                .Concat(location.terrainFeatures.Pairs.Select(pair => pair.Key))
                .Select(tile => tile.ToPoint()).Distinct().ToDictionary(tile => tile, Read);
            activeSwing = this;
        }

        public bool HasCoverage => swept.Count > 0;

        public static void TrackDamage(MeleeWeapon __instance, GameLocation __0, Farmer __5)
        {
            if (activeSwing is not { } swing || swing.scythe != __instance || swing.location != __0 || swing.player != __5)
                return;
            foreach (var tile in Utility.getListOfTileLocationsForBordersOfNonTileRectangle(__instance.mostRecentArea))
            {
                var point = tile.ToPoint();
                if (InBounds(__0, point))
                    swing.swept.Add(point);
            }
        }

        public object Complete()
        {
            activeSwing = null;
            if (player.currentLocation == location && player.CurrentTool == scythe && player.UsingTool)
                player.completelyStopAnimatingOrDoingAction();

            var sweptTiles = swept.OrderBy(tile => tile.Y).ThenBy(tile => tile.X).ToArray();
            var changed = sweptTiles.Select(tile => (Tile: tile, Before: original.GetValueOrDefault(tile), After: Read(tile)))
                .Where(change => change.Before != change.After).ToArray();
            return new
            {
                swings = HasCoverage ? 1 : 0,
                swept_tiles = sweptTiles.Select(Tile).ToArray(),
                cleared = changed.Where(change =>
                    change.Before.ObjectId is not null && change.After.ObjectId is null
                    || change.Before.Grass is not null && change.After.Grass is null).Select(change => Tile(change.Tile)).ToArray(),
                changed_tiles = changed.Select(change => Tile(change.Tile)).ToArray(),
                outside_target = changed.Where(change => change.Tile != target).Select(change => Tile(change.Tile)).ToArray(),
            };
        }

        private object Tile(Point tile) => new { map_id = location.NameOrUniqueName, x = tile.X, y = tile.Y };

        private TileState Read(Point tile)
        {
            var point = tile.ToVector2();
            location.Objects.TryGetValue(point, out var obj);
            location.terrainFeatures.TryGetValue(point, out var feature);
            var crop = (feature as HoeDirt)?.crop;
            return new TileState(obj?.QualifiedItemId, obj?.MinutesUntilReady,
                (feature as Grass)?.numberOfWeeds.Value, crop?.netSeedIndex.Value, crop?.dead.Value);
        }

        private readonly record struct TileState(string? ObjectId, int? HitsLeft, int? Grass, string? Crop, bool? CropDead);
    }
}
