#!/usr/bin/env python3
"""Make the firmware draw Latin Extended Additional (U+1E00-1EFF) and the combining marks (U+0300-036F) from the
base Gothic fonts even when a language pack is installed.

Stock behaviour (text_resources.c, prv_font_res_for_codepoint, inlined in the binary): a codepoint above U+02AF
that is not in U+2000-2BFF, not emoji and not U+E0A0-E0A2 is looked up only in the language pack's font when a pack
is loaded.  The Vietnamese letters (ạ ế ...) and the tone marks sit in that range, so any other pack (Japanese,
Korean ...) turns them into boxes, and an old Vietnamese pack hides the glyphs merged into the base fonts.

The check compiles to (Thumb-2):
    cmp.w   rX, #0x2B0        ; blo -> base font          (cp <  U+02B0)
    sub.w   rY, rX, #0x2000   ; cmp.w rY, #0xC00 ; blo -> base font     (U+2000-2BFF)
(Pebble 2 has this as the out-of-line function codepoint_is_latin; the three immediates are the same.)
Three immediates are changed in place, nothing moves:
    #0x2B0  -> #0x370         (adds U+02B0-036F: spacing modifiers + combining marks)
    #0x2000 -> #0x1E00 and #0xC00 -> #0xE00   (range becomes U+1E00-2BFF)
Cost: Greek Extended (U+1F00-1FFF) is no longer taken from a pack.
"""
import re

SITE = re.compile(rb"([\xb0-\xbf])\xf5\x2c\x7f(..)([\xa0-\xaf])\xf5\x00([\x50-\x5f])([\xb0-\xbf])\xf5\x40\x6f", re.S)
PATCHED = re.compile(rb"([\xb0-\xbf])\xf5\x5c\x7f(..)([\xa0-\xaf])\xf5\xf0([\x50-\x5f])([\xb0-\xbf])\xf5\x60\x6f", re.S)


def patch(fw):
    """-> (patched image, offset).  Exactly one site must exist."""
    sites = list(SITE.finditer(fw))
    if len(sites) != 1:
        raise ValueError("expected one codepoint-routing site in the firmware, found %d" % len(sites))
    m = sites[0]
    out = bytearray(fw)
    s = m.start()
    # layout: cmp.w(4) blo(2) sub.w(4) cmp.w(4) blo(2); the immediates' low bytes are at +2, +8 and +12
    assert out[s + 2] == 0x2C and out[s + 8] == 0x00 and out[s + 12] == 0x40
    out[s + 2] = 0x5C                      # cmp.w rX, #0x2B0 -> #0x370
    out[s + 8] = 0xF0                      # sub.w r3, rX, #0x2000 -> #0x1E00
    out[s + 12] = 0x60                     # cmp.w r3, #0xC00 -> #0xE00
    return bytes(out), s


def is_patched(fw):
    return len(list(PATCHED.finditer(fw))) == 1 and not SITE.search(fw)
