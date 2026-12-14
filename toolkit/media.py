"""Reading a film or episode: audio, speech, shot changes and sound events.

Everything here runs locally on the machine (no upload of the client's video):
  * ffmpeg decodes the audio track,
  * faster-whisper (OpenAI Whisper) transcribes speech with a time for every word,
  * PySceneDetect finds shot changes (cuts) in the picture,
  * an Audio Spectrogram Transformer (AudioSet labels, ONNX) spots non-speech
    sounds such as music, gunshots or a phone ringing, for SDH sound cues.

Models download once from Hugging Face and are then cached.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
DEFAULT_ASR_MODEL = os.environ.get("TOOLKIT_WHISPER_MODEL", "large-v3-turbo")
SOUND_MODEL = "onnx-community/ast-finetuned-audioset-10-10-0.4593-ONNX"


@dataclass
class Word:
    text: str      # as Whisper gives it, usually with a leading space
    start: float   # seconds
    end: float
    prob: float    # Whisper's confidence, 0-1


@dataclass
class SoundEvent:
    label: str     # AudioSet label, e.g. "Gunshot, gunfire"
    start: float   # the stretch without dialogue that was listened to
    end: float
    prob: float
    peak: float | None = None   # when that stretch is loudest (where a short sound most likely is)


def load_audio(video: str | Path) -> np.ndarray:
    """Decode the first audio track to 16 kHz mono float32 with ffmpeg.

    Sample 0 is the start of the file as a player shows it. A sound track that starts later than
    the picture (common after an edit or a re-wrap) is padded with silence, and holes in a broken
    recording are filled, so every time measured on the sound is a time on the film's own clock.
    Without this, subtitles came out early by however late the sound track started."""
    if not Path(video).is_file():
        raise FileNotFoundError(f"cannot find {video}")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
           "-af", "aresample=async=1:first_pts=0", "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True)
    if out.returncode != 0 or not out.stdout:
        msg = [x for x in out.stderr.decode(errors="replace").splitlines() if x.strip()]
        raise RuntimeError(f"could not read audio from {video}" + (f" ({msg[-1].strip()})" if msg else
                                                                   " (no audio track?)"))
    return np.frombuffer(out.stdout, dtype=np.float32)


def _probe(video: str | Path) -> tuple[bool, float | None]:
    """(has a picture, frames a second) read with PyAV, for where ffprobe is not installed (the Mac app)."""
    import av

    with av.open(str(video)) as c:
        if not c.streams.video:
            return False, None
        v = c.streams.video[0]
        rate = v.base_rate or v.average_rate or v.guessed_rate
        return True, (round(float(rate), 3) if rate else None)


def has_video(video: str | Path) -> bool:
    import shutil

    if not shutil.which("ffprobe"):
        try:
            return _probe(video)[0]
        except Exception:
            return False
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_type",
                          "-of", "csv=p=0", str(video)], capture_output=True, text=True)
    return "video" in out.stdout


STANDARD_RATES = (23.976, 24.0, 25.0, 29.97, 30.0, 48.0, 50.0, 59.94, 60.0)


def picture_clock(video: str | Path) -> dict:
    """When each picture frame is really shown, on the same clock as `load_audio`.

    Returns {"start": seconds before the first frame, "times": [a time for every frame] or None,
    "variable": True when the frames are not evenly spaced, "fps": frames a second to time on}.
    Phone and screen recordings have a variable frame rate, and some files show their first frame
    late; counting frames at a fixed rate then puts every shot change in the wrong place. Reading
    the frame times costs no decoding. Anything unreadable gives start 0 and no times (the old way)."""
    out = {"start": 0.0, "times": None, "variable": False, "fps": None}
    try:
        import av

        with av.open(str(video)) as c:
            if not c.streams.video:
                return out
            v = c.streams.video[0]
            zero = (c.start_time or 0) / 1_000_000
            tb = float(v.time_base)
            pts = sorted(p.pts for p in c.demux(v) if p.pts is not None)
            rate = v.average_rate or v.base_rate or v.guessed_rate
    except Exception:
        return out
    if len(pts) < 2:
        return out
    times = [round(p * tb - zero, 4) for p in pts]
    out["start"] = max(0.0, times[0])
    gaps = np.diff(times)
    typical = float(np.median(gaps))
    # even spacing: almost every gap is the usual one (a few doubled frames do not make a file variable)
    uneven = float(np.mean(np.abs(gaps - typical) > typical * 0.2))
    out["variable"] = uneven > 0.02
    out["times"] = times
    measured = (len(times) - 1) / (times[-1] - times[0]) if times[-1] > times[0] else float(rate or 24)
    if out["variable"]:
        out["fps"] = min(STANDARD_RATES, key=lambda r: abs(r - measured))
    return out


def video_fps(video: str | Path) -> float:
    import shutil

    if not shutil.which("ffprobe"):
        try:
            return _probe(video)[1] or 24.0
        except Exception:
            return 24.0
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=r_frame_rate", "-of", "csv=p=0", str(video)], capture_output=True, text=True)
    try:
        num, den = out.stdout.strip().split("/")
        return round(float(num) / float(den), 3)
    except ValueError:
        return 24.0


# Lines Whisper is known to invent over music, credits and silence (learned from its
# training data of captioned web video). Removed when they appear on their own.
HALLUCINATIONS = re.compile(
    r"^(?:we'll be right back|thank you for watching|thanks for watching|please subscribe|"
    r"(?:subtitles|captions|transcription|translation) by\b.*|amara\.org.*|you|bye|thank you)[.!]*$",
    re.IGNORECASE)


def _sentences(words: list[Word]) -> list[list[Word]]:
    out, cur = [], []
    for w in words:
        cur.append(w)
        if re.search(r"[.?!…]['\"”’)]*$", w.text.strip()):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def drop_hallucinations(words: list[Word]) -> tuple[list[Word], list[str]]:
    """Remove text Whisper made up: stock phrases, and sentences whose words have
    almost no duration (a sign the words were not really heard)."""
    kept, dropped = [], []
    for sent in _sentences(words):
        text = "".join(w.text for w in sent).strip()
        flat = sum(1 for w in sent if w.end - w.start < 0.06)
        # Credits text often glues onto a real line: strip a known phrase from the front.
        m = re.match(r"^(?:(?:subtitles|captions|transcription|translation) by \S+)\s", text, re.I)
        if m:
            n = len(m.group(0).split())
            dropped.append(" ".join(w.text.strip() for w in sent[:n]))
            sent, text = sent[n:], "".join(w.text for w in sent[n:]).strip()
        if HALLUCINATIONS.match(text) or (len(sent) >= 3 and flat / len(sent) >= 0.5):
            dropped.append(text)
            continue
        kept += sent
    return kept, dropped


PIECE_S = 10 * 60    # the speech model is given this much of a film at a time


def pieces(audio: np.ndarray, piece: int = PIECE_S) -> list[int]:
    """Where to cut a long soundtrack so the speech model hears it a piece at a time (sample
    positions, first 0 and last the end). Each cut sits in the quietest half second of the 30
    seconds before the piece would have ended, so it falls between lines, not inside a word.

    Why: the model's first step turns the sound it is given into a picture of the whole of it, and
    for a two-hour film that picture took 8 GB of memory, more than many laptops have."""
    size, look, half, step = piece * SAMPLE_RATE, 30 * SAMPLE_RATE, SAMPLE_RATE // 2, SAMPLE_RATE // 10
    cuts = [0]
    while len(audio) - cuts[-1] > size * 1.25:      # a short tail joins the last piece
        end = cuts[-1] + size
        tail = audio[end - look:end].astype(np.float32)
        power = np.concatenate(([0.0], np.cumsum(tail * tail)))
        starts = np.arange(0, len(tail) - half, step)
        quietest = int(starts[np.argmin(power[starts + half] - power[starts])])
        cuts.append(end - look + quietest + half // 2)
    return cuts + [len(audio)]


def transcribe(audio: np.ndarray, language: str | None = None, model: str | None = None,
               threads: int = 0, vad: bool = False, heard=None) -> tuple[list[Word], str, list[str]]:
    """Speech to text with a start and end time for every word.

    By default every part of the soundtrack is listened to (no voice-activity
    filter): on a real film the filter dropped about a quarter of the lines that
    were shouted over action or music. Text Whisper invents in music and credits
    is then removed. Returns the words, the language heard and what was removed.
    `heard(seconds_done, seconds_in_all)` is called as the film is worked through.
    A long film is heard in pieces (see `pieces`); the language heard in the first is used for the rest.
    """
    from faster_whisper import WhisperModel

    m = WhisperModel(model or DEFAULT_ASR_MODEL, device="cpu", compute_type="int8",
                     cpu_threads=threads or os.cpu_count() or 4)
    if language:
        language = language.split("-")[0].split("_")[0].lower()  # Whisper wants 'pt', not 'pt-br'
    words, total = [], len(audio) / SAMPLE_RATE
    cuts = pieces(audio)
    for a, b in zip(cuts, cuts[1:]):
        segments, info = m.transcribe(audio[a:b], language=language, word_timestamps=True, vad_filter=vad,
                                      condition_on_previous_text=False, beam_size=5)
        language = language or info.language
        at = a / SAMPLE_RATE
        for seg in segments:
            words += [Word(w.word, round(w.start + at, 3), round(w.end + at, 3), round(w.probability, 3))
                      for w in (seg.words or [])]
            if heard:
                heard(min(at + seg.end, total), total)
    words, dropped = drop_hallucinations(words)
    return words, language or "en", dropped


def detect_shots(video: str | Path, clock: dict | None = None) -> list[float]:
    """Times (seconds) of shot changes in the picture ([] for an audio-only file).

    `clock` (from `picture_clock`) puts the detector's times on the file's own clock, which matters
    when the picture starts late or its frame rate varies."""
    if not has_video(video):
        return []
    from scenedetect import AdaptiveDetector, detect

    scenes = detect(str(video), AdaptiveDetector(), show_progress=False)
    clock = clock if clock is not None else picture_clock(video)
    times, start = clock.get("times"), clock.get("start", 0.0)
    out = []
    for s in scenes[1:]:
        t = s[0]
        if hasattr(t, "pts"):      # PySceneDetect 0.7+: the frame's real time, counted from the first frame
            out.append(round(t.seconds + start, 3))
        elif times and 0 <= t.get_frames() < len(times):   # older: a frame count, so look its time up
            out.append(round(times[t.get_frames()], 3))
        else:
            out.append(round(t.get_seconds() + start, 3))
    return out


# --------------------------------------------------------------- sound events
def _kaldi_fbank(x: np.ndarray, n_mels: int = 128, frame_len: int = 400, shift: int = 160) -> np.ndarray:
    """Log mel filterbank matching Kaldi's defaults (what the sound model was trained on).

    The samples stay between -1 and 1, as the model's own feature step leaves them. Until
    December 2026 they were multiplied up to 16-bit size here; that made every sound look far
    louder than anything the model had learned from, and it then heard only speech and music."""
    x = x.astype(np.float64)
    x = x - x.mean()
    if len(x) < frame_len:
        x = np.pad(x, (0, frame_len - len(x)))
    n = 1 + (len(x) - frame_len) // shift
    frames = x[np.arange(frame_len)[None, :] + shift * np.arange(n)[:, None]]
    frames = frames - frames.mean(axis=1, keepdims=True)
    frames = np.concatenate([frames[:, :1] * 0.03, frames[:, 1:] - 0.97 * frames[:, :-1]], axis=1)
    frames *= 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(frame_len) / (frame_len - 1))
    power = np.abs(np.fft.rfft(frames, 512)) ** 2
    mel = lambda f: 1127.0 * np.log(1 + f / 700.0)  # noqa: E731
    lo, hi = mel(20.0), mel(SAMPLE_RATE / 2)
    step = (hi - lo) / (n_mels + 1)
    bins = mel(np.arange(256) * SAMPLE_RATE / 512)
    banks = np.zeros((n_mels, 256))
    for m in range(n_mels):
        left, centre, right = lo + m * step, lo + (m + 1) * step, lo + (m + 2) * step
        banks[m] = np.maximum(0, np.minimum((bins - left) / (centre - left), (right - bins) / (right - centre)))
    energy = power[:, :256] @ banks.T
    return np.log(np.maximum(energy, np.finfo(np.float32).eps)).astype(np.float32)


SOUND_WINDOW = 10.24     # seconds of sound the model takes at a time
QUIET = 0.08             # a stretch this far below the film's usual level is treated as silence


def detect_sounds(audio: np.ndarray, spans: list[tuple[float, float]], floor: float = 0.1,
                  heard=None) -> list[SoundEvent]:
    """What can be heard in each stretch without dialogue (AudioSet labels at `floor` or above).

    `spans` are (start, end) times of at most ten seconds each, normally the pauses between
    subtitles: that is where a sound cue can go, and with no speech over it the model names the
    sound far more surely. A short stretch is repeated to fill the model's window. Stretches that
    are as good as silent are skipped. `heard(done, total)` is called as the work goes on."""
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download

    model = ort.InferenceSession(hf_hub_download(SOUND_MODEL, "onnx/model_quantized.onnx"),
                                 providers=["CPUExecutionProvider"])
    labels = json.loads(Path(hf_hub_download(SOUND_MODEL, "config.json")).read_text())["id2label"]
    name = model.get_inputs()[0].name
    usual = float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0
    want = int(SOUND_WINDOW * SAMPLE_RATE)
    events: list[SoundEvent] = []
    for i, (t0, t1) in enumerate(spans):
        if heard:
            heard(i, len(spans))
        chunk = audio[int(t0 * SAMPLE_RATE): int(t1 * SAMPLE_RATE)]
        if len(chunk) < SAMPLE_RATE // 4 or float(np.sqrt(np.mean(chunk ** 2))) < max(usual * QUIET, 1e-4):
            continue
        half = SAMPLE_RATE // 2                      # loudest half second: where a short sound sits
        if len(chunk) > half:
            level = np.convolve(chunk ** 2, np.ones(half), "valid")[::SAMPLE_RATE // 20]
            peak = t0 + int(np.argmax(level)) / 20
        else:
            peak = t0
        feats = _kaldi_fbank(np.tile(chunk, -(-want // len(chunk)))[:want])
        feats = np.pad(feats, ((0, max(0, 1024 - len(feats))), (0, 0)))[:1024]
        feats = ((feats + 4.2677393) / (4.5689974 * 2))[None].astype(np.float32)
        probs = 1 / (1 + np.exp(-model.run(None, {name: feats})[0][0]))
        for k in np.where(probs >= floor)[0]:
            events.append(SoundEvent(labels[str(k)], round(t0, 3), round(t1, 3), round(float(probs[k]), 2),
                                     round(peak, 2)))
    return events


def save_json(items: list, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([asdict(x) if hasattr(x, "__dataclass_fields__") else x for x in items],
                               ensure_ascii=False, indent=1), encoding="utf-8")
    return path
