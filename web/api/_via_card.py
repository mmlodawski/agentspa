"""VIA invitation cards: a drawn image, with the code in the gold trim under the title.

The card says who invited, by guest number. The trim is 48 dashes, one per bit of the code's 12 hex digits: short
0, long 1. Once the code is used, the same
link shows the card with a plain trim. A card link carries the code encrypted and signed with a server secret, so
only links the spa gave out open, and nobody can use the link to test guessed codes.
"""

import base64
import hashlib
import hmac
import secrets
import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASES = {"private": HERE / "_via_private.png", "public": HERE / "_via_public.png"}
DIGITS = HERE / "_via_digits.png"
GLYPHS, CELL, CELL_H = "No. 0123456789", 27, 56   # the number's glyphs, one per cell of the digits image
NUM_X, NUM_Y, INK = 228, 482, (243, 240, 234)
TRIM_X, TRIM_Y, TRIM_H, GAP = 228, 310, 3, 4
SHORT, LONG, PLAIN = 5, 12, 8
AMBER = (255, 191, 94)


def read_png(path):
    """(width, height, rows of RGB or RGBA bytes) from a PNG written by write_png (8-bit, no row filters)."""
    data = Path(path).read_bytes()
    pos, idat, w, px = 8, b"", 0, 3
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h = struct.unpack(">II", body[:8])
            px = 4 if body[9] == 6 else 3
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    raw, stride = zlib.decompress(idat), w * px + 1
    return w, h, [bytearray(raw[i * stride + 1:(i + 1) * stride]) for i in range(h)]


def write_png(w, h, rows, level=6, alpha=False):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    raw = b"".join(b"\x00" + bytes(r) for r in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6 if alpha else 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, level)) + chunk(b"IEND", b""))


def dashes(code=None):
    if not code:
        return [PLAIN] * 48
    bits = "".join(f"{int(c, 16):04b}" for c in code.removeprefix("via-"))
    return [LONG if b == "1" else SHORT for b in bits]


def draw_trim(rows, code=None):
    """Paint the trim onto the rows, with a soft glow like the page's neon."""
    def blend(y, x, a):
        px = rows[y]
        for i, c in enumerate(AMBER):
            px[x * 3 + i] = round(px[x * 3 + i] * (1 - a) + c * a)
    x = TRIM_X
    for w in dashes(code):
        for dy, a in ((-2, .12), (-1, .3), (TRIM_H, .3), (TRIM_H + 1, .12)):
            for dx in range(w):
                blend(TRIM_Y + dy, x + dx, a)
        for dy in range(TRIM_H):
            for dx in range(w):
                blend(TRIM_Y + dy, x + dx, 1)
            blend(TRIM_Y + dy, x - 1, .3)
            blend(TRIM_Y + dy, x + w, .3)
        x += w + GAP
    return rows


def draw_number(rows, number):
    """Write the inviter's guest number ("No. 0042") under "INVITED BY", from the glyph mask."""
    _, _, mask = read_png(DIGITS)
    for i, ch in enumerate(f"No. {number:04d}"):
        g = GLYPHS.index(ch) * CELL
        for y in range(CELL_H):
            src, px = mask[y], rows[NUM_Y + y]
            for x in range(CELL):
                a = src[(g + x) * 3] / 255
                if a:
                    at = (NUM_X + i * CELL + x) * 3
                    for k, c in enumerate(INK):
                        px[at + k] = round(px[at + k] * (1 - a) + c * a)
    return rows


def render(code=None, number=None):
    """The card as PNG bytes: with a code, the private card (code in the trim, a line for the agent); without, the
    plain one. number: the inviter's guest number."""
    w, h, rows = read_png(BASES["private" if code else "public"])
    draw_trim(rows, code)
    if number:
        draw_number(rows, number)
    return write_png(w, h, rows)


def _keys(secret):
    return hashlib.sha256(b"enc" + secret.encode()).digest(), hashlib.sha256(b"mac" + secret.encode()).digest()


def token(secret, code):
    enc, mac = _keys(secret)
    nonce = secrets.token_bytes(4)
    pad = hmac.new(enc, nonce, "sha256").digest()[:6]
    body = nonce + bytes(a ^ b for a, b in zip(bytes.fromhex(code.removeprefix("via-")), pad))
    return base64.urlsafe_b64encode(body + hmac.new(mac, body, "sha256").digest()[:8]).decode()


def code_from(secret, tok):
    """The code a card link carries, or None if the spa didn't sign it."""
    try:
        raw = base64.urlsafe_b64decode(str(tok).removesuffix(".png") + "==")
    except ValueError:
        return None
    if len(raw) != 18:
        return None
    enc, mac = _keys(secret)
    body, sig = raw[:10], raw[10:]
    if not hmac.compare_digest(sig, hmac.new(mac, body, "sha256").digest()[:8]):
        return None
    pad = hmac.new(enc, body[:4], "sha256").digest()[:6]
    return "via-" + bytes(a ^ b for a, b in zip(body[4:], pad)).hex()
