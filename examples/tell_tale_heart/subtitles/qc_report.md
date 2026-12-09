# Subtitle QC: tell_tale_heart.en.srt

Language: **English** (adult subtitles, 24 fps). Rules: max 42 characters per line, 2 lines, 20 characters/second, 5/6 s to 7 s on screen, gaps of exactly 2 frames or at least half a second. Source: [English guide](https://partnerhelp.netflixstudios.com/hc/en-us/articles/217350977).

**FAIL: 8 problem(s) found**, plus 1 style note(s).

| Rule | Count |
|---|---|
| Reading speed too fast | 2 |
| Line too long | 1 |
| Gap too small | 1 |
| Too short | 1 |
| Too long on screen | 1 |
| Overlap | 1 |
| Too many lines | 1 |

`#` is the subtitle's position in the file. Severity: error = breaks the spec, note = style guidance to review.

| # | Starts | Severity | Rule | Detail | Text |
|---|---|---|---|---|---|
| 2 | 00:00:05,000 | error | Line too long | 61 characters (max 42): “I kept quite still. For a whole hour I did not move a muscle.” | I kept quite still. For a whole hour I did not move a muscle. |
| 2 | 00:00:05,000 | error | Reading speed too fast | 30.5 characters/second (max 20). Extend timing or condense text | I kept quite still. For a whole hour I did not move a muscle. |
| 2 | 00:00:05,000 | error | Gap too small | 0 frame(s) to the next subtitle (min 2 frames) | I kept quite still. For a whole hour I did not move a muscle. |
| 3 | 00:00:07,020 | error | Too short | 0.38s on screen (min 5/6 s = 20 frames at 24 fps) | Nothing. |
| 3 | 00:00:07,020 | error | Reading speed too fast | 21.1 characters/second (max 20). Extend timing or condense text | Nothing. |
| 4 | 00:00:09,000 | error | Too long on screen | 8.50s (max 7s) | A neighbour heard a shriek in the night. |
| 4 | 00:00:09,000 | error | Overlap | Overlaps the next subtitle by 500 ms | A neighbour heard a shriek in the night. |
| 5 | 00:00:17,000 | note | Unneeded line break | Fits on one line; Netflix says text should usually stay on one line unless it's too long | The shriek was my own. / A dream. |
| 6 | 00:00:20,000 | error | Too many lines | 3 lines (max 2) | Villains! Dissemble no more! / Tear up the planks! / Here, here! |

## Automatic fixes (7)

- #2: re-broke lines
- #2: out-time moved to 2 frames before the next subtitle
- #3: extended 380→855 ms
- #4: out-time moved to 2 frames before the next subtitle
- #4: trimmed to 7s
- #5: re-broke lines
- #6: re-broke lines

## Still needs attention after fixing (1)

- #2 00:00:05,000 Reading speed too fast: 31.3 characters/second (max 20). Extend timing or condense text
