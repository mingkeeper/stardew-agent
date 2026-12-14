using System.Reflection;
using Microsoft.Xna.Framework;

var bridge = Assembly.LoadFrom(Path.GetFullPath(args.Single()));
var spacing = bridge.GetType("AgentControl.MineSurvivalSpacing", throwOnError: true)!;
var threatType = spacing.GetNestedType("Threat", BindingFlags.NonPublic)!;
object? Call(string name, params object?[] values)
    => spacing.GetMethod(name, BindingFlags.Static | BindingFlags.NonPublic)!.Invoke(null, values);
Rectangle Body(int x, int y) => new(x * 64 + 8, y * 64 + 24, 48, 32);
object Threat(Rectangle body, Rectangle? previous = null, long tick = 16, bool flying = false)
    => Call("Predict", body, previous ?? body, tick, flying)!;
Array Pack(params object[] threats)
{
    var list = Array.CreateInstance(threatType, threats.Length);
    for (int i = 0; i < threats.Length; i++)
        list.SetValue(threats[i], i);
    return list;
}
// Floor 83, frames 204–228. A completed miss does not change the physical
// reach of the next swing. Both movement and combat must accept this stance.
{
    var player = new Rectangle(708, 1345, 48, 32);
    var actor = new Rectangle(720, 1437, 48, 32);
    Func<Point, Rectangle?> corridor = _ => null;
    var route = (Stack<Point>?)Call("EngagementRoute", new Point(11, 21), player, new[] { Point.Zero },
        corridor, actor, Pack(Threat(actor)), 12, null, true, true);
    Require(Call("StrikeFacing", player, actor) is null
        && (int?)Call("CurrentStrikeFacing", player, actor, corridor, true) == 2
        && route is { Count: 0 }, "Movement discarded a valid current stance after a miss.");
}
bool Near(Rectangle player, object threat, bool clearing = false) => (bool)Call("Nearby", player, threat, clearing)!;
bool Safe(Rectangle from, Rectangle to, params object[] threats) => (bool)Call("SafeStep", from, to, Pack(threats))!;
Point? Dodge(Rectangle from, (Point, Rectangle)[] candidates, params object[] threats)
    => (Point?)Call("BestStep", from, candidates, Pack(threats));
void Require(bool condition, string message)
{
    if (!condition)
        throw new InvalidOperationException(message);
}

// Floor 81 replay at the recorded 515 ms sample interval. Pixel bounds and
// continued monster motion without a charging player are synthetic.
var start = Body(10, 11);
var approach = Body(13, 11);
var contact = Body(12, 11);
Require(Near(start, Threat(approach)) && Call("StrikeFacing", start, approach) is null,
    "Floor 81 must fence mining on approach and hold instead of moving toward the slime.");
int oldContactFrames = Body(12, 11).Intersects(contact) ? 1 : 0;
int holdContactFrames = start.Intersects(contact) ? 1 : 0;
Require(oldContactFrames == 1 && holdContactFrames == 0,
    "Holding the pre-chase position must avoid the synthetic overlap at the recorded damage sample.");
Require(!Safe(start, Body(11, 11), Threat(contact, approach, 80)),
    "A forecast crossing into the next cell must reject movement before overlap.");
Require((int)Call("GapSquared", start, contact)! == 80 * 80,
    "The held position must retain an 80-pixel synthetic edge gap at the old contact frame.");
// Second run, floor 84. The old controller closed from (19, 8) to (17, 8)
// while the slime moved from (16, 8) to (17, 8) over 548 ms.
var secondStart = Body(19, 8);
var secondContact = Body(17, 8);
Require(Near(secondStart, Threat(Body(16, 8))) && Call("StrikeFacing", secondStart, Body(16, 8)) is null,
    "The floor-84 attack must wait at the pre-chase distance.");
Require((int)Call("GapSquared", secondStart, secondContact)! == 80 * 80,
    "The floor-84 held position must preserve an 80-pixel gap at the old contact sample.");

var flyer = Body(15, 11);
Require(!Near(start, Threat(flyer)) && Near(start, Threat(flyer, flying: true)),
    "Flying threats must start defense earlier at the same separation.");
var prior = flyer;
prior.Offset(32, 0);
Require(Near(start, Threat(flyer, prior, 80)),
    "An approaching ground threat must already trigger at the synthetic five-tile sample.");
var nearBat = Body(12, 11);
nearBat.Offset(-34, 0);
Require(Call("StrikeFacing", start, nearBat) is 1 && !start.Intersects(nearBat),
    "A bat in the forward strike window may be engaged without pursuing its tile.");
Require(Call("StrikeFacing", start, Body(12, 11)) is null,
    "A bat pushed back beyond the strike window must not be chased.");
var diagonal = Body(11, 12);
diagonal.Offset(-16, -16);
Require(Call("StrikeFacing", start, diagonal) is int,
    "A close diagonal threat must be eligible for an actual native swing attempt.");

var left = (new Point(9, 11), Body(9, 11));
var up = (new Point(10, 10), Body(10, 10));
var right = (new Point(11, 11), Body(11, 11));
var movingIn = Body(10, 11);
movingIn.Offset(0, -30);
var threatLeft = Threat(left.Item2);
var threatUp = Threat(movingIn, Body(10, 9), 80, flying: true);
Require(Dodge(start, new[] { left, up, right }, threatLeft, threatUp) == right.Item1,
    "The safe lateral move must consider both ground and predicted flying occupancy.");
Require(Dodge(start, new[] { left, up }, threatLeft, threatUp) is null,
    "A corner with no safe candidate must hold.");
Require(Safe(start, right.Item2, threatLeft) && !Safe(start, right.Item2, threatLeft, Threat(right.Item2)),
    "Rechecking a selected step after a new actor occupies it must stop movement.");
CheckFloor82Standoff();
CheckFlightBuffer();
CheckFloor81Engagement();
CheckFloor82Pursuit();
CheckReturnToStand();
CheckFloor82InterruptedApproach();
CheckPursuitBudget();
CheckCrossingCombatTargets();
CheckFloor84Ladder();
CheckFloor82Brute();
CheckFloor82EngagementStone();
CheckFloor85Sludge();
CheckCloseApproach();
CheckFloor83ShellApproach();
Console.WriteLine($"Floor 81 replay: {oldContactFrames} old / {holdContactFrames} hold overlaps at 515 ms. Floor 84 preserves the 80 px synthetic gap at 548 ms. Flight, crowd, and blocked steps passed.");

