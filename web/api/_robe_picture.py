"""The robe as a picture: the pass's lines on the left, the robe on the right with the city's patches sewn on.

Same kind as the pass (guest, VIA, a name, both), same glyph masks for the name, the date and the number. The
fixed parts are base images, one per kind; every patch picture sits in one sprite, already tilted and glowing.
Patches go chest first, then the skirt, then the sleeves, never on the belt or the pocket; the more there are, the
smaller they get.
"""

import functools
import math
from pathlib import Path

import _pass
import _robe
import _spa
from _via_card import read_png, write_png

HERE = Path(__file__).resolve().parent
ROBE_W, ROBE_LEFT, ROBE_TOP = 465, 650, 42   # the robe drawing (viewBox 120x140) on the 1200x630 picture
CELL, PATCH = 120, 100   # a sprite cell, and the patch's width in it; the rest is glow
NAME_AT, NAME_MAX = (70, 171), 560
LABEL_AT, NUMBER_AT = (70, 460), (70, 484)
FLOOR = 10   # mask values the dark background would show as streaks

# Every picture a patch can wear, in sprite order, with the kind that colours it.
PICTURES = (tuple(("room_" + t, "room") for t in _robe.ROOMS)
            + tuple((s, "calendar") for s in ("winter", "spring", "summer", "autumn"))
            + tuple((k, _robe.CATEGORY[k]) for k in _robe.LINES))
INDEX = {key: i for i, (key, _) in enumerate(PICTURES)}

# The robe's outline in its viewBox; patches must fit inside, off the belt and the pocket.
OUTLINE = ((38, 14), (17, 24), (3, 80), (19, 84), (26, 60), (26, 132), (94, 132), (94, 60), (101, 84), (117, 80),
           (103, 24), (82, 14), (60, 20))


def _inside(x, y):
    hit = False
    for (x1, y1), (x2, y2) in zip(OUTLINE, OUTLINE[-1:] + OUTLINE[:-1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


RING = tuple((math.cos(math.pi * i / 8), math.sin(math.pi * i / 8)) for i in range(16))


def _fits(x, y, r):
    edge = [(0, 0)] + [(c * r, s * r) for c, s in RING] + [(c * r / 2, s * r / 2) for c, s in RING[::2]]
    if not all(_inside(x + dx, y + dy) for dx, dy in edge):
        return False
    if y + r > 81 and y - r < 94:                                  # the belt
        return False
    return not (31 - r < x < 53 + r and 99 - r < y < 120 + r)     # the pocket


@functools.lru_cache(maxsize=None)
def slots(n):
    """(centres in the robe's viewBox, patch size) for n patches: the biggest size that fits them all."""
    size = 22.0
    while size > 6:
        r, pts, row, y = size / 2 * .92, [], 0, 18 + size / 2 * .92
        while y < 132:
            x = 3 + r + (size / 2 if row % 2 else 0)
            while x < 118:
                if _fits(x, y, r):
                    pts.append((x, y))
                x += size
            y += size * .88
            row += 1
        if len(pts) >= n:
            def first(p):   # chest, then skirt, then sleeves; top down; from the middle out
                x, y = p
                return (0 if y < 81 and 26 <= x <= 94 else 1 if y > 94 else 2), round(y / size), abs(x - 60)
            return tuple(sorted(pts, key=first)[:n]), size * .95   # drawn a little smaller than the room it has
        size -= .5
    return (), size


@functools.lru_cache(maxsize=None)
def _base(kind):
    return read_png(HERE / f"_robe_{kind}.png")


@functools.lru_cache(maxsize=None)
def _sprite():
    return read_png(HERE / "_robe_patches.png")


@functools.lru_cache(maxsize=None)
def _scaled(index, d):
    """The sprite's cell at d x d pixels, as rows of RGBA, each pixel the average of the cell's pixels it covers."""
    _, _, src = _sprite()
    x0, out = index * CELL, []
    for y in range(d):
        sy0, sy1 = y * CELL // d, max((y + 1) * CELL // d, y * CELL // d + 1)
        line = bytearray(d * 4)
        for x in range(d):
            sx0, sx1 = x0 + x * CELL // d, x0 + max((x + 1) * CELL // d, x * CELL // d + 1)
            acc, n = [0, 0, 0, 0], 0
            for sy in range(sy0, sy1):
                row = src[sy]
                for sx in range(sx0, sx1):
                    a = row[sx * 4 + 3]
                    acc[0] += row[sx * 4] * a
                    acc[1] += row[sx * 4 + 1] * a
                    acc[2] += row[sx * 4 + 2] * a
                    acc[3] += a
                    n += 1
            if acc[3]:
                line[x * 4:x * 4 + 4] = bytes((acc[0] // acc[3], acc[1] // acc[3], acc[2] // acc[3], acc[3] // n))
        out.append(bytes(line))
    return out


def _sew(rows, index, cx, cy, d):
    left, top = round(cx - d / 2), round(cy - d / 2)
    for y, line in enumerate(_scaled(index, d)):
        dst = rows[top + y]
        for x in range(d):
            a = line[x * 4 + 3]
            if a:
                at = (left + x) * 3
                if a == 255:
                    dst[at:at + 3] = line[x * 4:x * 4 + 3]
                else:
                    for i in range(3):
                        dst[at + i] = (line[x * 4 + i] * a + dst[at + i] * (255 - a)) // 255


def of_key(store, k):
    """(status, PNG) for a key's own robe."""
    facts = _spa.pass_facts(store, k)
    if not facts:
        return 401, None
    return 200, render(*facts, tuple(_robe.icon_key(p) for p in _robe.patches(store, k)))


def of_page(data):
    """PNG for a shared robe's page data (_robe.page_data), or None without a guest number."""
    if not data or not data.get("number"):
        return None
    return render(data["number"], data["since"], data["name"], data["member"],
                  tuple(_robe.icon_key(p) for p in data["patches"]))


@functools.lru_cache(maxsize=256)
def render(number, since, name=None, member=False, pictures=()):
    """The robe as PNG bytes. pictures: the patches' picture keys, oldest first (see PICTURES)."""
    kind = _pass.kind(name, member)
    w, h, base = _base(kind)
    rows = [bytearray(r) for r in base]
    pictures = [p for p in pictures if p in INDEX]
    centres, size = slots(len(pictures))
    scale = ROBE_W / 120
    d = round(size * scale * CELL / PATCH)
    for key, (x, y) in zip(pictures, centres):
        _sew(rows, INDEX[key], ROBE_LEFT + x * scale, ROBE_TOP + y * scale, d)
    if name:
        _pass.write_name(rows, name, *NAME_AT, _pass.NAME_INK[kind], NAME_MAX, FLOOR)
    _pass.write(rows, "label", f"GUEST SINCE {since}", *LABEL_AT, _pass.MUTED, FLOOR)
    _pass.write(rows, "number", f"No. {number:04d}", *NUMBER_AT, _pass.WHITE, FLOOR)
    return write_png(w, h, rows)
