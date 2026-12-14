"""Timelines for editors: every format written, read back and checked, by us and by OpenTimelineIO."""
from __future__ import annotations

import copy
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote

import pytest

from toolkit.trailer import timeline as tm
from toolkit.trailer.timeline import (check, compare, frames_to_tc, read_edl, read_fcp7_xml, tc_to_frames,
                                      write_edl, write_fcp7_xml, write_otio)

try:  # OpenTimelineIO is for the tests only (the app itself uses the standard library)
    import opentimelineio as otio
    otio.adapters.from_name("fcp_xml")
    otio.adapters.from_name("cmx_3600")
    HAVE_OTIO = True
except Exception:  # pragma: no cover - depends on the machine
    otio = None
    HAVE_OTIO = False

needs_otio = pytest.mark.skipif(not HAVE_OTIO, reason="needs opentimelineio with the fcp_xml and cmx_3600 adapters")

FILM = "C:/Users/Ana María/Films/Tears of Steel.mov"
MUSIC = "C:/Users/Ana María/Music/Steel Rain – bed.wav"
CARDS = "C:/Users/Ana María/Films/Cutline/Tears of Steel/cards"
FILM_FRAMES = 17620

# the hand-made sample trailer's cut (frames at 24 fps): rec_in, length, kind, film second or card, name
CUT = [
    (14, 47, "sync", 22.5, "Line: You're a jerk, Tom."),
    (61, 110, "sync", 29.85, "Line: Why don't you just admit that you're freaked out by my robot hand?"),
    (171, 144, "sync", 39.4, "Line: I have nightmares about giant robotic claws chasing me."),
    (315, 50, "shot", 70.117, "Shot at 1:10.12"),
    (365, 49, "shot", 114.2, "Shot at 1:54.20"),
    (414, 48, "card", "card_a", "Card: THE WORLD IS ENDING"),
    (462, 49, "shot", 330.492, "Shot at 5:30.49"),
    (511, 49, "shot", 434.5, "Shot at 7:14.50"),
    (560, 51, "shot", 150.0, "Shot at 2:30.00"),
    (611, 99, "bite", 190.7, "Line: Are you ready? Of course you're ready. You're a rock star."),
    (710, 74, "bite", 233.25, "Line: Now, you love her."),
    (784, 85, "bite", 244.8, "Line: Remind her what love is."),
    (869, 72, "bite", 291.95, "Line: And action!"),
    (941, 13, "shot", 295.408, "Shot at 4:55.41"),
    (954, 24, "shot", 299.658, "Shot at 4:59.66"),
    (978, 12, "shot", 307.908, "Shot at 5:07.91"),
    (990, 12, "shot", 369.017, "Shot at 6:09.02"),
    (1002, 11, "shot", 370.866, "Shot at 6:10.87"),
    (1013, 13, "shot", 378.55, "Shot at 6:18.55"),
    (1026, 48, "bite", 383.12, "Line: No! You broke my heart."),
    (1074, 71, "bite", 390.22, "Line: I should just crush you!"),
    (1145, 13, "shot", 382.367, "Shot at 6:22.37"),
    (1158, 11, "shot", 416.825, "Shot at 6:56.83"),
    (1169, 13, "shot", 440.45, "Shot at 7:20.45"),
    (1182, 11, "shot", 465.033, "Shot at 7:45.03"),
    (1193, 24, "shot", 471.866, "Shot at 7:51.87"),
    (1217, 12, "shot", 502.575, "Shot at 8:22.58"),
    (1229, 12, "shot", 496.95, "Shot at 8:16.95"),
    # half a second of black (1241-1253), then the dry line and the title
    (1253, 214, "sync", 354.6, "Line: Listen, Celia, I was young and a dick, but that's no reason to destroy the world."),
    (1467, 99, "card", "card_title", "Card: TEARS OF STEEL"),
    (1566, 99, "card", "card_credit", "Card: (CC) Blender Foundation | mango.blender.org"),
]
SOUND = {  # gain and fades of the spoken pieces on A1-A2, by name
    "Line: You're a jerk, Tom.": (2.5, 8, 2),
    "Line: Why don't you just admit that you're freaked out by my robot hand?": (1.5, 2, 2),
    "Line: I have nightmares about giant robotic claws chasing me.": (2.0, 2, 3),
    "Line: Are you ready? Of course you're ready. You're a rock star.": (3.0, 2, 2),
    "Line: Now, you love her.": (4.5, 2, 2),
    "Line: Remind her what love is.": (2.0, 2, 2),
    "Line: And action!": (1.0, 2, 0),
    "Line: No! You broke my heart.": (3.5, 0, 2),
    "Line: I should just crush you!": (2.5, 2, 2),
    "Line: Listen, Celia, I was young and a dick, but that's no reason to destroy the world.": (2.0, 4, 2),
}


def sample_timeline() -> dict:
    """The 31-event sample trailer: 14 frames of black at the head, 8 at the tail, 12 in the middle."""
    video, speech = [], []
    for rec_in, length, kind, source, name in CUT:
        if kind == "card":
            event = {"name": name, "kind": "card", "file": f"{CARDS}/{source}.mp4", "src_in": 0, "src_out": length,
                     "rec_in": rec_in, "media_frames": length, "media_width": 1920, "media_height": 1080}
        else:
            src_in = int(round(source * 24))
            event = {"name": name, "kind": "film", "file": FILM, "src_in": src_in, "src_out": src_in + length,
                     "rec_in": rec_in, "media_frames": FILM_FRAMES, "media_width": 1920, "media_height": 800}
            if len(video) % 2:
                event["fit"] = "fit"            # half say so, half leave it to the default
            if kind in ("sync", "bite"):
                gain, fade_in, fade_out = SOUND[name]
                sound = {k: event[k] for k in ("name", "kind", "file", "src_in", "src_out", "rec_in", "media_frames")}
                sound["gain_db"] = gain
                if fade_in:
                    sound["fade_in"] = fade_in
                if fade_out:
                    sound["fade_out"] = fade_out
                speech.append(sound)
        video.append(event)
    music = [
        {"name": "Music bed", "kind": "film", "file": MUSIC, "src_in": 0, "src_out": 926, "rec_in": 315,
         "media_frames": 4320, "gain_db": -3.0},
        {"name": "Music on the title", "kind": "film", "file": MUSIC, "src_in": 2400, "src_out": 2598,
         "rec_in": 1467, "media_frames": 4320, "gain_db": -3.0, "fade_out": 24},
    ]
    return {"name": "Tears of Steel - Trailer", "fps": 24, "ntsc": False, "width": 1920, "height": 1080,
            "duration": 1673, "video": video, "audio": [speech, music],
            "markers": [{"frame": 315, "name": "Music in", "note": "The bed slams in on the first cut after the cold open"},
                        {"frame": 1241, "name": "Music out", "note": "Stops dead; half a second of black"},
                        {"frame": 1467, "name": "Title", "note": ""}]}


def tall_timeline() -> dict:
    """The phone cut: the same events in a 1080x1920 frame, film cropped to fill."""
    tl = sample_timeline()
    tl.update(name="Tears of Steel - Phone cut", width=1080, height=1920)
    for event in tl["video"]:
        if event["kind"] == "film":
            event["fit"] = "fill"
    return tl


VIDEO_KEYS = ("name", "kind", "src_in", "src_out", "rec_in", "media_frames", "media_width", "media_height")
AUDIO_KEYS = ("name", "kind", "src_in", "src_out", "rec_in", "media_frames")


def same_path(a: str, b: str) -> bool:
    return a.replace("\\", "/") == b.replace("\\", "/")


def assert_same_events(got: list[dict], want: list[dict], keys: tuple[str, ...], audio: bool = False) -> None:
    assert len(got) == len(want)
    for g, w in zip(got, want):
        for key in keys:
            assert g.get(key) == w.get(key), (key, g, w)
        assert same_path(g["file"], w["file"]), (g["file"], w["file"])
        if audio:
            assert g.get("gain_db", 0.0) == pytest.approx(w.get("gain_db", 0.0), abs=0.01), (g, w)
            assert g.get("fade_in", 0) == w.get("fade_in", 0), (g, w)
            assert g.get("fade_out", 0) == w.get("fade_out", 0), (g, w)
        else:
            assert g.get("fit", "fit") == w.get("fit", "fit"), (g, w)


def otio_items(track) -> list[tuple[object, int, int]]:
    """(item, record start, record length) for every child of an OTIO track, in frames."""
    out = []
    for index, child in enumerate(track):
        if isinstance(child, otio.schema.Transition):
            continue
        place = track.range_of_child_at_index(index)
        out.append((child, round(place.start_time.to_frames()), round(place.duration.to_frames())))
    return out


def otio_clips(track) -> list[tuple[object, int, int]]:
    return [(c, s, n) for c, s, n in otio_items(track)
            if isinstance(c, otio.schema.Clip) and not isinstance(c.media_reference, otio.schema.GeneratorReference)]