void CheckFloor83ShellApproach()
{
    // Floor 83, frame 192. Recorded walkability, x=1..18 and y=17..24.
    // Later movement and moving threats are synthetic.
    string[] rows =
    {
        "..####........####",
        "..####..#...S....S",
        "..####S........S..",
        "..####.S..S##.S...",
        ".##...S..........#",
        ".##...............",
        ".##......S######..",
        ".##....##.#....#..",
    };
    var origin = new Point(6, 22);
    var shell = new Point(9, 18);
    var player = new Rectangle(393, 1392, 48, 32);
    var crab = new Rectangle(575, 1168, 48, 32);
    Point[] directions = { new(0, -1), new(1, 0), new(0, 1), new(-1, 0) };
    Rectangle? Passable(Point tile)
    {
        if (tile.X < 1 || tile.X > 18 || tile.Y < 17 || tile.Y > 24
            || rows[tile.Y - 17][tile.X - 1] != '.' || tile == shell)
            return null;
        return Body(tile.X, tile.Y);
    }
    Stack<Point>? Approach(Func<Point, Rectangle?> cells, int steps, params object[] threats)
        => (Stack<Point>?)Call("ShellApproach", origin, player, directions, cells, shell, Pack(threats), steps, null);
    var others = new[] { Threat(crab), Threat(Body(13, 20)) };
    var route = Approach(Passable, 12, others)?.ToArray();
    Console.WriteLine($"Floor 83 shell layout: {string.Join(" > ", route?.Select(tile => $"({tile.X},{tile.Y})") ?? Array.Empty<string>())}.");
    Require(route is { Length: 6 } && directions.Contains(shell - route[^1])
        && route.All(tile => Passable(tile) is not null),
        "A nearby guarded crab must have a bounded approach even when the player could walk away.");
    Require(Approach(Passable, 5, others) is null
        && Approach(tile => directions.Contains(shell - tile) ? null : Passable(tile), 12, others) is null,
        "Do not extend the step budget or invent a stand when all neighbors are blocked.");
    var flying = Threat(Body(8, 22), Body(9, 22), 80, flying: true);
    var threatened = others.Append(flying).ToArray();
    Require(!Safe(player, Passable(route![0])!.Value, flying)
        && Approach(tile => route.Contains(tile) ? Passable(tile) : null, 12, threatened) is null,
        "An incoming flyer must veto the otherwise valid next step, even when the target crab is the same.");
}

void CheckFlightBuffer()
{
    // Floor 99, frames 1066–1110. A knocked-back bat and the farmer
    // travelled together seven tiles apart. Inter-frame pixels are synthetic.
    const BindingFlags instance = BindingFlags.Instance | BindingFlags.NonPublic;
    var type = bridge.GetType("AgentControl.MineSurvival", throwOnError: true)!;
    var guard = Activator.CreateInstance(type, nonPublic: true)!;
    type.GetMethod("Enable", instance)!.Invoke(guard, new object?[] { "fixture", "session", 1L, 30, 120, 0L, null });
    type.GetMethod("Interrupt", instance)!.Invoke(guard, new object[] { "mine-node" });
    var player = Body(47, 19);
    string Select(Rectangle bat, long time)
    {
        var previous = bat;
        previous.Offset(0, 8);
        var flight = Threat(bat, previous, flying: true);
        return type.GetMethod("Select", instance)!.Invoke(guard, new object[]
            { 100, Near(player, flight), !Near(player, flight, clearing: true), true, time })!.ToString()!;
    }
    var incoming = Body(46, 26);
    Require(Select(incoming, 16) == "Hold",
        "A distant returning flyer must not start another dodge or release the unfinished action.");
    incoming.Offset(0, -64);
    Require(Select(incoming, 144) == "Fight", "As the flyer closes, return to local combat.");
    var clear = Body(46, 28);
    Require(Select(clear, 200) == "Hold" && Select(Body(46, 26), 600) == "Hold"
        && Select(clear, 700) == "Hold" && Select(clear, 1149) == "Hold" && Select(clear, 1150) == "Watch",
        "A return through the buffer resets the clearance dwell without moving the farmer.");
}

void CheckFloor82Standoff()
{
    // Actual route_passable rows x=0..11, y=4..14. Missing cells remain unknown.
    string[] rows =
    {
        ".###########", ".###........", ".#.........#", "###.....#..#", "##..#.##..#.",
        "###.###.##.#", "##..##....#.", "##..##.#....", "##...#.####.", "#...#.#.#.#.", "####..##.##.",
    };
    var origin = new Point(3, 8);
    var bounds = Body(origin.X, origin.Y);
    var sludge = Threat(Body(6, 9));
    var guardType = bridge.GetType("AgentControl.MineSurvival", throwOnError: true)!;
    const BindingFlags instance = BindingFlags.Instance | BindingFlags.NonPublic;
    var guard = Activator.CreateInstance(guardType, nonPublic: true)!;
    guardType.GetMethod("Enable", instance)!.Invoke(guard, new object?[] { "fixture", "session", 1L, 55, 120, 0L, null });
    guardType.GetMethod("Interrupt", instance)!.Invoke(guard, new object[] { "mine-node" });
    Rectangle? Observed(Point tile) => tile.X >= 0 && tile.X < 12 && tile.Y >= 4 && tile.Y < 15
        && rows[tile.Y - 4][tile.X] == '.' ? Body(tile.X, tile.Y) : null;
    Point[] directions = { new(0, -1), new(1, 0), new(0, 1), new(-1, 0) };
    Stack<Point>? Route(Func<Point, Rectangle?> cells, params object[] threats)
        => (Stack<Point>?)Call("ClearanceRoute", origin, bounds, directions, cells, Pack(threats));
    var shaman = Threat(Body(11, 16));
    var distantSludge = Threat(Body(32, 18));
    var route = Route(Observed, sludge, shaman, distantSludge)?.ToArray();
    var expected = new[] { new Point(3, 9), new Point(3, 10), new Point(3, 11), new Point(3, 12),
        new Point(3, 13), new Point(2, 13), new Point(1, 13) };
    Require(route is not null && route.SequenceEqual(expected) && !Near(Body(1, 13), sludge, clearing: true),
        "Floor 82 requires a short outside-band route through observed passable cells.");
    Require(Route(tile => tile.Y == 11 ? null : Observed(tile), sludge) is null,
        "A missing cell must not become a shortcut.");
    Require(Route(Observed, sludge, Threat(Body(3, 10), flying: true)) is null
        && Route(Observed, sludge, Threat(Body(3, 10))) is null,
        "An independent nearby actor must prevent use of the recorded corridor.");
    Require(Call("SafeClearanceStep", bounds, Body(3, 9), Pack(sludge)) is true
        && Call("SafeClearanceStep", bounds, Body(3, 9), Pack(sludge, Threat(Body(3, 9), flying: true))) is false,
        "An already selected step must reject newly occupied airspace.");
    var final = Body(1, 13);
    Require(!Near(final, sludge, clearing: true) && !Near(Body(2, 13), sludge),
        "The recorded endpoint must provide clearance before resumption and a one-step entry buffer.");
    string Response(long now) => guardType.GetMethod("Select", instance)!
        .Invoke(guard, new object[] { 100, false, true, true, now })!.ToString()!;
    Require(Response(4000) == "Hold" && Response(4449) == "Hold" && Response(4450) == "Watch",
        "Arriving outside the band must still require continuous clearance before resuming mining.");
    Console.WriteLine("Floor 82 replay: bounded seven-step clearance, occupied and missing routes rejected, recovery dwell retained.");
}

