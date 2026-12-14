# Worked examples

## Tears of Steel: subtitles made from the film itself (the main service)

*Tears of Steel* is a 12-minute live-action short by the Blender Foundation
(© Blender Foundation, mango.blender.org), released under
[Creative Commons Attribution 3.0](https://creativecommons.org/licenses/by/3.0/).
The subtitle files here are our own transcription and translation of its dialogue.
The video itself is not in this repository.

| Folder | What's in it |
|---|---|
| `tears_of_steel/1_automatic_draft/` | What the machine made on its own from the video, with no human touch: 71 English subtitles, timed to speech and to the film's 129 shot changes. QC left 2 lines that read too fast. `review.json` lists 25 words the speech model was unsure of. |
| `tears_of_steel/2_final/` | After Claude's pass: 2 lines condensed, mishearings corrected from context (e.g. "Should it you be down there?" became "Shouldn't you be down there?"), and one subtitle split where two people speak. `review_notes.md` lists every change and the 4 lines a person should listen to. English and Spanish, each in SRT, WebVTT and TTML (IMSC 1.1), both PASS QC including shot changes. |
| `tears_of_steel/3_sdh_draft/` | The deaf and hard of hearing (SDH) draft with suggested sound cues, as made by version 1.4, whose sound model only found music in this film. |
| `tears_of_steel/4_filmhub_ready/` | The English SDH file as it would go to Filmhub (version 1.5): the reviewed English text from `2_final`, the character's name spelled from a cast list (Thom), and 10 sound cues. The sound model suggested 13; Claude looked at the film's frames at each one and kept 10, dropped 3 the picture did not support, and reworded one (the model heard an "explosion" where the picture shows a rocket's engines firing, right after "We have main engine start"). Nobody has checked them by ear. In SRT, WebVTT, iTT and SCC, with `Filmhub check.txt` (follows every Filmhub caption rule a program can check) and `qc_report.html`, the page a client gets. `tears_of_steel.en.sdh.streaming-style.srt` is the same file before it was put into Filmhub's style. |

**Honest accuracy.** Compared with the film's official English subtitles, about
1 word in 15 to 20 was misheard by the machine, nearly all in shouted lines over
music and explosions; most of those words are on the "unsure" list. Names are
spelled by sound ("Tom" for the character Thom), so a character list from the
client helps. Two people speaking in one subtitle are not detected automatically (Claude split the one case here).
A final watch-through by a person is still needed before delivery.

## Older examples (breakdowns, coverage, storyboards; no longer the focus)

Two scripts run through every service. Source files are in [`../samples/`](../samples/).

### The Tell-Tale Heart (short scene, public domain)

| Folder | What's in it |
|---|---|
| `tell_tale_heart/breakdown/` | `breakdown.html` (open in a browser): stripboard, draft schedule and colour-coded breakdown sheets, reviewed by Claude. Also CSV and Markdown versions. |
| `tell_tale_heart/subtitles/` | `qc_report.md`: the original English file had 8 problems. `tell_tale_heart.en.fixed.srt` after automatic fixes plus one line condensed by Claude (`qc_en_final/`: PASS). `tell_tale_heart.es.srt`: Spanish translation made through the worksheet (`qc_es/`: PASS). |
| `tell_tale_heart/coverage/` | `coverage.md`: the finished reader's report. `coverage_stats.md`: the numbers. |
| `tell_tale_heart/storyboard/` | `shotlist.json`: one prompt per panel, ready for fal.ai once a key is added. |

### Low Tide (original 12-scene crime thriller, written as a hard test)

The script has numbered scenes, side-by-side dialogue, a filtered voice-over,
off-screen lines, a car stunt with a cliff-edge rig, a drone VFX shot, dawn scenes,
reporters and police extras, a collie, a shotgun, rain and wind effects. It is
supplied as Fountain and as PDF; both give the same breakdown and schedule.

| Folder | What's in it |
|---|---|
| `low_tide/breakdown/` | Reviewed breakdown and a 3-day draft schedule: one day block (boat, police station), then two night blocks, with the dawn scenes at the end of their night and the car stunt on its own night. |
| `low_tide/subtitles/` | `qc_report.md`: the English file had 17 planted problems (bad gaps, overlap, out-of-order and empty subtitles, 3-line and over-long lines, too fast, too long on screen, two-speaker format). After automatic fixes and three lines condensed by Claude: `qc_en_final/` PASS. Spanish translation `low_tide.es.srt`: `qc_es/` PASS. |
| `low_tide/coverage/` | `coverage.md`: finished reader's report (CONSIDER, as a series cold open). `coverage.html`: the same as the page a client gets. |
| `low_tide/storyboard/` | `shotlist.json`: 24 panels with prompts rewritten by Claude (lens, framing, light, the same description of each character in every panel). About 60 US cents to generate with fal.ai. |
