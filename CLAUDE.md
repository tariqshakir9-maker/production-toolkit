# How Claude runs this toolkit

The owner (riq) is not technical. Claude does all the work and reports back in
plain English, attaching the finished files. Never ask riq to run commands.

Setup each session: `pip install -r requirements.txt` (ffmpeg must be installed).
Client material goes in `input/`, results in `output/` (both git-ignored).

## Service workflows

Services riq offers: **subtitles** (from the video, QC, SDH, translation) and, since
2026-12-10, **script breakdown, shooting schedule / Day Out of Days and coverage**.
Storyboards still work but are not offered; leave them be.

**Windows app (Scriptline; called Production Toolkit until v1.2, and the repository still is)**: `toolkit/gui.py` (window, two tabs), `toolkit/job.py`
(whole subtitle job), `toolkit/review.py` (Claude subtitle review via API),
`toolkit/script_job.py` (breakdown + Claude check, schedule, DOOD, xlsx, coverage).
The look is all the app's own (riq: "I don't want it to even look like Windows"): `toolkit/chrome.py`
takes the Windows frame off and the app draws its title bar, buttons and pop-ups (`dialog/ask/tell`
in gui.py; never use `messagebox`). `toolkit/art.py` draws every picture (light behind the title and
rail, glowing buttons, drop areas, the opening splash); colours are in `toolkit/brand.py`, which also
re-tints the Sun Valley theme to midnight (bump `LOOK` there when that recolouring changes). The installer is a borderless window made of pictures drawn by
`app/installer_art.py` and driven by `app/installer.iss`. To see either on real Windows from a cloud
session, push to a `claude/` branch: the `gui-preview` and `installer-preview` workflows print
screenshots into their logs (base64 between `NAME_PNG_BASE64_START/END`).
**Mac app**: the same code, built by the `mac-app` workflow on an Apple-chip runner into
`Scriptline-Mac.dmg` (`app/mac/`: test clip, pictures, disk image picture and check). On a Mac the
window keeps the Mac's own title bar (the custom frame in `chrome.py` is Windows only), ffmpeg comes
from the `imageio-ffmpeg` package (there is no ffprobe: `media.py` reads the video with PyAV instead),
settings live in `~/Library/Application Support/Scriptline` and the key in the Keychain. The app has no
Apple Developer ID, so a Mac asks before first opening it (steps in INSTALL.md); removing that needs
Apple's developer programme (99 dollars a year), which is riq's call. Push a change under `app/mac/`
to a `claude/` branch to build and see pictures (`MAC..._PNG_BASE64_START/END` in the log). GitHub has
been short of Mac machines since November 2026 (a job waits 15 minutes and is cancelled unstarted), so
`mac-app.yml` tries `mac-build.yml` again by itself, up to 16 times, 10 minutes apart: look for the
try that ran.
To release: a tag `vX.Y.Z` starts the windows-app and mac-app workflows, which build, self-test both
tabs and attach `Scriptline-Setup.exe` and `Scriptline-Mac.dmg` to the release. Cloud sessions cannot push
tags or create releases, so give riq the prefilled link
`https://github.com/tariqshakir9-maker/production-toolkit/releases/new?tag=vX.Y.Z&target=main&title=Scriptline+vX.Y.Z`
(one click on Publish release); the installer appears on it about 10 minutes later.
The download links people have are the always-latest ones (`releases/latest/download/<file>`), so a
version must not become the latest release before both files are on it. When the Mac build may be
slow, add `&prerelease=1` to that link; afterwards the `make-live` workflow (`app/make_live.sh`)
makes the version the latest release and checks both links. If the version still has no Mac file, it
first copies in the Mac file of the version that is live and says so in the release notes; run it
once more after the real Mac build lands and the note comes off. It acts only on riq's own click
(Actions > make-live > Run workflow, with the version; or merging a change to it into main) and only
rehearses on a pull request. Cloud sessions are not allowed to change releases: never start that job
from a session.

