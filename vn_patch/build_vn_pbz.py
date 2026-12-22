#!/usr/bin/env python3
"""Build Vietnamese-capable Rebble 4.4.x firmware bundles.

Takes a Rebble 4.4.x-rbl .pbz plus a Vietnamese language pack (.pbl) whose extended
Gothic fonts hold the missing glyphs, merges those glyphs straight into the base
Gothic 14/18/24/28 (regular + bold) system font resources, and writes a new .pbz.

The firmware binary is untouched apart from the version tag, the resource-pack CRC
and the in-image timestamp (same fix-ups legacy-firmware-patcher/patchpbz.py makes).

Needs a checkout of https://github.com/pebble-dev/legacy-firmware-patcher
(for stm32_crc / mkpack / verifpack), given with --patcher-dir.
"""
import argparse, binascii, contextlib, io, json, os, struct, sys, time, zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pbfmerge import Pbf, decode_glyph, encode_glyph  # noqa: E402
import hook_style  # noqa: E402
import hook_shape  # noqa: E402
import combining_marks  # noqa: E402
import fw_patch  # noqa: E402

FIRMWARE, RESPACK = "tintin_fw.bin", "system_resources.pbpack"
LANG_BASE = 0x100C                    # language packs: 256-entry table, not the system pack's 512
# Codepoints that exist in the stock Gothic fonts but are wrong there (e.g. Đ drawn as D + macron)
# or that the pack redraws to match its stacked marks: take the pack's version.
# Not U+0128 (Ĩ): the pack's capital Ĩ has its tilde clipped to one row in five of the eight sizes,
# the stock glyph is complete.
PREFER_PACK = {0x110, 0x111, 0x129, 0x168, 0x169}
SIZES = (14, 18, 24, 28)
BANK_SIZE = 0x80000                   # SYSTEM_RESOURCES_BANK_0/1 on snowy, spalding and silk (512 KiB)


def read_lang_pack(path, crc32):
    d = open(path, "rb").read()
    n, crc = struct.unpack("<II", d[:8])
    if crc32(d[LANG_BASE:]) != crc:
        sys.exit("language pack CRC mismatch")
    res = []
    for i in range(n):
        idx, off, size, c = struct.unpack("<iiiI", d[12 + 16 * i: 28 + 16 * i])
        data = d[LANG_BASE + off: LANG_BASE + off + size]
        if crc32(data) != c:
            sys.exit("language pack resource %d CRC mismatch" % idx)
        res.append(data)
    return res


def load_font(data):
    try:
        return Pbf(data)
    except ValueError:
        return None


glyph_pixels = decode_glyph


def repair_dot_below_y(font):
    """The pack's regular-weight U+1EF5 (y + dot below) is truncated in some sizes: the top of the
    letter is blank and its tail is lost.  Rebuild it from the stock `y` plus the pack's dot."""
    y, adv = decode_glyph(font.glyphs[ord("y")])
    cur, cadv = decode_glyph(font.glyphs[0x1EF5])
    if y <= cur:
        return False
    dot = {p for p in cur if p[1] > max(py for _, py in y)}
    if not dot or cadv != adv:
        sys.exit("cannot repair U+1EF5: unexpected glyph shape")
    font.glyphs[0x1EF5] = encode_glyph(y | dot, adv)
    return True


# base letter -> precomposed "letter + dot below" in the extension; the extension glyph must
# be the base glyph with extra pixels only underneath it
DOT_BELOW = {"a": 0x1EA1, "A": 0x1EA0, "e": 0x1EB9, "E": 0x1EB8, "o": 0x1ECD,
             "O": 0x1ECC, "u": 0x1EE5, "U": 0x1EE4}   # y/Y are left out: the pack redraws the tail


def separate_dot_below_y(font):
    """Keep a one-row gap between the tail of the y and the dot of U+1EF5 (ỵ).  At 18, 24, 28 and 28 bold the
    pack's dot touches the tail, which makes the tail look longer; the other sizes already have the gap."""
    y, _ = decode_glyph(font.glyphs[ord("y")])
    cur, adv = decode_glyph(font.glyphs[0x1EF5])
    bottom = max(r for _, r in y)
    dot = {p for p in cur if p[1] > bottom}
    if dot and min(r for _, r in dot) == bottom + 1:
        font.glyphs[0x1EF5] = encode_glyph((cur - dot) | {(x, r + 1) for x, r in dot}, adv)
        return True
    return False


