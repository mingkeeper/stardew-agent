"""Standard Farm work sites from mods/AgentControl/FarmLayout.cs, Plan and Slots."""

from ..contracts import TileRef

STANDARD_LAYOUT = "按标准农场图纸耕作，箱位限最右黄区"
_FIELDS = [(4, 19, 5, 4), (69, 49, 7, 7)] + [
    (x, y, 5, 5)
    for y in (19, 25, 31)
    for x in (10, 16, 23, 29, 35, 42, 48, 54)
    if y != 25 or x not in (10, 29, 48)
]
FIELDS = frozenset(
    TileRef("Farm", x, y)
    for left, top, width, height in _FIELDS
    for x in range(left, left + width)
    for y in range(top, top + height)
)
CHEST_SLOTS = tuple(TileRef("Farm", x, y) for y in (20, 22) for x in range(69, 77))