void CheckFloor81Engagement()
{
    // Floor 81 observation 11. Boxes and later motion are synthetic, original
    // route_passable cells are used for the first approach.
    var origin = new Point(9, 6);
    var shaman = Threat(Body(14, 6));
    Point[] directions = { new(0, -1), new(1, 0), new(0, 1), new(-1, 0) };
    Rectangle? Corridor(Point tile) => tile.Y == 6 && tile.X is >= 9 and <= 14 ? Body(tile.X, tile.Y) : null;
    Stack<Point>? Approach(Func<Point, Rectangle?> cells, params object[] threats)
        => (Stack<Point>?)Call("EngagementRoute", origin, Body(9, 6), directions, cells, Body(14, 6), Pack(threats), 6, null, false, false);
    string[] recordedRows =
    {
        "#######...#######.", "##.........#.#####", "..#.....#...#..###",
        ".......#.......###", "...............#.#", "#...#.##..#.....##",
        "#...#######....###",
    };
    Rectangle? Recorded(Point tile) => tile.X is >= 2 and < 20 && tile.Y is >= 4 and <= 10
        && recordedRows[tile.Y - 4][tile.X - 2] == '.' ? Body(tile.X, tile.Y) : null;
    var recorded = Approach(Recorded, shaman);
    Require(recorded is { Count: 6 } && recorded.Peek() == new Point(9, 5),
        "The recorded 81st floor collision cells permit a bounded detour to the shaman.");
    var route = Approach(Corridor, shaman);
    Require(route is { Count: 4 } && route.Peek() == new Point(10, 6),
        "A reachable shaman on floor 81 should trigger a bounded approach instead of only moving away.");
    Require(Approach(tile => tile.X == 12 ? null : Corridor(tile), shaman) is null,
        "A shaman behind a known wall must not make the farmer move through it.");
    Require(Approach(Corridor, shaman, Threat(Body(11, 6), flying: true)) is null,
        "An independent flying threat blocks the selected approach.");
    var near = Body(10, 6);
    Rectangle? Open(Point tile) => Body(tile.X, tile.Y);
    var alternate = (Point?)Call("LateralStand", origin, Body(9, 6), directions, (Func<Point, Rectangle?>)Open,
        near, Pack(Threat(near)), new HashSet<Point>(), null);
    Require(alternate == new Point(9, 5), "A missed swing should find a lateral strike stand.");
    Require(Call("LateralStand", origin, Body(9, 6), directions, (Func<Point, Rectangle?>)Open,
        near, Pack(Threat(near), Threat(Body(9, 7), flying: true)), new HashSet<Point> { new(9, 5) }, null) is null,
        "A lateral move cannot revisit a stand, enter a flying threat, or back away.");
    Require(Call("LineOpen", Body(9, 6), Body(10, 7), (Func<Point, Rectangle?>)(_ => null)) is false,
        "A ranged threat across a blocked diagonal has no clear line.");
    Console.WriteLine("Floor 81 local engagement replay: four-step approach, wall and flight rejection, alternate stand.");
}

void CheckFloor82Pursuit()
{
    // Frames 102, 110–131: 77 player HP, 3 shaman HP. Frames 116–119
    // remain at (12,11), then clearance moves north to (12,8) by 121.
    // Tile collision rows are recorded; pixel boxes are synthesized.
    string[] rows = { ".......#", "...#....", "........", "#......#", "......#.",
        ".....##.", ".....##.", ".#..###.", ".....##." };
    var player = new Point(12, 11);
    var anchor = new Point(9, 7);
    var shaman = Body(12, 14);
    Point[] directions = { new(0, -1), new(1, 0), new(0, 1), new(-1, 0) };
    Rectangle? Recorded(Point tile) => tile.X is >= 8 and <= 15 && tile.Y is >= 7 and <= 15
        && rows[tile.Y - 7][tile.X - 8] == '.' ? Body(tile.X, tile.Y) : null;
    Rectangle? Clipped(Point tile)
    {
        var delta = tile - anchor;
        return delta.X * delta.X + delta.Y * delta.Y <= 36 ? Recorded(tile) : null;
    }
    Stack<Point>? Approach(Func<Point, Rectangle?> cells, int budget = 6, HashSet<Point>? visited = null)
        => (Stack<Point>?)Call("EngagementRoute", player, Body(player.X, player.Y), directions, cells,
            shaman, Pack(Threat(shaman)), budget, visited, false, false);
    Point firstPlayer = new(9, 11);
    var firstShaman = Body(10, 13);
    string[] earlyRows = { "......##", "...#....", "........", "#......#", "......#.",
        ".....##.", ".....##.", ".#...##.", ".....##." };
    Rectangle? Early(Point tile) => tile.X is >= 8 and <= 15 && tile.Y is >= 7 and <= 15
        && earlyRows[tile.Y - 7][tile.X - 8] == '.' ? Body(tile.X, tile.Y) : null;
    Require(Call("EngagementRoute", firstPlayer, Body(firstPlayer.X, firstPlayer.Y), directions,
        (Func<Point, Rectangle?>)Early, firstShaman, Pack(Threat(firstShaman)), 6, null, false, false) is Stack<Point> { Count: 1 },
        "Frame 102 also has a nearby strike stand in the recorded collision cells.");
    Require(Approach(Clipped) is null, "The original anchor rejects the final stand in frame 116.");
    var route = Approach(Recorded);
    Require(route is { Count: 2 } && route.Last() == new Point(12, 13),
        "The current frame permits the two remaining steps to a strike stand.");
    Require(Approach(Recorded, budget: 1) is null, "A reachable stand still needs the full step budget.");
    var north = new Point(12, 8);
    Require(Call("EngagementRoute", north, Body(north.X, north.Y), directions,
        (Func<Point, Rectangle?>)Recorded, shaman, Pack(Threat(shaman)), 6, null, false, false) is Stack<Point> { Count: 5 },
        "Moving north to the later hold tile increases the distance to a strike stand from two to five.");
    Require(Approach(tile => tile == new Point(12, 13) ? null : Recorded(tile)) is { Count: 3 } detour
        && detour.Last() == new Point(11, 13), "A new blockage requires the western detour.");
    Require(Approach(tile => tile.Y <= 12 ? Recorded(tile) : null) is null,
        "Missing or blocked strike cells cannot be inferred from the monster tile.");
    Console.WriteLine("Floor 82 frame 116: fixed anchor finds no stand; current frame reaches the stand in two steps.");
}

