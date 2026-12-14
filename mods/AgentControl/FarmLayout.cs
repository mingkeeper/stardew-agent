using Microsoft.Xna.Framework;
using StardewValley;
using StardewValley.Buildings;

namespace AgentControl;

/// <summary>Standard farm. Drawing columns and rows are 1-based, the map starts two columns and seven rows earlier.</summary>
internal static class FarmLayout
{
    internal sealed record Zone(string kind, int x, int y, int width, int height)
    {
        public bool Contains(Point p) => p.X >= x && p.X < x + width && p.Y >= y && p.Y < y + height;
        public IEnumerable<Point> Tiles()
        {
            for (int row = y; row < y + height; row++)
                for (int col = x; col < x + width; col++)
                    yield return new Point(col, row);
        }
    }

    internal static readonly Zone Depot = new("east_processing", 69, 20, 8, 6);
    internal static readonly Zone Glass = new("greenhouse_beds", 4, 10, 12, 10);
    internal static readonly Zone[] Zones = Plan().ToArray();
    internal static readonly Zone[] Fields = Zones.Where(z => z.kind == "field").ToArray();
    internal static readonly HashSet<Point> Roads = Zones.Where(z => z.kind == "road").SelectMany(z => z.Tiles()).ToHashSet();
    internal static readonly Point[] Slots = Depot.Tiles().Where(p => p.Y is 20 or 22).ToArray();

    private static IEnumerable<Zone> Plan()
    {
        // The drawing labels this 4-by-5 plot by height first.
        yield return new("field", 4, 19, 5, 4);
        foreach (int y in new[] { 19, 25, 31 })
            foreach (int x in new[] { 10, 16, 23, 29, 35, 42, 48, 54 })
                if (y != 25 || x is not (10 or 29 or 48))
                    yield return new("field", x, y, 5, 5);
        yield return new("field", 69, 49, 7, 7);
        foreach (int x in new[] { 11, 30, 49 })
            yield return new("junimo", x, 26, 3, 2);
        yield return new("junimo", 74, 47, 3, 2);
        foreach (int y in new[] { 23, 26, 29, 32, 35 })
            yield return new("silo", 7, y, 3, 3);
        yield return new("silo", 4, 35, 3, 3);
        foreach (int x in new[] { 4, 10, 16 })
            foreach (int y in new[] { 44, 50, 56 })
                yield return new("fish_pond", x, y, 5, 5);
        foreach (int y in new[] { 8, 12, 38 })
            yield return new("brewery", 15, y, 7, 3);
        yield return new("shrine", 4, 8, 10, 8);
        yield return new("greenhouse", 25, 10, 7, 6);
        yield return new("energy", 32, 8, 8, 9);
        yield return new("obelisk", 43, 9, 3, 2);
        yield return new("obelisk", 51, 9, 3, 2);
        yield return new("obelisk", 44, 13, 3, 2);
        yield return new("obelisk", 50, 13, 3, 2);
        yield return new("stable", 55, 15, 4, 2);
        yield return new("house", 59, 12, 9, 5);
        yield return new("mail", 68, 16, 1, 1);
        yield return new("shipping", 69, 16, 2, 1);
        yield return new("picnic", 69, 12, 8, 3);
        yield return new("west_processing", 61, 20, 6, 6);
        yield return Depot;
        yield return new("honey", 61, 26, 16, 10);
        yield return new("cabin", 3, 38, 5, 3);
        yield return new("slime", 8, 38, 7, 4);
        yield return new("barn", 25, 38, 7, 4);
        yield return new("coop", 32, 38, 6, 3);
        yield return new("coop", 38, 38, 6, 3);
        yield return new("barn", 44, 38, 7, 4);
        yield return new("barn", 35, 44, 7, 4);
        yield return new("mill", 25, 57, 4, 2);
        yield return new("animal_products", 54, 38, 7, 3);
        yield return new("gems", 62, 38, 7, 3);
        yield return new("preserves", 70, 38, 7, 3);
        yield return new("forest_products", 54, 48, 13, 12);

        yield return new("road", 3, 17, 75, 2);
        yield return new("road", 17, 15, 3, 2);
        yield return new("road", 27, 16, 3, 1);
        yield return new("road", 40, 7, 2, 10);
        yield return new("road", 21, 19, 2, 17);
        yield return new("road", 40, 19, 2, 17);
        yield return new("road", 59, 19, 2, 17);
        yield return new("road", 10, 36, 67, 2);
        yield return new("road", 22, 38, 2, 22);
        yield return new("road", 52, 38, 2, 22);
        yield return new("road", 61, 38, 1, 3);
        yield return new("road", 69, 38, 1, 3);
        yield return new("road", 54, 41, 23, 2);
        foreach (int x in new[] { 59, 69 })
            foreach (int y in new[] { 43, 46 })
                yield return new("road", x, y, 3, 1);
        yield return new("road", 54, 47, 18, 1);
        yield return new("road", 69, 48, 3, 1);
        yield return new("road", 67, 48, 2, 12);
        yield return new("road", 22, 60, 47, 1);
        yield return new("road", 22, 61, 46, 1);
        yield return new("road", 40, 62, 2, 1);
    }