def repair_hook_i(font):
    """The pack's U+1EC9 / U+1EC8 (i / I with hook above) have the wrong stem in most sizes: 2 px where
    the regular fonts use 1 px (and 2 px where bold 28 uses 3), and the stem sits one pixel right of
    the other i-family letters.  Rebuild them from the font's own stem and the pack's hook, centred."""
    fixed = []
    for cp, stem in ((0x1EC9, 0x131), (0x1EC8, ord("I"))):
        sp, adv = decode_glyph(font.glyphs[stem])
        gp, gadv = decode_glyph(font.glyphs[cp])
        top, bottom = min(y for _, y in sp), max(y for _, y in sp)
        hook = {p for p in gp if p[1] < top}
        body = {p for p in gp if p[1] >= top}
        if not hook or not body:
            continue
        centre = lambda px: (min(x for x, _ in px) + max(x for x, _ in px)) // 2
        moved = {(x + centre(sp) - centre(body), y) for x, y in hook}
        new = sp | moved
        if new != gp:
            font.glyphs[cp] = encode_glyph(new, max(adv, gadv))
            fixed.append(cp)
    return fixed


def matches(base, ext):
    for ch, cp in DOT_BELOW.items():
        if ord(ch) not in base.glyphs or cp not in ext.glyphs:
            return False
        bpx, badv = glyph_pixels(base.glyphs[ord(ch)])
        epx, eadv = glyph_pixels(ext.glyphs[cp])
        extra = epx - bpx
        if badv != eadv or not bpx <= epx or not extra or min(y for _, y in extra) <= max(y for _, y in bpx):
            return False
    return True


def find_pairs(sys_res, lang_res):
    """Match every extended Gothic font in the pack to its base font in the system pack."""
    bases = [(j, load_font(r)) for j, r in enumerate(sys_res)]
    bases = [(j, f) for j, f in bases if f and len(f.glyphs) > 300 and 0x1E00 not in f.glyphs]
    pairs, seen = [], set()
    for i, r in enumerate(lang_res):
        ext = load_font(r)
        if not ext or ext.max_height not in SIZES or 0x1EA1 not in ext.glyphs:
            continue
        if r in seen:                 # older packs repeat the 28px fonts in the Bitham slots
            continue
        seen.add(r)
        pairs.append((i, ext, [j for j, base in bases if base.max_height == ext.max_height and matches(base, ext)]))
    return pairs


def read_emoji_list(path):
    """-> ({'emoji': [cp, ...], 'symbol': [cp, ...]}, names)"""
    groups, names, cur = {"emoji": [], "symbol": []}, {}, None
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            cur = line.strip("[]")
            continue
        cp, _, name = line.partition(" ")
        groups[cur].append(int(cp, 16)); names[int(cp, 16)] = name
    return groups, names


def load_donors(groups, names, src_dir):
    donors = {}
    for size in SIZES:
        donors[size] = Pbf(open(os.path.join(src_dir, "EMOJI_%d.pbf" % size), "rb").read())
        for cp in groups["emoji"] + groups["symbol"]:
            if cp not in donors[size].glyphs:
                sys.exit("U+%X (%s) is not in the %dpx donor font" % (cp, names[cp], size))
    return donors


def emoji_resources(sys_res):
    res = {}
    for j, r in enumerate(sys_res):
        f = load_font(r)
        if f and f.cp_bytes == 4 and 0x1F600 in f.glyphs and f.max_height in SIZES:
            if f.max_height in res:
                sys.exit("more than one %dpx emoji font in the resource pack" % f.max_height)
            res[f.max_height] = j
    if sorted(res) != list(SIZES):
        sys.exit("could not find the four system emoji fonts")
    return res


def apply_emoji(sys_res, plan, donors, emoji_cps, symbol_cps):
    """Merge extra emoji into the system EMOJI_nn fonts (the firmware routes U+E000-E537 and
    U+1F300-1F6FF there) and symbols (U+2000-2BFF, drawn from the base text font) into the
    Gothic fonts of the same size, regular and bold.  Modifies sys_res in place."""
    if emoji_cps:
        for size, j in sorted(emoji_resources(sys_res).items()):
            f = Pbf(sys_res[j])
            f.merge(donors[size], only=set(emoji_cps))
            sys_res[j] = f.serialize()
    if symbol_cps:
        for j, ext in sorted(plan.items()):
            f = Pbf(sys_res[j])
            f.merge(donors[ext.max_height], only=set(symbol_cps))
            sys_res[j] = f.serialize()