def assert_otio_agrees(track, events: list[dict], tc_start: int = 0) -> None:
    clips = otio_clips(track)
    assert len(clips) == len(events)
    for (clip, start, length), event in zip(clips, events):
        assert start == event["rec_in"], (clip.name, start, event)
        assert length == event["src_out"] - event["src_in"], (clip.name, length, event)
        assert round(clip.source_range.start_time.to_frames()) == tc_start + event["src_in"], (clip.name, event)
        assert round(clip.source_range.duration.to_frames()) == event["src_out"] - event["src_in"]


# ------------------------------------------------------------------------------------------------ timecode

def test_timecode_non_drop_and_drop_frame():
    assert frames_to_tc(0, 24) == "00:00:00:00"
    assert frames_to_tc(1673, 24) == "00:01:09:17"
    assert tc_to_frames("01:00:00:00", 24) == 86400
    assert frames_to_tc(1800, 30, drop=True) == "00:01:00;02"
    assert frames_to_tc(1799, 30, drop=True) == "00:00:59;29"
    assert frames_to_tc(17982, 30, drop=True) == "00:10:00;00"
    assert frames_to_tc(107892, 30, drop=True) == "01:00:00;00"
    assert tc_to_frames("00:01:00;02", 30) == 1800
    assert tc_to_frames("01:00:00;00", 30) == 107892
    assert frames_to_tc(3600, 60, drop=True) == "00:01:00;04"
    for frame in range(0, 40000):
        assert tc_to_frames(frames_to_tc(frame, 30, True), 30) == frame
    for frame in range(0, 400000, 7):
        assert tc_to_frames(frames_to_tc(frame, 60, True), 60) == frame
        assert tc_to_frames(frames_to_tc(frame, 24), 24) == frame
    with pytest.raises(ValueError):
        tc_to_frames("00:00:00:24", 24)
    with pytest.raises(ValueError):
        frames_to_tc(10, 24, drop=True)


def test_file_urls_for_every_kind_of_path():
    assert tm._path_to_url(FILM) == "file://localhost/C%3a/Users/Ana%20Mar%C3%ADa/Films/Tears%20of%20Steel.mov"
    assert tm._path_to_url("C:\\Films\\a&b #1.mov") == "file://localhost/C%3a/Films/a%26b%20%231.mov"
    assert tm._path_to_url("//nas/Edit Share/film.mov") == "file://nas/Edit%20Share/film.mov"
    assert tm._path_to_url("/Users/ana/Movies/film.mov") == "file://localhost/Users/ana/Movies/film.mov"
    for path in (FILM, "C:/Films/a&b #1.mov", "//nas/Edit Share/film.mov", "/Users/ana/Movies/Ça va.mov"):
        assert tm._url_to_path(tm._path_to_url(path)) == path
    assert tm._url_to_path("file:///C:/Films/x%20y.mov") == "C:/Films/x y.mov"
    assert tm._url_to_path("file://localhost/D%3a/media/sc01.mov") == "D:/media/sc01.mov"
    assert tm._url_to_path("file://localhost/%5c%5cnas%5cshare%5cx.mov") == "//nas/share/x.mov"
    assert tm._url_to_path("file://localhost/Volumes/Media/x.mov") == "/Volumes/Media/x.mov"
    with pytest.raises(ValueError):
        tm._path_to_url("films/relative.mov")


# --------------------------------------------------------------------------------------------------- check

def test_sample_is_a_clean_31_event_cut():
    tl = sample_timeline()
    assert check(tl) == []
    assert len(tl["video"]) == 31
    assert sum(e["kind"] == "card" for e in tl["video"]) == 3
    assert tl["video"][0]["rec_in"] == 14 and tm._rec_out(tl["video"][-1]) == tl["duration"] - 8
    assert check(tall_timeline()) == []


def test_check_catches_what_would_break_an_import():
    tl = sample_timeline()
    tl["video"][5]["rec_in"] = 400                                   # overlaps the shot before
    tl["video"][6]["src_out"] = tl["video"][6]["src_in"]             # no length
    tl["video"][7]["src_out"] = FILM_FRAMES + 10                     # past the end of the film
    tl["video"][8]["name"] = " "
    tl["video"][9]["file"] = "Films/Tears of Steel.mov"
    tl["audio"][0][0]["fade_in"] = 46
    tl["audio"][0][1]["gain_db"] = 9.0
    problems = "\n".join(check(tl))
    assert "overlaps the event before it" in problems
    assert "has no length" in problems
    assert "past the end of the media (17620 frames)" in problems
    assert "video event 9 has no name" in problems
    assert "is not absolute" in problems
    assert "fades (46 + 2 frames) are longer than the clip (47 frames)" in problems
    assert "above +6 dB" in problems
    short = dict(sample_timeline(), duration=1600)
    assert check(short) == ["duration 1600 is shorter than the last event, which ends at frame 1665"]
    swapped = sample_timeline()
    swapped["video"][3], swapped["video"][4] = swapped["video"][4], swapped["video"][3]
    assert any("record order" in p for p in check(swapped))
    assert check({"name": "x"})                                       # missing everything
    with pytest.raises(ValueError, match="cannot be written"):
        write_fcp7_xml(tl, Path("/tmp/never-written.xml"))
    clash = sample_timeline()
    clash["audio"][0][0]["media_tc_start"] = 86400                    # the film's clock given two ways
    clash["video"][3]["media_height"] = 1080
    problems = "\n".join(check(clash))
    assert "two different media_tc_start values" in problems and "two different media_height values" in problems


def test_a_timeline_of_only_black_still_writes(tmp_path):
    tl = {"name": "Nothing yet", "fps": 24, "ntsc": False, "width": 1920, "height": 1080, "duration": 48,
          "video": [], "audio": [[]], "markers": []}
    assert check(tl) == []
    assert read_fcp7_xml(write_fcp7_xml(tl, tmp_path / "b.xml"))["duration"] == 48
    lines = write_edl(tl, tmp_path / "b.edl").read_text(encoding="utf-8").splitlines()
    assert lines[-1] == "001  BL       V     C        00:00:00:00 00:00:02:00 00:00:00:00 00:00:02:00"
    assert read_edl(tmp_path / "b.edl")["duration"] == 48
    if HAVE_OTIO:
        assert round(otio.adapters.read_from_file(str(write_otio(tl, tmp_path / "b.otio"))).duration().to_frames()) == 48


# ------------------------------------------------------------------------------------------------ FCP7 XML

def test_fcp7_xml_round_trip(tmp_path):
    tl = sample_timeline()
    back = read_fcp7_xml(write_fcp7_xml(tl, tmp_path / "trailer.xml"))
    for key in ("name", "fps", "ntsc", "width", "height", "duration", "markers"):
        assert back[key] == tl[key], key
    assert_same_events(back["video"], tl["video"], VIDEO_KEYS)
    assert len(back["audio"]) == 2
    for got, want in zip(back["audio"], tl["audio"]):
        assert_same_events(got, want, AUDIO_KEYS, audio=True)
    assert back["notes"] == []
    assert all(r["change"] == "kept" for r in compare(tl, back))


def test_fcp7_xml_is_written_the_way_premiere_writes_it(tmp_path):
    tl = sample_timeline()
    out = write_fcp7_xml(tl, tmp_path / "trailer.xml")
    text = out.read_text(encoding="utf-8")
    assert text.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">')
    root = ET.fromstring(text)
    sequence = root.find("sequence")
    assert sequence.get("explodedTracks") == "true"
    assert sequence.findtext("duration") == "1673"
    assert (sequence.findtext("in"), sequence.findtext("out")) == ("0", "1673")    # tail black kept as In/Out
    full = [f for f in root.iter("file") if len(f)]
    assert len(full) == 5                                       # film, music, three cards: each defined once
    assert len({f.get("id") for f in full}) == 5
    film = next(f for f in full if f.findtext("name") == "Tears of Steel.mov")
    assert film.findtext("pathurl") == "file://localhost/C%3a/Users/Ana%20Mar%C3%ADa/Films/Tears%20of%20Steel.mov"
    assert film.find("media/video") is not None and film.findtext("media/audio/channelcount") == "2"
    music = next(f for f in full if f.findtext("name") == "Steel Rain – bed.wav")
    assert music.find("media/video") is None
    video_tracks = sequence.findall("media/video/track")
    audio_tracks = sequence.findall("media/audio/track")
    assert len(video_tracks) == 1 and len(audio_tracks) == 4
    assert [t.get("currentExplodedTrackIndex") for t in audio_tracks] == ["0", "1", "0", "1"]
    assert [t.findtext("outputchannelindex") for t in audio_tracks] == ["1", "2", "1", "2"]
    first = video_tracks[0].find("clipitem")
    assert (first.findtext("start"), first.findtext("end"), first.findtext("in"), first.findtext("out")) == ("14", "61", "540", "587")
    assert first.findtext("duration") == str(FILM_FRAMES)
    scale = [p for p in first.iter("parameter") if p.findtext("parameterid") == "scale"][0]
    assert scale.findtext("value") == "100"                      # 1920x800 letterboxes in 1080p at 100%
    # every link points at the clip it names, in the track and place it names
    clips = {c.get("id"): c for c in sequence.iter("clipitem")}
    links = 0
    for clip in clips.values():
        for link in clip.iterfind("link"):
            tracks = video_tracks if link.findtext("mediatype") == "video" else audio_tracks
            track = tracks[int(link.findtext("trackindex")) - 1]
            assert list(track.iterfind("clipitem"))[int(link.findtext("clipindex")) - 1] is clips[link.findtext("linkclipref")]
            links += 1
    assert links == (31 + 10 * 2) + 10 * 2 * 3 + 2 * 2 * 2   # pictures (10 linked to sound), lines, music
    assert "<file id=\"file-1\"/>" in text and " />" not in text
    # the first line is linked picture-to-sound; fades are level keyframes in source frames
    jerk = audio_tracks[0].find("clipitem")
    assert {l.findtext("linkclipref") for l in jerk.iterfind("link")} == {first.get("id"), jerk.get("id"),
                                                                          audio_tracks[1].find("clipitem").get("id")}
    level = [p for p in jerk.iter("parameter") if p.findtext("parameterid") == "level"][0]
    assert float(level.findtext("value")) == pytest.approx(10 ** (2.5 / 20), abs=1e-5)
    keys = [(int(k.findtext("when")), float(k.findtext("value"))) for k in level.iterfind("keyframe")]
    assert keys == [(540, 0.0), (548, pytest.approx(1.333521, abs=1e-5)), (585, pytest.approx(1.333521, abs=1e-5)), (587, 0.0)]
    cards = [c for c in video_tracks[0].iterfind("clipitem") if c.findtext("labels/label2") == "Mango"]
    assert len(cards) == 3


