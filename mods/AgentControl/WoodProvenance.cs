using System.Runtime.CompilerServices;
using HarmonyLib;
using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewValley;
using StardewValley.TerrainFeatures;

namespace AgentControl;

internal static class WoodProvenance
{
    internal const string WoodId = "(O)388";
    private const int EventLimit = 512;
    private static ConditionalWeakTable<Debris, Drop> drops = new();
    private static ConditionalWeakTable<Tree, Source> falling = new();
    private static ConditionalWeakTable<Chunk, object> collected = new();
    private static readonly Queue<object> events = new();
    private static long lastEventId;
    private static long droppedThrough;

    internal sealed record Source(string OperationId, GameLocation Location, Point Tile, string Origin)
    {
        internal object Target => Navigation.Reference(Location.NameOrUniqueName, Tile);
    }

    internal sealed record Drop(Guid Id, Source Source);
    internal sealed record Pickup(Drop Drop, Chunk Chunk, int Quality, int Expected);

    internal static void Install(string modId)
    {
        new Harmony(modId).Patch(AccessTools.DeclaredMethod(typeof(Tree), nameof(Tree.tickUpdate)),
            prefix: new HarmonyMethod(typeof(WoodProvenance), nameof(BeforeTreeTick)),
            finalizer: new HarmonyMethod(typeof(WoodProvenance), nameof(AfterTreeTick)));
    }

    internal static void Reset()
    {
        drops = new();
        falling = new();
        collected = new();
        events.Clear();
        lastEventId = 0;
        droppedThrough = 0;
    }

    internal static IDisposable CaptureClear(GameLocation location, Point tile, string operationId, string origin, Tree? tree)
        => new Capture(new Source(operationId, location, tile, origin), tree is not null && !tree.falling.Value ? tree : null);

    private static void BeforeTreeTick(Tree __instance, out IDisposable? __state)
        => __state = falling.TryGetValue(__instance, out _) && !Context.IsMultiplayer
            ? CaptureFall(__instance, __instance.Location) : null;

    private static void AfterTreeTick(Tree __instance, IDisposable? __state, bool __result, Exception? __exception)
    {
        if (__state is null)
            return;

        __state.Dispose();
        if (__exception is not null || __result || !__instance.falling.Value)
            falling.Remove(__instance);
    }

    internal static IDisposable? CaptureFall(Tree tree, GameLocation? location)
    {
        if (!falling.TryGetValue(tree, out var source))
            return null;
        if (!tree.falling.Value || !ReferenceEquals(location, source.Location))
        {
            falling.Remove(tree);
            return null;
        }
        return new Capture(source, null);
    }

    private sealed class Capture : IDisposable
    {
        private readonly Source source;
        private Tree? startedTree;

        internal Capture(Source source, Tree? startedTree)
        {
            this.source = source;
            this.startedTree = startedTree;
            source.Location.debris.OnValueAdded += Added;
        }

        private void Added(Debris debris)
        {
            if (!IsWood(debris))
                return;

            Guid id = source.Location.debris.GuidOf(debris);
            if (id != Guid.Empty && !drops.TryGetValue(debris, out _))
                drops.Add(debris, new Drop(id, source));
        }

        public void Dispose()
        {
            source.Location.debris.OnValueAdded -= Added;
            if (startedTree?.falling.Value == true)
            {
                falling.Remove(startedTree);
                falling.Add(startedTree, source);
            }
            startedTree = null;
        }
    }

    private static bool IsWood(Debris debris)
        => debris.debrisType.Value is Debris.DebrisType.RESOURCE or Debris.DebrisType.OBJECT
            && (debris.item?.QualifiedItemId ?? debris.itemId.Value) == WoodId;

    private static Drop? Identify(GameLocation location, Debris debris)
        => drops.TryGetValue(debris, out var drop) && ReferenceEquals(location, drop.Source.Location)
            && location.debris.GuidOf(debris) == drop.Id ? drop : null;

    internal static Source? FindSource(GameLocation location, Debris debris) => IsWood(debris) ? Identify(location, debris)?.Source : null;

    internal static Pickup? InspectPickup(GameLocation location, Debris debris, Chunk? chunk)
    {
        if (Identify(location, debris) is not { } drop || !IsWood(debris))
            return null;
        // The vanilla loop passes a chunk. The explicit single-drop pickup may omit it.
        chunk ??= debris.Chunks.Count == 1 ? debris.Chunks[0] : null;
        return chunk is not null && debris.Chunks.Contains(chunk) && !collected.TryGetValue(chunk, out _)
            ? new Pickup(drop, chunk, debris.item?.Quality ?? debris.itemQuality, debris.item?.Stack ?? 1)
            : null;
    }

    internal static void RecordPickup(Pickup pickup, string farmerId, bool nativeSuccess, int quantity)
    {
        if (!nativeSuccess || quantity <= 0 || quantity > pickup.Expected || collected.TryGetValue(pickup.Chunk, out _))
            return;

        collected.Add(pickup.Chunk, new object());
        var source = pickup.Drop.Source;
        events.Enqueue(new
        {
            event_id = ++lastEventId, drop_id = pickup.Drop.Id.ToString("N"), farmer_id = farmerId,
            item_id = WoodId, quality = pickup.Quality, quantity,
            source_operation_id = source.OperationId, source_target = source.Target, origin = source.Origin,
        });
        if (events.Count > EventLimit)
        {
            events.Dequeue();
            droppedThrough++;
        }
    }

    internal static object Observation() => new { events = events.ToArray(), dropped_through = droppedThrough };
}
