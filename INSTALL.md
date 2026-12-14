# Scriptline for Windows and Mac: install and use

One program with two tabs: **Subtitles** (from a video) and **Script breakdown,
schedule & coverage** (from a screenplay).

## Install on Windows (once)
1. Download **Scriptline-Setup.exe** from the latest release on GitHub.
2. Double-click it. Windows may say "Windows protected your PC" because the app is
   new and not from a big company: click **More info**, then **Run anyway**.
3. Press **Install**, then **Open Scriptline** when it finishes. It adds **Scriptline**
   to the Start menu and the desktop.

## Install on a Mac (once)
For Macs with an Apple chip (M1 or newer, which is every Mac sold since 2020-2021) running
macOS 14 (Sonoma) or newer.
1. Download **Scriptline-Mac.dmg** from the latest release on GitHub and double-click it.
2. In the window that opens, drag **Scriptline** onto **Applications**.
3. Open **Scriptline** from Applications (or Launchpad). The first time, the Mac says it
   *could not verify* the app, because it is new and not yet registered with Apple. Press
   **Done**, then open **System Settings > Privacy & Security**, scroll down to *Security*
   and press **Open Anyway** next to the line about Scriptline. Press **Open Anyway** once
   more and type the Mac's password. This is needed only once.
4. If the Mac instead says the app *is damaged and should be moved to the Trash*, it is not
   damaged: it is the same check, worded differently on some Macs. Open **Terminal**, paste
   `xattr -dr com.apple.quarantine /Applications/Scriptline.app`, press Return, and open
   Scriptline again.

On a Mac the Claude key is kept in the Mac's Keychain, the shortcuts use the Command key
instead of Ctrl, and the app's own files are in `~/Library/Application Support/Scriptline`
(where this guide says `%APPDATA%\Scriptline`).

## Subtitles
1. Open **Scriptline** and stay on the **Subtitles** tab.
2. **Video**: click *Choose...* and pick the film or episode (`.mov`, `.mp4`, `.mxf` and others).
3. **Spoken language**: leave on *Detect automatically*, or pick it.
4. Tick **Also make SDH** for a deaf and hard of hearing version, and **Children's content**
   if it is for kids (slower reading speeds).
5. **Translate into**: tick the languages you need (needs Claude or the free AI).
6. **Character names**: type the cast's names so they are spelled right (needs Claude or the free AI).
7. **Connect Claude** (one time, under Settings): press **Get my key**, create a key on the
   page that opens (name it Scriptline), copy it, then press **Paste key**. The app
   checks it, keeps it in Windows Credential Manager and switches to Claude; it never asks
   again. Usage comes out of your Claude account's API credit (Max plans include monthly
   credit). No Claude account? Press **Set up free AI** instead: see *Thinking engine* below.
8. **Save to**: the folder for the results. Click **Start**.

The first run downloads the speech models (about 2 GB), so it is slower. After that,
expect very roughly 1 to 2 minutes of work for every 5 minutes of video on a normal
laptop, plus a few minutes more for SDH. Keep the window open until it says **Done**.

## What you get
A folder named after the video with:
- the subtitles for each language as `.srt`, `.vtt`, `.ttml` (what streamers ingest), `.itt` (Apple) and,
  for Western European languages, `.scc` (US broadcast captions);
- with SDH ticked on an English film, a `Filmhub-ready` folder: the English SDH file in the style Filmhub
  asks for, with a check sheet against Filmhub's own caption rules. For a film in another language, tick
  SDH and also add English under the languages (this needs Claude or the free AI): the stores ask for
  English SDH with every film;
- **READ ME FIRST.txt**, saying whether every file passed the checks;
- **QC report** files, one per language;
- **Review notes** (with a key): every change Claude made, with guesses marked *listen*.

Watch the final file once before it goes to a client. The machine can mishear words
shouted over music or action, and Claude cannot hear the audio.

## Thinking engine and learning
At the bottom of the window, **Thinking engine** chooses who does the reviewing and writing:
- **Claude** (best): needs the Claude API key. A feature script or an episode usually costs well
  under a few dollars.
- **Free AI on this computer** (no account, no cost, works offline): press **Set up free AI**
  once, on the first-start screen or under Settings. The app downloads it by itself (about
  3.4 GB on most computers, more with an NVIDIA graphics card, which makes it much faster) and
  from then on it just works. It is the engine the app uses when no Claude key is connected.
  It is slower and less sharp than Claude, so check its work. Remove it again under Settings.
- **None**: the machine drafts only.

**The app learns.** Every time Claude corrects a breakdown or a subtitle draft, the app saves
what was wrong and fixes it by itself next time, whatever engine you choose. You can teach it
too: correct the *Breakdown* tab of a results Excel file, then click **Teach from my
corrections...** on the Scripts tab and choose that results folder. A lesson is only used once
it has been seen at least twice, so one odd correction never changes later jobs. Lessons are
kept in `%APPDATA%\Scriptline\lessons`, and each new version of the app ships with
the lessons Claude has learned on our own jobs.

## Script breakdown, schedule and coverage
1. Open the **Script breakdown, schedule & coverage** tab.
2. **Script**: click *Choose...* and pick the screenplay: PDF, Final Draft (`.fdx`), Fountain or text.
3. **Make**: tick the breakdown (with stripboard, shooting schedule and Day Out of Days),
   the coverage, or both.
4. **Pages per shoot day**: TV drama is usually 5 to 8, feature films 2 to 4. Use the
   client's number if they gave one. **Locations per day** limits company moves (3 is normal).
5. **Thinking engine**: Claude or the free AI checks the breakdown scene by scene against
   the script and writes the coverage. With *None* you get the machine breakdown (plus learned
   lessons) and the script's numbers only.
6. Click **Start**. With no engine it takes seconds; with Claude, a few minutes.

You get a folder named after the script with:
- **Breakdown and schedule.xlsx** for Excel: the coloured stripboard / shooting schedule,
  every scene's breakdown (cast, extras, props, wardrobe, makeup, stunts, effects, vehicles,
  animals, weapons, sound), **Day out of days** (which actor works which shoot day) and the cast list;
- **Breakdown and schedule.html**: the same as a printable page, with a sheet per scene;
- **Coverage.html** (with Claude or the free AI): a page for the client with the verdict on the
  script and on the writer (PASS / CONSIDER / RECOMMEND) at the top, then the logline, a short
  summary, synopsis, characters, comments, grades, budget level, comparable titles and the script's
  numbers. If the AI left a part out, the page says which at the top;
- **Breakdown notes.txt**: what Claude corrected and which learned lessons were applied;
- **READ ME FIRST.txt**.

The schedule is a first draft for the 1st AD: it does not know actor availability,
location access or weather.

## If something goes wrong
The window shows what happened, and the details are saved in
`%APPDATA%\Scriptline\last_error.txt`. Send that file to Claude.

## Handy extras

- **Several files at once**: choose or drop several videos or scripts; they run one after
  another with the same settings, and each appears under **Recent jobs**.
- **Shortcuts**: Ctrl+O choose a file, Ctrl+Enter start, Ctrl+1/2/3 switch pages.
- **Cancel** stops a job straight away; files already written are kept.
- Running a script again keeps a copy of a workbook you corrected by hand.
- Each results folder has `working files/Activity log.txt` if something needs explaining.