def test_tall_phone_cut_crops_to_fill(tmp_path):
    tl = tall_timeline()
    out = write_fcp7_xml(tl, tmp_path / "phone.xml")
    root = ET.parse(out).getroot()
    first = root.find("sequence/media/video/track/clipitem")
    scale = [p for p in first.iter("parameter") if p.findtext("parameterid") == "scale"][0]
    assert scale.findtext("value") == "240"                      # 800 px tall filled to 1920
    card = [c for c in root.iter("clipitem") if c.findtext("labels/label2") == "Mango"][0]
    card_scale = [p for p in card.iter("parameter") if p.findtext("parameterid") == "scale"][0]
    assert card_scale.findtext("value") == "56.25"               # a 1920x1080 card fits the tall frame
    back = read_fcp7_xml(out)
    assert (back["width"], back["height"]) == (1080, 1920)
    assert_same_events(back["video"], tl["video"], VIDEO_KEYS)


@needs_otio
def test_opentimelineio_reads_the_fcp7_xml(tmp_path):
    tl = sample_timeline()
    out = write_fcp7_xml(tl, tmp_path / "trailer.xml")
    timeline = otio.adapters.read_from_file(str(out), adapter_name="fcp_xml")
    video = [t for t in timeline.tracks if t.kind == otio.schema.TrackKind.Video]
    audio = [t for t in timeline.tracks if t.kind == otio.schema.TrackKind.Audio]
    assert len(video) == 1 and len(audio) == 2                   # stereo pairs come back as one track each
    assert_otio_agrees(video[0], tl["video"])
    assert_otio_agrees(audio[0], tl["audio"][0])
    assert_otio_agrees(audio[1], tl["audio"][1])
    head = video[0][0]
    assert isinstance(head, otio.schema.Gap) and round(head.duration().to_frames()) == 14
    # OTIO's XML reader ignores <duration>, so its track ends with the last clip; ours keeps the tail black
    assert round(video[0].duration().to_frames()) == 1665
    assert read_fcp7_xml(out)["duration"] == 1673
    first = otio_clips(video[0])[0][0]
    assert tm._url_to_path(first.media_reference.target_url) == FILM
    assert unquote(first.media_reference.target_url).endswith("Ana María/Films/Tears of Steel.mov")
    assert round(first.media_reference.available_range.duration.to_frames()) == FILM_FRAMES
    assert [m.name for m in timeline.tracks.markers] == ["Music in", "Music out", "Title"]
    assert round(timeline.tracks.markers[1].marked_range.start_time.to_frames()) == 1241


# ----------------------------------------------------------------------------------------------------- EDL

def test_edl_text_follows_cmx3600(tmp_path):
    out = write_edl(sample_timeline(), tmp_path / "trailer.edl")
    raw = out.read_bytes().decode("utf-8")
    assert "\r\n" in raw
    lines = raw.split("\r\n")
    assert lines[:3] == ["TITLE: Tears of Steel - Trailer", "FCM: NON-DROP FRAME", ""]
    assert lines[3] == "001  BL       V     C        00:00:00:00 00:00:00:14 00:00:00:00 00:00:00:14"
    assert lines[4] == "002  AX       V     C        00:00:22:12 00:00:24:11 00:00:00:14 00:00:02:13"
    assert lines[5] == "* FROM CLIP NAME: Tears of Steel.mov"
    assert lines[6] == f"* SOURCE FILE: {FILM}"
    assert lines[7] == "* COMMENT: Line: You're a jerk, Tom."
    events = [l for l in lines if l[:3].isdigit()]
    assert len(events) == 31 + 3                                  # 31 events, black at head, middle and tail
    assert events[-1] == "034  BL       V     C        00:00:00:00 00:00:00:08 00:01:09:09 00:01:09:17"


def test_edl_round_trip(tmp_path):
    tl = sample_timeline()
    back = read_edl(write_edl(tl, tmp_path / "trailer.edl"), fps=24)
    assert back["duration"] == 1673 and back["name"] == tl["name"]
    assert_same_events(back["video"], tl["video"], ("name", "src_in", "src_out", "rec_in"))
    assert all(r["change"] == "kept" for r in compare(tl, back))


@needs_otio
def test_opentimelineio_reads_the_edl_with_head_and_tail_black(tmp_path):
    tl = sample_timeline()
    out = write_edl(tl, tmp_path / "trailer.edl")
    timeline = otio.adapters.read_from_file(str(out), adapter_name="cmx_3600", rate=24)
    assert len(timeline.tracks) == 1
    track = timeline.tracks[0]
    assert round(track.duration().to_frames()) == 1673          # the earlier attempt lost the head: 1651
    assert_otio_agrees(track, tl["video"])
    black = [(s, n) for c, s, n in otio_items(track) if isinstance(c, otio.schema.Clip)
             and isinstance(c.media_reference, otio.schema.GeneratorReference)]
    assert black == [(0, 14), (1241, 12), (1665, 8)]
    first = otio_clips(track)[0][0]
    assert first.name == "Tears of Steel.mov"
    assert f"SOURCE FILE: {FILM}" in first.metadata["cmx_3600"]["comments"]


@needs_otio
def test_sound_edls_carry_each_stereo_track(tmp_path):
    tl = sample_timeline()
    for number, events in enumerate(tl["audio"], 1):
        out = write_edl(tl, tmp_path / f"trailer-A{number}.edl", track=f"A{number}")
        text = out.read_text(encoding="utf-8")
        assert f"TITLE: Tears of Steel - Trailer - A{number}" in text
        assert " AA    C  " in text and "* SOUND: gain" in text
        timeline = otio.adapters.read_from_file(str(out), adapter_name="cmx_3600", rate=24)
        assert [t.name for t in timeline.tracks] == ["A1", "A2"]     # AA = both channels of the pair
        for track in timeline.tracks:
            assert round(track.duration().to_frames()) == 1673
            assert_otio_agrees(track, events)
    with pytest.raises(ValueError, match="no such track"):
        write_edl(tl, tmp_path / "x.edl", track="A3")


def test_read_edl_from_another_program(tmp_path):
    """A Premiere-style EDL: AX reels, clip names only, a sequence starting at 01:00:00:00, a dissolve."""
    edl = tmp_path / "from_premiere.edl"
    edl.write_text(
        "TITLE: Sequence 01\n"
        "FCM: NON-DROP FRAME\n\n"
        "001  AX       V     C        00:00:22:12 00:00:24:11 01:00:00:14 01:00:02:13\n"
        "* FROM CLIP NAME: Tears of Steel.mov\n"
        "002  AX       AA    C        00:00:22:12 00:00:24:11 01:00:00:14 01:00:02:13\n"
        "* FROM CLIP NAME: Tears of Steel.mov\n"
        "003  AX       V     C        00:00:30:00 00:00:30:00 01:00:02:13 01:00:02:13\n"
        "* FROM CLIP NAME: Tears of Steel.mov\n"
        "003  AX       V     D    012 00:01:10:00 00:01:12:00 01:00:02:13 01:00:04:13\n"
        "* FROM CLIP NAME: card_a.mp4\n"
        "* TO CLIP NAME: card_a.mp4\n"
        "004  AX       V     C        00:00:40:00 00:00:41:00 01:00:04:13 01:00:05:13\n"
        "M2   AX       048.0                00:00:40:00\n"
        "* FROM CLIP NAME: Unknown.mov\n", encoding="utf-8")
    back = read_edl(edl, fps=24, files=[FILM, f"{CARDS}/card_a.mp4"])
    assert [e["file"] for e in back["video"]] == [FILM, f"{CARDS}/card_a.mp4", "Unknown.mov"]
    # the 12-frame dissolve is read with the cut in its middle: 6 frames later, the clip before playing on
    assert [(e["src_in"], e["src_out"], e["rec_in"]) for e in back["video"]] == [(540, 593, 14), (1686, 1728, 67), (960, 984, 109)]
    assert back["duration"] == 133
    notes = " ".join(back["notes"])
    assert "speed change" in notes and "1 sound-only event was not read" in notes


