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
Console.WriteLine($"Floor 81 replay: {oldContactFrames} old / {holdContactFrames} hold overlaps at 515 ms. Floor 84 preserves the 80 px synthetic gap at 548 ms. Flight, crowd, and blocked steps passed.");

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
    guardType.GetMethod("Enable", instance)!.Invoke(guard, new object[] { "fixture", "session", 1L, 55, 120, 0L });
    guardType.GetMethod("Interrupt", instance)!.Invoke(guard, new object[] { "mine-node" });
    guardType.GetMethod("Set", instance)!.Invoke(guard, new object[] { "defending", "holding_range" });
    var due = guardType.GetMethod("ClearanceDue", instance);
    long[] samples =
    {
        0, 33, 514, 998, 1480, 1964, 2448, 2934, 3414, 3898, 4379, 4859, 5342, 5827, 6308, 6793,
        7277, 7758, 8242, 8727, 9210, 9692, 10184, 10666, 11143, 11637, 12110, 12592, 13078, 13558,
        14042, 14527, 15009, 15492, 15978, 16459, 16943, 17428,
    };
    var requestAt = samples.Where(now => due?.Invoke(guard, new object[] { now }) is true).Select(now => (long?)now).FirstOrDefault();
    Require(requestAt == 998, "Floor 82 remained in holding_range through the recorded stationary frames.");
    guardType.GetMethod("Set", instance)!.Invoke(guard, new object[] { "blocked", "clearance_unreachable" });
    Require(due!.Invoke(guard, new object[] { 1100L }) is false && due.Invoke(guard, new object[] { 1480L }) is true,
        "An unchanged blocked route must not be searched on every update.");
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
