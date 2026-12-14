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
    start: float
    end: float
    prob: float


def load_audio(video: str | Path) -> np.ndarray:
    """Decode the first audio track to 16 kHz mono float32 with ffmpeg."""
    if not Path(video).is_file():
        raise FileNotFoundError(f"cannot find {video}")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
           "-f", "f32le", "-"]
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


def transcribe(audio: np.ndarray, language: str | None = None, model: str | None = None,
               threads: int = 0, vad: bool = False, heard=None) -> tuple[list[Word], str, list[str]]:
    """Speech to text with a start and end time for every word.

    By default every part of the soundtrack is listened to (no voice-activity
    filter): on a real film the filter dropped about a quarter of the lines that
    were shouted over action or music. Text Whisper invents in music and credits
    is then removed. Returns the words, the language heard and what was removed.
    `heard`, when given, is told how far into the sound (seconds) Whisper has got, as it goes.
    """
    from faster_whisper import WhisperModel

    m = WhisperModel(model or DEFAULT_ASR_MODEL, device="cpu", compute_type="int8",
                     cpu_threads=threads or os.cpu_count() or 4)
    if language:
        language = language.split("-")[0].split("_")[0].lower()  # Whisper wants 'pt', not 'pt-br'
    segments, info = m.transcribe(audio, language=language, word_timestamps=True, vad_filter=vad,
                                  condition_on_previous_text=False, beam_size=5)
    words = []
    for seg in segments:                  # a generator: Whisper works through the sound as it is read
        words += [Word(w.word, round(w.start, 3), round(w.end, 3), round(w.probability, 3))
                  for w in (seg.words or [])]
        if heard is not None:
            try:
                heard(float(seg.end))
            except Exception:
                pass
    words, dropped = drop_hallucinations(words)
    return words, info.language, dropped


def detect_shots(video: str | Path) -> list[float]:
    """Times (seconds) of shot changes in the picture ([] for an audio-only file)."""
    if not has_video(video):
        return []
    from scenedetect import AdaptiveDetector, detect

    scenes = detect(str(video), AdaptiveDetector(), show_progress=False)
    return [round(s[0].seconds if hasattr(s[0], "seconds") else s[0].get_seconds(), 3) for s in scenes[1:]]


# --------------------------------------------------------------- sound events
def _kaldi_fbank(x: np.ndarray, n_mels: int = 128, frame_len: int = 400, shift: int = 160) -> np.ndarray:
    """Log mel filterbank matching Kaldi's defaults (what the sound model was trained on)."""
    x = x.astype(np.float64) * 32768.0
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


def detect_sounds(audio: np.ndarray, window: float = 10.24, hop: float = 5.0,
                  threshold: float = 0.3) -> list[SoundEvent]:
    """Non-speech sounds (AudioSet labels) above `threshold`, in overlapping windows."""
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download

    model = ort.InferenceSession(hf_hub_download(SOUND_MODEL, "onnx/model_quantized.onnx"),
                                 providers=["CPUExecutionProvider"])
    labels = json.loads(Path(hf_hub_download(SOUND_MODEL, "config.json")).read_text())["id2label"]
    name = model.get_inputs()[0].name
    events: list[SoundEvent] = []
    total = len(audio) / SAMPLE_RATE
    t = 0.0
    while t < total:
        chunk = audio[int(t * SAMPLE_RATE): int((t + window) * SAMPLE_RATE)]
        feats = _kaldi_fbank(chunk)
        feats = np.pad(feats, ((0, max(0, 1024 - len(feats))), (0, 0)))[:1024]
        feats = ((feats + 4.2677393) / (4.5689974 * 2))[None].astype(np.float32)
        probs = 1 / (1 + np.exp(-model.run(None, {name: feats})[0][0]))
        for k in np.where(probs >= threshold)[0]:
            events.append(SoundEvent(labels[str(k)], round(t, 2), round(min(t + window, total), 2),
                                     round(float(probs[k]), 2)))
        t += hop
    return events


def save_json(items: list, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([asdict(x) if hasattr(x, "__dataclass_fields__") else x for x in items],
                               ensure_ascii=False, indent=1), encoding="utf-8")
    return path