void CheckReturnToStand()
{
    // Floor 91, samples 524–554. The actor crossed the pursuit trail.
    // Bounds and tiles are from the game. Reconstruct the four footprints
    // from the sampled motion and remaining budget.
    var origin = new Point(4, 6);
    var body = new Rectangle(264, 412, 48, 32);
    var actor = new Rectangle(392, 384, 48, 32);
    Point[] directions = { new(1, 0), new(0, 1), new(-1, 0), new(0, -1) };
    var old = new HashSet<Point> { new(6, 8), new(6, 7), new(6, 6), new(5, 6) };
    Rectangle? Cells(Point tile) => tile.X is >= 2 and <= 6 && tile.Y is >= 6 and <= 8
        && tile != new Point(5, 7) && tile != new Point(4, 8) && tile != new Point(6, 6)
        ? Body(tile.X, tile.Y) : null;
    Stack<Point>? Approach(int budget, Func<Point, Rectangle?> passable, params object[] actors)
        => (Stack<Point>?)Call("EngagementRoute", origin, body, directions, passable, actor,
            Pack(actors), budget, old, true, true);
    var step = new Point(5, 6);
    Require(Approach(8, Cells, Threat(actor)) is { Count: 1 } route && route.Peek() == step,
        "An old footprint must not forbid the sole current strike stand.");
    Require(Approach(0, Cells, Threat(actor)) is null && Approach(8, p => p == step ? null : Cells(p), Threat(actor)) is null
        && Approach(8, Cells, Threat(actor), Threat(Body(5, 6))) is null,
        "A return still requires budget, current terrain and a safe swept body.");
    var shell = new Point(6, 6);
    Require(Call("ShellApproach", origin, body, directions, (Func<Point, Rectangle?>)Cells, shell,
        Pack(Threat(actor)), 8, old) is Stack<Point> { Count: 1 }, "Shell pursuit also uses current reachability.");
    // Two equally short approaches. The first direction leads back over
    // the old trail, so take the equally cheap fresh step south.
    var diagonal = Body(5, 7);
    Require(Call("ShellApproach", origin, body, directions, (Func<Point, Rectangle?>)Cells, new Point(5, 7),
        Pack(Threat(diagonal)), 2, old) is Stack<Point> { Count: 1 } same && same.Peek() == new Point(4, 7),
        "Prefer a fresh first step when costs tie.");

    // Reachability and shortest distance depend on today's geometry and
    // remaining budget, never on the trail left by a previous approach.
    var random = new Random(91);
    for (int sample = 0; sample < 128; sample++)
    {
        var cells = new HashSet<Point>();
        old.Clear();
        for (int x = 1; x <= 7; x++)
        for (int y = 3; y <= 9; y++)
        {
            var tile = new Point(x, y);
            if (tile != shell && random.Next(3) != 0)
                cells.Add(tile);
            if (random.Next(2) == 0)
                old.Add(tile);
        }
        Func<Point, Rectangle?> terrain = p => cells.Contains(p) ? Body(p.X, p.Y) : null;
        int budget = sample % 13;
        var clean = (Stack<Point>?)Call("EngagementRoute", origin, body, directions, terrain,
            actor, Pack(Threat(actor)), budget, null, true, true);
        var retraced = Approach(budget, terrain, Threat(actor));
        Require(clean?.Count == retraced?.Count && (retraced is null || retraced.Distinct().Count() == retraced.Count),
            $"Pursuit trail changed reachability or produced a cycle in layout {sample}.");
    }
}

void CheckFloor82InterruptedApproach()
{
    // Floor 82, observations 64–67. Only the in-between trigger and monster
    // pixel boxes are synthetic. (10,11) is unknown and cannot be traversed.
    string[] cells = {
        "......#..#.", "........#..", "......#.#.#", ".....?##.#.",
        "...#....##.", "........##.", ".##.....##.", "......#.##.",
        "#######.##.", "....#....#.", ".....##..#.",
    };
    var former = new Point(9, 10);
    var trigger = new Point(10, 10);
    var sludge = new Point(10, 16);
    var returnedBody = new Rectangle(612, 644, 48, 32);
    var triggerBody = new Rectangle(616, 644, 48, 32);
    var targetBody = Body(sludge.X, sludge.Y);
    var type = bridge.GetType("AgentControl.MineSurvivalPursuit", throwOnError: true)!;
    const BindingFlags flags = BindingFlags.Instance | BindingFlags.NonPublic;
    var pursuit = Activator.CreateInstance(type, nonPublic: true)!;
    var target = new object();
    var unrelated = new object();
    object? Act(string name, params object?[] input) => type.GetMethod(name, flags)!.Invoke(pursuit, input);
    object? Read(string name) => type.GetProperty(name, flags)!.GetValue(pursuit);
    void Remember() => Act("RememberBoundary", target, "floor82", former, trigger, sludge, triggerBody, targetBody);
    bool Retain(Point player, Point monster, object motion, string visit = "floor82")
        => Act("RetainBoundary", visit, player, monster, motion) is true;

    Point[] directions = { new(0, -1), new(1, 0), new(0, 1), new(-1, 0) };
    Rectangle? Passable(Point tile)
        => tile.X >= 5 && tile.X < 16 && tile.Y >= 8 && tile.Y < 19 && cells[tile.Y - 8][tile.X - 5] == '.'
            ? Body(tile.X, tile.Y) : null;
    Stack<Point>? Route(Point at, Rectangle body, int limit, IReadOnlySet<Point>? visited = null)
        => (Stack<Point>?)Call("EngagementRoute", at, body, directions, (Func<Point, Rectangle?>)Passable,
            targetBody, Pack(Threat(targetBody)), limit, visited, true, false);

    var stationary = Threat(targetBody);
    Require(!Retain(former, sludge, stationary), "An untriggered target outside six tiles remains outside the engagement.");
    Act("RememberBoundary", target, "floor82", former, trigger, sludge + new Point(0, 1), triggerBody, targetBody);
    Act("RememberBoundary", target, "floor82", former - new Point(1, 0), trigger, sludge, triggerBody, targetBody);
    Act("RememberBoundary", target, "floor82", trigger + new Point(0, 1), trigger, sludge, triggerBody, targetBody);
    Require(Read("BoundaryTarget") is null, "No admission from outside the range, across two tiles or from wholly inside the radius.");
    var triggerRoute = Route(trigger, triggerBody, 12);
    Require(triggerRoute is { Count: > 0 } && triggerRoute.Peek() == former,
        "The observed terrain sends the original fight back to (9,10) before turning south.");
    Remember();
    Require(!Retain(trigger, sludge, stationary) && ReferenceEquals(Read("BoundaryTarget"), target),
        "At the trigger tile the same monster already qualifies by the normal radius.");
    Act("Select", target, 205);
    Act("StartStep", trigger, former, triggerRoute!.Count);
    Require(Retain(former, sludge, stationary) && ReferenceEquals(Read("BoundaryTarget"), target),
        "After the partial native route returns across the boundary, retain just the original target.");
    var returnedRoute = Route(former, returnedBody, Math.Min(6, (int)Read("Remaining")!),
        (IReadOnlySet<Point>)Read("Visited")!);
    Require(returnedRoute is { Count: 5 } && !returnedRoute.Contains(trigger) && !returnedRoute.Contains(new Point(10, 11))
        && (int)Read("Remaining")! == 11,
        "Replan from the actual return position, without backtracking, traversing unknown cells, or restoring a spent step.");
    Require(!Retain(returnedRoute!.Peek(), sludge, stationary) && Read("BoundaryTarget") is null,
        "After leaving the witnessed pair of tiles, the ordinary radius takes over.");

    Remember();
    Require(!Retain(former, sludge, stationary, visit: "other-visit") && Read("BoundaryTarget") is null,
        "The saved target cannot follow the player into another visit.");
    Remember();
    Require(!Retain(former, sludge + new Point(0, 1), stationary), "A monster changing its tile cannot be chased via the boundary.");
    Remember();
    var farther = targetBody;
    farther.Offset(0, 8);
    Require(!Retain(former, sludge, Threat(farther, targetBody)), "Even sub-tile movement away invalidates the saved intent.");
    Remember();
    Require(!Retain(former, sludge, Threat(targetBody, flying: true)), "Flight must never gain boundary retention.");
    Remember();
    Act("Select", unrelated, 100);
    Require(Read("BoundaryTarget") is null, "Fighting a different monster cannot carry over the prior intent.");
    Remember();
    Act("Reset");
    Require(Read("BoundaryTarget") is null, "Recovery, takeover and lease cleanup clear the intent.");
    Console.WriteLine("Floor 82 boundary replay: squared ranges 36→37, five safe steps retained with unchanged pursuit budget.");
}

