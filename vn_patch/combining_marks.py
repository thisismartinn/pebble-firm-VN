#!/usr/bin/env python3
"""Zero-advance glyphs for the combining tone marks (U+0300 range), so text that arrives as base letter + mark
(Zalo, Google Calendar, ...) draws instead of showing the missing-glyph box.

A glyph is drawn relative to the pen, which already moved past the previous letter, so the mark is shifted left by
the advance of a typical letter and drawn over it.  Marks are cut out of the font's own accented letters.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pbfmerge import decode_glyph, encode_glyph

# combining cp -> (accented letter, plain letter) for lowercase, and the capital equivalents
LOWER = {0x300: (0xE0, 0x61), 0x301: (0xE1, 0x61), 0x302: (0xE2, 0x61), 0x303: (0xE3, 0x61),
         0x306: (0x103, 0x61), 0x309: (0x1EA3, 0x61), 0x323: (0x1EA1, 0x61), 0x31B: (0x1A1, 0x6F)}
UPPER = {0x300: (0xC0, 0x41), 0x301: (0xC1, 0x41), 0x302: (0xC2, 0x41), 0x303: (0xC3, 0x41),
         0x306: (0x102, 0x41), 0x309: (0x1EA2, 0x41), 0x323: (0x1EA0, 0x41), 0x31B: (0x1A0, 0x4F)}


ABOVE = {0x300, 0x301, 0x302, 0x303, 0x306, 0x309}
BELOW = {0x323}


def derive(font, variant="lower", shift=None, dy=0):
    """-> {codepoint: record}; `font` must hold the accented letters (stock font merged with the extension)."""
    table = LOWER if variant == "lower" else UPPER
    adv = decode_glyph(font.glyphs[0x61])[1] if shift is None else shift
    out = {}
    for cp, (acc, plain) in table.items():
        if acc not in font.glyphs or plain not in font.glyphs:
            continue
        a, _ = decode_glyph(font.glyphs[acc])
        p, _ = decode_glyph(font.glyphs[plain])
        mark = a - p
        if cp in ABOVE:
            top = min(y for _, y in p)
            mark = {(x, y) for x, y in mark if y < top}
        elif cp in BELOW:
            bot = max(y for _, y in p)
            mark = {(x, y) for x, y in mark if y > bot}
        if not mark:
            continue
        # stock GOTHIC_18_BOLD ã is hinted 1px left of a; nudge U+0303 +1px right to centre over a/e/o/u
        dx = 1 if (variant == "lower" and cp == 0x303 and font.max_height == 18 and adv == 8) else 0
        # a mark of the dotted/horn kind may touch the letter; keep it as cut out
        out[cp] = encode_glyph({(x - adv + dx, y - dy) for x, y in mark}, 0)
    return out


def rise(font):
    """Rows between the lowercase and the capital tone-mark position (acute), at this size."""
    lo, up = derive(font, "lower"), derive(font, "upper")
    top = lambda r: decode_glyph(r[0x301])[0] and min(y for _, y in decode_glyph(r[0x301])[0])
    return top(lo) - top(up)


CODEPOINTS = sorted(LOWER)


TONES = (0x300, 0x301, 0x303, 0x309, 0x323)      # grave, acute, tilde, hook above, dot below


def apply(font, stock, only=None):
    """Add the zero-advance combining marks (at lowercase height) to `font`.  The accented letters they are cut from
    must be in `font`; missing ones are borrowed from `stock` for the cut and not kept.  -> number of marks added."""
    need = {c for pair in LOWER.values() for c in pair}
    borrowed = [cp for cp in need if cp not in font.glyphs and cp in stock.glyphs]
    for cp in borrowed:
        font.glyphs[cp] = stock.glyphs[cp]
    marks = {cp: r for cp, r in derive(font, "lower").items() if only is None or cp in only}
    for cp in borrowed:
        del font.glyphs[cp]
    font.glyphs.update(marks)
    return len(marks)
