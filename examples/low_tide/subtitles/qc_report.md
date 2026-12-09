# Subtitle QC: low_tide.en.srt

Language: **English** (adult subtitles, 24 fps). Rules: max 42 characters per line, 2 lines, 20 characters/second, 5/6 s to 7 s on screen, gaps of exactly 2 frames or at least half a second. Source: [English guide](https://partnerhelp.netflixstudios.com/hc/en-us/articles/217350977).

**FAIL: 17 problem(s) found**, plus 1 style note(s).

| Rule | Count |
|---|---|
| Line too long | 4 |
| Reading speed too fast | 3 |
| Gap too small | 2 |
| Gap should be closed | 1 |
| Too short | 1 |
| Too many lines | 1 |
| Out of order | 1 |
| Extra spaces / blank line | 1 |
| Too long on screen | 1 |
| Overlap | 1 |
| Empty subtitle | 1 |

`#` is the subtitle's position in the file. Severity: error = breaks the spec, note = style guidance to review.

| # | Starts | Severity | Rule | Detail | Text |
|---|---|---|---|---|---|
| 1 | 00:00:01,000 | error | Gap should be closed | 5-frame gap: gaps under half a second must be closed to 2 frames | Who found him? |
| 2 | 00:00:02,708 | error | Line too long | 70 characters (max 42): “The owner. Came out for a smoke at two o'clock this morning, poor man.” | The owner. Came out for a smoke at two o'clock this morning, poor man. |
| 2 | 00:00:02,708 | error | Reading speed too fast | 30.5 characters/second (max 20). Extend timing or condense text | The owner. Came out for a smoke at two o'clock this morning, poor man. |
| 2 | 00:00:02,708 | error | Gap too small | 0 frame(s) to the next subtitle (min 2 frames) | The owner. Came out for a smoke at two o'clock this morning, poor man. |
| 3 | 00:00:05,000 | error | Too short | 0.40s on screen (min 5/6 s = 20 frames at 24 fps) | In this? |
| 5 | 00:00:08,000 | error | Too many lines | 3 lines (max 2) | He used to sit right there. / Every morning. / Same table. |
| 4 | 00:00:12,000 | error | Out of order | Listed before subtitle 5 in the file but plays after it | Everyone knew Tom Hale. / Nobody liked him. |
| 4 | 00:00:12,000 | note | Unneeded line break | Fits on one line; Netflix says text should usually stay on one line unless it's too long | Everyone knew Tom Hale. / Nobody liked him. |
| 4 | 00:00:12,000 | error | Gap too small | 1 frame(s) to the next subtitle (min 2 frames) | Everyone knew Tom Hale. / Nobody liked him. |
| 6 | 00:00:14,050 | error | Extra spaces / blank line | Leading, trailing or double spaces, or an empty line | Somebody did,   once. |
| 7 | 00:00:18,000 | error | Line too long | 53 characters (max 42): “Drowned. No marks. Pathologist says he went in alive.” | Drowned. No marks. Pathologist says he went in alive. |
| 7 | 00:00:18,000 | error | Too long on screen | 9.00s (max 7s) | Drowned. No marks. Pathologist says he went in alive. |
| 7 | 00:00:18,000 | error | Overlap | Overlaps the next subtitle by 500 ms | Drowned. No marks. Pathologist says he went in alive. |
| 8 | 00:00:26,500 | error | Line too long | 61 characters (max 42): “-I'm checking the boat, which you would know if you listened.” | -Check the boat. / -I'm checking the boat, which you would know if you listened. |
| 8 | 00:00:26,500 | error | Reading speed too fast | 51.3 characters/second (max 20). Extend timing or condense text | -Check the boat. / -I'm checking the boat, which you would know if you listened. |
| 9 | 00:00:30,000 | error | Line too long | 63 characters (max 42): “Then why was he holding a compass like his life depended on it?” | Then why was he holding a compass like his life depended on it? |
| 9 | 00:00:30,000 | error | Reading speed too fast | 63.0 characters/second (max 20). Extend timing or condense text | Then why was he holding a compass like his life depended on it? |
| 10 | 00:00:33,000 | error | Empty subtitle | No text in this event |  |

## Automatic fixes (15)

- removed 1 empty subtitle(s); numbers below refer to the fixed file
- #1: closed 5-frame gap to 2 frames
- #2: re-broke lines
- #2: out-time moved to 2 frames before the next subtitle
- #3: extended 400→833 ms
- #4: re-broke lines
- #5: re-broke lines
- #5: out-time moved to 2 frames before the next subtitle
- #6: re-broke lines
- #7: re-broke lines
- #7: out-time moved to 2 frames before the next subtitle
- #7: trimmed to 7s
- #8: extended 1500→3417 ms
- #9: re-broke lines
- #9: extended 1000→3125 ms

## Still needs attention after fixing (4)

- #2 00:00:02,708 Reading speed too fast: 31.2 characters/second (max 20). Extend timing or condense text
- #5 00:00:12,000 Reading speed too fast: 20.9 characters/second (max 20). Extend timing or condense text
- #8 00:00:26,500 Line too long: 61 characters (max 42): “-I'm checking the boat, which you would know if you listened.”
- #8 00:00:26,500 Reading speed too fast: 22.5 characters/second (max 20). Extend timing or condense text