void CheckPursuitBudget()
{
    var type = bridge.GetType("AgentControl.MineSurvivalPursuit", throwOnError: true)!;
    const BindingFlags instance = BindingFlags.Instance | BindingFlags.NonPublic;
    var pursuit = Activator.CreateInstance(type, nonPublic: true)!;
    object? Act(string name, params object?[] input) => type.GetMethod(name, instance)!.Invoke(pursuit, input);
    T Read<T>(string name) => (T)type.GetProperty(name, instance)!.GetValue(pursuit)!;
    (int, int, int, int, int, int) Priority(int urgency, bool retained, bool blocking, bool special)
        => ((int, int, int, int, int, int))type.GetMethod("TargetPriority", BindingFlags.Static | BindingFlags.NonPublic)!
            .Invoke(null, new object[] { urgency, retained, blocking, special, 0 })!;
    Require(Priority(0, false, false, true).CompareTo(Priority(1, true, true, true)) < 0,
        "An immediate flying threat takes precedence over the wounded shaman.");
    Require(Priority(2, true, false, false).CompareTo(Priority(2, false, true, true)) < 0,
        "Among non-immediate reachable targets, retain the wounded target.");
    var shaman = new object();
    var bat = new object();
    Act("Select", shaman, 3);
    Require(Act("ObserveHealth", 3) is false && Act("ObserveHealth", 2) is true
        && Act("ObserveHealth", 3) is false && Act("ObserveHealth", 2) is false,
        "Only a new observed health loss on the tracked target advances the clock.");

    var current = new Point(12, 11);
    var next = new Point(12, 12);
    Act("StartStep", current, next, 2);
    Require(Act("ObserveStep", shaman, current, 1) is false
        && Act("ObserveStep", shaman, next, 1) is true, "The shorter route counts only after movement.");
    Act("FinishStep", true);
    Act("StartStep", next, current, 1);
    Require(Act("ObserveStep", shaman, current, 0) is false, "A revisited cell cannot extend the clock.");
    Act("FinishStep", true);
    Act("StartStep", current, next, 2);
    Require(Act("ObserveStep", bat, next, 0) is false, "A different target cannot prove pursuit progress.");
    Act("FinishStep", true);
    Act("Reset");
    Act("StartClearance", current, 2);
    Act("ObserveClearanceTile", next);
    Require(Read<int>("Remaining") == 10 && Read<IReadOnlySet<Point>>("Visited").SetEquals(new[] { current, next }),
        "Clearance charges the route but fences only visited tiles if an attack interrupts it.");
    Act("Reset");
    Act("Select", shaman, 3);

    Point[] directions = { new(0, -1), new(1, 0), new(0, 1), new(-1, 0) };
    Rectangle? Corridor(Point tile) => tile.Y == 11 && tile.X >= 0 ? Body(tile.X, tile.Y) : null;
    for (int step = 0; step < 12; step++)
    {
        int remaining = Read<int>("Remaining");
        // The target moves one tile away after each step until the final
        // attempt, when the target is only one step from a strike stand.
        var fleeing = Body(current.X + (remaining == 1 ? 2 : 3), current.Y);
        var route = (Stack<Point>?)Call("EngagementRoute", current, Body(current.X, current.Y), directions,
            (Func<Point, Rectangle?>)Corridor, fleeing, Pack(Threat(fleeing)), remaining, Read<IReadOnlySet<Point>>("Visited"), false, false);
        Require(route is { Count: > 0 }, "An affordable route to the fleeing target should be considered from the current cell.");
        next = route!.Peek();
        Act("StartStep", current, next, route.Count);
        Require(Act("ObserveStep", shaman, next, route.Count) is false, "Following a fleeing target without gaining ground is not progress.");
        Act("FinishStep", true);
        current = next;
    }
    Act("Select", bat, 10);
    var beyond = Body(current.X + 2, current.Y);
    Require(Read<int>("Remaining") == 0
        && Call("EngagementRoute", current, Body(current.X, current.Y), directions, (Func<Point, Rectangle?>)Corridor,
            beyond, Pack(Threat(beyond)), Read<int>("Remaining"), Read<IReadOnlySet<Point>>("Visited"), false, false) is null,
        "Changing targets cannot restore the episode's movement budget.");
    Require(Act("ObserveHealth", 10) is false && Read<int>("Remaining") == 0,
        "An unsuccessful swing cannot extend the movement allowance.");
    Require(Act("ObserveHealth", 3) is true && Read<int>("Remaining") == 12
        && Read<IReadOnlySet<Point>>("Visited").Count == 0,
        "A confirmed hit opens a fresh approach to finish a wounded actor, within the same combat deadline.");
    Act("StartStep", current, next, 1);
    Require(Act("ObserveHealth", 3) is false && Read<int>("Remaining") == 11,
        "Repeated samples must not replenish the approach.");
    Console.WriteLine("Pursuit replay: twelve steps between hits, no extension for an empty swing, unrelated target or backtrack.");
}

