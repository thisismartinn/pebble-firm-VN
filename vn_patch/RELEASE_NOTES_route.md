# 4.4.3-rbl-vn: Vietnamese without a language pack

Rebble 4.4.3-rbl firmware with Vietnamese built into the system fonts. This build removes the need for the `vi-VN` language pack, fixes Vietnamese text in the timeline and notifications, and stops other language packs from turning Vietnamese into boxes.

## What's new

### Vietnamese works with no language pack
- Combining marks (U+0300–036F) and Latin Extended Additional (U+1E00–2BFF) now always draw from the built-in fonts.
- Installing another language's pack (for example Japanese) no longer replaces Vietnamese letters and tone marks with boxes.
- This is a small in-place firmware patch (three constants in the font-selection check). It adds no code and uses no extra RAM.

### Timeline events and notifications
- Text that arrives as a base letter plus a separate tone mark (`a` + `◌̀`, as in Zalo notifications and calendar events) now renders. It used to show a box.
- Marks are available for all five tones (huyền, sắc, ngã, hỏi, nặng), plus circumflex, breve and horn.

### 28px font fixes
- Redrawn "?" hook above, with a blank row between the hook and any mark below it (Ẩ Ẳ Ể Ổ and lowercase), in regular and bold.
- Capital Â Ă Ê Ô tone marks sit higher so they no longer collide.

### Also included
- Font compaction and the 0px blank-emoji fix.
- Vietnamese letters merged into the system fonts from the `vi_VN` pack, plus the extra emoji set.

## Per watch

| Watch | Build | Emoji | Notes |
|---|---|---|---|
| Pebble Time | `snowy_dvt` | 52 | all marks at every size |
| Pebble Time Steel | `snowy_s3` | 52 | all marks at every size |
| Pebble Time Round | `spalding` | 52 | all marks at every size |
| Pebble 2 | `silk` | 44 | aggressive compaction; tone marks up to 28px; 36px has none |

Pebble 2 has almost no spare flash. To fit, these emoji are dropped: 🙋 🙍 🙎 🙅 🏠 🎶 💰 💡.

## Performance
- RAM use is unchanged. The fonts live in flash.
- The first draw of a glyph costs about one extra flash read on Time, Time Steel and Time Round, and about two to three extra on Pebble 2. Repeat draws are served from the firmware's glyph cache.
- Not timed on hardware.

## Known limits
- Fallback marks (decomposed text) sit at lowercase height, so on capitals and on ô/ê plus a mark they can look low. A single glyph can't tell the cases apart. The proper fix is for the phone app to send NFC-normalised text.
- Pebble 2: decomposed text at 36px still shows boxes.
- Greek Extended (U+1F00–1FFF) is no longer taken from a language pack.
- Built from Rebble's binary 4.3 firmware; only the resources and three constants are patched.

## Install
Flash the `.pbz` for your watch like any Rebble firmware. Keep stock Rebble firmware to hand to recover if needed. The `vi-VN` language pack is no longer required; if one is installed it is harmless.

## Credits
Based on Rebble's legacy-firmware-patcher and 4.4.x-rbl builds, and on Core Devices PRs #1771, #1725 and #2288. Vietnamese glyphs come from the `vi_VN` language pack.
