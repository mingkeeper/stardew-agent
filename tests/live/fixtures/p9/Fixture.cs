using System.Reflection;
using Microsoft.Xna.Framework;
using StardewModdingAPI;
using StardewModdingAPI.Events;
using StardewValley;
using StardewValley.Locations;
using StardewValley.Menus;
using StardewValley.Monsters;
using StardewValley.Objects;
using SObject = StardewValley.Object;

namespace P9Fixture;

public sealed class Fixture : Mod
{
    private readonly string? request = Environment.GetEnvironmentVariable("STARDEW_P9_FIXTURE_REQUEST");
    private bool create;

    public override void Entry(IModHelper helper)
    {
        helper.ConsoleCommands.Add("p9_fixture_create", "Create the isolated P9 test save", (_, _) => create = true);
        helper.Events.GameLoop.UpdateTicked += (_, _) =>
        {
            if (create && Game1.activeClickableMenu is TitleMenu title)
            {
                create = false;
                Game1.player.Name = "P9Test";
                Game1.player.farmName.Value = "P9Test";
                Game1.player.favoriteThing.Value = "Testing";
                Game1.whichFarm = 0;
                title.createdNewCharacter(true);
                return;
            }
            if (!Context.IsWorldReady || Game1.player.Name != "P9Test" || Game1.isWarping
                || request is null || !File.Exists(request))
                return;
            string action = File.ReadAllText(request).Trim();
            File.Delete(request);
            Game1.options.pauseWhenOutOfFocus = false;
            var player = Game1.player;
            switch (action)
            {
                case "lobby":
                    Game1.exitActiveMenu();
                    foreach (var key in Game1.content.Load<Dictionary<string, string>>("Data/Events/Mine").Keys)
                        player.eventsSeen.Add(key.Split('/')[0]);
                    player.Items[0] = ItemRegistry.Create("(T)Pickaxe");
                    player.Items[1] = ItemRegistry.Create("(W)4");
                    player.CurrentToolIndex = 0;
                    player.health = player.maxHealth;
                    MineShaft.lowestLevelReached = 5;
                    Game1.warpFarmer("Mine", 17, 4, false);
                    break;
                case "ore" when Game1.currentLocation is MineShaft oreFloor:
                    ClearThreats(oreFloor);
                    var oreTile = FreeAdjacent(oreFloor, player);
                    oreFloor.Objects[oreTile] = new SObject("751", 1) { TileLocation = oreTile, MinutesUntilReady = 1 };
                    break;
                case "stairs" when Game1.currentLocation is MineShaft shaft:
                    var stairs = FreeAdjacent(shaft, player);
                    shaft.createLadderDown((int)stairs.X, (int)stairs.Y, false);
                    break;
                case "monster" or "stubborn_monster" when Game1.currentLocation is MineShaft combatFloor:
                    ClearThreats(combatFloor);
                    var combatSite = PlaceOnClearStrip(combatFloor, player, 3);
                    var slime = new GreenSlime((combatSite + Vector2.UnitX) * 64, combatFloor.mineLevel)
                    {
                        Health = action == "monster" ? 1 : 10000,
                    };
                    combatFloor.characters.Add(slime);
                    player.health = action == "monster" ? 10 : player.maxHealth;
                    break;
                case "full_bag" when Game1.currentLocation is MineShaft dropFloor:
                    ClearThreats(dropFloor);
                    for (int slot = 0; slot < player.maxItems.Value; slot++)
                        player.Items[slot] = ItemRegistry.Create("(O)388", 999);
                    var dropTile = PlaceOnClearStrip(dropFloor, player, 4) + new Vector2(3, 0);
                    var drop = Game1.createItemDebris(ItemRegistry.Create("(O)72"), dropTile * 64, 1, dropFloor);
                    drop.Chunks[0].position.X = dropTile.X * 64;
                    drop.Chunks[0].position.Y = dropTile.Y * 64;
                    drop.Chunks[0].xVelocity.Value = 0;
                    drop.Chunks[0].yVelocity.Value = 0;
                    drop.Chunks[0].bounces = 3;
                    drop.Chunks[0].hasPassedRestingLineOnce.Value = true;
                    drop.chunkFinalYLevel = (int)dropTile.Y * 64;
                    drop.chunkFinalYTarget = drop.chunkFinalYLevel;
                    drop.movingFinalYLevel = false;
                    drop.chunksMoveTowardPlayer = true;
                    break;
                case "free_slot":
                    player.Items[0] = null!;
                    break;
                case "takeover":
                    RaiseTakeover();
                    break;
                case "seal_entrance" when Game1.currentLocation.NameOrUniqueName == "Mine":
                    var lobby = Game1.currentLocation;
                    var buildings = lobby.Map.GetLayer("Buildings");
                    var entrance = (from x in Enumerable.Range(0, buildings.LayerWidth)
                                    from y in Enumerable.Range(0, buildings.LayerHeight)
                                    let entry = lobby.doesTileHaveProperty(x, y, "Action", "Buildings")?.Split(' ', 2)[0]
                                    where entry is "Mine" or "NextMineLevel"
                                    select new Vector2(x, y)).First();
                    foreach (var offset in new[] { Vector2.UnitX, -Vector2.UnitX, Vector2.UnitY, -Vector2.UnitY })
                    {
                        Vector2 tile = entrance + offset;
                        if (lobby.isTileOnMap(tile) && !lobby.Objects.ContainsKey(tile))
                            lobby.Objects[tile] = new Chest(true, tile, "130");
                    }
                    break;
                case "heal":
                    player.health = player.maxHealth;
                    break;
                default:
                    throw new InvalidOperationException($"Unsupported mine fixture action {action}");
            }
            Monitor.Log($"P9 fixture ready: {action}", LogLevel.Info);
        };
    }