void CheckCrossingCombatTargets()
{
    var rank = bridge.GetType("AgentControl.MineSurvivalPursuit", throwOnError: true)!
        .GetMethod("TargetPriority", BindingFlags.Static | BindingFlags.NonPublic)!;
    (int, int, int, int, int, int) Priority(int urgency, bool retained, int steps)
        => ((int, int, int, int, int, int))rank.Invoke(null, new object[] { urgency, retained, false, false, steps })!;
    Require(Priority(0, false, 1).CompareTo(Priority(1, true, 0)) < 0,
        "A safe one-step response to imminent contact may interrupt an ordinary hit.");
    Require(Priority(1, false, 0).CompareTo(Priority(1, true, 1)) < 0,
        "A current hit must take priority over approaching a non-imminent target.");
    Require(Priority(2, true, 2).CompareTo(Priority(2, false, 1)) < 0
        && Priority(2, false, 1).CompareTo(Priority(2, true, 3)) < 0,
        "One step of changing geometry preserves focus, while a materially better stand can switch it.");

    // Recorded floor-84 frames 56–63. Swing targets are sampled from
    // last_swing, so the request still in progress at frame 62 is not a miss.
    (int Seq, Point Player, Point? A, Point B, char Target, int Requests, int Confirmed)[] observed = {
        (56, new(8, 7),  new Point(11, 8), new(12, 9),  'A', 9, 9),
        (58, new(10, 8), new Point(12, 7), new(11, 9),  'A', 10, 10),
        (59, new(10, 8), new Point(12, 7), new(12, 10), 'B', 11, 12),
        (60, new(11, 8), null,              new(11, 10), 'A', 12, 13),
        (62, new(11, 8), null,              new(11, 8),  'B', 13, 13),
        (63, new(11, 8), null,              new(11, 10), 'B', 13, 15),
    };
    int observedSwitches = observed.Zip(observed.Skip(1)).Count(pair => pair.First.Target != pair.Second.Target);
    Require(observedSwitches == 3 && observed[^1].Requests - observed[0].Requests == 4
        && observed[^1].Confirmed - observed[0].Confirmed == 6,
        "The historical sampled A/B/A/B selection and original confirmed-hit counters must be preserved.");

    string[][] changing = {
        new[] { ".....#...#.", "..#...###..", "...#...#...", "..#.#...#.#" },
        new[] { ".....#.#.#.", "..#.....#..", "...#..#....", "..#.#...#.#" },
        new[] { ".....#.###.", "..#.....#..", "...#.......", "..#.#..##.#" },
        new[] { ".....#...#.", "..#.....#..", "...#.......", "..#.#.#.#.#" },
        new[] { ".....#...#.", "..#.....#..", "...#.......", "..#.#...#.#" },
        new[] { ".....#...#.", "..#.....#..", "...#.......", "..#.#...#.#" },
    };
    Point[] directions = { new(0, -1), new(1, 0), new(0, 1), new(-1, 0) };
    (int Switches, int Strikes, int SafeApproaches) Reconstruct(bool legacy)
    {
        int switches = 0, strikes = 0, approaches = 0;
        char? focus = null;
        for (int i = 0; i < observed.Length; i++)
        {
            var frame = observed[i];
            string[] rows = new[] { ".....#....#", ".......##.." }.Concat(changing[i])
                .Concat(new[] { "..#.#....#.", ".#....####.", "..##..#.##." }).ToArray();
            Rectangle? Passable(Point tile) => tile.X is >= 5 and <= 15 && tile.Y is >= 5 and <= 13
                && rows[tile.Y - 5][tile.X - 5] == '.' ? Body(tile.X, tile.Y) : null;
            var origin = Body(frame.Player.X, frame.Player.Y);
            var targets = new[] { (Id: 'A', Tile: frame.A), (Id: 'B', Tile: (Point?)frame.B) }
                .Where(row => row.Tile.HasValue).Select(row => (row.Id, Bounds: Body(row.Tile!.Value.X, row.Tile.Value.Y))).ToArray();
            var threats = Pack(targets.Select(row => Threat(row.Bounds)).ToArray());
            var reachable = targets.Select(row =>
            {
                var path = (Stack<Point>?)Call("EngagementRoute", frame.Player, origin, directions,
                    (Func<Point, Rectangle?>)Passable, row.Bounds, threats, 6, null, false, false);
                int urgency = (int)Call("ContactUrgency", origin, Threat(row.Bounds),
                    Call("LineOpen", origin, row.Bounds, (Func<Point, Rectangle?>)Passable) is true, -1)!;
                int gap = (int)Call("GapSquared", origin, row.Bounds)!;
                return (row.Id, Steps: path?.Count, Urgency: urgency, Gap: gap);
            }).Where(row => row.Steps.HasValue).ToArray();
            if (reachable.Length == 0)
                continue;
            var selected = legacy ? reachable.OrderBy(row => row.Steps == 0 ? 0 : 1).ThenBy(row => row.Urgency)
                .ThenBy(row => focus == row.Id ? 0 : 1).ThenBy(row => row.Gap).First()
                : reachable.OrderBy(row => Priority(row.Urgency, focus == row.Id, row.Steps!.Value)).ThenBy(row => row.Gap).First();
            if (focus.HasValue && focus != selected.Id)
                switches++;
            focus = selected.Id;
            if (selected.Steps == 0)
                strikes++;
            else
                approaches++;
        }
        return (switches, strikes, approaches);
    }
    var gridOld = Reconstruct(legacy: true);
    var gridNew = Reconstruct(legacy: false);
    Require(gridNew.Strikes > 0 && gridNew.SafeApproaches > 0,
        "The recorded tile geometry must exercise both current and reachable strike positions.");

    var player = Body(observed[1].Player.X, observed[1].Player.Y);
    var offGridBatStart = Body(13, 10); // Floor 81 frame 21, after the hit down to 1 HP.
    var offGridBatEnd = Body(14, 14);   // Frame 22.
    var bat = Threat(offGridBatEnd, offGridBatStart, tick: 80, flying: true);
    Require(Call("MovingAway", Body(12, 8), bat) is true
        && Call("MovingAway", Body(12, 8), Threat(offGridBatStart, offGridBatEnd, tick: 80, flying: true)) is false,
        "Native movement projection excludes a knocked-back bat, without excluding the same approaching bat.");
    var nearB = player;
    nearB.Offset(0, 69);
    int Urgency(Rectangle box, int jump = -1, bool clearLine = true)
        => (int)Call("ContactUrgency", player, Threat(box), clearLine, jump)!;
    Require(Urgency(nearB, 600) == 1 && Urgency(nearB, 160) == 0 && Urgency(nearB, 160, clearLine: false) == 2,
        "Only the final native windup and an open line confer imminent-contact priority.");

    // Counterfactual pixel-spacing and impact outcomes. Fresh monsters cross
    // at equal priority, B then winds up, and later native i-frames fence B.
    // These impact outcomes are scripted opportunities, not measured replay HP.
    (int GapA, int GapB, int JumpB, bool BImmune, bool ImpactA, bool ImpactB)[] crossing = {
        (32, 37, -1,  false, true, true),
        (39, 33, -1,  false, true, false),
        (32, 37, -1,  false, true, true),
        (38, 34, 160, false, true, true),
        (37, 32, -1,  true,  true, false),
    };
    (int Switches, int Empty, int Progress) Measure(bool legacy)
    {
        char? selected = null;
        int switches = 0, empty = 0, progress = 0;
        var open = (Func<Point, Rectangle?>)(tile => Body(tile.X, tile.Y));
        foreach (var sample in crossing)
        {
            var a = new Rectangle(player.X, player.Top - 32 - sample.GapA, 48, 32);
            var b = new Rectangle(player.X, player.Bottom + sample.GapB, 48, 32);
            var ready = new[] { (Id: 'A', Box: a, Jump: -1, Immune: false, Impact: sample.ImpactA),
                (Id: 'B', Box: b, Jump: sample.JumpB, Immune: sample.BImmune, Impact: sample.ImpactB) }
                .Where(row => !row.Immune && Call("CurrentStrikeFacing", player, row.Box, open, false) is not null);
            var choice = legacy
                ? ready.OrderBy(row => (int)Call("GapSquared", player, row.Box)!).First()
                : ready.OrderBy(row => Priority(Urgency(row.Box, row.Jump), selected == row.Id, 0))
                    .ThenBy(row => (int)Call("GapSquared", player, row.Box)!).First();
            if (selected.HasValue && selected != choice.Id)
                switches++;
            selected = choice.Id;
            if (choice.Impact)
                progress++;
            else
                empty++;
        }
        return (switches, empty, progress);
    }
    var old = Measure(legacy: true);
    var current = Measure(legacy: false);
    Require(old == (4, 1, 4) && current == (2, 0, 5),
        $"Expected less synthetic retargeting and no missed opportunity. Legacy: {old}; new: {current}.");
    Console.WriteLine($"Floor 84 sampled: {observedSwitches} target switches; four requests and six confirmed hits since frame 56.");
    Console.WriteLine($"Recorded terrain with reconstructed bounds, switches/strikes/approaches: legacy {gridOld}, current {gridNew}.");
    Console.WriteLine($"Synthetic crossing switches/empty/progress: legacy {old}, current {current}; windup, immunity and flight covered.");
}

