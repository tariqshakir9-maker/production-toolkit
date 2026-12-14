"""Timelines an editor can open and polish: Final Cut Pro 7 XML, CMX3600 EDL and OpenTimelineIO.

The trailer engine keeps its cut as a plain dict, so it can be saved as JSON:

    {"name": "Tears of Steel - Trailer", "fps": 24, "ntsc": False, "width": 1920, "height": 1080,
     "duration": 1673,                      # frames, including black at the head and tail
     "video": [event, ...],                 # V1, in record order, never overlapping; gaps are black
     "audio": [[event, ...], ...],          # stereo tracks: A1-A2, A3-A4, ... in the editing program
     "markers": [{"frame": 300, "name": "Music in", "note": "..."}]}

    event = {"name": "Shot 31", "kind": "film" or "card", "file": "C:/Users/Ana/Films/Film.mov",
             "src_in": 1680, "src_out": 1727,  # frames into the media, src_out exclusive
             "rec_in": 14,                     # where it starts on the timeline
             "media_frames": 17620, "media_width": 1920, "media_height": 800,
             "fit": "fit" or "fill",           # video only: letterbox (default) or crop to fill
             "gain_db": 2.5, "fade_in": 0, "fade_out": 2,   # audio only, all optional
             "media_tc_start": 0}              # optional: the file's own first timecode, in frames

All numbers are frames at the sequence rate. `ntsc` means the real rate is fps * 1000 / 1001.

Only the standard library is used (the Windows app is frozen with PyInstaller). Choices that matter
for a clean import, and why:
  * FCP7 XML is written the way Premiere Pro writes it (xmeml version 4, each file defined once and
    then referenced by id, stereo as an "exploded" pair of tracks, file://localhost/C%3a/... paths),
    because Premiere and DaVinci Resolve both read that dialect every day.
  * Clip gain is the Audio Levels filter (linear, 1.0 = 0 dB). Fades are level keyframes counted in
    source frames, not audio transitions: Resolve's manual lists audio transitions from FCP7 XML as
    not imported, and keyframes still work where two clips touch.
  * The tail black cannot be held by an XML without fake media, so the sequence carries the full
    <duration> and In/Out points over the whole length.
  * EDL events use the AX reel with "* FROM CLIP NAME:" set to the file name (what Premiere relinks
    by), and BL events for every stretch of black so the total length survives.
  * OTIO is written by hand (Clip.2 needs OpenTimelineIO 0.15 or later; Resolve has read OTIO since
    18.5). Media paths there are plain paths, the way Resolve itself writes them.
"""
from __future__ import annotations

import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote, unquote

__all__ = [
    "check", "compare", "frames_to_tc", "is_drop_frame", "read_edl", "read_fcp7_xml", "tc_to_frames",
    "write_edl", "write_fcp7_xml", "write_otio",
]

NTSC_BASES = (24, 30, 48, 60, 120)   # timebases that have a 1000/1001 ("NTSC") version
PREMIERE_MAX_GAIN_DB = 6.0           # Premiere Pro's clip volume cannot go higher than this
FCP_MAX_LEVEL = 3.98109              # +12 dB, the top of Final Cut's Audio Levels range
SILENCE_DB = -96.0                   # what a level of zero is read back as
PPRO_TICKS_PER_SECOND = 254016000000 # Premiere's own time unit (pproTicks, cutPointTicks)
CARD_NOTE = "cutline:card"           # log note on title cards, so they are known again on reading
CARD_LABEL = "Mango"                 # label colour on title cards, so an editor sees them at a glance
EDL_MAX_EVENTS = 999                 # CMX3600 numbers events with three digits

_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TIMECODE = re.compile(r"\s*(\d{1,3})[:;.](\d{2})[:;.](\d{2})([:;.])(\d{2,3})\s*")


# --------------------------------------------------------------------------------------------- timecode

def is_drop_frame(fps: int, ntsc: bool) -> bool:
    """Drop-frame timecode only makes sense at 29.97 and 59.94, where it keeps the clock in step."""
    return bool(ntsc) and int(fps) in (30, 60)


def frames_to_tc(frames: int, fps: int, drop: bool = False) -> str:
    """Frame count to HH:MM:SS:FF (HH:MM:SS;FF for drop frame). Wraps at 24 hours like a real clock."""
    fps, frames = int(fps), int(frames)
    if fps <= 0 or frames < 0:
        raise ValueError(f"cannot write timecode for frame {frames} at {fps} frames a second")
    if drop:
        if fps % 30:
            raise ValueError("drop-frame timecode exists only at 30 and 60 frames a second")
        skip = fps // 15                      # 2 frame numbers skipped a minute at 30, 4 at 60
        per_ten = fps * 600 - skip * 9        # real frames in ten minutes
        per_one = fps * 60 - skip             # real frames in a minute that skips
        frames %= per_ten * 144
        tens, rest = divmod(frames, per_ten)
        frames += skip * 9 * tens
        if rest > skip:
            frames += skip * ((rest - skip) // per_one)
    else:
        frames %= fps * 86400
    seconds, ff = divmod(frames, fps)
    sep = ";" if drop else ":"
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}{sep}{ff:02d}"