**Subtitles from a video** (the main job)
1. `python -m toolkit subs-from-video input/<video> -l <lang> -o output/<job>` (add
   `--sdh` for the deaf and hard of hearing version, `--kids` for children's content).
   First run downloads the Whisper and sound models from huggingface.co; the
   environment must allow huggingface.co, cdn-lfs.huggingface.co,
   cas-bridge.xethub.hf.co, cas-server.xethub.hf.co and us.aws.cdn.hf.co.
   Re-runs can reuse the words with `--transcript output/<job>/transcript.json`.
2. Read the whole SRT yourself. Fix mishearings that context makes clear, check
   every word in `review.json` (low confidence), spell names from the client's
   character list, and split subtitles where two people speak (dual-speaker format).
   You cannot hear the audio: say which corrections were guesses.
3. SDH: keep, reword or drop each suggested cue (`review.json` → `sound_cues`) and add
   speaker labels. The sound model names effects as well as music (`autosub.SDH_CUES` maps its
   labels to wording; one cue per pause, at the pause's loudest moment), but it guesses: a
   person or Claude decides what stays, and nothing identifies who is speaking.
4. Condense anything QC still lists, then
   `subs-qc <srt> -l <lang> --fix --shots output/<job>/shots.json` until PASS.
5. Translate as below (always pass `--shots` to the target-language QC), then
   `subs-formats <final srt> -l <lang> --fps <fps> -o output/<job>/deliver/<name>.<lang>`
   for SRT, WebVTT, TTML, iTT (Apple) and SCC (broadcast captions; skipped when the language has
   letters SCC cannot show). For Filmhub and the stores it feeds, `subs-filmhub <english sdh srt>
   --fps <fps>` writes a `Filmhub-ready` folder in Filmhub's own caption style (43 characters,
   capitals in brackets for sounds, `NAME:` for speakers) with a `Filmhub check.txt`; the app does
   this by itself after an English SDH job. The rules are in `toolkit/delivery.py` (`FILMHUB`), read
   from help.filmhub.com on 2026-12-14: check the page again before relying on them.
   Every QC run also writes `qc_report.html`, the page to send a client.
6. Tell riq honestly what was checked by machine, what Claude corrected by context,
   and that a person should watch the final file once.
Timing notes: `media.load_audio` pads sound that starts late and `media.picture_clock` reads the
picture's real frame times, so files whose sound or picture starts late, or whose frame rate
varies, stay in sync (`tests/test_sync.py` builds such clips with ffmpeg). A long film is given to
the speech model ten minutes at a time, cut in a quiet moment (`media.pieces`): the whole of a
two-hour film at once needed 8 GB of memory.

**Breakdown**
1. `python -m toolkit breakdown input/<script> -o output/<job>/breakdown`
2. Read the whole script yourself and fix `breakdown.json`: missing props, wardrobe
   changes, makeup continuity, extras counts, stunts/VFX the keywords missed, false
   flags (e.g. a "beetle" that is only a sound). Write synopses as one clear sentence.
   For a PDF script, compare the scene list and dialogue against the PDF itself:
   text extraction can occasionally glue two words together.
3. `python -m toolkit render-breakdown output/<job>/breakdown/breakdown.json --pages-per-day 5`
   (TV drama is often 5–8 pages/day; ask if the client gave a number). This writes the
   stripboard, schedule, Day Out of Days (`day_out_of_days.csv`) and `breakdown.xlsx`.

**Subtitle files from the client (no video)**
1. `subs-qc <file> -l <lang> --fix` on the source language first. Add `--kids` for
   children's content and `--sdh` for SDH files; their reading speeds differ.
   "Style notes" (e.g. unneeded line breaks) do not fail QC but fix them if easy.
2. For anything left in "Still needs attention", condense the text yourself in the
   fixed file (keep meaning, follow the language guide), then re-run QC until PASS.
3. Translation: `subs-export` the clean file, fill every `translation` yourself
   within `max_total_characters` (or `subs-translate` if ANTHROPIC_API_KEY is set),
   `subs-import`, then `subs-qc --fix` in the target language until PASS.
4. Check the current Netflix language guide on the web before delivery; update
   `LANGUAGE_RULES` in `toolkit/subtitles.py` if a number changed.

**Coverage**
1. `python -m toolkit coverage input/<script> -o output/<job>/coverage`
2. Follow `coverage_brief.md` and write `coverage.md` yourself (or it is written
   automatically when ANTHROPIC_API_KEY is set; review it either way). Keep every heading and
   row of the template: budget level, comparable titles (real, produced ones), a verdict on the
   script and one on the writer, "In short", and a line on each lead character.
3. `python -m toolkit coverage-page output/<job>/coverage/coverage.md input/<script>` makes
   `coverage.html`, the page for the client, and says if a part is still missing
   (`coverage.finish` is the check; the app runs it and asks the AI once more for missing parts).
   The title and the writer come from the script's title page (`screenplay.title_page`).

**Storyboards / previs**
1. `shotlist` then improve every prompt in `shotlist.json` (character look, lens,
   framing, lighting, consistent descriptions of recurring characters) before spending.
2. `board` (uses fal.ai only if FAL_KEY is set; otherwise placeholders). Tell riq the
   cost estimate before generating more than ~20 images or any video (FLUX dev is
   about 2.5 US cents per 16:9 panel; check fal.ai pricing for video models).
3. `animatic`, `previs --ids ...`, `assemble` as needed.

**Learning (so the app needs Claude less over time)**
`toolkit/learning.py` turns corrections into lessons; `toolkit/claude_api.py` picks the engine
(Claude, the free AI on the computer, or none). The free AI is the default when no Claude key is
connected: `toolkit/local_ai.py` downloads only the needed parts of Ollama's Windows zip (pinned
`OLLAMA_VERSION`; the NVIDIA libraries only for an NVIDIA card), runs it on its own port (11435),
picks a Qwen 3.5 size for the computer (`MODELS`, `pick`) and downloads it. Small-model rules live
in `claude_api.ask_list/batch/workers`: small batches, a JSON schema, one retry. Cloud sessions
cannot reach ollama.com, so try the real thing with the `free-ai-test` workflow (push to a `claude/`
branch; it prints what the AI wrote into its log) and check there is no newer Ollama or Qwen first. After every job you correct in a chat session, teach the
shipped lessons and commit `toolkit/lessons/claude.json` so the next release knows them:
- breakdown: `python -m toolkit learn-breakdown input/<script> output/<job>/breakdown/breakdown.json --into toolkit/lessons/claude.json`
- subtitles: `python -m toolkit learn-subs <machine draft srt> <final srt> -l <lang> --job <name> --into toolkit/lessons/claude.json`
Never teach from copyrighted test scripts' text beyond these lessons (they hold short item names only).

Always run `python -m pytest -q` after changing code.