void CheckFloor84Ladder()
{
    // Floor 84 frame 96. Passable cells and tile positions are recorded;
    // pixel boxes are synthesized. The next recorded frame is already in
    // the lobby, so this exercises geometry rather than the missing combat.
    string[] rows = {
        ".###########........", "##############......", "###############.....", "###############.....",
        "###.......#####.....", "#..#.#..#...###.....", "...#.......#..#.....", "..............#.....",
        "..........#..##.....", "#..........##.#.....", "##..##..##...######.", ".##...#...###.######",
        "..##..####....######", "####...##.....######", "####....#######.####",
    };
    var player = new Point(18, 4);
    var ladder = new Point(23, 9);
    Point[] monsters = { new(23, 8), new(24, 6), new(2, 14), new(4, 12) };
    Point[] directions = { new(0, -1), new(1, 0), new(0, 1), new(-1, 0) };
    bool Passable(Point tile) => tile.X is >= 12 and < 32 && tile.Y >= 0 && tile.Y < rows.Length
        && rows[tile.Y][tile.X - 12] == '.';
    int[]? Blockers(Point from, Point target, Point[] live, int budget = 12)
        => (int[]?)Call("LadderBlockers", from, target, directions, (Func<Point, bool>)Passable, live, budget);

    Require(Blockers(player, ladder, Array.Empty<Point>(), 8) is null && Blockers(player, ladder, Array.Empty<Point>(), 9) is { Length: 0 },
        "The recorded terrain proves a nine-step route to a ladder stand.");
    Require(Blockers(player, ladder, monsters) is { } blockers && blockers.SequenceEqual(new[] { 0, 1 }),
        "Two tiles of safety margin obstruct the route; distant slimes must not become targets.");
    Require(Blockers(player, ladder, new[] { new Point(15, 14) }) is { Length: 0 },
        "An unrelated monster or one that moved away must not hold a safe ladder.");
    Require(Blockers(player, new Point(31, 14), monsters) is null,
        "Terrain outside the bounded approach cannot authorize pursuit.");

    var guard = Body(player.X, player.Y);
    Rectangle? Bounds(Point tile) => Passable(tile) ? Body(tile.X, tile.Y) : null;
    var threats = Pack(monsters.Select(tile => Threat(Body(tile.X, tile.Y))).ToArray());
    var metalHead = Body(monsters[0].X, monsters[0].Y);
    Stack<Point>? Approach(int lookahead) => (Stack<Point>?)Call("EngagementRoute", player, guard, directions,
        (Func<Point, Rectangle?>)Bounds, metalHead, threats, lookahead, new HashSet<Point>(), false, false);
    Require(Approach(6) is null, "The ordinary lookahead cannot reach the ladder's front blocker.");
    var route = Approach(12);
    Require(route is { Count: > 6 and <= 12 } && route.All(tile => tile != ladder && !monsters.Contains(tile)),
        "A scoped blocker can be proved reachable using the existing episode budget without entering the ladder or a monster.");
    Console.WriteLine("Floor 84 frame 96: nine-step terrain route, two reachable-area blockers, unrelated slimes excluded.");
}

void CheckFloor82Brute()
{
    // Recorded route_passable cells at frame 74. Pixel boxes are synthesized.
    string[] rows = {
        ".......####..........",
        "..###############....",
        ".#################...",
        ".#################...",
        ".#################...",
        ".###..##......####...",
        ".##..####..#....##...",
        "##....###.....####...",
        "##....#..#...#...#...",
        "####...#...#.....#...",
        "###.#...#.##...###...",
        "#......#.#..#.#......",
        "#..#.#...#...##......",
        "#....#.......##......",
        "####.#..#.#..##......",
        "..###........##......",
        "....######...##......",
        ".........#....#....##",
        "..........#.#.#..####",
        "..........#...#######",
        "..........###.#######",
        "..........#...#######",
        "..........#...#####..",
    };
    var start = new Point(4, 6);
    var brute = Body(8, 6);
    Point[] directions = { new(0, -1), new(1, 0), new(0, 1), new(-1, 0) };
    Rectangle? Bounds(Point tile) => tile.Y >= 0 && tile.Y < rows.Length && tile.X >= 0 && tile.X < rows[tile.Y].Length
        && rows[tile.Y][tile.X] == '.' ? Body(tile.X, tile.Y) : null;
    var threats = Pack(Threat(brute));
    Stack<Point>? Approach(int limit) => (Stack<Point>?)Call("EngagementRoute", start, Body(start.X, start.Y),
        directions, (Func<Point, Rectangle?>)Bounds, brute, threats, limit, null, false, false);
    Require(Approach(6) is null, "The original six-step lookahead sees no strike stand.");
    Require(Approach(12) is null && Approach(483) is null,
        "The recorded farmer collision cells show no bounded or longer bypass in the sampled area.");
    Rectangle? OpenDetour(Point tile) => (tile.X == 4 && tile.Y is >= 6 and <= 9)
        || (tile.Y == 9 && tile.X is >= 4 and <= 9) || (tile.X == 9 && tile.Y is >= 6 and <= 9)
        ? Body(tile.X, tile.Y) : null;
    var around = (Stack<Point>?)Call("EngagementRoute", start, Body(start.X, start.Y), directions,
        (Func<Point, Rectangle?>)OpenDetour, brute, threats, 12, null, false, false);
    Require(around is { Count: > 6 and <= 12 } && around.Peek() == new Point(4, 7),
        "A known southern route can reach a safe strike stand within the original pursuit budget.");
    Console.WriteLine("Floor 82 frame 74 has no observed strike stand; a synthetic opened detour fits the existing pursuit budget.");
}

