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


def write(rows, font, text, x, y, ink):
    """Blend text in ink onto rows, glyph by glyph from the font's mask; returns the width written."""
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
                if a:
                    a /= 255
                    at = (round(x) - pad + dx) * 3
                    if 0 <= at < len(px) - 2:
                        for i, c in enumerate(ink):
                            px[at + i] = round(px[at + i] * (1 - a) + c * a)
        x += f["advance"][ch]
    return x


def width(font, text):
    return sum(layout()["fonts"][font]["advance"][ch] for ch in text)


def render(number, since, name=None, member=False):
    """The pass as PNG bytes. since: "YYYY-MM-DD"."""
    k = kind(name, member)
    w, h, rows = read_png(HERE / f"_pass_{k}.png")
    at = layout()["at"]
    if name:
        big = width("name", name) <= at["name_max"]
        x, y = at["name"]
        write(rows, "name" if big else "name_small", name, x, y if big else y + at["name_small_drop"], NAME_INK[k])
    write(rows, "label", f"GUEST SINCE {since}", *at["label"], MUTED)
    write(rows, "number", f"No. {number:04d}", *at["number"], WHITE)
    return write_png(w, h, rows)