# ---------------------------------------------------------------------------------------------------- OTIO

def test_otio_json_is_hand_written_with_the_right_schemas(tmp_path):
    out = write_otio(sample_timeline(), tmp_path / "trailer.otio")
    data = json.loads(out.read_text(encoding="utf-8"))
    schemas = set()

    def walk(node):
        if isinstance(node, dict):
            if "OTIO_SCHEMA" in node:
                schemas.add(node["OTIO_SCHEMA"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    assert schemas == {"Timeline.1", "Stack.1", "Track.1", "Clip.2", "Gap.1", "ExternalReference.1", "Marker.2",
                       "RationalTime.1", "TimeRange.1"}
    v1 = data["tracks"]["children"][0]
    clip = v1["children"][1]
    assert clip["media_references"]["DEFAULT_MEDIA"]["target_url"] == "C:\\Users\\Ana María\\Films\\Tears of Steel.mov"
    assert clip["metadata"]["cutline"] == {"kind": "film", "fit": "fit", "media_width": 1920, "media_height": 800}


@needs_otio
def test_opentimelineio_reads_the_otio_file(tmp_path):
    tl = sample_timeline()
    timeline = otio.adapters.read_from_file(str(write_otio(tl, tmp_path / "trailer.otio")))
    assert [t.name for t in timeline.tracks] == ["V1", "A1", "A2"]
    for track in timeline.tracks:
        assert round(track.duration().to_frames()) == 1673
    assert round(timeline.duration().to_frames()) == 1673
    assert_otio_agrees(timeline.tracks[0], tl["video"])
    assert_otio_agrees(timeline.tracks[1], tl["audio"][0])
    assert_otio_agrees(timeline.tracks[2], tl["audio"][1])
    assert timeline.tracks[1][1].metadata["cutline"]["gain_db"] == 2.5
    assert [m.name for m in timeline.tracks.markers] == ["Music in", "Music out", "Title"]
    assert timeline.tracks.markers[0].comment.startswith("The bed slams in")


# ------------------------------------------------------------------------------------- paths and frame rates

def test_windows_mac_and_network_paths_survive_every_format(tmp_path):
    files = [FILM, "C:/Users/Ana María/Films/Ça & co (v2) #1.mov", "//nas/Edit Share/Ünïcode 片.mov",
             "/Users/ana/Movies/Tears of Steel.mov"]
    video = [{"name": f"Clip {i}", "kind": "film", "file": f, "src_in": 100 * i, "src_out": 100 * i + 24,
              "rec_in": 30 * i, "media_frames": 1000} for i, f in enumerate(files)]
    tl = {"name": "Paths", "fps": 24, "ntsc": False, "width": 1920, "height": 1080, "duration": 120,
          "video": video, "audio": [], "markers": []}
    assert check(tl) == []
    xml_back = read_fcp7_xml(write_fcp7_xml(tl, tmp_path / "p.xml"))
    assert [e["file"] for e in xml_back["video"]] == files
    edl_back = read_edl(write_edl(tl, tmp_path / "p.edl"))
    assert [e["file"] for e in edl_back["video"]] == files
    data = json.loads(write_otio(tl, tmp_path / "p.otio").read_text(encoding="utf-8"))
    urls = [c["media_references"]["DEFAULT_MEDIA"]["target_url"] for c in data["tracks"]["children"][0]["children"]
            if c["OTIO_SCHEMA"] == "Clip.2"]
    assert [u.replace("\\", "/") for u in urls] == files
    if HAVE_OTIO:
        timeline = otio.adapters.read_from_file(str(tmp_path / "p.xml"), adapter_name="fcp_xml")
        assert [tm._url_to_path(c.media_reference.target_url) for c, _, _ in otio_clips(timeline.tracks[0])] == files


def test_ntsc_23976_timeline(tmp_path):
    tl = sample_timeline()
    tl["ntsc"] = True
    xml_path = write_fcp7_xml(tl, tmp_path / "ntsc.xml")
    root = ET.parse(xml_path).getroot()
    assert root.findtext("sequence/rate/timebase") == "24" and root.findtext("sequence/rate/ntsc") == "TRUE"
    assert root.findtext("sequence/timecode/displayformat") == "NDF"   # 23.976 has no drop frame
    back = read_fcp7_xml(xml_path)
    assert (back["fps"], back["ntsc"], back["duration"]) == (24, True, 1673)
    assert_same_events(back["video"], tl["video"], VIDEO_KEYS)
    edl_path = write_edl(tl, tmp_path / "ntsc.edl")
    assert "FCM: NON-DROP FRAME" in edl_path.read_text(encoding="utf-8")
    data = json.loads(write_otio(tl, tmp_path / "ntsc.otio").read_text(encoding="utf-8"))
    assert data["global_start_time"]["rate"] == pytest.approx(24000 / 1001)
    if HAVE_OTIO:
        rate = 24000 / 1001
        timeline = otio.adapters.read_from_file(str(xml_path), adapter_name="fcp_xml")
        assert timeline.tracks[0].duration().rate == pytest.approx(rate)
        assert_otio_agrees(timeline.tracks[0], tl["video"])
        edl = otio.adapters.read_from_file(str(edl_path), adapter_name="cmx_3600", rate=rate)
        assert round(edl.tracks[0].duration().to_frames()) == 1673
        assert_otio_agrees(edl.tracks[0], tl["video"])
        native = otio.adapters.read_from_file(str(tmp_path / "ntsc.otio"))
        assert native.duration().rate == pytest.approx(rate)


def test_2997_uses_drop_frame_timecode(tmp_path):
    tl = sample_timeline()
    tl.update(fps=30, ntsc=True)
    edl_path = write_edl(tl, tmp_path / "df.edl")
    text = edl_path.read_text(encoding="utf-8")
    assert "FCM: DROP FRAME" in text and "00:00:18;00 00:00:19;17 00:00:00;14" in text
    back = read_edl(edl_path, fps=30)
    assert back["ntsc"] is True and back["duration"] == 1673
    assert_same_events(back["video"], tl["video"], ("src_in", "src_out", "rec_in"))
    root = ET.parse(write_fcp7_xml(tl, tmp_path / "df.xml")).getroot()
    assert root.findtext("sequence/timecode/displayformat") == "DF"
    if HAVE_OTIO:
        edl = otio.adapters.read_from_file(str(edl_path), adapter_name="cmx_3600", rate=30000 / 1001)
        assert round(edl.tracks[0].duration().to_frames()) == 1673
        assert_otio_agrees(edl.tracks[0], tl["video"])


def test_media_with_its_own_start_timecode(tmp_path):
    tl = sample_timeline()
    for event in tl["video"] + tl["audio"][0]:
        if event["file"] == FILM:
            event["media_tc_start"] = 86400                       # the film's clock starts at 01:00:00:00
    back = read_fcp7_xml(write_fcp7_xml(tl, tmp_path / "tc.xml"))
    assert back["video"][0]["media_tc_start"] == 86400 and back["video"][0]["src_in"] == 540
    assert "01:00:22:12 01:00:24:11" in write_edl(tl, tmp_path / "tc.edl").read_text(encoding="utf-8")
    if HAVE_OTIO:
        timeline = otio.adapters.read_from_file(str(write_otio(tl, tmp_path / "tc.otio")))
        first = otio_clips(timeline.tracks[0])[0][0]
        assert round(first.source_range.start_time.to_frames()) == 86400 + 540
        assert round(first.media_reference.available_range.start_time.to_frames()) == 86400
        xml = otio.adapters.read_from_file(str(tmp_path / "tc.xml"), adapter_name="fcp_xml")
        assert round(otio_clips(xml.tracks[0])[0][0].source_range.start_time.to_frames()) == 86400 + 540


# ------------------------------------------------------------------------------------------------- compare

def _ripple(events: list[dict]) -> list[dict]:
    """Close the gaps the way an editor's ripple edit does, keeping the head black."""
    position = 14
    out = []
    for event in events:
        event = dict(event, rec_in=position)
        position += event["src_out"] - event["src_in"]
        out.append(event)
    return out


def test_compare_finds_kept_trimmed_moved_removed_replaced_and_added():
    original = sample_timeline()
    events = copy.deepcopy(original["video"][:12])
    events[4]["src_in"] += 6                                     # trimmed head of "Shot at 1:54.20"
    del events[3]                                                # removed "Shot at 1:10.12"
    events[5], events[6] = events[6], events[5]                  # "Shot at 5:30.49" now after "Shot at 7:14.50"
    events[7] = dict(events[7], name="Shot at 9:00.00", src_in=12960, src_out=13011)   # replaces "Shot at 2:30.00"
    events.append(dict(events[0], name="Again: jerk", src_in=540, src_out=560))       # reuses the first line
    events.append({"name": "New card", "kind": "card", "file": f"{CARDS}/card_new.mp4", "src_in": 0,
                   "src_out": 48, "rec_in": 0, "media_frames": 48})
    edited = dict(original, video=_ripple(events))
    report = compare(dict(original, video=original["video"][:12]), edited)
    by_name = {r["name"]: r for r in report if r["event"] is not None}
    assert by_name["Line: You're a jerk, Tom."]["change"] == "kept"
    assert by_name["Shot at 1:10.12"]["change"] == "removed"
    trimmed = by_name["Shot at 1:54.20"]
    assert (trimmed["change"], trimmed["src_shift"], trimmed["length_change"]) == ("trimmed", 6, -6)
    assert by_name["Card: THE WORLD IS ENDING"]["change"] == "kept" and by_name["Card: THE WORLD IS ENDING"]["rec_shift"] == -56
    moved = [r["name"] for r in report if r["change"] == "moved"]
    assert moved in (["Shot at 5:30.49"], ["Shot at 7:14.50"])
    replaced = by_name["Shot at 2:30.00"]
    assert replaced["change"] == "replaced" and replaced["replaced_by"]["name"] == "Shot at 9:00.00"
    added = [r for r in report if r["change"] == "added"]
    assert [a["name"] for a in added] == ["Again: jerk", "New card"]
    assert added[0]["from_event"] == 0 and added[1]["from_event"] is None


def test_compare_matches_media_that_moved_folders():
    original = sample_timeline()
    edited = copy.deepcopy(original)
    for event in edited["video"]:
        event["file"] = event["file"].replace("C:/Users/Ana María", "E:/Edit/Trailer Media").upper()
    assert all(r["change"] == "kept" for r in compare(original, edited))


# ------------------------------------------------------------------------- reading other programs' exports

PREMIERE_STYLE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xmeml>
<xmeml version="4">
	<sequence id="sequence-1" TL.SQAudioVisibleBase="0" TL.SQVideoVisibleBase="0" TL.SQVisibleBaseTime="0" TL.SQAVDividerPosition="0.5" TL.SQHideShyTracks="0" TL.SQHeaderWidth="236" Monitor.ProgramZoomOut="1065945945945" Monitor.ProgramZoomIn="0" TL.SQTimePerPixel="0.2" MZ.EditLine="0" MZ.Sequence.PreviewFrameSizeHeight="1080" MZ.Sequence.PreviewFrameSizeWidth="1920" MZ.Sequence.AudioTimeDisplayFormat="200" MZ.Sequence.PreviewRenderingClassID="1061109567" MZ.Sequence.PreviewRenderingPresetCodec="1634755443" MZ.Sequence.PreviewRenderingPresetPath="EncoderPresets/SequencePreview/795454d9-d3c2-429d-9474-923ab13b7018/QuickTime.epr" MZ.Sequence.PreviewUseMaxRenderQuality="false" MZ.Sequence.PreviewUseMaxBitDepth="false" MZ.Sequence.EditingModeGUID="795454d9-d3c2-429d-9474-923ab13b7018" MZ.Sequence.VideoTimeDisplayFormat="110" MZ.WorkOutPoint="15522048000000" MZ.WorkInPoint="0" explodedTracks="true">
		<uuid>3f6d2c1e-8a0b-4a43-9b8e-1c2d3e4f5a6b</uuid>
		<duration>600</duration>
		<rate>
			<timebase>24</timebase>
			<ntsc>TRUE</ntsc>
		</rate>
		<name>Tears of Steel - Trailer (editor v2)</name>
		<media>
			<video>
				<format>
					<samplecharacteristics>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<codec>
							<name>Apple ProRes 422</name>
							<appspecificdata>
								<appname>Final Cut Pro</appname>
								<appmanufacturer>Apple Inc.</appmanufacturer>
								<appversion>7.0</appversion>
								<data>
									<qtcodec>
										<codecname>Apple ProRes 422</codecname>
										<codectypename>Apple ProRes 422</codectypename>
										<codectypecode>apcn</codectypecode>
										<codecvendorcode>appl</codecvendorcode>
										<spatialquality>1024</spatialquality>
										<temporalquality>0</temporalquality>
										<keyframerate>0</keyframerate>
										<datarate>0</datarate>
									</qtcodec>
								</data>
							</appspecificdata>
						</codec>
						<width>1920</width>
						<height>1080</height>
						<anamorphic>FALSE</anamorphic>
						<pixelaspectratio>square</pixelaspectratio>
						<fielddominance>none</fielddominance>
						<colordepth>24</colordepth>
					</samplecharacteristics>
				</format>
				<track TL.SQTrackShy="0" TL.SQTrackExpandedHeight="41" TL.SQTrackExpanded="0" MZ.TrackTargeted="1">
					<clipitem id="clipitem-1" frameBlend="FALSE">
						<masterclipid>masterclip-1</masterclipid>
						<name>Line: You're a jerk, Tom.</name>
						<enabled>TRUE</enabled>
						<duration>17620</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>14</start>
						<end>61</end>
						<in>540</in>
						<out>587</out>
						<pproTicksIn>5720075520000</pproTicksIn>
						<pproTicksOut>6218018928000</pproTicksOut>
						<alphatype>none</alphatype>
						<pixelaspectratio>square</pixelaspectratio>
						<anamorphic>FALSE</anamorphic>
						<file id="file-1">
							<name>Tears of Steel.mov</name>
							<pathurl>file://localhost/C%3a/Users/Ana%20Mar%C3%ADa/Films/Tears%20of%20Steel.mov</pathurl>
							<rate>
								<timebase>24</timebase>
								<ntsc>TRUE</ntsc>
							</rate>
							<duration>17620</duration>
							<timecode>
								<rate>
									<timebase>24</timebase>
									<ntsc>TRUE</ntsc>
								</rate>
								<string>00:00:00:00</string>
								<frame>0</frame>
								<displayformat>NDF</displayformat>
								<reel>
									<name></name>
								</reel>
							</timecode>
							<media>
								<video>
									<samplecharacteristics>
										<rate>
											<timebase>24</timebase>
											<ntsc>TRUE</ntsc>
										</rate>
										<width>1920</width>
										<height>800</height>
										<anamorphic>FALSE</anamorphic>
										<pixelaspectratio>square</pixelaspectratio>
										<fielddominance>none</fielddominance>
									</samplecharacteristics>
								</video>
								<audio>
									<samplecharacteristics>
										<depth>16</depth>
										<samplerate>48000</samplerate>
									</samplecharacteristics>
									<channelcount>2</channelcount>
								</audio>
							</media>
						</file>
						<filter>
							<effect>
								<name>Basic Motion</name>
								<effectid>basic</effectid>
								<effectcategory>motion</effectcategory>
								<effecttype>motion</effecttype>
								<mediatype>video</mediatype>
								<pproBypass>false</pproBypass>
								<parameter authoringApp="PremierePro">
									<parameterid>scale</parameterid>
									<name>Scale</name>
									<valuemin>0</valuemin>
									<valuemax>1000</valuemax>
									<value>100</value>
								</parameter>
								<parameter authoringApp="PremierePro">
									<parameterid>center</parameterid>
									<name>Center</name>
									<value>
										<horiz>0</horiz>
										<vert>0</vert>
									</value>
								</parameter>
							</effect>
						</filter>
						<link>
							<linkclipref>clipitem-1</linkclipref>
							<mediatype>video</mediatype>
							<trackindex>1</trackindex>
							<clipindex>1</clipindex>
						</link>
						<link>
							<linkclipref>clipitem-20</linkclipref>
							<mediatype>audio</mediatype>
							<trackindex>1</trackindex>
							<clipindex>1</clipindex>
							<groupindex>1</groupindex>
						</link>
						<link>
							<linkclipref>clipitem-22</linkclipref>
							<mediatype>audio</mediatype>
							<trackindex>2</trackindex>
							<clipindex>1</clipindex>
							<groupindex>1</groupindex>
						</link>
						<logginginfo>
							<description></description>
							<scene></scene>
							<shottake></shottake>
							<lognote></lognote>
						</logginginfo>
						<labels>
							<label2>Iris</label2>
						</labels>
					</clipitem>
					<clipitem id="clipitem-2" frameBlend="FALSE">
						<masterclipid>masterclip-1</masterclipid>
						<name>Line: Why don't you just admit</name>
						<enabled>TRUE</enabled>
						<duration>17620</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>61</start>
						<end>-1</end>
						<in>716</in>
						<out>835</out>
						<alphatype>none</alphatype>
						<pixelaspectratio>square</pixelaspectratio>
						<anamorphic>FALSE</anamorphic>
						<file id="file-1"/>
						<labels>
							<label2>Iris</label2>
						</labels>
					</clipitem>
					<transitionitem>
						<start>160</start>
						<end>180</end>
						<alignment>center</alignment>
						<cutPointTicks>105945840000</cutPointTicks>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<effect>
							<name>Cross Dissolve</name>
							<effectid>Cross Dissolve</effectid>
							<effectcategory>Dissolve</effectcategory>
							<effecttype>transition</effecttype>
							<mediatype>video</mediatype>
							<wipecode>0</wipecode>
							<wipeaccuracy>100</wipeaccuracy>
							<startratio>0</startratio>
							<endratio>1</endratio>
							<reverse>FALSE</reverse>
						</effect>
					</transitionitem>
					<clipitem id="clipitem-3" frameBlend="FALSE">
						<masterclipid>masterclip-1</masterclipid>
						<name>Shot at 1:10.12</name>
						<enabled>TRUE</enabled>
						<duration>17620</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>-1</start>
						<end>260</end>
						<in>1650</in>
						<out>1750</out>
						<alphatype>none</alphatype>
						<pixelaspectratio>square</pixelaspectratio>
						<anamorphic>FALSE</anamorphic>
						<file id="file-1"/>
					</clipitem>
					<clipitem id="clipitem-4" frameBlend="FALSE">
						<masterclipid>masterclip-1</masterclipid>
						<name>Shot at 2:00.00</name>
						<enabled>FALSE</enabled>
						<duration>17620</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>260</start>
						<end>300</end>
						<in>2880</in>
						<out>2920</out>
						<file id="file-1"/>
					</clipitem>
					<clipitem id="clipitem-5" frameBlend="FALSE">
						<masterclipid>masterclip-2</masterclipid>
						<name>Card: THE WORLD IS ENDING</name>
						<enabled>TRUE</enabled>
						<duration>48</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>300</start>
						<end>348</end>
						<in>0</in>
						<out>48</out>
						<alphatype>none</alphatype>
						<pixelaspectratio>square</pixelaspectratio>
						<anamorphic>FALSE</anamorphic>
						<file id="file-2">
							<name>card_a.mp4</name>
							<pathurl>file://localhost/C%3a/Users/Ana%20Mar%C3%ADa/Films/Cutline/Tears%20of%20Steel/cards/card_a.mp4</pathurl>
							<rate>
								<timebase>24</timebase>
								<ntsc>TRUE</ntsc>
							</rate>
							<duration>48</duration>
							<timecode>
								<rate>
									<timebase>24</timebase>
									<ntsc>TRUE</ntsc>
								</rate>
								<string>00:00:00:00</string>
								<frame>0</frame>
								<displayformat>NDF</displayformat>
							</timecode>
							<media>
								<video>
									<samplecharacteristics>
										<width>1920</width>
										<height>1080</height>
									</samplecharacteristics>
								</video>
							</media>
						</file>
						<logginginfo>
							<description>Title card</description>
							<scene></scene>
							<shottake></shottake>
							<lognote>cutline:card</lognote>
						</logginginfo>
						<labels>
							<label2>Mango</label2>
						</labels>
					</clipitem>
					<clipitem id="clipitem-6" frameBlend="FALSE">
						<masterclipid>masterclip-3</masterclipid>
						<name>Nested Sequence 01</name>
						<enabled>TRUE</enabled>
						<duration>52</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>348</start>
						<end>400</end>
						<in>0</in>
						<out>52</out>
						<sequence id="sequence-2">
							<duration>52</duration>
							<rate>
								<timebase>24</timebase>
								<ntsc>TRUE</ntsc>
							</rate>
							<name>Nested Sequence 01</name>
							<media>
								<video>
									<track>
										<clipitem id="clipitem-7" frameBlend="FALSE">
											<name>Inside the nest</name>
											<enabled>TRUE</enabled>
											<duration>17620</duration>
											<rate>
												<timebase>24</timebase>
												<ntsc>TRUE</ntsc>
											</rate>
											<start>0</start>
											<end>52</end>
											<in>3000</in>
											<out>3052</out>
											<file id="file-1"/>
										</clipitem>
									</track>
								</video>
							</media>
						</sequence>
					</clipitem>
					<clipitem id="clipitem-8" frameBlend="FALSE">
						<masterclipid>masterclip-1</masterclipid>
						<name>Shot at 2:46.67</name>
						<enabled>TRUE</enabled>
						<duration>17620</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>400</start>
						<end>460</end>
						<in>4000</in>
						<out>4060</out>
						<file id="file-1"/>
						<filter>
							<effect>
								<name>Basic Motion</name>
								<effectid>basic</effectid>
								<effectcategory>motion</effectcategory>
								<effecttype>motion</effecttype>
								<mediatype>video</mediatype>
								<parameter authoringApp="PremierePro">
									<parameterid>scale</parameterid>
									<name>Scale</name>
									<valuemin>0</valuemin>
									<valuemax>1000</valuemax>
									<value>110</value>
								</parameter>
							</effect>
						</filter>
					</clipitem>
					<clipitem id="clipitem-9" frameBlend="FALSE">
						<masterclipid>masterclip-4</masterclipid>
						<name>Black Video</name>
						<enabled>TRUE</enabled>
						<duration>1296000</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>460</start>
						<end>472</end>
						<in>107892</in>
						<out>107904</out>
						<file id="file-3">
							<name>Black Video</name>
							<mediaSource>Slug</mediaSource>
							<rate>
								<timebase>24</timebase>
								<ntsc>TRUE</ntsc>
							</rate>
							<timecode>
								<rate>
									<timebase>24</timebase>
									<ntsc>TRUE</ntsc>
								</rate>
								<string>00:00:00:00</string>
								<frame>0</frame>
								<displayformat>NDF</displayformat>
							</timecode>
							<media>
								<video>
									<samplecharacteristics>
										<width>1920</width>
										<height>1080</height>
									</samplecharacteristics>
								</video>
							</media>
						</file>
					</clipitem>
					<clipitem id="clipitem-10" frameBlend="FALSE">
						<masterclipid>masterclip-1</masterclipid>
						<name>Shot at 3:28.33</name>
						<enabled>TRUE</enabled>
						<duration>17620</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>472</start>
						<end>560</end>
						<in>5000</in>
						<out>5088</out>
						<file id="file-1"/>
					</clipitem>
					<enabled>TRUE</enabled>
					<locked>FALSE</locked>
				</track>
				<track TL.SQTrackShy="0" TL.SQTrackExpandedHeight="41" TL.SQTrackExpanded="0" MZ.TrackTargeted="0">
					<clipitem id="clipitem-11" frameBlend="FALSE">
						<masterclipid>masterclip-1</masterclipid>
						<name>Insert from 6:15</name>
						<enabled>TRUE</enabled>
						<duration>17620</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>500</start>
						<end>520</end>
						<in>9000</in>
						<out>9020</out>
						<file id="file-1"/>
					</clipitem>
					<enabled>TRUE</enabled>
					<locked>FALSE</locked>
				</track>
			</video>
			<audio>
				<numOutputChannels>2</numOutputChannels>
				<format>
					<samplecharacteristics>
						<depth>16</depth>
						<samplerate>48000</samplerate>
					</samplecharacteristics>
				</format>
				<outputs>
					<group>
						<index>1</index>
						<numchannels>1</numchannels>
						<downmix>0</downmix>
						<channel>
							<index>1</index>
						</channel>
					</group>
					<group>
						<index>2</index>
						<numchannels>1</numchannels>
						<downmix>0</downmix>
						<channel>
							<index>2</index>
						</channel>
					</group>
				</outputs>
				<track TL.SQTrackAudioKeyframeStyle="0" TL.SQTrackShy="0" TL.SQTrackExpandedHeight="41" TL.SQTrackExpanded="0" MZ.TrackTargeted="1" PannerCurrentValue="0.5" PannerIsInverted="true" PannerStartKeyframe="-91445760000000000,0.5,0,0,0,0,0,0" PannerName="Balance" currentExplodedTrackIndex="0" totalExplodedTrackCount="2" premiereTrackType="Stereo">
					<clipitem id="clipitem-20" premiereChannelType="stereo">
						<masterclipid>masterclip-1</masterclipid>
						<name>Line: You're a jerk, Tom.</name>
						<enabled>TRUE</enabled>
						<duration>17620</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>14</start>
						<end>61</end>
						<in>540</in>
						<out>587</out>
						<file id="file-1"/>
						<sourcetrack>
							<mediatype>audio</mediatype>
							<trackindex>1</trackindex>
						</sourcetrack>
						<filter>
							<effect>
								<name>Audio Levels</name>
								<effectid>audiolevels</effectid>
								<effectcategory>audiolevels</effectcategory>
								<effecttype>audiolevels</effecttype>
								<mediatype>audio</mediatype>
								<parameter authoringApp="PremierePro">
									<parameterid>level</parameterid>
									<name>Level</name>
									<valuemin>0</valuemin>
									<valuemax>3.98109</valuemax>
									<value>1.33352</value>
									<keyframe>
										<when>540</when>
										<value>0</value>
									</keyframe>
									<keyframe>
										<when>548</when>
										<value>1.33352</value>
									</keyframe>
									<keyframe>
										<when>585</when>
										<value>1.33352</value>
									</keyframe>
									<keyframe>
										<when>587</when>
										<value>0</value>
									</keyframe>
								</parameter>
							</effect>
						</filter>
						<link>
							<linkclipref>clipitem-1</linkclipref>
							<mediatype>video</mediatype>
							<trackindex>1</trackindex>
							<clipindex>1</clipindex>
						</link>
						<link>
							<linkclipref>clipitem-20</linkclipref>
							<mediatype>audio</mediatype>
							<trackindex>1</trackindex>
							<clipindex>1</clipindex>
							<groupindex>1</groupindex>
						</link>
						<link>
							<linkclipref>clipitem-22</linkclipref>
							<mediatype>audio</mediatype>
							<trackindex>2</trackindex>
							<clipindex>1</clipindex>
							<groupindex>1</groupindex>
						</link>
					</clipitem>
					<transitionitem>
						<start>200</start>
						<end>210</end>
						<alignment>start-black</alignment>
						<cutPointTicks>0</cutPointTicks>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<effect>
							<name>Cross Fade (+3dB)</name>
							<effectid>KGAudioTransCrossFade3dB</effectid>
							<effectcategory>audiotransition</effectcategory>
							<effecttype>transition</effecttype>
							<mediatype>audio</mediatype>
						</effect>
					</transitionitem>
					<clipitem id="clipitem-21" premiereChannelType="stereo">
						<name>Room tone</name>
						<enabled>TRUE</enabled>
						<duration>17620</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>-1</start>
						<end>300</end>
						<in>2000</in>
						<out>2100</out>
						<file id="file-1"/>
						<sourcetrack>
							<mediatype>audio</mediatype>
							<trackindex>1</trackindex>
						</sourcetrack>
					</clipitem>
					<enabled>TRUE</enabled>
					<locked>FALSE</locked>
					<outputchannelindex>1</outputchannelindex>
				</track>
				<track TL.SQTrackAudioKeyframeStyle="0" TL.SQTrackShy="0" TL.SQTrackExpandedHeight="41" TL.SQTrackExpanded="0" MZ.TrackTargeted="1" PannerCurrentValue="0.5" PannerIsInverted="true" PannerStartKeyframe="-91445760000000000,0.5,0,0,0,0,0,0" PannerName="Balance" currentExplodedTrackIndex="1" totalExplodedTrackCount="2" premiereTrackType="Stereo">
					<clipitem id="clipitem-22" premiereChannelType="stereo">
						<name>Line: You're a jerk, Tom.</name>
						<enabled>TRUE</enabled>
						<duration>17620</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>14</start>
						<end>61</end>
						<in>540</in>
						<out>587</out>
						<file id="file-1"/>
						<sourcetrack>
							<mediatype>audio</mediatype>
							<trackindex>2</trackindex>
						</sourcetrack>
					</clipitem>
					<transitionitem>
						<start>200</start>
						<end>210</end>
						<alignment>start-black</alignment>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<effect>
							<name>Cross Fade (+3dB)</name>
							<effectid>KGAudioTransCrossFade3dB</effectid>
							<effecttype>transition</effecttype>
							<mediatype>audio</mediatype>
						</effect>
					</transitionitem>
					<clipitem id="clipitem-23" premiereChannelType="stereo">
						<name>Room tone</name>
						<enabled>TRUE</enabled>
						<duration>17620</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>-1</start>
						<end>300</end>
						<in>2000</in>
						<out>2100</out>
						<file id="file-1"/>
						<sourcetrack>
							<mediatype>audio</mediatype>
							<trackindex>2</trackindex>
						</sourcetrack>
					</clipitem>
					<enabled>TRUE</enabled>
					<locked>FALSE</locked>
					<outputchannelindex>2</outputchannelindex>
				</track>
				<track currentExplodedTrackIndex="0" totalExplodedTrackCount="2" premiereTrackType="Stereo">
					<clipitem id="clipitem-24" premiereChannelType="stereo">
						<name>Music bed</name>
						<enabled>TRUE</enabled>
						<duration>4320</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>315</start>
						<end>560</end>
						<in>0</in>
						<out>245</out>
						<file id="file-4">
							<name>Steel Rain – bed.wav</name>
							<pathurl>file://localhost/C%3a/Users/Ana%20Mar%C3%ADa/Music/Steel%20Rain%20%E2%80%93%20bed.wav</pathurl>
							<rate>
								<timebase>24</timebase>
								<ntsc>TRUE</ntsc>
							</rate>
							<duration>4320</duration>
							<media>
								<audio>
									<samplecharacteristics>
										<depth>16</depth>
										<samplerate>48000</samplerate>
									</samplecharacteristics>
									<channelcount>2</channelcount>
								</audio>
							</media>
						</file>
						<sourcetrack>
							<mediatype>audio</mediatype>
							<trackindex>1</trackindex>
						</sourcetrack>
						<filter>
							<effect>
								<name>Audio Levels</name>
								<effectid>audiolevels</effectid>
								<effectcategory>audiolevels</effectcategory>
								<effecttype>audiolevels</effecttype>
								<mediatype>audio</mediatype>
								<parameter authoringApp="PremierePro">
									<parameterid>level</parameterid>
									<name>Level</name>
									<valuemin>0</valuemin>
									<valuemax>3.98109</valuemax>
									<value>0.707946</value>
								</parameter>
							</effect>
						</filter>
					</clipitem>
					<enabled>TRUE</enabled>
					<locked>FALSE</locked>
					<outputchannelindex>1</outputchannelindex>
				</track>
				<track currentExplodedTrackIndex="1" totalExplodedTrackCount="2" premiereTrackType="Stereo">
					<clipitem id="clipitem-25" premiereChannelType="stereo">
						<name>Music bed</name>
						<enabled>TRUE</enabled>
						<duration>4320</duration>
						<rate>
							<timebase>24</timebase>
							<ntsc>TRUE</ntsc>
						</rate>
						<start>315</start>
						<end>560</end>
						<in>0</in>
						<out>245</out>
						<file id="file-4"/>
						<sourcetrack>
							<mediatype>audio</mediatype>
							<trackindex>2</trackindex>
						</sourcetrack>
					</clipitem>
					<enabled>TRUE</enabled>
					<locked>FALSE</locked>
					<outputchannelindex>2</outputchannelindex>
				</track>
				<track currentExplodedTrackIndex="0" totalExplodedTrackCount="2" premiereTrackType="Stereo">
					<enabled>TRUE</enabled>
					<locked>FALSE</locked>
					<outputchannelindex>1</outputchannelindex>
				</track>
				<track currentExplodedTrackIndex="1" totalExplodedTrackCount="2" premiereTrackType="Stereo">
					<enabled>TRUE</enabled>
					<locked>FALSE</locked>
					<outputchannelindex>2</outputchannelindex>
				</track>
			</audio>
		</media>
		<timecode>
			<rate>
				<timebase>24</timebase>
				<ntsc>TRUE</ntsc>
			</rate>
			<string>00:00:00:00</string>
			<frame>0</frame>
			<displayformat>NDF</displayformat>
		</timecode>
		<marker>
			<comment>Bed comes in here</comment>
			<name>Music in</name>
			<in>315</in>
			<out>-1</out>
		</marker>
		<labels>
			<label2>Forest</label2>
		</labels>
	</sequence>
</xmeml>
"""


def test_reads_a_premiere_pro_export(tmp_path):
    path = tmp_path / "Tears of Steel - Trailer (editor v2).xml"
    path.write_text(PREMIERE_STYLE, encoding="utf-8")
    tl = read_fcp7_xml(path)
    assert (tl["name"], tl["fps"], tl["ntsc"], tl["width"], tl["height"], tl["duration"]) == (
        "Tears of Steel - Trailer (editor v2)", 24, True, 1920, 1080, 600)
    got = [(e["name"], e["kind"], e["src_in"], e["src_out"], e["rec_in"]) for e in tl["video"]]
    assert got == [
        ("Line: You're a jerk, Tom.", "film", 540, 587, 14),
        ("Line: Why don't you just admit", "film", 716, 825, 61),     # ends on the dissolve's cut (frame 170)
        ("Shot at 1:10.12", "film", 1660, 1750, 170),                  # starts on it
        ("Card: THE WORLD IS ENDING", "card", 0, 48, 300),
        ("Shot at 2:46.67", "film", 4000, 4060, 400),
        ("Shot at 3:28.33", "film", 5000, 5028, 472),                  # V2 covers frames 500-520
        ("Insert from 6:15", "film", 9000, 9020, 500),
        ("Shot at 3:28.33", "film", 5048, 5088, 520),
    ]
    assert all(e["file"] == FILM for e in tl["video"] if e["kind"] == "film")
    assert tl["video"][3]["file"] == f"{CARDS}/card_a.mp4" and tl["video"][3]["media_frames"] == 48
    assert tl["video"][0]["media_frames"] == FILM_FRAMES and tl["video"][0]["media_height"] == 800
    assert len(tl["audio"]) == 3 and tl["audio"][2] == []
    jerk, room = tl["audio"][0]
    assert (jerk["gain_db"], jerk["fade_in"], jerk["fade_out"]) == (2.5, 8, 2)
    assert (room["rec_in"], room["src_in"], room["src_out"], room["fade_in"]) == (200, 2000, 2100, 10)
    music = tl["audio"][1][0]
    assert music["file"] == MUSIC and music["gain_db"] == -3.0 and music["media_frames"] == 4320
    assert tl["markers"] == [{"frame": 315, "name": "Music in", "note": "Bed comes in here"}]
    notes = "\n".join(tl["notes"])
    for words in ("'Cross Dissolve' from frame 160 to 180", "'Shot at 2:00.00' at frame 260 is switched off",
                  "nested sequence 'Nested Sequence 01'", "'Black Video' at frame 460 is made by the editing program",
                  "scaled to 110%", "2 video tracks hold clips"):
        assert words in notes, words
    assert check(dict(tl, notes=None)) == []
    if HAVE_OTIO:   # OpenTimelineIO agrees on where V1's clips sit
        timeline = otio.adapters.read_from_file(str(path), adapter_name="fcp_xml")
        starts = [s for c, s, n in otio_items(timeline.tracks[0]) if isinstance(c, otio.schema.Clip)]
        assert starts[:3] == [14, 61, 170]


FCP7_STYLE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xmeml>
<xmeml version="5">
  <project>
    <name>Trailer project</name>
    <children>
      <bin>
        <name>Sequences</name>
        <children>
          <sequence id="seq-a">
            <name>Teaser</name>
            <duration>200</duration>
            <rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>
            <in>-1</in>
            <out>-1</out>
            <timecode>
              <rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>
              <string>01:00:00;00</string>
              <frame>107892</frame>
              <displayformat>DF</displayformat>
            </timecode>
            <media>
              <video>
                <format><samplecharacteristics><width>1920</width><height>1080</height></samplecharacteristics></format>
                <track>
                  <clipitem id="a1">
                    <name>Opening</name>
                    <duration>9000</duration>
                    <rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>
                    <start>30</start>
                    <end>90</end>
                    <in>300</in>
                    <out>360</out>
                    <file id="f1">
                      <name>Tears of Steel.mov</name>
                      <pathurl>file:///C:/Users/Ana%20Mar%C3%ADa/Films/Tears%20of%20Steel.mov</pathurl>
                      <rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>
                      <duration>9000</duration>
                      <timecode>
                        <rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>
                        <string>00:59:58;00</string>
                        <displayformat>DF</displayformat>
                      </timecode>
                      <media>
                        <video><samplecharacteristics><width>1920</width><height>800</height></samplecharacteristics></video>
                        <audio><channelcount>2</channelcount></audio>
                      </media>
                    </file>
                  </clipitem>
                  <clipitem id="a2">
                    <name>Second</name>
                    <duration>9000</duration>
                    <rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>
                    <start>90</start>
                    <end>150</end>
                    <in>900</in>
                    <out>960</out>
                    <file id="f1"/>
                  </clipitem>
                </track>
              </video>
              <audio>
                <track>
                  <clipitem id="a3">
                    <name>Opening</name>
                    <rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>
                    <start>30</start>
                    <end>90</end>
                    <in>300</in>
                    <out>360</out>
                    <file id="f1"/>
                    <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>
                  </clipitem>
                </track>
                <track>
                  <clipitem id="a4">
                    <name>Opening</name>
                    <rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>
                    <start>30</start>
                    <end>90</end>
                    <in>300</in>
                    <out>360</out>
                    <file id="f1"/>
                    <sourcetrack><mediatype>audio</mediatype><trackindex>2</trackindex></sourcetrack>
                  </clipitem>
                </track>
                <track>
                  <clipitem id="a5">
                    <name>Voice over</name>
                    <rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>
                    <start>100</start>
                    <end>160</end>
                    <in>0</in>
                    <out>60</out>
                    <file id="f2">
                      <name>vo.wav</name>
                      <pathurl>file://nas/Edit%20Share/vo.wav</pathurl>
                      <duration>600</duration>
                    </file>
                  </clipitem>
                </track>
              </audio>
            </media>
          </sequence>
          <sequence id="seq-b">
            <name>Trailer</name>
            <duration>10</duration>
            <rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>
            <media><video><track/></video></media>
          </sequence>
        </children>
      </bin>
    </children>
  </project>
</xmeml>
"""


def test_reads_an_fcp7_style_export_without_premiere_extras(tmp_path):
    """Version 5, a project with bins, file:/// paths, a network path, stereo as plain linked tracks."""
    path = tmp_path / "fcp7.xml"
    path.write_text(FCP7_STYLE, encoding="utf-8")
    tl = read_fcp7_xml(path)
    assert (tl["name"], tl["fps"], tl["ntsc"], tl["duration"]) == ("Teaser", 30, True, 200)
    assert [(e["src_in"], e["src_out"], e["rec_in"]) for e in tl["video"]] == [(300, 360, 30), (900, 960, 90)]
    assert tl["video"][0]["file"] == FILM and tl["video"][0]["media_tc_start"] == 107832
    assert len(tl["audio"]) == 2                                   # a stereo pair, then a mono voice-over
    assert [e["name"] for e in tl["audio"][0]] == ["Opening"]
    assert tl["audio"][1][0]["file"] == "//nas/Edit Share/vo.wav"
    assert "the file holds 2 sequences; read 'Teaser'" in tl["notes"]
    assert any("mono" in n for n in tl["notes"])
    assert read_fcp7_xml(path, sequence="Trailer")["duration"] == 10
    with pytest.raises(ValueError):
        read_fcp7_xml(path, sequence="Missing")


def dissolve_timeline() -> dict:
    """The sample with a cross dissolve on every cut where two film clips touch (6 frames each side)."""
    tl = sample_timeline()
    v = tl["video"]
    for a, b in zip(v, v[1:]):
        if a["kind"] == b["kind"] == "film" and a["rec_in"] + a["src_out"] - a["src_in"] == b["rec_in"] \
                and a["src_out"] - a["src_in"] >= 12 and b["src_out"] - b["src_in"] >= 12:
            a["x_out"] = b["x_in"] = 6
    return tl


def test_dissolves_round_trip_through_the_fcp7_xml(tmp_path):
    tl = dissolve_timeline()
    n = sum(1 for e in tl["video"] if e.get("x_out"))
    assert n >= 5
    out = write_fcp7_xml(tl, tmp_path / "trailer.xml")
    root = ET.parse(out).getroot()
    items = root.findall(".//video/track/transitionitem")
    assert len(items) == n
    for item in items:
        assert item.findtext("alignment") == "center"
        assert int(item.findtext("end")) - int(item.findtext("start")) == 12
        assert item.findtext("effect/name") == "Cross Dissolve"
    back = read_fcp7_xml(out)
    assert_same_events(back["video"], tl["video"], VIDEO_KEYS)       # clips keep their cut points
    assert all(r["change"] == "kept" for r in compare(tl, back))


@needs_otio
def test_opentimelineio_reads_the_dissolves(tmp_path):
    tl = dissolve_timeline()
    n = sum(1 for e in tl["video"] if e.get("x_out"))
    for path, adapter in ((write_fcp7_xml(tl, tmp_path / "t.xml"), "fcp_xml"), (write_otio(tl, tmp_path / "t.otio"), None)):
        timeline = otio.adapters.read_from_file(str(path), adapter_name=adapter) if adapter else \
            otio.adapters.read_from_file(str(path))
        video = [t for t in timeline.tracks if t.kind == otio.schema.TrackKind.Video][0]
        trans = [c for c in video if isinstance(c, otio.schema.Transition)]
        assert len(trans) == n, path
        assert all(round(t.in_offset.to_frames()) == 6 and round(t.out_offset.to_frames()) == 6 for t in trans)
        assert_otio_agrees(video, [e for e in tl["video"]])


def test_dissolves_round_trip_through_the_edl(tmp_path):
    """The EDL carries each cross dissolve the CMX3600 way (a zero-length line, then a D line) and reads it back
    with the cut in the dissolve's middle, so the clips keep their cut points."""
    tl = dissolve_timeline()
    n = sum(1 for e in tl["video"] if e.get("x_out"))
    out = write_edl(tl, tmp_path / "trailer.edl")
    lines = out.read_bytes().decode("utf-8").split("\r\n")
    d_lines = [l for l in lines if l[:3].isdigit() and l.split()[3] == "D"]
    assert len(d_lines) == n and all(l.split()[4] == "012" for l in d_lines)
    for i, line in enumerate(lines):
        if line in d_lines:
            before = lines[i - 1].split()
            assert before[0] == line.split()[0] and before[3] == "C"         # same event, zero length
            assert before[4] == before[5] and before[6] == before[7] == line.split()[7]
            assert lines[i + 1].startswith("* FROM CLIP NAME: ") and lines[i + 2].startswith("* TO CLIP NAME: ")
    back = read_edl(out, fps=24)
    assert back["duration"] == 1673 and not any("dissolve" in note for note in back["notes"])
    assert_same_events(back["video"], tl["video"], ("name", "src_in", "src_out", "rec_in"))
    assert all(r["change"] == "kept" for r in compare(tl, back))
    write_edl(tl, tmp_path / "a1.edl", "A1")                              # sound tracks stay straight cuts
    assert not [l for l in (tmp_path / "a1.edl").read_text().splitlines() if l[:3].isdigit() and l.split()[3] != "C"]


@needs_otio
def test_opentimelineio_reads_the_edl_dissolves(tmp_path):
    tl = dissolve_timeline()
    n = sum(1 for e in tl["video"] if e.get("x_out"))
    timeline = otio.adapters.read_from_file(str(write_edl(tl, tmp_path / "t.edl")), adapter_name="cmx_3600", rate=24)
    track = timeline.tracks[0]
    assert round(track.duration().to_frames()) == 1673
    trans = [c for c in track if isinstance(c, otio.schema.Transition)]
    assert len(trans) == n
    assert all(round((t.in_offset + t.out_offset).to_frames()) == 12 for t in trans)
