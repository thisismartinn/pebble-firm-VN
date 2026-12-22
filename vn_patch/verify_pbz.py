#!/usr/bin/env python3
"""Independent check of a Vietnamese build against the stock .pbz it came from."""
import argparse, io, json, os, struct, sys, zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

VN = "ĂÂÊÔƠƯăâêôơưĐđ" + "".join(map(chr, range(0x1EA0, 0x1EFA))) + "ÀÁÃÈÉÌÍÒÓÕÙÚÝàáãèéìíòóõùúýĨĩŨũ"
BANK = 0x80000


def lookup(d, cp):
    """Find a glyph the way the firmware does: hash bucket -> offset table -> glyph record."""
    ver, mh, n, wc, ts, cpb, ss, ft = struct.unpack("<BBHHBBBB", d[:10])
    assert ver == 3 and cpb in (2, 4) and ft in (0, 1)
    entry = "<" + ("I" if cpb == 4 else "H") + ("H" if ft & 1 else "I")
    es = struct.calcsize(entry)
    h, cnt, off = struct.unpack("<BBH", d[10 + 4 * (cp % ts): 14 + 4 * (cp % ts)])
    assert h == cp % ts
    ot = 10 + 4 * ts
    gt = ot + es * n
    for j in range(cnt):
        c, go = struct.unpack(entry, d[ot + off + es * j: ot + off + es * (j + 1)])
        if c == cp:
            w, hh = d[gt + go], d[gt + go + 1]
            assert gt + go + 5 + ((w * hh + 31) // 32) * 4 <= len(d)
            return d[gt + go: gt + go + 5 + ((w * hh + 31) // 32) * 4]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--patcher-dir", required=True)
    ap.add_argument("--emoji-list", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "emoji_list.txt"))
    ap.add_argument("stock"); ap.add_argument("built")
    a = ap.parse_args()
    sys.path.insert(0, a.patcher_dir)
    from stm32_crc import crc32
    from verifpack import verif_pbpack
    from pbfmerge import decode_glyph

    zs, zb = zipfile.ZipFile(a.stock), zipfile.ZipFile(a.built)
    ok = True

    def check(cond, msg):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + msg)
        ok &= bool(cond)

    man = json.loads(zb.read("manifest.json"))
    fw, rp = zb.read("tintin_fw.bin"), zb.read("system_resources.pbpack")
    check(crc32(fw) == man["firmware"]["crc"] and len(fw) == man["firmware"]["size"], "manifest firmware crc/size")
    check(crc32(rp) == man["resources"]["crc"] and len(rp) == man["resources"]["size"], "manifest resources crc/size")
    check(len(rp) <= BANK, "resource pack %d bytes fits the 512 KiB bank (%d spare)" % (len(rp), BANK - len(rp)))
    check(rp[4:8] in fw and rp[4:8] != zs.read("system_resources.pbpack")[4:8], "firmware embeds the new resource CRC")
    check(zs.read("system_resources.pbpack")[4:8] not in fw, "old resource CRC no longer in firmware")
    check(man["firmware"]["versionTag"] == fw[-43:-11].rstrip(b"\0").decode(), "version tag %s matches image" % man["firmware"]["versionTag"])

    old = verif_pbpack(io.BytesIO(zs.read("system_resources.pbpack")), quiet=True)
    new = verif_pbpack(io.BytesIO(rp), quiet=True)       # prints ERR lines on any bad CRC
    check(len(old) == len(new), "resource count unchanged (%d)" % len(new))
    changed = [i + 1 for i in range(len(new)) if old[i] != new[i]]
    print("changed resource ids:", changed)
    info = json.load(open(a.built + ".json"))
    compacted = set(info.get("compacted_fonts", []))
    expected = 8 + len(info["large_fonts"]) + (4 if info["emoji"] else 0)
    if compacted:
        check(len(changed) >= expected and len(set(changed) - compacted) <= expected,
              "all %d changed resources are expected fonts (%d compacted)" % (len(changed), len(compacted)))
    else:
        check(len(changed) == expected, "exactly %d resources changed (14-28px Gothic x8, %s%s)" % (
            expected, "+".join(info["large_fonts"]) or "no 09/36", ", 4 emoji fonts" if info["emoji"] else ""))
    sofar = zs.read("tintin_fw.bin")
    diff = sum(x != y for x, y in zip(sofar, fw))
    routed = bool(info.get("firmware_patch", {}).get("route_glyphs_to_base"))
    check(len(sofar) == len(fw) and diff < 40 + (3 if routed else 0),
          "firmware image differs in only %d bytes (version, timestamp, CRCs%s)" % (diff, ", 3 routing immediates" if routed else ""))
    if routed:
        import fw_patch
        check(fw_patch.is_patched(fw) and not fw_patch.is_patched(sofar), "firmware routes U+1E00-1EFF and U+0300-036F to the base fonts")
    for name in zs.namelist():
        if name not in ("manifest.json", "tintin_fw.bin", "system_resources.pbpack"):
            check(zs.read(name) == zb.read(name), "%s unchanged" % name)

    from build_vn_pbz import read_emoji_list
    from pbfmerge import Pbf
    import hook_style
    import hook_shape
    import combining_marks
    partial = info.get("only_codepoints")
    vn_chars = [chr(c) for c in partial] if partial else list(VN)
    groups, names = read_emoji_list(a.emoji_list)
    groups["emoji"] = info.get("emoji_codepoints", [])           # what this build actually kept
    groups["symbol"] = groups["symbol"] if info["symbols"] else []
    merged_ids = set(info.get("merged_font_ids", []))
    for rid in changed:
        d, o = new[rid - 1], old[rid - 1]
        if rid in compacted and rid not in merged_ids:
            fo, fn = Pbf(o), Pbf(d)
            same_keys = set(fo.glyphs) == set(fn.glyphs)
            same_px = same_keys and all(decode_glyph(fo.glyphs[cp]) == decode_glyph(fn.glyphs[cp]) for cp in fo.glyphs)
            check(same_px, "resource %d (compacted h%d): all %d glyphs pixel-identical, %d -> %d B" % (
                rid, fn.max_height, len(fn.glyphs), len(o), len(d)))
            continue
        if d[7] == 4 and d[1] in (14, 18, 24, 28):      # system emoji font (Gothic 36 also has 4-byte codepoints)
            miss = [names[c] for c in groups["emoji"] if lookup(d, c) is None]
            lost = [hex(cp) for cp in list(range(0xE000, 0xE540)) + list(range(0x1F300, 0x1F700)) + [0x2192, 0x2605, 0x2764]
                    if lookup(o, cp) is not None and lookup(d, cp) is None]
            check(not miss and not lost and lookup(d, 0x1F438) is not None,
                  "resource %d (emoji h%d): all %d extra emoji resolve (frog included), nothing lost" % (rid, d[1], len(groups["emoji"])))
            if info.get("zero_width_emoji_wildcard"):
                wc_rec = lookup(d, 0x25AF)
                wc_adv = struct.unpack("b", wc_rec[4:5])[0] if wc_rec else None
                check(wc_rec is not None and wc_rec[0] == 0 and wc_rec[1] == 0 and wc_adv == 0,
                      "resource %d (emoji h%d): wildcard U+25AF has 0px advance (no blank gap)" % (rid, d[1]))
            continue
        if d[1] in (14, 18, 24, 28):
            check(all(lookup(d, c) is not None for c in groups["symbol"]), "resource %d: coffee/symbol glyphs resolve" % rid)
        missing = [c for c in vn_chars if lookup(d, ord(c)) is None]
        kept = all(lookup(d, c) is not None for c in range(0x20, 0x7F))
        lost = [cp for cp in list(range(0x10000)) + list(range(0x1F300, 0x1F700))
                if lookup(o, cp) is not None and lookup(d, cp) is None]
        cm = info.get("combining_marks", {"max_height": 36, "tones_only": False})
        want = combining_marks.TONES if cm["tones_only"] else combining_marks.CODEPOINTS
        if d[1] in (14, 18, 24, 28, 36) and d[1] <= cm["max_height"] and not partial:
            a_px, _ = decode_glyph(lookup(d, ord("a")))
            a_top, a_bot = min(y for _, y in a_px), max(y for _, y in a_px)
            marks_ok = True
            for cp in want:
                rec = lookup(d, cp)
                if rec is None:
                    marks_ok = False
                    break
                mpx, madv = decode_glyph(rec)
                if madv != 0 or not mpx:
                    marks_ok = False
                    break
                if cp in combining_marks.ABOVE and any(y >= a_top for _, y in mpx):
                    marks_ok = False
                    break
                if cp in combining_marks.BELOW and any(y <= a_bot for _, y in mpx):
                    marks_ok = False
                    break
            check(marks_ok, "resource %d: combining marks present with zero advance and clean cutout" % rid)
        if d[1] in (14, 18, 24, 28) and not partial:
            check(lookup(d, 0x128) == lookup(o, 0x128), "resource %d: Ĩ is the stock glyph (complete tilde)" % rid)
            for cp in hook_style.HOOK_GLYPHS:
                px, _ = decode_glyph(lookup(d, cp))
                top = min(y for _, y in px); bar = max(x for x, y in px if y == top)
                if d[1] == 28:
                    check(hook_shape.hook_ok_28(px), "resource %d: %s has the isolated 28px \"?\" hook" % (rid, chr(cp)))
                elif d[1] in (18, 24):
                    check(hook_shape.hook_ok(px, d[1], cp), "resource %d: %s has the %dpx \"?\" hook" % (rid, chr(cp), d[1]))
                else:
                    check(not any(y == top + 1 and x > bar for x, y in px), "resource %d: %s has no pixel sticking out of its hook" % (rid, chr(cp)))
        if d[1] in (14, 18, 24, 28, 36) and not partial:
            for cp, stem in ((0x1EC9, 0x131), (0x1EC8, ord("I"))):
                sp, _ = decode_glyph(lookup(d, stem)); gp, _ = decode_glyph(lookup(d, cp))
                top = min(y for _, y in sp)
                hook = hook_style._component(gp, min(p for p in gp if p[1] == min(y for _, y in gp)))
                body_i = gp - hook
                gap_i = min(y for _, y in body_i) - max(y for _, y in hook) - 1
                check(gap_i == 1, "resource %d: %s has 1px blank row above stem (got %d)" % (rid, chr(cp), gap_i))
                if d[1] in (14, 18, 24, 28):
                    body = {p for p in gp if p[1] >= top}
                    ext = lambda px: (min(x for x, _ in px), max(x for x, _ in px))
                    check(ext(body) == ext(sp), "resource %d: %s has the same stem as its base letter" % (rid, chr(cp)))
        if d[1] == 36 and not partial:
            def comps8(px):
                rem, out = set(px), 0
                while rem:
                    out += 1
                    todo = [next(iter(rem))]
                    while todo:
                        p = todo.pop()
                        if p in rem:
                            rem.remove(p)
                            todo.extend((p[0] + dx, p[1] + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (p[0] + dx, p[1] + dy) in rem)
                return out
            bad3 = [ch for ch in "ẤẾỐẦỀỒẰẮẲ" if comps8(decode_glyph(lookup(d, ord(ch)))[0]) < 3]
            check(not bad3, "resource %d (36px): capital double marks have 3 separate components%s" % (rid, " (%s)" % "".join(bad3) if bad3 else ""))
            low_bad = [ch for ch in "ấầếềốồ" if min(y for _, y in decode_glyph(lookup(d, ord(ch)))[0]) < 7]
            check(not low_bad, "resource %d (36px): lowercase circ tones stay compact (min y >= 7)%s" % (rid, " (%s)" % "".join(low_bad) if low_bad else ""))
        if not partial:
            y, _ = decode_glyph(lookup(d, ord("y"))); dy, _ = decode_glyph(lookup(d, 0x1EF5))
            check(y <= dy, "resource %d: U+1EF5 contains the full letter y" % rid)
            if d[1] in (14, 18, 24, 28):
                bottom = max(r for _, r in y)
                dot = [r for _, r in dy if r > bottom]
                check(dot and min(dot) >= bottom + 2, "resource %d: the dot of ỵ is separated from the tail by a blank row" % rid)
        check(not missing and kept and not lost,
              "resource %d (h%d): all %d Vietnamese chars resolve, nothing lost" % (rid, d[1], len(vn_chars)))
    print("\nALL CHECKS PASSED" if ok else "\nFAILURES")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