    private void RaiseTakeover()
    {
        const BindingFlags fields = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
        var input = Helper.Events.Input;
        var manager = input.GetType().BaseType!.GetField("EventManager", fields)!.GetValue(input)!;
        var pressed = manager.GetType().GetField("ButtonPressed", fields)!.GetValue(manager)!;
        var args = typeof(ButtonPressedEventArgs).GetConstructors(fields).Single()
            .Invoke([SButton.F8, Helper.Input.GetCursorPosition(), null]);
        pressed.GetType().GetMethod("Raise", fields, null, [typeof(ButtonPressedEventArgs)], null)!.Invoke(pressed, [args]);
    }

    private static void ClearThreats(MineShaft floor)
    {
        foreach (var monster in floor.characters.OfType<Monster>().ToArray())
            floor.characters.Remove(monster);
    }

    private static bool Clear(MineShaft floor, Vector2 tile) => floor.isTileOnMap(tile) && floor.isTilePassable(tile)
        && !floor.Objects.ContainsKey(tile) && floor.Map.GetLayer("Buildings").Tiles[(int)tile.X, (int)tile.Y] is null;

    private static Vector2 FreeAdjacent(MineShaft floor, Farmer player)
        => new[] { new Vector2(0, 1), new Vector2(1, 0), new Vector2(-1, 0), new Vector2(0, -1) }
            .Select(offset => player.Tile + offset).First(tile => Clear(floor, tile));

    private static Vector2 PlaceOnClearStrip(MineShaft floor, Farmer player, int length)
    {
        var map = floor.Map.Layers[0];
        var start = (from y in Enumerable.Range(1, map.LayerHeight - 2)
                     from x in Enumerable.Range(1, map.LayerWidth - length - 1)
                     let tile = new Vector2(x, y)
                     where Enumerable.Range(0, length).All(offset => Clear(floor, tile + new Vector2(offset, 0)))
                     orderby Vector2.DistanceSquared(tile, player.Tile)
                     select tile).First();
        player.setTileLocation(start);
        return start;
    }
}
