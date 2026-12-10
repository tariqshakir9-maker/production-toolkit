# Production Toolkit for Windows: install and use

One program with two tabs: **Subtitles** (from a video) and **Script breakdown,
schedule & coverage** (from a screenplay).

## Install (once)
1. Download **ProductionToolkit-Setup.exe** from the latest release on GitHub.
2. Double-click it. Windows may say "Windows protected your PC" because the app is
   new and not from a big company: click **More info**, then **Run anyway**.
3. Click through the installer. It adds **Production Toolkit** to the Start menu and the desktop.

## Subtitles
1. Open **Production Toolkit** and stay on the **Subtitles** tab.
2. **Video**: click *Choose...* and pick the film or episode (`.mov`, `.mp4`, `.mxf` and others).
3. **Spoken language**: leave on *Detect automatically*, or pick it.
4. Tick **Also make SDH** for a deaf and hard of hearing version, and **Children's content**
   if it is for kids (slower reading speeds).
5. **Translate into**: tick the languages you need (needs a Claude API key).
6. **Character names**: type the cast's names so they are spelled right (needs a key).
7. **Claude API key**: optional. With it, Claude reviews every line and translates.
   Without it you get the machine draft and its check report.
   Get a key at console.anthropic.com (Settings, API keys). It usually costs a few
   cents to a dollar per episode, depending on length and languages.
8. **Save to**: the folder for the results. Click **Start**.

The first run downloads the speech models (about 2 GB), so it is slower. After that,
expect very roughly 1 to 2 minutes of work for every 5 minutes of video on a normal
laptop, plus a few minutes more for SDH. Keep the window open until it says **Done**.

## What you get
A folder named after the video with:
- the subtitles for each language as `.srt`, `.vtt` and `.ttml` (TTML is what streamers ingest);
- **READ ME FIRST.txt**, saying whether every file passed the checks;
- **QC report** files, one per language;
- **Review notes** (with a key): every change Claude made, with guesses marked *listen*.

Watch the final file once before it goes to a client. The machine can mishear words
shouted over music or action, and Claude cannot hear the audio.

## Script breakdown, schedule and coverage
1. Open the **Script breakdown, schedule & coverage** tab.
2. **Script**: click *Choose...* and pick the screenplay: PDF, Final Draft (`.fdx`), Fountain or text.
3. **Make**: tick the breakdown (with stripboard, shooting schedule and Day Out of Days),
   the coverage, or both.
4. **Pages per shoot day**: TV drama is usually 5 to 8, feature films 2 to 4. Use the
   client's number if they gave one. **Locations per day** limits company moves (3 is normal).
5. **Claude API key** (same box as for subtitles): with it, Claude checks the breakdown
   scene by scene against the script and writes the coverage. Without it you get the
   machine breakdown and the script's numbers only. A feature script usually costs well
   under a few dollars.
6. Click **Start**. Without a key it takes seconds; with a key, a few minutes.

You get a folder named after the script with:
- **Breakdown and schedule.xlsx** for Excel: the coloured stripboard / shooting schedule,
  every scene's breakdown (cast, extras, props, wardrobe, makeup, stunts, effects, vehicles,
  animals, weapons, sound), **Day out of days** (which actor works which shoot day) and the cast list;
- **Breakdown and schedule.html**: the same as a printable page, with a sheet per scene;
- **Coverage.html** (with a key): logline, synopsis, comments, grades and a
  PASS / CONSIDER / RECOMMEND verdict, plus the script's numbers;
- **Breakdown review notes.txt** (with a key): what Claude corrected;
- **READ ME FIRST.txt**.

The schedule is a first draft for the 1st AD: it does not know actor availability,
location access or weather.

## If something goes wrong
The window shows what happened, and the details are saved in
`%APPDATA%\ProductionToolkit\last_error.txt`. Send that file to Claude.
