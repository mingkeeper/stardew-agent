using System.Security.Cryptography;
using System.Text;
using Microsoft.Xna.Framework;
using Newtonsoft.Json.Linq;
using StardewValley;
using StardewValley.Locations;
using StardewValley.TerrainFeatures;

namespace AgentControl;

internal static class FarmSnapshot
{
    public static object Sample(JObject request, string sessionId, int seq)
    {
        var size = request["page_size"];
        if (size is not null && (size.Type != JTokenType.Integer || (long)size is < 1 or > 256)
            || request["cursor"] is { Type: not JTokenType.String })
            return new SampleFailure("invalid_request", "农场分页参数无效");
        int pageSize = (int?)size ?? 64;

        var locations = new List<GameLocation>();
        var farm = Game1.getFarm();
        locations.Add(farm);
        if (farm.greenhouseUnlocked.Value && Game1.getLocationFromName("Greenhouse") is { } greenhouse)
            locations.Add(greenhouse);
        if (Game1.getLocationFromName("IslandSouth") is IslandSouth { westernTurtleMoved.Value: true }
            && Game1.getLocationFromName("IslandWest") is { } island)
            locations.Add(island);

        var rows = new List<FarmTile>();
        var summaries = new Dictionary<string, object>();
        var signature = new StringBuilder($"{Game1.year}:{Game1.currentSeason}:{Game1.dayOfMonth}");
        foreach (var location in locations)
        {
            var region = location.NameOrUniqueName;
            var layer = location.Map.Layers[0];
            signature.Append('|').Append(region);
            int start = rows.Count;
            for (int y = 0; y < layer.LayerHeight; y++)
            {
                for (int x = 0; x < layer.LayerWidth; x++)
                {
                    Vector2 point = new(x, y);
                    location.terrainFeatures.TryGetValue(point, out var feature);
                    var dirt = feature as HoeDirt;
                    bool mature = dirt?.crop is { dead.Value: false } && dirt.readyForHarvest();
                    bool needsWater = dirt?.crop is { dead.Value: false } && !dirt.isWatered();
                    bool tillable = feature is null
                        && location.doesTileHaveProperty(x, y, "Diggable", "Back", false) is not null
                        && !location.IsTileOccupiedBy(point, CollisionMask.All, CollisionMask.None, true);
                    if (!mature && !needsWater && !tillable)
                        continue;
                    rows.Add(new FarmTile(region, x, y, needsWater, mature, tillable));
                    int flags = (needsWater ? 1 : 0) | (mature ? 2 : 0) | (tillable ? 4 : 0);
                    signature.Append(';').Append(x).Append(',').Append(y).Append(',').Append(flags);
                }
            }
            summaries.Add(region, Summarize(rows.Skip(start)));
        }

        string digest = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(signature.ToString())));
        string snapshotId = $"{sessionId}:{digest}";
        int offset = 0;
        if ((string?)request["cursor"] is { } cursor)
        {
            int separator = cursor.LastIndexOf(':');
            if (separator < 0 || !int.TryParse(cursor[(separator + 1)..], out offset) || offset < 0)
                return new SampleFailure("invalid_request", "无效的农场分页位置");
            if (cursor[..separator] != snapshotId)
                return new SampleFailure("snapshot_changed", "农场已变化，请从首页重新读取");
            if (offset >= rows.Count)
                return new SampleFailure("invalid_request", "无效的农场分页位置");
        }

        int end = offset + pageSize;
        return new
        {
            schema = Protocol.SchemaVersion, op = "farm_snapshot", ok = true, seq,
            snapshot_id = snapshotId, regions = summaries.Keys.ToArray(),
            summary = Summarize(rows), region_summaries = summaries,
            tiles = rows.Skip(offset).Take(pageSize).ToArray(),
            next_cursor = end < rows.Count ? $"{snapshotId}:{end}" : null,
        };
    }

    private static object Summarize(IEnumerable<FarmTile> rows)
    {
        int needsWater = 0, mature = 0, tillable = 0;
        foreach (var row in rows)
        {
            if (row.needs_water)
                needsWater++;
            if (row.mature)
                mature++;
            if (row.tillable)
                tillable++;
        }
        return new { needs_water = needsWater, mature, tillable };
    }

    private sealed record FarmTile(string map_id, int x, int y, bool needs_water, bool mature, bool tillable);
}