void CheckFloor82EngagementStone()
{
    // Frame 64 records the farmer collision grid. Pixel boxes and the
    // prospective opened stone cells are synthesized for this route test.
    string[] rows = {
        ".......####..........",
        "..###############....",
        ".#################...",
        ".#################...",
        ".#################...",
        ".###..#.#..#..####...",
        ".#...#.#.#####.#.#...",
        "##...#....##..#.##...",
        "##..###..##...#.##...",
        "####..#..#.......#...",
        "##....#....##..###...",
        "#..#.###.#.#..#......",
        "#.#.#.#...#..##......",
        "#...#....##..##......",
        "####........###......",
        "..###........##......",
        "....######...##......",
        ".........#....#....##",
        "..........#...#..####",
        "..........#...#######",
        "..........#.#.#######",
        "..........#...#######",
        "..........##..#####..",
    };
    var start = new Point(4, 6);
    var brute = Body(4, 12);
    Point[] directions = { new(0, -1), new(1, 0), new(0, 1), new(-1, 0) };
    Rectangle? NativeGrid(Point p) => p.Y >= 0 && p.Y < rows.Length && p.X >= 0 && p.X < rows[p.Y].Length
        && rows[p.Y][p.X] == '.' ? Body(p.X, p.Y) : null;
    var threats = Pack(Threat(brute));
    Require(Call("EngagementRoute", start, Body(4, 6), directions,
        (Func<Point, Rectangle?>)NativeGrid, brute, threats, 12, null, false, false) is null,
        "The recorded terrain has no normal bounded approach to the brute.");

    var engagement = bridge.GetType("AgentControl.MineEngagementRoute", throwOnError: true)!;
    var stone = engagement.GetNestedType("Stone", BindingFlags.NonPublic)!;
    var stones = (System.Collections.IDictionary)Activator.CreateInstance(typeof(Dictionary<,>).MakeGenericType(typeof(Point), stone))!;
    void Add(int x, int y, int hits) => stones.Add(new Point(x, y), Activator.CreateInstance(stone, Body(x, y), hits));
    object? Plan(Array actors, int limit) => engagement.GetMethod("Find", BindingFlags.Static | BindingFlags.NonPublic)!
        .Invoke(null, new object?[] { start, Body(4, 6), directions, (Func<Point, Rectangle?>)NativeGrid, stones, brute, actors, limit, 24, null, null, null });
    Require(Plan(threats, 12) is null, "No breakable stone is assumed without tool and geometry evidence.");
    Add(5, 6, 1);
    Add(3, 9, 2);
    Add(4, 8, 2);
    var route = Plan(threats, 12);
    T Read<T>(string property) => (T)route!.GetType().GetProperty(property,
        BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic)!.GetValue(route)!;
    Require(route is not null && Read<Point>("Target") == new Point(4, 8) && Read<int>("Hits") == 2
        && Read<Point[]>("Path").SequenceEqual(new[] { new Point(4, 7) })
        && Read<Point[]>("EngagementPath")[1] == new Point(4, 8)
        && Read<int>("Cost") == 250 * Read<Point[]>("EngagementPath").Length + 2400,
        "The shortest costed strike path requires the southern stone, one native strike at a time.");
    Require(Plan(threats, 3) is null && Plan(Pack(Threat(brute), Threat(Body(4, 10), flying: true)
        , Threat(Body(3, 8), flying: true)), 12) is null,
        "Out-of-budget routes and routes swept by another threat cannot authorize a stone.");
    // A synthetic sealed corridor uses the same first-stone contract for an armored target.
    Rectangle? Corridor(Point point) => point.X == 4 && point.Y is >= 6 and <= 11 && point.Y != 8
        ? Body(point.X, point.Y) : null;
    object? ShellPlan(Array actors, int hits) => engagement.GetMethod("Find", BindingFlags.Static | BindingFlags.NonPublic)!
        .Invoke(null, new object?[] { start, Body(4, 6), directions, (Func<Point, Rectangle?>)Corridor,
            stones, Rectangle.Empty, actors, 12, hits, new Point(4, 12), null, null });
    route = ShellPlan(threats, 2);
    Require(route is not null && Read<Point>("Target") == new Point(4, 8)
        && Read<Point[]>("EngagementPath")[^1] == new Point(4, 11)
        && ShellPlan(threats, 1) is null && ShellPlan(Pack(Threat(brute), Threat(Body(4, 10), flying: true)), 2) is null,
        "A guarded-shell clearance path needs a safe orthogonal stand, sufficient hit budget, and no intersecting threat.");
    Console.WriteLine("Floor 82 frame 64 replay: stone (4,8), stand (4,7), proved approach to the brute after removal.");
}

void CheckFloor85Sludge()
{
    // Farmer collision cells from frame 90. Pixel boxes are reconstructed.
    string[] rows =
    {
        "............................",
        "............................",
        "......##########............",
        "....#############...........",
        "..###############...........",
        ".################...........",
        ".#######......###.....######",
        ".######.........###.########",
        ".###............############",
        ".#.#.........#.#############",
        ".#..............########...#",
        ".#.......#..###..#####.##...",
        ".#..........##...#.#..#.....",
        "..#........##......#........",
        "...#.#...........##....#..#.",
        "....#.............##....##..",
        ".....#######..####....######",
        "............##...#....#....#",
        "...##########....#....#....#",
        "..#############..#....#....#",
        "..#################.###....#",
        "..##################..######",
        "..###......#######..########",
        "..#...#......#####.#..######",
        "..#....#.#.....###..#.######",
        "...#...............#.##..#..",
        "...#.#..............#.#.#...",
    };
    const int left = 0, top = 0;
    var start = new Point(11, 10);
    var sludge = Body(13, 12);
    Point[] directions = { new(0, -1), new(1, 0), new(0, 1), new(-1, 0) };
    Rectangle? Recorded(Point p) => p.Y >= top && p.Y - top < rows.Length && p.X >= left && p.X - left < rows[0].Length
        && rows[p.Y - top][p.X - left] == '.' ? Body(p.X, p.Y) : null;
    var threats = Pack(Threat(sludge));
    Stack<Point>? Route(int steps) => (Stack<Point>?)Call("EngagementRoute", start, Body(start.X, start.Y),
        directions, (Func<Point, Rectangle?>)Recorded, sludge, threats, steps, null, false, false);
    var shortRoute = Route(6);
    var fullRoute = Route(12);
    Require(shortRoute is null && fullRoute is { Count: 7 }, "The 6- and 12-step budgets must disagree on the recorded floor.");
    Require(fullRoute!.Last() == new Point(14, 12), "The eastern detour ends at a strike stand and never steps onto the slime.");
    var routeType = bridge.GetType("AgentControl.MineEngagementRoute", throwOnError: true)!;
    var stone = routeType.GetNestedType("Stone", BindingFlags.NonPublic)!;
    var stones = (System.Collections.IDictionary)Activator.CreateInstance(typeof(Dictionary<,>).MakeGenericType(typeof(Point), stone))!;
    stones.Add(new Point(13, 11), Activator.CreateInstance(stone, Body(13, 11), 1));
    var cleared = routeType.GetMethod("Find", BindingFlags.Static | BindingFlags.NonPublic)!
        .Invoke(null, new object?[] { start, Body(start.X, start.Y), directions, (Func<Point, Rectangle?>)Recorded, stones, sludge, threats, 12, 24, null, null, null });
    Require(cleared is not null && (Point)cleared.GetType().GetProperty("Target", BindingFlags.Instance | BindingFlags.NonPublic)!
        .GetValue(cleared)! == new Point(13, 11),
        "If the controller does not accept a free route, the weighted search must not abort on its shorter zero-blocker label.");
    Console.WriteLine($"Floor 85 frame 90 free route: {string.Join(", ", fullRoute!)}.");
}

void CheckCloseApproach()
{
    var from = Body(5, 5);
    var target = Body(6, 5);
    var side = Body(5, 6);
    Rectangle? Open(Point tile) => Body(tile.X, tile.Y);
    bool Step(Rectangle to, bool knownGround, params object[] threats) => Call("SafeEngagementStep", from, to, target,
        Pack(threats), (Func<Point, Rectangle?>)Open, knownGround, false) is true;
    var still = Threat(target);
    Require(Step(side, true, still), "A final lateral step can reach a strike pose with greater swept clearance.");
    Require(!Step(side, false, still) && !Step(Body(6, 5), true, still),
        "Close steps need native ground evidence and may never enter the actor's swept body.");
    var previous = target;
    previous.Offset(8, 0);
    var bystander = Body(5, 4);
    bystander.Offset(0, 8);
    Require(!Step(side, true, Threat(target, previous, 40))
        && !Step(side, true, Threat(target, flying: true))
        && !Step(side, true, still, Threat(bystander)),
        "An approaching actor, flyer, or second close threat still fences the step.");
    Require(!Step(Body(4, 5), true, still), "Near-range lateral permission cannot authorize travel beyond the final strike stand.");
    Console.WriteLine("Final close-range step permits only a native ground strike pose without contact or reduced clearance.");
}