    internal static bool Water(GameLocation farm, Point tile)
        => farm.doesTileHaveProperty(tile.X, tile.Y, "Water", "Back", false) is not null;

    internal static bool Calibrated(Farm farm, int type)
    {
        if (type != 0 || farm.NameOrUniqueName != "Farm"
            || farm.Map.GetLayer("Back") is not { LayerWidth: 80, LayerHeight: 65 })
            return false;
        // Both full shorelines are independent of buildings (all of which may be moved).
        foreach (var (x, end, y, widths) in new[] {
            (69, 76, 28, new (int, int)[] { (70, 74), (70, 75), (70, 75), (70, 75), (70, 75), (71, 74) }),
            (32, 47, 49, new (int, int)[] { (36, 42), (35, 43), (34, 45), (33, 46), (33, 46),
                (33, 46), (34, 46), (34, 45), (36, 44), (37, 41) }),
        })
            for (int i = 0; i < widths.Length; i++)
                for (int col = x; col <= end; col++)
                    if (Water(farm, new Point(col, y + i)) != (col >= widths[i].Item1 && col <= widths[i].Item2))
                        return false;
        return !Depot.Tiles().Any(tile => Water(farm, tile));
    }

    internal static string Region(Farm farm, Point tile)
    {
        if (Water(farm, tile))
            return "natural_pond";
        return Zones.FirstOrDefault(zone => zone.Contains(tile))?.kind
            ?? (tile.X is >= 24 and <= 51 && tile.Y is >= 38 and <= 59 ? "pasture" : "reserved");
    }

    internal static Zone? BuildingZone(Building building)
    {
        var origin = new Point(building.tileX.Value, building.tileY.Value);
        var zone = Zones.FirstOrDefault(z => z.x == origin.X && z.y == origin.Y
            && z.width == building.tilesWide.Value && z.height == building.tilesHigh.Value);
        return (zone?.kind, building.buildingType.Value) switch
        {
            ("brewery" or "animal_products" or "gems" or "preserves", "Shed" or "Big Shed") => zone,
            ("greenhouse", "Greenhouse") or ("fish_pond", "Fish Pond") or ("mill", "Mill")
                or ("slime", "Slime Hutch") or ("junimo", "Junimo Hut") or ("silo", "Silo")
                or ("barn", "Barn" or "Big Barn" or "Deluxe Barn")
                or ("coop", "Coop" or "Big Coop" or "Deluxe Coop")
                or ("stable", "Stable") or ("house", "Farmhouse") or ("cabin", "Cabin")
                or ("shipping", "Shipping Bin") or ("obelisk", "Earth Obelisk" or "Water Obelisk" or "Desert Obelisk" or "Island Obelisk") => zone,
            _ => null,
        };
    }
}