def large_fonts(sys_res):
    """The stock Gothic 09 / 36 / 36 bold text fonts -> {'09': j, '36': j, '36b': j}."""
    found = {}
    for j, r in enumerate(sys_res):
        f = load_font(r)
        if not f or f.max_height not in (9, 36) or len(f.glyphs) < 200 or ord("a") not in f.glyphs \
                or ord("\u0131") not in f.glyphs:
            continue
        if f.max_height == 9:
            kind = "09"
        else:
            px, _ = decode_glyph(f.glyphs[0x131])               # stem width of the dotless i
            kind = "36b" if max(x for x, _ in px) - min(x for x, _ in px) >= 3 else "36"
        if kind in found:
            sys.exit("more than one candidate for the %s font" % kind)
        found[kind] = j
    if sorted(found) != ["09", "36", "36b"]:
        sys.exit("could not find the Gothic 09 / 36 / 36 bold fonts (found %s)" % sorted(found))
    return found


def apply_large(sys_res, kind, j, combining=(36, None)):
    """Draw and merge the Vietnamese glyphs the stock font lacks (see compose_vn.py)."""
    from compose_vn import compose, refresh_gothic_36
    f = Pbf(sys_res[j])
    if kind == "36":
        refresh_gothic_36(f)
    glyphs, _ = compose(f, kind)
    for cp, (px, adv) in glyphs.items():
        f.glyphs[cp] = encode_glyph(px, adv)
    if f.max_height <= combining[0]:
        combining_marks.apply(f, f, combining[1])
    sys_res[j] = f.serialize()
    return len(glyphs)


def font_min_table_size(f, mode="tiered"):
    """Hash table size floors:
    - mode='tiered': Gothic text fonts (n >= 300) >= 127 (~20 B/miss),
      emoji fonts (cp_bytes == 4, h in 14/18/24/28) >= 63 (~30 B/miss), others 1.
    - mode='aggressive': 1 for all fonts (target_bucket_len=12, max space savings)."""
    if mode == "aggressive":
        return 1
    if f.cp_bytes == 4 and f.max_height in SIZES:
        return 63
    if len(f.glyphs) >= 300:
        return 127
    return 1


def collapse_emoji_wildcard(font):
    """Set horiz_advance = 0 on an empty (0x0) emoji wildcard so unsupported emoji leave no blank gap."""
    wc = font.wildcard
    rec = font.glyphs.get(wc)
    if rec and rec[0] == 0 and rec[1] == 0:
        w, h, l, t, a = struct.unpack("<BBbbb", rec[:5])
        if a != 0:
            font.glyphs[wc] = struct.pack("<BBbbb", w, h, l, t, 0) + rec[5:]
            return True
    return False


