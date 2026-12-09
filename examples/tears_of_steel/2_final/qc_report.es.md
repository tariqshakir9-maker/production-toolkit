# Subtitle QC: tos.es.srt

Language: **Spanish** (adult subtitles, 24 fps). Rules: max 42 characters per line, 2 lines, 17 characters/second, 5/6 s to 7 s on screen, gaps of exactly 2 frames or at least half a second. Source: [Spanish guide](https://partnerhelp.netflixstudios.com/hc/en-us/articles/217349997).

**PASS.** No rule broken. 5 style note(s) below.

`#` is the subtitle's position in the file. Severity: error = breaks the spec, note = style guidance to review.

| # | Starts | Severity | Rule | Detail | Text |
|---|---|---|---|---|---|
| 17 | 00:03:12,375 | note | Unneeded line break | Fits on one line; Netflix says text should usually stay on one line unless it's too long | Claro que sí. / Eres una estrella. |
| 7 | 00:00:39,500 | note | Out-time just after a shot change | ends 8 frame(s) after a cut: end 2 frames before it or at least half a second after it | Tengo pesadillas con / garras robóticas gigantes. |
| 8 | 00:00:42,500 | note | In-time just after a shot change | 10 frame(s) after a cut: start on the cut | Bah, Tom. |
| 49 | 00:06:13,292 | note | Out-time just after a shot change | ends 6 frame(s) after a cut: end 2 frames before it or at least half a second after it | ¡Joder! |
| 50 | 00:06:14,208 | note | In-time just after a shot change | 8 frame(s) after a cut: start on the cut | ¡Uau! |

## Automatic fixes (1)

- #17: re-broke lines

## Still needs attention after fixing (4)

- #7 00:00:39,500 Out-time just after a shot change (note): ends 8 frame(s) after a cut: end 2 frames before it or at least half a second after it
- #8 00:00:42,500 In-time just after a shot change (note): 10 frame(s) after a cut: start on the cut
- #49 00:06:13,292 Out-time just after a shot change (note): ends 6 frame(s) after a cut: end 2 frames before it or at least half a second after it
- #50 00:06:14,208 In-time just after a shot change (note): 8 frame(s) after a cut: start on the cut