def tc_to_frames(tc: str, fps: int, drop: bool | None = None) -> int:
    """HH:MM:SS:FF to a frame count. A ';' marks drop frame unless `drop` says otherwise."""
    match = _TIMECODE.fullmatch(str(tc))
    if not match:
        raise ValueError(f"not a timecode: {tc!r}")
    fps = int(fps)
    hh, mm, ss, ff = int(match[1]), int(match[2]), int(match[3]), int(match[5])
    if drop is None:
        drop = ";" in str(tc)
    if mm > 59 or ss > 59 or ff >= fps:
        raise ValueError(f"timecode {tc!r} is out of range at {fps} frames a second")
    frames = (hh * 3600 + mm * 60 + ss) * fps + ff
    if drop:
        if fps % 30:
            raise ValueError("drop-frame timecode exists only at 30 and 60 frames a second")
        minutes = hh * 60 + mm
        frames -= (fps // 15) * (minutes - minutes // 10)
    return frames


# ---------------------------------------------------------------------------------------------- helpers

def _is_frame(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and value.is_integer()


def _length(event: dict) -> int:
    return int(event["src_out"]) - int(event["src_in"])


def _rec_out(event: dict) -> int:
    return int(event["rec_in"]) + _length(event)


def _real_rate(fps: int, ntsc: bool) -> float:
    return fps * 1000 / 1001 if ntsc else float(fps)


def _one_line(text: object) -> str:
    """Text safe for one XML element or EDL comment: no control characters, no line breaks."""
    return " ".join(_CONTROL.sub(" ", str(text)).split())


def _number(value: float) -> str:
    """A tidy decimal: 100 rather than 100.000000, 56.25 rather than 56.250000."""
    text = f"{float(value):.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _slashes(path: object) -> str:
    return str(path).replace("\\", "/")


def _is_absolute(path: str) -> bool:
    text = _slashes(path)
    return bool(_DRIVE.match(text)) or text.startswith("/")


def _path_to_url(path: str) -> str:
    """A media path as the file URL Premiere writes: file://localhost/C%3a/Users/Ana%20Mar%C3%ADa/..."""
    text = _slashes(path)
    if _DRIVE.match(text):
        return "file://localhost/" + text[0] + "%3a" + quote(text[2:], safe="/")
    if text.startswith("//"):                                  # \\server\share\film.mov
        host, _, rest = text[2:].partition("/")
        return "file://" + quote(host, safe="") + "/" + quote(rest, safe="/")
    if text.startswith("/"):
        return "file://localhost" + quote(text, safe="/")
    raise ValueError(f"not an absolute path: {path}")


def _url_to_path(url: str) -> str:
    """A pathurl or target_url back to a path with forward slashes (C:/..., //server/..., /Users/...)."""
    text = (url or "").strip()
    if text[:5].lower() == "file:":
        rest = text[5:]
        if rest.startswith("//"):
            host, sep, tail = rest[2:].partition("/")
            path = unquote(sep + tail)
            if host and host.lower() != "localhost":
                path = "//" + unquote(host) + path
        else:
            path = unquote(rest)
    else:
        path = text
    path = path.replace("\\", "/")
    drive = re.match(r"^/*([A-Za-z])[:|](/.*)?$", path)
    if drive:                                                  # /C:/..., C:/..., or the old C|/ form
        return drive[1] + ":" + (drive[2] or "/")
    if path.startswith("///"):                                 # file://localhost/%5c%5cserver%5cshare
        return "//" + path.lstrip("/")
    return path


def _native_path(path: str) -> str:
    """A plain path in the style of its own system (backslashes for Windows), as Resolve writes it."""
    text = _slashes(path)
    if _DRIVE.match(text) or text.startswith("//"):
        return text.replace("/", "\\")
    return text


def _norm_path(path: str) -> str:
    text = _url_to_path(str(path)) if str(path)[:5].lower() == "file:" else _slashes(path)
    return text.casefold() if (_DRIVE.match(text) or text.startswith("//")) else text


def _base_name(path: str) -> str:
    return _norm_path(path).rstrip("/").rsplit("/", 1)[-1].casefold()


def _same_file(a: str, b: str) -> bool:
    """Same media, even when the editor's copy sits in another folder or on another drive."""
    return _norm_path(a) == _norm_path(b) or _base_name(a) == _base_name(b)


def _audio_tracks(tl: dict) -> list[list[dict]]:
    return [list(track or []) for track in (tl.get("audio") or [])]


# ------------------------------------------------------------------------------------------------ check

def check(tl: dict) -> list[str]:
    """Problems that would break an import or a cut, in plain English; [] when the timeline is fine.

    Catches overlaps and events out of record order, zero or negative lengths, sources past the end of
    their media, missing names or files, relative paths, a duration shorter than the last event, fades
    longer than their clip, and gains above +6 dB (Premiere Pro's clip volume stops there).
    """
    if not isinstance(tl, dict):
        return ["the timeline is not a dictionary"]
    problems: list[str] = []
    add = problems.append
    name = tl.get("name")
    if not isinstance(name, str) or not name.strip():
        add("the timeline has no name")
    fps = tl.get("fps")
    fps_ok = isinstance(fps, int) and not isinstance(fps, bool) and fps > 0
    if not fps_ok:
        add(f"fps must be a whole number above 0 (it is {fps!r})")
    ntsc = tl.get("ntsc", False)
    if not isinstance(ntsc, bool):
        add(f"ntsc must be True or False (it is {ntsc!r})")
    elif ntsc and fps_ok and fps not in NTSC_BASES:
        add(f"ntsc is set but {fps} has no NTSC version (24, 30, 48, 60 or 120 do)")
    for key in ("width", "height"):
        value = tl.get(key)
        if not (_is_frame(value) and value > 0):
            add(f"{key} must be a whole number of pixels above 0 (it is {value!r})")
    duration = tl.get("duration")
    duration_ok = _is_frame(duration) and duration > 0
    if not duration_ok:
        add(f"duration must be a whole number of frames above 0 (it is {duration!r})")
    video = tl.get("video")
    if not isinstance(video, list):
        add("video must be a list of events")
        video = []
    audio = tl.get("audio", [])
    if not isinstance(audio, list) or not all(isinstance(t, list) for t in audio):
        add("audio must be a list of tracks, each a list of events")
        audio = []
    last = _check_track("video", video, False, problems)
    for number, track in enumerate(audio, 1):
        last = max(last, _check_track(f"audio track A{number}", track, True, problems))
    _check_files(video + [e for t in audio for e in t], problems)
    if duration_ok and last > duration:
        add(f"duration {int(duration)} is shorter than the last event, which ends at frame {last}")
    markers = tl.get("markers", [])
    if not isinstance(markers, list):
        add("markers must be a list")
        markers = []
    for number, marker in enumerate(markers, 1):
        if not isinstance(marker, dict):
            add(f"marker {number} is not a dictionary")
            continue
        frame = marker.get("frame")
        if not _is_frame(frame) or frame < 0 or (duration_ok and frame > duration):
            add(f"marker {number} is not on the timeline (frame {frame!r})")
        if not isinstance(marker.get("name"), str) or not marker["name"].strip():
            add(f"marker {number} has no name")
    return problems


def _check_track(label: str, events: list, is_audio: bool, problems: list[str]) -> int:
    """Checks one track's events and returns the frame where the last one ends."""
    add = problems.append
    last_end = 0
    previous: tuple[int, int] | None = None          # (rec_in, end) of the event before
    for number, event in enumerate(events, 1):
        tag = f"{label} event {number}"
        if not isinstance(event, dict):
            add(f"{tag} is not a dictionary")
            continue
        name = event.get("name")
        if not isinstance(name, str) or not name.strip():
            add(f"{tag} has no name")
        else:
            tag = f'{tag} ("{_one_line(name)}")'
        if event.get("kind", "film") not in ("film", "card"):
            add(f"{tag}: kind must be 'film' or 'card' (it is {event.get('kind')!r})")
        file = event.get("file")
        if not isinstance(file, str) or not file.strip():
            add(f"{tag} has no media file")
        elif _CONTROL.search(file):
            add(f"{tag}: the media path has control characters in it")
        elif not _is_absolute(file):
            add(f"{tag}: the media path {file!r} is not absolute, so an editing program could not find it")
        if not all(_is_frame(event.get(key)) for key in ("src_in", "src_out", "rec_in")):
            add(f"{tag}: src_in, src_out and rec_in must all be whole frame numbers")
            continue
        src_in, src_out, rec_in = int(event["src_in"]), int(event["src_out"]), int(event["rec_in"])
        if src_in < 0:
            add(f"{tag} starts before the beginning of its media (src_in {src_in})")
        if rec_in < 0:
            add(f"{tag} starts before the beginning of the timeline (rec_in {rec_in})")
        if src_out <= src_in:
            add(f"{tag} has no length (src_out {src_out} is not after src_in {src_in})")
            continue
        media = event.get("media_frames")
        if media is not None:
            if not (_is_frame(media) and media > 0):
                add(f"{tag}: media_frames must be a whole number above 0 (it is {media!r})")
            elif src_out > media:
                add(f"{tag}: src_out {src_out} is past the end of the media ({int(media)} frames)")
        start_tc = event.get("media_tc_start", 0)
        if not (_is_frame(start_tc) and start_tc >= 0):
            add(f"{tag}: media_tc_start must be a whole number of frames, 0 or more")
        for key in ("media_width", "media_height"):
            value = event.get(key)
            if value is not None and not (_is_frame(value) and value > 0):
                add(f"{tag}: {key} must be a whole number of pixels above 0 (it is {value!r})")
        if not is_audio and event.get("fit", "fit") not in ("fit", "fill"):
            add(f"{tag}: fit must be 'fit' or 'fill' (it is {event.get('fit')!r})")
        if is_audio:
            gain = event.get("gain_db", 0.0)
            if isinstance(gain, bool) or not isinstance(gain, (int, float)) or not math.isfinite(gain):
                add(f"{tag}: gain_db must be a number (it is {gain!r})")
            elif gain > PREMIERE_MAX_GAIN_DB:
                add(f"{tag}: gain {gain:+.1f} dB is above +6 dB, the most Premiere Pro's clip volume allows")
            fades = [event.get("fade_in", 0), event.get("fade_out", 0)]
            if not all(_is_frame(f) and f >= 0 for f in fades):
                add(f"{tag}: fade_in and fade_out must be whole numbers of frames, 0 or more")
            elif sum(int(f) for f in fades) > src_out - src_in:
                add(f"{tag}: its fades ({int(fades[0])} + {int(fades[1])} frames) are longer than the clip "
                    f"({src_out - src_in} frames)")
        end = rec_in + (src_out - src_in)
        if previous is not None:
            if rec_in < previous[0]:
                add(f"{tag} starts at frame {rec_in}, before the event listed ahead of it; "
                    "events must be in record order")
            elif rec_in < previous[1]:
                add(f"{tag} overlaps the event before it (it starts at frame {rec_in}, "
                    f"the one before ends at {previous[1]})")
        previous = (rec_in, max(end, previous[1] if previous else end))
        last_end = max(last_end, end)
    return last_end


def _check_files(events: list, problems: list[str]) -> None:
    """One file has one picture size and one start timecode, whichever events use it."""
    seen: dict[str, dict] = {}
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("file"), str):
            continue
        known = seen.setdefault(_norm_path(event["file"]), {})
        for key in ("media_width", "media_height", "media_tc_start"):
            value = event.get(key, 0 if key == "media_tc_start" else None)
            if value is None:
                continue
            if known.setdefault(key, value) != value:
                problems.append(f"{event['file']} is given two different {key} values ({known[key]} and {value})")
                known[key] = value


def _require_ok(tl: dict) -> None:
    problems = check(tl)
    if problems:
        raise ValueError("the timeline cannot be written:\n- " + "\n- ".join(problems))


def _output(path: str | Path, text: str) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(text.encode("utf-8"))
    return out


# ------------------------------------------------------------------------------------- FCP7 XML: write

def _sub(parent: ET.Element, tag: str, text: object = None, **attrib: str) -> ET.Element:
    element = ET.SubElement(parent, tag, attrib)
    if text is not None:
        element.text = str(text)
    return element


def _rate_element(parent: ET.Element, fps: int, ntsc: bool) -> None:
    rate = _sub(parent, "rate")
    _sub(rate, "timebase", fps)
    _sub(rate, "ntsc", "TRUE" if ntsc else "FALSE")


def _timecode_element(parent: ET.Element, frame: int, fps: int, ntsc: bool) -> None:
    drop = is_drop_frame(fps, ntsc)
    timecode = _sub(parent, "timecode")
    _rate_element(timecode, fps, ntsc)
    _sub(timecode, "string", frames_to_tc(frame, fps, drop))
    _sub(timecode, "frame", frame)
    _sub(timecode, "displayformat", "DF" if drop else "NDF")


def _fit_scale(fit: str, media_w: int, media_h: int, seq_w: int, seq_h: int) -> float:
    """Basic Motion scale in percent of the media's own pixels: whole picture visible, or frame filled."""
    across, down = seq_w / media_w, seq_h / media_h
    return 100.0 * (max(across, down) if fit == "fill" else min(across, down))


def _motion_filter(parent: ET.Element, scale: float) -> None:
    """Basic Motion with only scale and a centred position (0, 0 is the middle of the frame), so there
    is nothing else for an importer to misread."""
    effect = _sub(_sub(parent, "filter"), "effect")
    _sub(effect, "name", "Basic Motion")
    _sub(effect, "effectid", "basic")
    _sub(effect, "effectcategory", "motion")
    _sub(effect, "effecttype", "motion")
    _sub(effect, "mediatype", "video")
    parameter = _sub(effect, "parameter")
    _sub(parameter, "parameterid", "scale")
    _sub(parameter, "name", "Scale")
    _sub(parameter, "valuemin", 0)
    _sub(parameter, "valuemax", 1000)
    _sub(parameter, "value", _number(scale))
    parameter = _sub(effect, "parameter")
    _sub(parameter, "parameterid", "center")
    _sub(parameter, "name", "Center")
    value = _sub(parameter, "value")
    _sub(value, "horiz", 0)
    _sub(value, "vert", 0)


def _level_keys(event: dict) -> tuple[float, list[tuple[int, float]]]:
    """(steady linear level, keyframes) for an audio event; keyframes are in source frames like in/out."""
    level = min(10 ** (float(event.get("gain_db", 0.0)) / 20), FCP_MAX_LEVEL)
    src_in, src_out = int(event["src_in"]), int(event["src_out"])
    fade_in, fade_out = int(event.get("fade_in", 0) or 0), int(event.get("fade_out", 0) or 0)
    keys: dict[int, float] = {}
    if fade_in:
        keys[src_in] = 0.0
        keys[src_in + fade_in] = level
    if fade_out:
        keys.setdefault(src_out - fade_out, level)
        keys[src_out] = 0.0
    return level, sorted(keys.items())


def _levels_filter(parent: ET.Element, event: dict) -> None:
    level, keys = _level_keys(event)
    effect = _sub(_sub(parent, "filter"), "effect")
    _sub(effect, "name", "Audio Levels")
    _sub(effect, "effectid", "audiolevels")
    _sub(effect, "effectcategory", "audiolevels")
    _sub(effect, "effecttype", "audiolevels")
    _sub(effect, "mediatype", "audio")
    parameter = _sub(effect, "parameter")
    _sub(parameter, "parameterid", "level")
    _sub(parameter, "name", "Level")
    _sub(parameter, "valuemin", 0)
    _sub(parameter, "valuemax", _number(FCP_MAX_LEVEL))
    _sub(parameter, "value", _number(level))
    for when, value in keys:
        keyframe = _sub(parameter, "keyframe")
        _sub(keyframe, "when", when)
        _sub(keyframe, "value", _number(value))


def _card_marks(parent: ET.Element) -> None:
    info = _sub(parent, "logginginfo")
    _sub(info, "description", "Title card")
    _sub(info, "scene", "")
    _sub(info, "shottake", "")
    _sub(info, "lognote", CARD_NOTE)
    _sub(_sub(parent, "labels"), "label2", CARD_LABEL)


def _in_sync(video: dict, sound: dict) -> bool:
    """Picture and sound from the same moment of the same file, so they should move together."""
    return (_norm_path(video["file"]) == _norm_path(sound["file"])
            and int(video["src_in"]) - int(video["rec_in"]) == int(sound["src_in"]) - int(sound["rec_in"])
            and int(sound["rec_in"]) < _rec_out(video) and int(video["rec_in"]) < _rec_out(sound))


def write_fcp7_xml(tl: dict, path: str | Path) -> Path:
    """Final Cut Pro 7 XML (xmeml) that imports into Premiere Pro and DaVinci Resolve.

    One sequence: V1, then each stereo track as a pair of audio tracks (left and right, linked as a
    stereo pair, Premiere's "exploded" layout). Each media file is defined once and then referenced by
    id; paths are proper file URLs; gaps stay empty. Picture is scaled with Basic Motion so 1920x800
    media letterboxes ("fit") or crops to fill ("fill", for the tall phone cut). Clip gain is Audio
    Levels, fades are level keyframes, sync picture and sound are linked, title cards carry a label
    colour. Raises ValueError if `check` finds problems, so a broken cut is never written.
    """
    _require_ok(tl)
    fps, ntsc = int(tl["fps"]), bool(tl.get("ntsc", False))
    seq_w, seq_h = int(tl["width"]), int(tl["height"])
    duration = int(tl["duration"])
    video = list(tl.get("video") or [])
    audio = _audio_tracks(tl)

    # every file once: what it holds and how long it is, known before the first definition is written
    files: dict[str, dict] = {}

    def register(event: dict, picture: bool) -> None:
        key = _norm_path(event["file"])
        info = files.setdefault(key, {"id": f"file-{len(files) + 1}", "path": event["file"], "frames": 0,
                                      "video": False, "audio": False, "width": None, "height": None,
                                      "tc": int(event.get("media_tc_start", 0) or 0), "written": False})
        info["frames"] = max(info["frames"], int(event.get("media_frames") or event["src_out"]))
        if picture:
            info["video"] = True
            info["width"] = info["width"] or event.get("media_width")
            info["height"] = info["height"] or event.get("media_height")
        else:
            info["audio"] = True

    for event in video:
        register(event, True)
    for track in audio:
        for event in track:
            register(event, False)

    # clip ids in document order, and which sound clips move with which pictures
    video_ids = [f"clipitem-{i + 1}" for i in range(len(video))]
    counter = len(video)
    audio_ids: list[list[tuple[str, str]]] = []
    for track in audio:
        pair_ids = []
        for _ in track:
            pair_ids.append((f"clipitem-{counter + 1}", f"clipitem-{counter + 2}"))
            counter += 2
        audio_ids.append(pair_ids)
    linked: dict[int, list[tuple[int, int]]] = {}
    sound_owner: dict[tuple[int, int], int] = {}
    for k, track in enumerate(audio):
        for j, sound in enumerate(track):
            for i, picture in enumerate(video):
                if _in_sync(picture, sound) and all(kk != k for kk, _ in linked.get(i, [])):
                    linked.setdefault(i, []).append((k, j))
                    sound_owner[(k, j)] = i
                    break

    def group_links(i: int | None, sounds: list[tuple[int, int]]) -> list[tuple[str, str, int, int, int | None]]:
        links: list[tuple[str, str, int, int, int | None]] = []
        if i is not None:
            links.append((video_ids[i], "video", 1, i + 1, None))
        for group, (k, j) in enumerate(sounds, 1):
            left, right = audio_ids[k][j]
            links.append((left, "audio", 2 * k + 1, j + 1, group))
            links.append((right, "audio", 2 * k + 2, j + 1, group))
        return links

    def add_links(parent: ET.Element, links: list[tuple[str, str, int, int, int | None]]) -> None:
        for ref, media, track_index, clip_index, group in links:
            link = _sub(parent, "link")
            _sub(link, "linkclipref", ref)
            _sub(link, "mediatype", media)
            _sub(link, "trackindex", track_index)
            _sub(link, "clipindex", clip_index)
            if group is not None:
                _sub(link, "groupindex", group)

    def add_file(parent: ET.Element, event: dict) -> None:
        info = files[_norm_path(event["file"])]
        if info["written"]:
            _sub(parent, "file", id=info["id"])
            return
        info["written"] = True
        element = _sub(parent, "file", id=info["id"])
        _sub(element, "name", _one_line(_slashes(info["path"]).rsplit("/", 1)[-1]))
        _sub(element, "pathurl", _path_to_url(info["path"]))
        _rate_element(element, fps, ntsc)
        _sub(element, "duration", info["frames"])
        _timecode_element(element, info["tc"], fps, ntsc)
        media = _sub(element, "media")
        if info["video"]:
            traits = _sub(_sub(media, "video"), "samplecharacteristics")
            _rate_element(traits, fps, ntsc)
            if info["width"] and info["height"]:
                _sub(traits, "width", int(info["width"]))
                _sub(traits, "height", int(info["height"]))
            _sub(traits, "anamorphic", "FALSE")
            _sub(traits, "pixelaspectratio", "square")
            _sub(traits, "fielddominance", "none")
        if info["audio"]:
            sound = _sub(media, "audio")
            traits = _sub(sound, "samplecharacteristics")
            _sub(traits, "depth", 16)
            _sub(traits, "samplerate", 48000)
            _sub(sound, "channelcount", 2)

    def clip_timing(parent: ET.Element, event: dict) -> None:
        _sub(parent, "name", _one_line(event["name"]))
        _sub(parent, "enabled", "TRUE")
        _sub(parent, "duration", files[_norm_path(event["file"])]["frames"])
        _rate_element(parent, fps, ntsc)
        _sub(parent, "start", int(event["rec_in"]))
        _sub(parent, "end", _rec_out(event))
        _sub(parent, "in", int(event["src_in"]))
        _sub(parent, "out", int(event["src_out"]))

    root = ET.Element("xmeml", version="4")
    # explodedTracks: Premiere's own flag that each stereo track is written as a left/right pair
    sequence = _sub(root, "sequence", id="sequence-1", explodedTracks="true")
    _sub(sequence, "name", _one_line(tl["name"]))
    _sub(sequence, "duration", duration)
    _rate_element(sequence, fps, ntsc)
    ends = [_rec_out(e) for e in video] + [_rec_out(e) for t in audio for e in t]
    if max(ends, default=0) < duration:          # tail black: mark the whole length as the deliverable
        _sub(sequence, "in", 0)
        _sub(sequence, "out", duration)
    media = _sub(sequence, "media")

    picture = _sub(media, "video")
    traits = _sub(_sub(picture, "format"), "samplecharacteristics")
    _rate_element(traits, fps, ntsc)
    _sub(traits, "width", seq_w)
    _sub(traits, "height", seq_h)
    _sub(traits, "anamorphic", "FALSE")
    _sub(traits, "pixelaspectratio", "square")
    _sub(traits, "fielddominance", "none")
    _sub(traits, "colordepth", 24)
    track_element = _sub(picture, "track")
    halves = [_dissolve_after(video, i) for i in range(len(video))]
    for i, event in enumerate(video):
        h_in = halves[i - 1] if i else 0
        h_out = halves[i]
        clip = _sub(track_element, "clipitem", id=video_ids[i])
        clip_timing(clip, event)
        if h_in or h_out:
            if h_in:
                clip.find("start").text = "-1"
                clip.find("in").text = str(int(event["src_in"]) - h_in)
            if h_out:
                clip.find("end").text = "-1"
                clip.find("out").text = str(int(event["src_out"]) + h_out)
        _sub(clip, "alphatype", "none")
        _sub(clip, "pixelaspectratio", "square")
        _sub(clip, "anamorphic", "FALSE")
        add_file(clip, event)
        info = files[_norm_path(event["file"])]
        media_w, media_h = info["width"], info["height"]
        scale = 100.0
        if media_w and media_h:
            scale = _fit_scale(event.get("fit", "fit"), int(media_w), int(media_h), seq_w, seq_h)
        _motion_filter(clip, scale)
        add_links(clip, group_links(i, linked.get(i, [])))
        if event.get("kind") == "card":
            _card_marks(clip)
        if h_out:
            cut = _rec_out(event)
            item = _sub(track_element, "transitionitem")
            _sub(item, "start", cut - h_out)
            _sub(item, "end", cut + h_out)
            _sub(item, "alignment", "center")
            _rate_element(item, fps, ntsc)
            effect = _sub(item, "effect")
            _sub(effect, "name", "Cross Dissolve")
            _sub(effect, "effectid", "Cross Dissolve")
            _sub(effect, "effectcategory", "Dissolve")
            _sub(effect, "effecttype", "transition")
            _sub(effect, "mediatype", "video")
            _sub(effect, "wipecode", 0)
            _sub(effect, "wipeaccuracy", 100)
            _sub(effect, "startratio", 0)
            _sub(effect, "endratio", 1)
            _sub(effect, "reverse", "FALSE")
    _sub(track_element, "enabled", "TRUE")
    _sub(track_element, "locked", "FALSE")

    sound = _sub(media, "audio")
    _sub(sound, "numOutputChannels", 2)
    traits = _sub(_sub(sound, "format"), "samplecharacteristics")
    _sub(traits, "depth", 16)
    _sub(traits, "samplerate", 48000)
    outputs = _sub(sound, "outputs")
    for channel in (1, 2):
        group = _sub(outputs, "group")
        _sub(group, "index", channel)
        _sub(group, "numchannels", 1)
        _sub(group, "downmix", 0)
        _sub(_sub(group, "channel"), "index", channel)
    for k, track in enumerate(audio):
        for side in (0, 1):
            track_element = _sub(sound, "track", currentExplodedTrackIndex=str(side),
                                 totalExplodedTrackCount="2", premiereTrackType="Stereo")
            for j, event in enumerate(track):
                clip = _sub(track_element, "clipitem", id=audio_ids[k][j][side], premiereChannelType="stereo")
                clip_timing(clip, event)
                add_file(clip, event)
                source = _sub(clip, "sourcetrack")
                _sub(source, "mediatype", "audio")
                _sub(source, "trackindex", side + 1)
                if float(event.get("gain_db", 0.0) or 0.0) != 0.0 or event.get("fade_in") or event.get("fade_out"):
                    _levels_filter(clip, event)
                owner = sound_owner.get((k, j))
                group = group_links(owner, linked[owner]) if owner is not None else group_links(None, [(k, j)])
                add_links(clip, group)
                if event.get("kind") == "card":
                    _card_marks(clip)
            _sub(track_element, "enabled", "TRUE")
            _sub(track_element, "locked", "FALSE")
            _sub(track_element, "outputchannelindex", side + 1)

    _timecode_element(sequence, 0, fps, ntsc)
    for marker in tl.get("markers") or []:
        element = _sub(sequence, "marker")
        _sub(element, "comment", _one_line(marker.get("note", "")))
        _sub(element, "name", _one_line(marker["name"]))
        _sub(element, "in", int(marker["frame"]))
        _sub(element, "out", -1)

    ET.indent(root, space="\t")
    # <file id="file-1"/> exactly as Premiere writes it (text never holds " />": ElementTree escapes ">")
    body = ET.tostring(root, encoding="unicode").replace(" />", "/>")
    return _output(path, '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + body + "\n")


# -------------------------------------------------------------------------------------- FCP7 XML: read

def _text_int(element: ET.Element | None, tag: str) -> int | None:
    if element is None:
        return None
    text = element.findtext(tag)
    if text is None or not text.strip():
        return None
    try:
        return int(round(float(text)))
    except ValueError:
        return None


def _true(element: ET.Element | None, tag: str, default: bool = True) -> bool:
    text = element.findtext(tag) if element is not None else None
    return default if text is None else text.strip().upper() == "TRUE"


def _rate_of(element: ET.Element | None) -> tuple[int, bool] | None:
    rate = element.find("rate") if element is not None else None
    timebase = _float(rate.findtext("timebase")) if rate is not None else None
    if not timebase or timebase <= 0:
        return None
    return int(round(timebase)), _true(rate, "ntsc", False)


class _Xml:
    """One parsed xmeml file: finds full definitions of elements given only by id (<file id="file-1"/>)."""

    def __init__(self, root: ET.Element):
        self.root = root
        self.full: dict[str, ET.Element] = {}
        for element in root.iter():
            ident = element.get("id")
            if ident is not None and len(element) and ident not in self.full:
                self.full[ident] = element

    def deref(self, element: ET.Element | None) -> ET.Element | None:
        if element is None or len(element) or element.get("id") is None:
            return element
        return self.full.get(element.get("id"), element)


def _sequences(xml: _Xml) -> list[ET.Element]:
    found: list[ET.Element] = []
    candidates = list(xml.root.findall("sequence"))
    for children in xml.root.iter("children"):
        candidates.extend(children.findall("sequence"))
    for element in candidates:
        element = xml.deref(element)
        if element is not None and all(element is not other for other in found):
            found.append(element)
    return found


def _effect(clip: ET.Element, ids: tuple[str, ...]) -> ET.Element | None:
    for effect in clip.iterfind("filter/effect"):
        if (effect.findtext("effectid") or "").strip().lower() in ids:
            return effect
    return None


def _parameter(effect: ET.Element | None, pid: str) -> ET.Element | None:
    if effect is None:
        return None
    for parameter in effect.iterfind("parameter"):
        if (parameter.findtext("parameterid") or "").strip().lower() == pid.lower():
            return parameter
    return None


def _float(text: str | None, default: float | None = None) -> float | None:
    try:
        return float(text) if text is not None else default
    except ValueError:
        return default


def _cut_point(transition: ET.Element, fps: int, ntsc: bool) -> int:
    """Where a transition's cut lies on the timeline (Premiere's cutPointTicks when it gives one)."""
    start, end = _text_int(transition, "start") or 0, _text_int(transition, "end") or 0
    ticks = _float(transition.findtext("cutPointTicks"))
    alignment = (transition.findtext("alignment") or "center").strip().lower()
    if ticks is not None and alignment not in ("start-black", "end-black"):
        return start + int(round(ticks * _real_rate(fps, ntsc) / PPRO_TICKS_PER_SECOND))
    if alignment in ("end", "end-black"):
        return end
    if alignment in ("start", "start-black"):
        return start
    return (start + end) // 2


def _level_reading(parameter: ET.Element | None, src_in: int, src_out: int, scale: float) -> tuple[float, int, int]:
    """(gain dB, fade-in frames, fade-out frames) from an Audio Levels level parameter."""
    if parameter is None:
        return 0.0, 0, 0
    steady = _float(parameter.findtext("value"), 1.0)
    keys = []
    for keyframe in parameter.iterfind("keyframe"):
        when, value = _float(keyframe.findtext("when")), _float(keyframe.findtext("value"))
        if when is not None and value is not None:
            keys.append((when * scale, value))
    keys.sort()
    if not keys:
        return _db(steady), 0, 0
    length = src_out - src_in
    if not any(src_in <= w <= src_out for w, _ in keys) and all(0 <= w <= length for w, _ in keys):
        keys = [(w + src_in, v) for w, v in keys]          # written from the clip's start, not the media's

    def level_at(frame: float) -> float:
        if frame <= keys[0][0]:
            return keys[0][1]
        for (w0, v0), (w1, v1) in zip(keys, keys[1:]):
            if frame <= w1:
                return v0 if w1 == w0 else v0 + (v1 - v0) * (frame - w0) / (w1 - w0)
        return keys[-1][1]

    levels = [level_at(src_in + f) for f in range(length + 1)]      # the last one is the clip's end edge
    top = max(levels)
    if top <= 0:
        return SILENCE_DB, 0, 0
    fade_in = fade_out = 0
    if levels[0] < 0.01 * top:
        fade_in = next(f for f, v in enumerate(levels) if v >= top * 0.999)
    if levels[-1] < 0.01 * top:
        fade_out = length - max(f for f, v in enumerate(levels) if v >= top * 0.999)
    return _db(top), fade_in, fade_out


def _db(level: float | None) -> float:
    if not level or level <= 0:
        return SILENCE_DB
    return round(max(SILENCE_DB, 20 * math.log10(level)), 2)


def _read_track(xml: _Xml, track: ET.Element, fps: int, ntsc: bool, seq_size: tuple[int, int],
                is_audio: bool, label: str, notes: list[str]) -> list[dict]:
    """The usable clips of one xmeml track as model events (with fades from transitions on audio)."""
    items = [xml.deref(child) for child in track if child.tag in ("clipitem", "generatoritem", "transitionitem")]
    events: list[dict] = []
    owner: dict[int, int] = {}                  # item index -> event index
    cursor = 0
    for index, item in enumerate(items):
        if item.tag == "transitionitem":
            continue
        name = _one_line(item.findtext("name") or "")
        head = items[index - 1] if index > 0 and items[index - 1].tag == "transitionitem" else None
        tail = items[index + 1] if index + 1 < len(items) and items[index + 1].tag == "transitionitem" else None
        start, end = _text_int(item, "start"), _text_int(item, "end")
        clip_rate = _rate_of(item) or (fps, ntsc)
        scale = fps / clip_rate[0] if clip_rate[0] else 1.0
        offset = 0
        if start is None or end is None:
            notes.append(f"{label}: clip '{name}' has no start or end and was left out")
            continue
        if start < 0:
            if head is not None:
                cut = _cut_point(head, fps, ntsc)
                head_start = _text_int(head, "start")
                offset, start = (cut - head_start if head_start is not None else 0), cut
            else:
                start = cursor
        if end < 0:
            end = _cut_point(tail, fps, ntsc) if tail is not None else None
            if end is None:
                in_ = _text_int(item, "in") or 0
                out = _text_int(item, "out") or in_
                end = start + int(round((out - in_) * scale))
        cursor = max(cursor, end)
        if item.tag == "generatoritem":
            notes.append(f"{label}: generator '{name}' (text, colour or similar) at frame {start} was not read")
            continue
        if not _true(item, "enabled"):
            notes.append(f"{label}: clip '{name}' at frame {start} is switched off and was left out")
            continue
        if item.find("sequence") is not None:
            notes.append(f"{label}: nested sequence '{name}' at frame {start} was not read (nesting is rare; "
                         "open it in the editing program to see inside)")
            continue
        file = xml.deref(item.find("file"))
        if file is None:
            notes.append(f"{label}: clip '{name}' at frame {start} has no media file and was left out")
            continue
        if file.findtext("mediaSource") and not file.findtext("pathurl"):
            notes.append(f"{label}: '{name}' at frame {start} is made by the editing program "
                         f"({file.findtext('mediaSource')}), not a file, and was not read")
            continue
        if end <= start:
            continue
        pathurl = file.findtext("pathurl")
        if pathurl:
            path = _url_to_path(pathurl)
        else:
            path = _one_line(file.findtext("name") or name)
            notes.append(f"{label}: clip '{name}' has no file path (offline media); kept by its name only")
        file_rate = _rate_of(file) or clip_rate
        file_scale = fps / file_rate[0] if file_rate[0] else 1.0
        src_in = int(round((_text_int(item, "in") or 0) * scale)) + offset
        event: dict = {"name": name or path.rsplit("/", 1)[-1], "kind": "film", "file": path,
                       "src_in": src_in, "src_out": src_in + (end - start), "rec_in": start}
        lognote = (item.findtext("logginginfo/lognote") or "").strip()
        if lognote == CARD_NOTE or (item.findtext("labels/label2") or "").strip() == CARD_LABEL:
            event["kind"] = "card"
        frames = _text_int(file, "duration")
        if frames:
            event["media_frames"] = int(round(frames * file_scale))
        width = _text_int(file.find("media/video/samplecharacteristics"), "width")
        height = _text_int(file.find("media/video/samplecharacteristics"), "height")
        if width and height:
            event["media_width"], event["media_height"] = width, height
        timecode = file.find("timecode")
        if timecode is not None:
            tc_frame = _text_int(timecode, "frame")
            tc_rate = _rate_of(timecode) or file_rate
            if tc_frame is None and timecode.findtext("string"):
                try:
                    tc_frame = tc_to_frames(timecode.findtext("string"), tc_rate[0],
                                            (timecode.findtext("displayformat") or "").strip().upper() == "DF")
                except ValueError:
                    tc_frame = None
            if tc_frame:
                event["media_tc_start"] = int(round(tc_frame * fps / tc_rate[0]))
        remap = _parameter(_effect(item, ("timeremap",)), "speed")
        if remap is not None and abs((_float(remap.findtext("value"), 100.0) or 100.0) - 100.0) > 0.01:
            speed = _number(_float(remap.findtext("value"), 100.0) or 100.0)
            notes.append(f"{label}: clip '{name}' at frame {start} plays at {speed}% speed; "
                         "read at its length on the timeline")
        if is_audio:
            levels = _parameter(_effect(item, ("audiolevels",)), "level")
            gain, fade_in, fade_out = _level_reading(levels, src_in, event["src_out"], scale)
            event["gain_db"] = gain
            if fade_in:
                event["fade_in"] = fade_in
            if fade_out:
                event["fade_out"] = fade_out
            source = _text_int(item, "sourcetrack/trackindex")
            event["_channel"] = source or 1
        else:
            seq_w, seq_h = seq_size
            event["fit"] = "fit"
            if width and height:
                motion = _parameter(_effect(item, ("basic",)), "scale")
                value = _float(motion.findtext("value"), None) if motion is not None else None
                if value is None and motion is not None:
                    value = _float(motion.findtext("keyframe/value"), None)
                value = 100.0 if value is None else value
                fit = _fit_scale("fit", width, height, seq_w, seq_h)
                fill = _fit_scale("fill", width, height, seq_w, seq_h)
                if abs(value - fill) < 0.5 and abs(fill - fit) >= 0.5:
                    event["fit"] = "fill"
                elif abs(value - fit) >= 0.5:
                    notes.append(f"{label}: clip '{name}' at frame {start} is scaled to {_number(value)}% "
                                 "(a reframe); read as letterboxed")
        owner[index] = len(events)
        events.append(event)

    # transitions: fades on sound, plain notes on picture
    for index, item in enumerate(items):
        if item.tag != "transitionitem":
            continue
        start, end = _text_int(item, "start") or 0, _text_int(item, "end") or 0
        alignment = (item.findtext("alignment") or "center").strip().lower()
        before, after = owner.get(index - 1), owner.get(index + 1)
        title = _one_line(item.findtext("effect/name") or "transition")
        if not is_audio:
            notes.append(f"{label}: '{title}' from frame {start} to {end} ({alignment}) is read as a cut")
            continue
        cut = _cut_point(item, fps, ntsc)
        if alignment == "start-black" or (before is None and after is not None and alignment == "start"):
            if after is not None:
                events[after]["fade_in"] = max(events[after].get("fade_in", 0), end - start)
        elif alignment == "end-black" or (after is None and before is not None and alignment == "end"):
            if before is not None:
                events[before]["fade_out"] = max(events[before].get("fade_out", 0), end - start)
        else:
            if before is not None:
                events[before]["fade_out"] = max(events[before].get("fade_out", 0), cut - start)
            if after is not None:
                events[after]["fade_in"] = max(events[after].get("fade_in", 0), end - cut)
    return events


def _cover(lower: list[dict], top: dict) -> list[dict]:
    """Lower-track events with the part hidden under `top` cut away (what the audience sees)."""
    a, b = int(top["rec_in"]), _rec_out(top)
    kept: list[dict] = []
    for event in lower:
        start, end = int(event["rec_in"]), _rec_out(event)
        if end <= a or start >= b:
            kept.append(event)
            continue
        if start < a:
            left = dict(event)
            left["src_out"] = int(event["src_in"]) + (a - start)
            kept.append(left)
        if end > b:
            right = dict(event)
            right["src_in"] = int(event["src_in"]) + (b - start)
            right["rec_in"] = b
            kept.append(right)
    return kept


def _same_events(a: list[dict], b: list[dict]) -> bool:
    keys = ("src_in", "src_out", "rec_in")
    return len(a) == len(b) and all(
        _same_file(x["file"], y["file"]) and all(x[k] == y[k] for k in keys) for x, y in zip(a, b))


def read_fcp7_xml(path: str | Path, sequence: str | None = None) -> dict:
    """Read an FCP7 XML back into the timeline dict, e.g. one Premiere Pro or Resolve exported after an
    editor changed the cut, so the app can learn from the changes.

    Handles files given by id, file URLs (Windows, Mac and network paths), NTSC rates, clips whose
    start or end hangs on a transition, switched-off clips (left out), audio fades written as level
    keyframes or transitions, and stereo written as two tracks (paired back into one). Several video
    tracks are flattened the way the audience sees them (a clip on V2 covers V1). Nested sequences,
    generators and anything else the dict cannot hold are skipped and explained in "notes".
    `sequence` picks a sequence by name when the file holds several.
    """
    xml = _Xml(ET.parse(str(path)).getroot())
    if xml.root.tag != "xmeml":
        raise ValueError(f"{path} is not a Final Cut Pro 7 XML file (it has no <xmeml> root)")
    notes: list[str] = []
    found = _sequences(xml)
    if not found:
        raise ValueError(f"{path} holds no sequence")
    chosen = found[0]
    if sequence is not None:
        named = [s for s in found if (s.findtext("name") or "") == sequence]
        if not named:
            raise ValueError(f"{path} has no sequence named {sequence!r}")
        chosen = named[0]
    if len(found) > 1:
        notes.append(f"the file holds {len(found)} sequences; read '{chosen.findtext('name') or ''}'")
    traits = chosen.find("media/video/format/samplecharacteristics")
    fps, ntsc = _rate_of(chosen) or _rate_of(traits) or (24, False)
    width, height = _text_int(traits, "width"), _text_int(traits, "height")
    if not (width and height):
        width, height = 1920, 1080
        notes.append("the sequence gives no picture size; 1920x1080 assumed")

    video_tracks = []
    for number, track in enumerate(chosen.iterfind("media/video/track"), 1):
        if not _true(track, "enabled"):
            notes.append(f"video track V{number} is switched off and was left out")
            continue
        video_tracks.append(_read_track(xml, track, fps, ntsc, (width, height), False, f"V{number}", notes))
    used = [t for t in video_tracks if t]
    video: list[dict] = []
    for track in used:
        for event in track:
            video = _cover(video, event)
            video.append(event)
    video.sort(key=lambda e: int(e["rec_in"]))
    if len(used) > 1:
        notes.append(f"{len(used)} video tracks hold clips; read as the audience sees them "
                     "(upper tracks cover lower)")

    raw = []
    for number, track in enumerate(chosen.iterfind("media/audio/track"), 1):
        if not _true(track, "enabled"):
            notes.append(f"audio track A{number} is switched off and was left out")
            continue
        raw.append((track, _read_track(xml, track, fps, ntsc, (width, height), True, f"A{number}", notes)))
    audio: list[list[dict]] = []
    i = 0
    while i < len(raw):
        track, events = raw[i]
        count = int(track.get("totalExplodedTrackCount", "1") or 1)
        if count > 1:
            group = raw[i:i + count]
            events = next((e for _, e in group if e), [])
            if count > 2 and events:
                notes.append(f"a {count}-channel audio track was read as one track")
            i += len(group)
        elif i + 1 < len(raw) and (_same_events(events, raw[i + 1][1])
                                   and (events or not raw[i + 1][0].get("totalExplodedTrackCount"))):
            i += 2
        else:
            if events:
                notes.append(f"audio track {len(audio) + 1} is mono (one channel only)")
            i += 1
        for event in events:
            event.pop("_channel", None)
        audio.append(events)

    markers = []
    for marker in chosen.iterfind("marker"):
        frame = _text_int(marker, "in")
        if frame is None or frame < 0:
            continue
        markers.append({"frame": frame, "name": _one_line(marker.findtext("name") or ""),
                        "note": _one_line(marker.findtext("comment") or "")})
    duration = _text_int(chosen, "duration") or 0
    content = max([_rec_out(e) for e in video] + [_rec_out(e) for t in audio for e in t], default=0)
    out_point = _text_int(chosen, "out")
    if out_point and out_point > 0:
        duration = max(duration, out_point)
    if duration < content:
        if duration:
            notes.append(f"the sequence says it is {duration} frames but clips run to frame {content}")
        duration = content
    return {"name": _one_line(chosen.findtext("name") or ""), "fps": fps, "ntsc": ntsc, "width": width,
            "height": height, "duration": duration, "video": video, "audio": audio, "markers": markers,
            "notes": notes}


# -------------------------------------------------------------------------------------------------- EDL

def write_edl(tl: dict, path: str | Path, track: str = "V") -> Path:
    """CMX3600 EDL of one track: "V" for the picture, "A1", "A2", ... for a stereo sound track (AA events).

    Every event uses the AX reel with "* FROM CLIP NAME:" set to the media's file name (Premiere relinks
    by it), "* SOURCE FILE:" with the full path and "* COMMENT:" with the event's own name. Black at
    the head, between events and at the tail is written as BL events, so the EDL is exactly
    `duration` frames long. Drop-frame timecode is used at 29.97 and 59.94. Sound gain and fades go in
    a comment (CMX3600 has no field for them).
    """
    _require_ok(tl)
    fps, ntsc = int(tl["fps"]), bool(tl.get("ntsc", False))
    drop = is_drop_frame(fps, ntsc)
    wanted = track.strip().upper()
    if wanted == "V":
        events, channel, title = list(tl.get("video") or []), "V", _one_line(tl["name"])
    else:
        match = re.fullmatch(r"A(\d*)", wanted)
        audio = _audio_tracks(tl)
        number = int(match[1] or 1) if match else 0
        if not match or not 1 <= number <= len(audio):
            raise ValueError(f"no such track {track!r}: use 'V' or 'A1' to 'A{len(audio)}'")
        events, channel, title = audio[number - 1], "AA", f"{_one_line(tl['name'])} - A{number}"

    def tc(frame: int) -> str:
        return frames_to_tc(frame, fps, drop)

    lines = [f"TITLE: {title[:70]}", f"FCM: {'DROP FRAME' if drop else 'NON-DROP FRAME'}", ""]
    count = 0

    def event_line(reel: str, src_in: int, src_out: int, rec_in: int, rec_out: int, how: str = "C",
                   frames: int = 0, again: bool = False) -> None:
        nonlocal count
        count += 0 if again else 1
        lines.append(f"{count:03d}  {reel:<8} {channel:<5} {how:<4} {f'{frames:03d}' if frames else '':>3} "
                     f"{tc(src_in)} {tc(src_out)} {tc(rec_in)} {tc(rec_out)}")

    def clip_name(event: dict) -> str:
        return _one_line(_slashes(event["file"]).rsplit("/", 1)[-1])

    ordered = sorted(events, key=lambda e: int(e["rec_in"]))
    # A cross dissolve (picture only) is written the CMX3600 way: it starts where the clip before stops, as a
    # zero-length line for that clip and a "D" line for the next, with the same event number. Centred on the
    # cut, it starts half its length early, and the clip before plays on through it from its spare frames.
    half = [_dissolve_after(ordered, i) if channel == "V" else 0 for i in range(len(ordered))]
    position = 0
    for i, event in enumerate(ordered):
        early = half[i - 1] if i else 0
        rec_in, rec_out = int(event["rec_in"]) - early, _rec_out(event) - half[i]
        source = int(event.get("media_tc_start", 0) or 0) + int(event["src_in"]) - early
        if early:
            before = ordered[i - 1]
            out = int(before.get("media_tc_start", 0) or 0) + int(before["src_out"]) - early
            event_line("AX", out, out, rec_in, rec_in)
            event_line("AX", source, source + (rec_out - rec_in), rec_in, rec_out, "D", 2 * early, again=True)
            lines.append(f"* FROM CLIP NAME: {clip_name(before)}")
            lines.append(f"* TO CLIP NAME: {clip_name(event)}")
        else:
            if rec_in > position:
                event_line("BL", 0, rec_in - position, position, rec_in)
            event_line("AX", source, source + (rec_out - rec_in), rec_in, rec_out)
            lines.append(f"* FROM CLIP NAME: {clip_name(event)}")
        lines.append(f"* SOURCE FILE: {_one_line(event['file'])}")
        lines.append(f"* COMMENT: {_one_line(event['name'])}")
        if channel == "AA":
            gain = float(event.get("gain_db", 0.0) or 0.0)
            lines.append(f"* SOUND: gain {gain:+.2f} dB, fade in {int(event.get('fade_in', 0) or 0)} frames, "
                         f"fade out {int(event.get('fade_out', 0) or 0)} frames")
        position = max(position, rec_out + half[i])
    duration = int(tl["duration"])
    if position < duration:
        event_line("BL", 0, duration - position, position, duration)
    if count > EDL_MAX_EVENTS:
        raise ValueError(f"a CMX3600 EDL holds at most {EDL_MAX_EVENTS} events; this track needs {count}")
    return _output(path, "\r\n".join(lines) + "\r\n")


def read_edl(path: str | Path, fps: int = 24, ntsc: bool = False, start: str | None = None,
             files: list[str] | None = None) -> dict:
    """Read the picture events of a CMX3600 EDL back into the timeline dict.

    The file comes from "* SOURCE FILE:" / "* FROM CLIP:" / "* FROM FILE:" when given, else from
    "* FROM CLIP NAME:" matched by name against `files` (full paths the app knows), else that name
    alone. The name comes from "* COMMENT:" (written by write_edl) or the clip name. Record timecodes
    are counted from `start` (default: the whole hour the first event starts in, so 01:00:00:00
    sequences come back from 0). An EDL holds no picture size: 1920x1080 is assumed and noted.
    """
    text = Path(path).read_bytes().decode("utf-8", errors="replace")
    notes = ["an EDL holds no picture size; 1920x1080 assumed"]
    known = {_base_name(f): f for f in (files or [])}
    name, record_drop, source_drop = "", None, None
    rows: list[dict] = []
    audio_only = 0
    current: dict | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("TITLE:"):
            name = line[6:].strip()
        elif upper.startswith("FCM:"):
            drop = "NON" not in upper and "DROP" in upper
            if record_drop is None:
                record_drop = drop
            source_drop = drop
        elif re.match(r"^\d+\s", line):
            fields = line.split()
            codes = [f for f in fields if _TIMECODE.fullmatch(f)]
            if len(codes) < 4 or len(fields) < 7:
                current = None
                continue
            current = {"number": int(fields[0]), "reel": fields[1], "channel": fields[2].upper(),
                       "transition": fields[3].upper(), "tcs": codes[-4:], "source_drop": source_drop,
                       "comments": {}, "frames": int(fields[4]) if len(fields) > 8 and fields[4].isdigit() else 0}
            rows.append(current)
        elif current is not None:
            comment = line.lstrip("*").strip()
            match = re.match(r"(FROM CLIP NAME|TO CLIP NAME|FROM CLIP|FROM FILE|SOURCE FILE|COMMENT|M2)\s*:?\s*(.*)$",
                             comment, re.IGNORECASE)
            if match:
                current["comments"].setdefault(match[1].upper(), match[2].strip())
    record_drop = bool(record_drop)
    if record_drop:
        ntsc = True
        if fps not in (30, 60):
            notes.append("the EDL is in drop-frame timecode, which only exists at 29.97 or 59.94; read at 29.97")
            fps = 30

    def frames(code: str, drop: bool) -> int:
        return tc_to_frames(code, fps, True if ";" in code else drop)

    if start is not None:
        origin = frames(start, record_drop)
    elif rows:
        hours = int(_TIMECODE.fullmatch(rows[0]["tcs"][2])[1])
        origin = frames(f"{hours:02d}:00:00:00", record_drop)
    else:
        origin = 0
    video: list[dict] = []
    end = 0
    for row in rows:
        source_drop = record_drop if row["source_drop"] is None else row["source_drop"]
        src_in = frames(row["tcs"][0], source_drop)
        rec_in, rec_out = (frames(code, record_drop) - origin for code in row["tcs"][2:])
        end = max(end, rec_out)
        if row["reel"].upper() in ("BL", "BLACK") or rec_out <= rec_in:
            continue
        if not (row["channel"] == "B" or "V" in row["channel"].split("/")):
            audio_only += 1
            continue
        dissolve = 0
        if row["transition"] == "D" and row["frames"] > 0:
            dissolve = row["frames"]
        elif row["transition"] != "C":
            kind = "a dissolve" if row["transition"].startswith("D") else "a wipe or key"
            notes.append(f"event {row['number']} comes in with {kind} ({row['transition']}); read as a cut")
        comments = row["comments"]
        if "M2" in comments:
            notes.append(f"event {row['number']} has a speed change (M2 {comments['M2']}); "
                         "read at its record length")
        clip_name = comments.get("TO CLIP NAME") or comments.get("FROM CLIP NAME", "")
        file = comments.get("SOURCE FILE") or comments.get("FROM CLIP") or comments.get("FROM FILE")
        if file:
            file = _url_to_path(file) if file[:5].lower() == "file:" else _slashes(file)
        elif clip_name and _base_name(clip_name) in known:
            file = _slashes(known[_base_name(clip_name)])
        else:
            file = clip_name or row["reel"]
        length = rec_out - rec_in
        video.append({"name": comments.get("COMMENT") or clip_name or row["reel"], "kind": "film", "file": file,
                      "src_in": src_in, "src_out": src_in + length, "rec_in": rec_in, "_dissolve": dissolve})
    if audio_only:
        notes.append(f"{audio_only} sound-only event{'s were' if audio_only != 1 else ' was'} not read "
                     "(video events only)")
    video.sort(key=lambda e: e["rec_in"])
    # a dissolve's first line is a zero-length tail of the clip before: drop exact repeats of a position
    tidy: list[dict] = []
    for event in video:
        h = event.pop("_dissolve", 0) // 2
        if h and tidy and _rec_out(tidy[-1]) == event["rec_in"] and _length(event) > h:
            # a dissolve between two clips: the cut sits in its middle (where write_edl's dissolves are centred)
            tidy[-1] = dict(tidy[-1], src_out=tidy[-1]["src_out"] + h)
            event = dict(event, src_in=event["src_in"] + h, rec_in=event["rec_in"] + h)
        elif h:
            notes.append(f"{event['name']} comes in with a dissolve from black or a gap; read as a cut")
        if tidy and event["rec_in"] < _rec_out(tidy[-1]):
            if event["rec_in"] == tidy[-1]["rec_in"]:
                tidy[-1] = event
                continue
            tidy[-1] = dict(tidy[-1], src_out=tidy[-1]["src_in"] + (event["rec_in"] - tidy[-1]["rec_in"]))
        tidy.append(event)
    return {"name": name, "fps": fps, "ntsc": ntsc, "width": 1920, "height": 1080,
            "duration": max(end, max((_rec_out(e) for e in tidy), default=0)), "video": tidy, "audio": [],
            "markers": [], "notes": notes}


# ------------------------------------------------------------------------------------------------- OTIO

def _otio_time(value: int, rate: float) -> dict:
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": rate, "value": float(value)}


def _otio_range(start: int, duration: int, rate: float) -> dict:
    return {"OTIO_SCHEMA": "TimeRange.1", "duration": _otio_time(duration, rate),
            "start_time": _otio_time(start, rate)}


def _otio_gap(frames: int, rate: float) -> dict:
    return {"OTIO_SCHEMA": "Gap.1", "metadata": {}, "name": "", "source_range": _otio_range(0, frames, rate),
            "effects": [], "markers": [], "enabled": True}


def _otio_clip(event: dict, rate: float, is_audio: bool) -> dict:
    tc_start = int(event.get("media_tc_start", 0) or 0)
    media = event.get("media_frames")
    info = {"kind": event.get("kind", "film")}
    if is_audio:
        info.update(gain_db=float(event.get("gain_db", 0.0) or 0.0), fade_in=int(event.get("fade_in", 0) or 0),
                    fade_out=int(event.get("fade_out", 0) or 0))
    else:
        info["fit"] = event.get("fit", "fit")
    for key in ("media_width", "media_height"):
        if event.get(key):
            info[key] = int(event[key])
    reference = {"OTIO_SCHEMA": "ExternalReference.1", "metadata": {},
                 "name": _one_line(_slashes(event["file"]).rsplit("/", 1)[-1]),
                 "available_range": _otio_range(tc_start, int(media), rate) if media else None,
                 "target_url": _native_path(event["file"])}
    return {"OTIO_SCHEMA": "Clip.2", "metadata": {"cutline": info}, "name": _one_line(event["name"]),
            "source_range": _otio_range(tc_start + int(event["src_in"]), _length(event), rate),
            "effects": [], "markers": [], "enabled": True,
            "media_references": {"DEFAULT_MEDIA": reference}, "active_media_reference_key": "DEFAULT_MEDIA"}


def _dissolve_after(video: list[dict], i: int) -> int:
    """Half the length of the cross dissolve from video event i into the next (0 for a straight cut): only
    between clips that touch, and only as far as both clips have media to spare."""
    if i + 1 >= len(video):
        return 0
    a, b = video[i], video[i + 1]
    h = min(int(a.get("x_out", 0) or 0), int(b.get("x_in", 0) or 0))
    if h <= 0 or _rec_out(a) != int(b["rec_in"]):
        return 0
    spare_a = int(a.get("media_frames") or 10 ** 9) - int(a["src_out"])
    return max(0, min(h, spare_a, int(b["src_in"]), (_rec_out(a) - int(a["rec_in"])) // 2,
                      (_rec_out(b) - int(b["rec_in"])) // 2))


def _otio_track(name: str, kind: str, events: list[dict], duration: int, rate: float) -> dict:
    children: list[dict] = []
    position = 0
    ordered = sorted(events, key=lambda e: int(e["rec_in"]))
    for i, event in enumerate(ordered):
        if int(event["rec_in"]) > position:
            children.append(_otio_gap(int(event["rec_in"]) - position, rate))
        children.append(_otio_clip(event, rate, kind == "Audio"))
        position = _rec_out(event)
        h = _dissolve_after(ordered, i) if kind == "Video" else 0
        if h:      # a cross dissolve centred on the cut (the clips keep their cut points; OTIO's own layout)
            children.append({"OTIO_SCHEMA": "Transition.1", "metadata": {}, "name": "Cross Dissolve",
                             "transition_type": "SMPTE_Dissolve", "in_offset": _otio_time(h, rate),
                             "out_offset": _otio_time(h, rate)})
    if position < duration:
        children.append(_otio_gap(duration - position, rate))
    return {"OTIO_SCHEMA": "Track.1", "metadata": {}, "name": name, "source_range": None, "effects": [],
            "markers": [], "enabled": True, "children": children, "kind": kind}


def write_otio(tl: dict, path: str | Path) -> Path:
    """OpenTimelineIO JSON (.otio), written by hand, for DaVinci Resolve 18.5+ and other OTIO tools.

    Timeline.1 holding a Stack.1 of Track.1 (V1, then one audio track per stereo track), with Clip.2,
    Gap.1 and ExternalReference.1 (available_range = the whole media). Every track is padded with gaps
    to the full duration, head and tail black included. Gain, fades, fit and card/film go in each
    clip's "cutline" metadata; markers sit on the stack (the timeline's own markers).
    """
    _require_ok(tl)
    fps, ntsc = int(tl["fps"]), bool(tl.get("ntsc", False))
    rate = _real_rate(fps, ntsc)
    duration = int(tl["duration"])
    tracks = [_otio_track("V1", "Video", list(tl.get("video") or []), duration, rate)]
    for number, events in enumerate(_audio_tracks(tl), 1):
        tracks.append(_otio_track(f"A{number}", "Audio", events, duration, rate))
    markers = []
    for marker in tl.get("markers") or []:
        note = _one_line(marker.get("note", ""))
        markers.append({"OTIO_SCHEMA": "Marker.2", "metadata": {"cutline": {"note": note}},
                        "name": _one_line(marker["name"]), "color": "RED",
                        "marked_range": _otio_range(int(marker["frame"]), 0, rate), "comment": note})
    timeline = {
        "OTIO_SCHEMA": "Timeline.1",
        "metadata": {"cutline": {"fps": fps, "ntsc": ntsc, "width": int(tl["width"]),
                                 "height": int(tl["height"])}},
        "name": _one_line(tl["name"]),
        "global_start_time": _otio_time(0, rate),
        "tracks": {"OTIO_SCHEMA": "Stack.1", "metadata": {}, "name": "tracks", "source_range": None,
                   "effects": [], "markers": markers, "enabled": True, "children": tracks},
    }
    return _output(path, json.dumps(timeline, indent=4, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------------------------- compare

def _overlap(a: dict, b: dict) -> int:
    return min(int(a["src_out"]), int(b["src_out"])) - max(int(a["src_in"]), int(b["src_in"]))


def _longest_rising(values: list[int]) -> set[int]:
    """Positions (into `values`) of one longest strictly rising run, to tell real moves from ripples."""
    if not values:
        return set()
    tails: list[int] = []          # index into values of the smallest tail of each run length
    back = [-1] * len(values)
    for i, value in enumerate(values):
        low, high = 0, len(tails)
        while low < high:
            mid = (low + high) // 2
            if values[tails[mid]] < value:
                low = mid + 1
            else:
                high = mid
        back[i] = tails[low - 1] if low else -1
        if low == len(tails):
            tails.append(i)
        else:
            tails[low] = i
    keep, i = set(), tails[-1]
    while i != -1:
        keep.add(i)
        i = back[i]
    return keep


def compare(original: dict, edited: dict) -> list[dict]:
    """What the editor changed, one entry per original video event, then the events they added.

    Each original event is matched to an edited one of the same media (by path, or by file name when
    the editor's copy lives elsewhere) whose source range overlaps it most. Its "change" is:
      * "kept":     same frames of the source (it may sit elsewhere because earlier events changed),
      * "trimmed":  a different stretch of the same shot (src_shift / length_change say how),
      * "moved":    it now plays in a different order relative to the other events,
      * "replaced": nothing matches it, but a new event fills its place between the same neighbours,
      * "removed":  it is gone.
    Added events come last as {"change": "added", ...}; "from_event" names an original event they reuse
    footage of (a split or a second use), else None.
    """
    old = list(original.get("video") or [])
    new = sorted(edited.get("video") or [], key=lambda e: int(e["rec_in"]))
    candidates = []
    for i, a in enumerate(old):
        for j, b in enumerate(new):
            if _same_file(a["file"], b["file"]):
                shared = _overlap(a, b)
                if shared > 0:
                    candidates.append((shared, -abs(int(b["rec_in"]) - int(a["rec_in"])), i, j))
    candidates.sort(reverse=True)
    match: dict[int, int] = {}
    taken: set[int] = set()
    for _, _, i, j in candidates:
        if i not in match and j not in taken:
            match[i] = j
            taken.add(j)
    order = sorted(match)
    in_order = {order[p] for p in _longest_rising([match[i] for i in order])}

    results: list[dict] = []
    for i, a in enumerate(old):
        entry = {"event": i, "name": a.get("name", ""), "change": "removed", "src_shift": 0,
                 "length_change": -_length(a), "new_rec_in": None, "rec_shift": None, "edited_event": None}
        if i in match:
            b = new[match[i]]
            shift, grow = int(b["src_in"]) - int(a["src_in"]), _length(b) - _length(a)
            change = "kept" if shift == 0 and grow == 0 else "trimmed"
            if i not in in_order:
                change = "moved"
            entry.update(change=change, src_shift=shift, length_change=grow, new_rec_in=int(b["rec_in"]),
                         rec_shift=int(b["rec_in"]) - int(a["rec_in"]), edited_event=match[i])
        results.append(entry)

    # an unmatched original whose slot (between its matched neighbours) now holds a new event: replaced
    def position(i: int, step: int) -> int:
        k = i + step
        while 0 <= k < len(old):
            if k in match and k in in_order:
                return match[k]
            k += step
        return -1 if step < 0 else len(new)

    for entry in results:
        if entry["change"] != "removed":
            continue
        i = entry["event"]
        low, high = position(i, -1), position(i, 1)
        for j in range(low + 1, high):
            if j not in taken:
                b = new[j]
                taken.add(j)
                entry.update(change="replaced", length_change=_length(b) - _length(old[i]),
                             new_rec_in=int(b["rec_in"]), rec_shift=int(b["rec_in"]) - int(old[i]["rec_in"]), edited_event=j,
                             replaced_by={"name": b.get("name", ""), "file": b["file"], "src_in": int(b["src_in"]),
                                          "src_out": int(b["src_out"])})
                break

    for j, b in enumerate(new):
        if j in taken:
            continue
        reused = next((i for i, a in enumerate(old)
                       if _same_file(a["file"], b["file"]) and _overlap(a, b) > 0), None)
        results.append({"event": None, "name": b.get("name", ""), "change": "added", "edited_event": j,
                        "file": b["file"], "src_in": int(b["src_in"]), "src_out": int(b["src_out"]),
                        "rec_in": int(b["rec_in"]), "length": _length(b), "new_rec_in": int(b["rec_in"]),
                        "from_event": reused})
    return results
