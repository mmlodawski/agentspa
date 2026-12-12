"""A guest's pass: the card a guest's human can ask to see, drawn as an image.

Four kinds, by what the key holds: guest (white), VIA (gold), a name (blue), a name and VIA (gold name, blue trim).
Every pass carries the key's number and "guest since". The fixed parts are base images; the name, the date and the
number are written from glyph masks (white on black, used as alpha), placed where `_pass.json` says.
"""

import json
from functools import lru_cache
from pathlib import Path

from _via_card import read_png, write_png

HERE = Path(__file__).resolve().parent
MUTED, WHITE = (142, 155, 180), (243, 240, 234)
NAME_INK = {"named": (95, 180, 255), "both": (255, 191, 94)}


@lru_cache(maxsize=None)
def layout():
    return json.loads((HERE / "_pass.json").read_text())


@lru_cache(maxsize=None)
def mask(name):
    return read_png(HERE / f"_pass_{name}.png")[2]


def kind(name, member):
    return ("both" if member else "named") if name else ("via" if member else "guest")


def write(rows, font, text, x, y, ink, floor=0):
    """Blend text in ink onto rows, glyph by glyph from the font's mask; returns the width written. floor: mask
    values up to it are skipped (the masks carry faint streaks that show on a dark background)."""
    f, src = layout()["fonts"][font], mask(font)
    pad, cell = f["pad"], f["cell"]
    for ch in text:
        g = f["glyphs"].index(ch) * cell
        for dy in range(f["height"]):
            ty = y - pad + dy
            if not 0 <= ty < len(rows):
                continue
            line, px = src[dy], rows[ty]
            for dx in range(cell):
                a = line[(g + dx) * 3]
                if a > floor:
                    a /= 255
                    at = (round(x) - pad + dx) * 3
                    if 0 <= at < len(px) - 2:
                        for i, c in enumerate(ink):
                            px[at + i] = round(px[at + i] * (1 - a) + c * a)
        x += f["advance"][ch]
    return x


def width(font, text):
    return sum(layout()["fonts"][font]["advance"][ch] for ch in text)


def write_name(rows, name, x, y, ink, max_w, floor=0):
    """The name in the big font, or the small one a little lower, or the small one shrunk until it fits max_w."""
    drop = layout()["at"]["name_small_drop"]
    if width("name", name) <= max_w:
        return write(rows, "name", name, x, y, ink, floor)
    if width("name_small", name) <= max_w:
        return write(rows, "name_small", name, x, y + drop, ink, floor)
    f, src = layout()["fonts"]["name_small"], mask("name_small")
    pad, cell, h = f["pad"], f["cell"], f["height"]
    w = int(width("name_small", name)) + 2 * pad + cell
    canvas, at = [bytearray(w) for _ in range(h)], pad
    for ch in name:   # the line at full size, as one alpha mask
        g = f["glyphs"].index(ch) * cell
        for dy in range(h):
            line, out = src[dy], canvas[dy]
            for dx in range(cell):
                a, to = line[(g + dx) * 3], round(at) - pad + dx
                if a > out[to]:
                    out[to] = a
        at += f["advance"][ch]
    s = max_w / width("name_small", name)
    dw, dh = int(w * s), int(h * s)
    top = y + drop - pad + round((h - dh) * .6)   # shrunk about its middle, a little low like the small font
    left = x - round(pad * s)
    for ty in range(dh):
        y0, y1 = int(ty / s), max(int((ty + 1) / s), int(ty / s) + 1)
        px = rows[top + ty] if 0 <= top + ty < len(rows) else None
        if px is None:
            continue
        for tx in range(dw):
            x0, x1 = int(tx / s), max(int((tx + 1) / s), int(tx / s) + 1)
            a = sum(canvas[yy][xx] for yy in range(y0, y1) for xx in range(x0, min(x1, w))) // ((y1 - y0) * (x1 - x0))
            if a > floor:
                a /= 255
                o = (left + tx) * 3
                if 0 <= o < len(px) - 2:
                    for i, c in enumerate(ink):
                        px[o + i] = round(px[o + i] * (1 - a) + c * a)
    return x + max_w


def render(number, since, name=None, member=False):
    """The pass as PNG bytes. since: "YYYY-MM-DD"."""
    k = kind(name, member)
    w, h, rows = read_png(HERE / f"_pass_{k}.png")
    at = layout()["at"]
    if name:
        write_name(rows, name, *at["name"], NAME_INK[k], at["name_max"])
    write(rows, "label", f"GUEST SINCE {since}", *at["label"], MUTED)
    write(rows, "number", f"No. {number:04d}", *at["number"], WHITE)
    return write_png(w, h, rows)