def compact_all_fonts(sys_res, skip_trim_map=None, mode="tiered"):
    """Losslessly compact every unique PBF font in sys_res (dedup, tight bbox, hash table sizing).
    Returns (changed_1based_ids, bytes_saved)."""
    skip_trim_map = skip_trim_map or {}
    saved = 0
    changed = []
    cache = {}
    for j, r in enumerate(sys_res):
        f = load_font(r)
        if not f:
            continue
        key = (r, tuple(sorted(skip_trim_map.get(j, ()))))
        if key in cache:
            out = cache[key]
        else:
            f.compact(skip_trim=skip_trim_map.get(j, ()), min_table_size=font_min_table_size(f, mode))
            out = f.serialize()
            if len(out) >= len(r):
                out = r
            cache[key] = out
        if out != r:
            saved += len(r) - len(out)
            sys_res[j] = out
            changed.append(j + 1)
    return changed, saved


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--patcher-dir", required=True)
    ap.add_argument("--pbl", required=True, help="Vietnamese language pack")
    ap.add_argument("--version", required=True, help="new version tag, max 32 bytes, e.g. v4.4.2-rbl-vn")
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--emoji-list", default=os.path.join(here, "emoji_list.txt"),
                    help="extra emoji to merge (default: emoji_list.txt); 'none' to skip")
    ap.add_argument("--emoji-src", default=os.path.join(here, "emoji_src"),
                    help="directory with the expanded EMOJI_14/18/24/28.pbf donor fonts")
    ap.add_argument("--combining-max-height", type=int, default=36,
                    help="add the combining tone-mark glyphs (U+0300 range) only to fonts up to this height (default 36)")
    ap.add_argument("--combining-tones-only", action="store_true",
                    help="only the five tone marks (grave, acute, tilde, hook, dot below), not circumflex/breve/horn")
    ap.add_argument("--route-glyphs-to-base", action="store_true",
                    help="patch the firmware (3 immediates, see fw_patch.py) so U+1E00-1EFF and the combining marks "
                         "are drawn from the base fonts even when a language pack is installed")
    ap.add_argument("--margin", type=int, default=1024,
                    help="bytes of the resource bank to leave free when fitting optional glyphs (default 1024)")
    ap.add_argument("--skip-large", action="append", default=[], choices=["09", "36", "36b"],
                    help="leave this Gothic font alone to save space (repeatable), e.g. --skip-large 36")
    ap.add_argument("--only-codepoints", default="",
                    help="comma-separated hex codepoints: merge only these glyphs from the language pack into the "
                         "14-28px fonts (for devices that get the rest from the pack, e.g. Pebble 2: 110,111,1A0,1A1,1AF,1B0)")
    ap.add_argument("--no-large", action="store_true", help="do not add glyphs to the Gothic 09/36/36 bold fonts")
    ap.add_argument("--no-compact", action="store_true",
                    help="disable lossless PBF compaction (hash table shrinking, bitmap dedup, tight bbox trimming)")
    ap.add_argument("--compact-mode", default="tiered", choices=["tiered", "aggressive"],
                    help="hash-table floor strategy: 'tiered' (ts>=127 text, ts>=63 emoji; default) or "
                         "'aggressive' (target_bucket_len=12 everywhere, maximum space savings)")
    ap.add_argument("--keep-emoji-gap", action="store_true",
                    help="keep stock blank-space advance on unsupported emoji wildcard (default: collapse to 0px)")
    ap.add_argument("pbzin"); ap.add_argument("pbzout")
    a = ap.parse_args()
    sys.path.insert(0, a.patcher_dir)
    from stm32_crc import crc32
    from mkpack import save_pbpack
    from verifpack import verif_pbpack

    zin = zipfile.ZipFile(a.pbzin)
    manifest = json.loads(zin.read("manifest.json"))
    orig = zin.read(RESPACK)
    sys_res = verif_pbpack(io.BytesIO(orig), quiet=True)
    lang_res = read_lang_pack(a.pbl, crc32)

    pairs = find_pairs(sys_res, lang_res)
    # collapse to base resources: regular and bold both carry U+1EA1, so they match different bases
    plan = {}
    for i, ext, cands in pairs:
        if len(cands) != 1:
            sys.exit("ambiguous/missing base for pack resource %d (height %d): %s" % (i + 1, ext.max_height, cands))
        plan[cands[0]] = ext
    if sorted({e.max_height for e in plan.values()}) != list(SIZES) or len(plan) != 8:
        sys.exit("expected 8 fonts at sizes %s, got %d" % (SIZES, len(plan)))

    only = {int(c, 16) for c in a.only_codepoints.split(",") if c.strip()} or None
    for j, ext in sorted(plan.items()):
        base = Pbf(sys_res[j])
        if only:
            added, replaced = base.merge(ext, PREFER_PACK & only, only=only)
            fixed, restyled = False, 0
        else:
            for cp in combining_marks.CODEPOINTS:        # the marks come from combining_marks.apply (see the flags)
                ext.glyphs.pop(cp, None)
            added, replaced = base.merge(ext, PREFER_PACK)
            fixed = repair_dot_below_y(base)
            separate_dot_below_y(base)
            repair_hook_i(base)
            changes = hook_style.restyle(base)
            base.glyphs.update(changes)
            restyled = len(changes)
            if base.max_height in (18, 24, 28):
                restyled += len(hook_shape.apply_hooks(base, base)[1])
            if base.max_height <= a.combining_max_height:
                combining_marks.apply(base, base, combining_marks.TONES if a.combining_tones_only else None)
        out = base.serialize()
        assert Pbf(out).glyphs.keys() == base.glyphs.keys()
        print("system resource %3d (h%2d): +%d glyphs, %d replaced%s%s, %d -> %d bytes"
              % (j + 1, base.max_height, added, replaced, ", U+1EF5 repaired" if fixed else "",
                 ", %d hooks restyled" % restyled if restyled else "", len(sys_res[j]), len(out)))
        sys_res[j] = out

    info = {"vietnamese_14_28": True, "combining_marks": {"max_height": a.combining_max_height, "tones_only": a.combining_tones_only}, "only_codepoints": sorted(only) if only else None, "large_fonts": [], "skipped_large_fonts": [], "symbols": [], "emoji": [],
            "skipped_emoji": [], "compacted_fonts": [], "merged_font_ids": [j + 1 for j in sorted(plan)]}
    limit = BANK_SIZE - a.margin

    if a.no_compact:
        pass
    else:
        skip_trim_map = {j: {0x128} for j in plan}
        compacted_ids, saved_bytes = compact_all_fonts(sys_res, skip_trim_map=skip_trim_map, mode=a.compact_mode)
        info["compacted_fonts"] = compacted_ids
        info["compaction_bytes_saved"] = saved_bytes
        info["compact_mode"] = a.compact_mode
        print("lossless PBF compaction (%s): %d fonts compacted, %d bytes saved" % (a.compact_mode, len(compacted_ids), saved_bytes))

    def size_of(res):
        buf = io.BytesIO()
        with contextlib.redirect_stdout(io.StringIO()):          # save_pbpack reports shared resources
            save_pbpack(buf, res)
        return len(buf.getvalue())

    base_size = size_of(sys_res)
    if base_size > BANK_SIZE:
        sys.exit("resource pack is %d bytes, bigger than the %d byte system resource bank "
                 "(over by %d); this device cannot take the Vietnamese glyphs"
                 % (base_size, BANK_SIZE, base_size - BANK_SIZE))
    print("after Vietnamese 14-28px: %d bytes, %d spare (keeping %d in reserve)" % (
        base_size, BANK_SIZE - base_size, a.margin))

    # tiers, most important first; each is kept only if the pack still fits
    if not a.no_large:
        larges = large_fonts(sys_res)
        for kind in ("36b", "09", "36"):
            if kind in a.skip_large:
                info["skipped_large_fonts"].append(kind)
                print("Gothic %-3s: skipped on request" % kind)
                continue
            trial = list(sys_res)
            n = apply_large(trial, kind, larges[kind], (a.combining_max_height, combining_marks.TONES if a.combining_tones_only else None))
            if not a.no_compact:
                f = Pbf(trial[larges[kind]])
                f.compact(skip_trim={0x128}, min_table_size=font_min_table_size(f, a.compact_mode))
                trial[larges[kind]] = f.serialize()
            if size_of(trial) <= limit:
                sys_res[:] = trial
                info["large_fonts"].append(kind)
                info["merged_font_ids"].append(larges[kind] + 1)
                print("Gothic %-3s: +%d Vietnamese glyphs (%d spare)" % (kind, n, BANK_SIZE - size_of(sys_res)))
            else:
                info["skipped_large_fonts"].append(kind)
                print("Gothic %-3s: SKIPPED, would need %d bytes more than available" % (kind, size_of(trial) - limit))
    emoji_res_map = emoji_resources(sys_res)
    if not a.keep_emoji_gap:
        collapsed = 0
        for j in sorted(emoji_res_map.values()):
            f = Pbf(sys_res[j])
            if collapse_emoji_wildcard(f):
                sys_res[j] = f.serialize()
                collapsed += 1
        info["zero_width_emoji_wildcard"] = True
        info["merged_font_ids"].extend(j + 1 for j in sorted(emoji_res_map.values()))
        print("emoji wildcard U+25AF: collapsed blank-gap advance to 0px in %d fonts" % collapsed)
    if a.emoji_list != "none":
        groups, names = read_emoji_list(a.emoji_list)
        donors = load_donors(groups, names, a.emoji_src)
        if not a.no_compact:
            for dfont in donors.values():
                dfont.compact(min_table_size=font_min_table_size(dfont, a.compact_mode))
        if groups["symbol"]:
            trial = list(sys_res)
            apply_emoji(trial, plan, donors, [], groups["symbol"])
            if not a.no_compact:
                for j in sorted(plan):
                    f = Pbf(trial[j])
                    f.compact(skip_trim={0x128}, min_table_size=font_min_table_size(f, a.compact_mode))
                    trial[j] = f.serialize()
            if size_of(trial) <= limit:
                sys_res[:] = trial
                info["symbols"] = [names[c] for c in groups["symbol"]]
        lo, hi = 0, len(groups["emoji"])                     # largest prefix of the list that fits
        while lo < hi:
            mid = (lo + hi + 1) // 2
            trial = list(sys_res)
            apply_emoji(trial, plan, donors, groups["emoji"][:mid], [])
            if not a.no_compact:
                for j in emoji_res_map.values():
                    f = Pbf(trial[j])
                    f.compact(min_table_size=font_min_table_size(f, a.compact_mode))
                    trial[j] = f.serialize()
            lo, hi = (mid, hi) if size_of(trial) <= limit else (lo, mid - 1)
        keep = groups["emoji"][:lo]
        apply_emoji(sys_res, plan, donors, keep, [])
        if keep and not a.no_compact:
            for j in emoji_res_map.values():
                f = Pbf(sys_res[j])
                f.compact(min_table_size=font_min_table_size(f, a.compact_mode))
                sys_res[j] = f.serialize()
        if keep:
            info["merged_font_ids"].extend(j + 1 for j in sorted(emoji_res_map.values()))
        info["emoji"] = [names[c] for c in keep]
        info["emoji_codepoints"] = keep
        info["skipped_emoji"] = [names[c] for c in groups["emoji"][lo:]]
        print("extra emoji: %d of %d fit%s" % (lo, len(groups["emoji"]),
              "" if lo == len(groups["emoji"]) else " (dropped: %s)" % ", ".join(info["skipped_emoji"])))
    info["merged_font_ids"] = sorted(set(info["merged_font_ids"]))

    new = io.BytesIO(); save_pbpack(new, sys_res)
    res_data = new.getvalue()
    if len(res_data) > BANK_SIZE:
        sys.exit("internal error: pack is %d bytes, over the %d byte bank" % (len(res_data), BANK_SIZE))
    info.update(pack_size=len(res_data), spare=BANK_SIZE - len(res_data))
    old_crc, new_crc = orig[4:8], res_data[4:8]
    manifest["resources"].update(crc=crc32(res_data), size=len(res_data), timestamp=int(time.time()))

    fw = zin.read(FIRMWARE)
    fw_ts = int(time.time())
    oldv = fw[-43:-11]
    fw = fw.replace(oldv, a.version.encode().ljust(32, b"\0"))
    n = fw.count(old_crc)
    if n < 1:
        sys.exit("old resource CRC not found in firmware")
    print("replacing resource CRC %s -> %s (%d occurrence(s))" % (
        binascii.hexlify(old_crc).decode(), binascii.hexlify(new_crc).decode(), n))
    fw = fw.replace(old_crc, new_crc)
    if a.route_glyphs_to_base:
        fw, site = fw_patch.patch(fw)
        info["firmware_patch"] = {"route_glyphs_to_base": True, "offset": site}
        print("firmware: glyph routing patched at 0x%x" % site)
    fw = fw[:-47] + struct.pack("<I", fw_ts) + fw[-43:]
    manifest["firmware"].update(crc=crc32(fw), size=len(fw), timestamp=fw_ts, versionTag=a.version)
    manifest["generatedBy"] = "Vietnamese font build on top of the Rebble Alliance 4.4.x patch"

    with zipfile.ZipFile(a.pbzout, "w", zipfile.ZIP_STORED) as z:
        for name in zin.namelist():
            if name not in ("manifest.json", FIRMWARE, RESPACK):
                z.writestr(name, zin.read(name))
        z.writestr(RESPACK, res_data)
        z.writestr(FIRMWARE, fw)
        z.writestr("manifest.json", json.dumps(manifest, indent=4, separators=(",", ": ")))
    with open(a.pbzout + ".json", "w") as f:
        json.dump(info, f, indent=2, ensure_ascii=False)
    print("wrote", a.pbzout, "(%d bytes of the bank spare)" % info["spare"])


if __name__ == "__main__":
    main()
