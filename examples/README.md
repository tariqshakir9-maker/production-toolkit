# Worked examples

Two scripts run through every service. Open the `.html` and `.md` files to see
what a client receives. Source files are in [`../samples/`](../samples/).

## The Tell-Tale Heart (short scene, public domain)

| Folder | What's in it |
|---|---|
| `tell_tale_heart/breakdown/` | `breakdown.html` (open in a browser): stripboard, draft schedule and colour-coded breakdown sheets, reviewed by Claude. Also CSV and Markdown versions. |
| `tell_tale_heart/subtitles/` | `qc_report.md`: the original English file had 8 problems. `tell_tale_heart.en.fixed.srt` after automatic fixes plus one line condensed by Claude (`qc_en_final/`: PASS). `tell_tale_heart.es.srt`: Spanish translation made through the worksheet (`qc_es/`: PASS). |
| `tell_tale_heart/coverage/` | `coverage.md`: the finished reader's report. `coverage_stats.md`: the numbers. |
| `tell_tale_heart/storyboard/` | `shotlist.json`: one prompt per panel, ready for fal.ai once a key is added. |

## Low Tide (original 12-scene crime thriller, written as a hard test)

The script has numbered scenes, side-by-side dialogue, a filtered voice-over,
off-screen lines, a car stunt with a cliff-edge rig, a drone VFX shot, dawn scenes,
reporters and police extras, a collie, a shotgun, rain and wind effects. It is
supplied as Fountain and as PDF; both give the same breakdown and schedule.

| Folder | What's in it |
|---|---|
| `low_tide/breakdown/` | Reviewed breakdown and a 3-day draft schedule: one day block (boat, police station), then two night blocks, with the dawn scenes at the end of their night and the car stunt on its own night. |
| `low_tide/subtitles/` | `qc_report.md`: the English file had 17 planted problems (bad gaps, overlap, out-of-order and empty subtitles, 3-line and over-long lines, too fast, too long on screen, two-speaker format). After automatic fixes and three lines condensed by Claude: `qc_en_final/` PASS. Spanish translation `low_tide.es.srt`: `qc_es/` PASS. |
| `low_tide/coverage/` | `coverage.md`: finished reader's report (CONSIDER, as a series cold open). |
| `low_tide/storyboard/` | `shotlist.json`: 24 panels with prompts rewritten by Claude (lens, framing, light, the same description of each character in every panel). About 60 US cents to generate with fal.ai. |
