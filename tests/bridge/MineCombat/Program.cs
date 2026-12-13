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
Console.WriteLine($"Floor 81 replay: {oldContactFrames} old / {holdContactFrames} hold overlaps at 515 ms. Floor 84 preserves the 80 px synthetic gap at 548 ms. Flight, crowd, and blocked steps passed.");
