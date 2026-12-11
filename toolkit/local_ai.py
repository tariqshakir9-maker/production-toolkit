"""The free AI that runs on this computer: finding it, setting it up and choosing a model.

The engine is Ollama (https://ollama.com, MIT licence) running an open model
(Qwen 3.5, Apache 2.0). Nothing is shipped inside the installer: the first time
someone picks the free AI the app downloads

1. the engine: only the parts of Ollama's Windows zip this computer needs. The zip
   is 1.7 GB because of the NVIDIA libraries; without them it is about 45 MB, so a
   computer with no NVIDIA card downloads just that (read with HTTP range requests);
2. a model sized to the computer (see ``pick``).

The app runs its own copy on its own port and stops it on closing. If the person
already has Ollama running, that one is used and no engine is downloaded.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

OLLAMA_VERSION = "v0.40.21"
ZIP_URL = f"https://github.com/ollama/ollama/releases/download/{OLLAMA_VERSION}/ollama-windows-amd64.zip"
MAC_URL = f"https://github.com/ollama/ollama/releases/download/{OLLAMA_VERSION}/ollama-darwin.tgz"
MAC = sys.platform == "darwin"
USER_URL = "http://127.0.0.1:11434"   # an Ollama the person installed themselves
OWN_PORT = 11435                      # the app's own copy
OWN_URL = f"http://127.0.0.1:{OWN_PORT}"

# name -> (Ollama tag, download in GB, what it needs)
MODELS = {
    "large": ("qwen3.5:9b-q4_K_M", 6.6),     # a graphics card with 8 GB or more
    "standard": ("qwen3.5:4b-q4_K_M", 3.3),  # most computers
    "small": ("qwen3.5:2b-q4_K_M", 1.9),     # under 8 GB of memory
}
ENGINE_GB = 0.05          # the engine without the NVIDIA libraries
Progress = Callable[[str, float, str], None]   # (stage, 0..1, detail)
timings: list[dict] = []   # one entry per answer: tokens read and written, and the seconds each took


class NotSetUp(RuntimeError):
    """The free AI is not on this computer yet."""


# ------------------------------------------------------------------ this computer
def ram_gb() -> float:
    try:
        if sys.platform == "win32":
            import ctypes

            class Mem(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "page_total", "page_avail",
                                                      "virt_total", "virt_avail", "ext")]
            m = Mem()
            m.length = ctypes.sizeof(Mem)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.total / 2 ** 30
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
    except Exception:
        return 8.0


def _quiet() -> dict:
    """Keyword arguments that keep a helper program from flashing a console window."""
    return {"creationflags": 0x08000000} if sys.platform == "win32" else {}   # CREATE_NO_WINDOW


_gpu: list = []   # asked once: the answer does not change while the app runs


def nvidia() -> tuple[float, int] | None:
    """(memory of the biggest NVIDIA card in GB, driver's major version), or None."""
    if not _gpu:
        _gpu.append(_nvidia())
    return _gpu[0]


def _nvidia() -> tuple[float, int] | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=memory.total,driver_version", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=15, **_quiet()).stdout
        best = None
        for line in out.splitlines():
            mem, _, drv = line.partition(",")
            got = (float(mem) / 1024, int(drv.strip().split(".")[0]))
            best = got if best is None or got[0] > best[0] else best
        return best
    except Exception:
        return None


def pick(ram: float | None = None, gpu: tuple[float, int] | None | bool = False) -> str:
    """Which model suits this computer: 'large', 'standard' or 'small'."""
    ram = ram_gb() if ram is None else ram
    gpu = nvidia() if gpu is False else gpu
    if gpu and gpu[0] >= 7.5:
        return "large"
    if MAC and ram >= 23:   # an Apple chip's graphics share the computer's memory
        return "large"
    return "standard" if ram >= 7 else "small"


def model() -> str:
    """The model in use: the person's own choice (TOOLKIT_LOCAL_MODEL), else the one that suits this computer."""
    return os.environ.get("TOOLKIT_LOCAL_MODEL") or MODELS[pick()][0]


def model_gb(tag: str | None = None) -> float:
    tag = tag or model()
    return next((gb for t, gb in MODELS.values() if t == tag), 5.0)


def context_limit(ram: float | None = None) -> int:
    """The most text (in tokens) the model is given at once: more needs more memory."""
    if os.environ.get("TOOLKIT_LOCAL_CONTEXT"):
        return int(os.environ["TOOLKIT_LOCAL_CONTEXT"])
    ram = ram_gb() if ram is None else ram
    return 32768 if ram >= 15 else 16384 if ram >= 7 else 8192


def tokens(text: str) -> int:
    """A safe over-estimate of how many tokens a text is."""
    return int(len(text) / 3) + 16


def context_for(prompt: str, answer: int) -> int:
    """The smallest context that holds the prompt and the answer (a smaller one is faster and lighter)."""
    need, limit = tokens(prompt) + answer, context_limit()
    if need > limit:
        raise ValueError(f"This is too long for the free AI on this computer in one go "
                         f"(about {need} tokens, it holds {limit}).")
    return next(c for c in (4096, 8192, 16384, 32768, 65536, 131072) if c >= need or c >= limit)


# ------------------------------------------------------------------ where things are
def home() -> Path:
    """The app's folder for the engine (big files: kept out of the roaming profile)."""
    if os.environ.get("TOOLKIT_AI_DIR"):
        return Path(os.environ["TOOLKIT_AI_DIR"])
    base = os.environ.get("LOCALAPPDATA")
    if MAC:
        return Path.home() / "Library" / "Application Support" / "Scriptline" / "ai"
    return (Path(base) if base else Path.home() / ".local" / "share") / "Scriptline" / "ai"


def own_exe() -> Path:
    folder = home() / "ollama"
    if sys.platform == "win32":
        return folder / "ollama.exe"
    return next((p for p in (folder / "ollama", folder / "bin" / "ollama") if p.is_file()), folder / "ollama")


def find_exe() -> Path | None:
    """The app's own engine, else an Ollama the person installed."""
    if own_exe().is_file():
        return own_exe()
    theirs = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    if sys.platform == "win32" and theirs.is_file():
        return theirs
    for theirs in (Path("/Applications/Ollama.app/Contents/Resources/ollama"), Path("/usr/local/bin/ollama"),
                   Path("/opt/homebrew/bin/ollama")):
        if MAC and theirs.is_file():
            return theirs
    found = shutil.which("ollama")
    return Path(found) if found else None


def _alive(url: str, timeout: float = 0.8) -> bool:
    try:
        with urllib.request.urlopen(url + "/api/version", timeout=timeout) as r:  # noqa: S310 (this computer)
            return r.status == 200
    except (OSError, ValueError):
        return False


_url: str | None = None
_looked = 0.0   # when no engine was found last: asking again at once only wastes seconds (Windows is slow to say no)


def url(fresh: bool = False) -> str | None:
    """The address of a running engine, or None if none is running."""
    global _url, _looked
    if os.environ.get("OLLAMA_HOST"):
        h = os.environ["OLLAMA_HOST"].rstrip("/")
        h = h if "://" in h else "http://" + h
        return h if _alive(h) else None
    if _url and not fresh and _alive(_url):
        return _url
    if not fresh and time.time() - _looked < 4:
        return None
    _url = next((u for u in (OWN_URL, USER_URL) if _alive(u)), None)
    _looked = 0.0 if _url else time.time()
    return _url


def _get(path: str, timeout: float = 5):
    base = url()
    if not base:
        raise NotSetUp("The free AI is not running.")
    with urllib.request.urlopen(base + path, timeout=timeout) as r:  # noqa: S310
        return json.load(r)


def post(path: str, body: dict, timeout: float = 3600):
    base = url()
    if not base:
        raise NotSetUp("The free AI is not running.")
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310


def has_model(tag: str | None = None) -> bool:
    tag = tag or model()
    try:
        names = {m.get("name", "") for m in _get("/api/tags").get("models", [])}
    except (OSError, ValueError, NotSetUp):
        return False
    return tag in names or f"{tag}:latest" in names


def status() -> str:
    """'ready', 'no-model' (engine here, model not downloaded) or 'no-engine'."""
    if url() is None and find_exe() is None:
        return "no-engine"
    if url() is None:
        try:
            start()
        except (OSError, NotSetUp):
            return "no-engine"
    return "ready" if has_model() else "no-model"


def download_gb() -> float:
    """How much the one-time setup still has to download on this computer."""
    gb = 0.0
    if url() is None and find_exe() is None:
        gb += 0.2 if MAC else ENGINE_GB + (1.0 if nvidia() else 0.0)
    if url() is None or not has_model():
        gb += model_gb()
    return round(gb, 1)


# ------------------------------------------------------------------ the engine: download, start, stop
def _web(req, timeout: float = 60):
    """Open a web address. A packaged Mac app has no list of trusted sites of its own (Windows has
    one built in), so there the list comes from the certifi package."""
    context = None
    if MAC:
        try:
            import ssl

            import certifi
            context = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            context = None
    return urllib.request.urlopen(req, timeout=timeout, context=context)  # noqa: S310 (fixed https addresses)


class HttpFile(io.RawIOBase):
    """A file on the web read piece by piece (range requests), so one part of a big zip can be taken."""

    AHEAD = 4 << 20

    def __init__(self, address: str, opener=None):
        opener = opener or _web
        self._open = opener
        with self._open(urllib.request.Request(address, headers={"Range": "bytes=0-0"}), timeout=60) as r:
            self.address = r.geturl()     # the signed address behind the redirect
            self.size = int(r.headers["Content-Range"].rsplit("/", 1)[1])
        self.pos, self.fetched = 0, 0
        self._buf, self._at = b"", 0

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, off: int, whence: int = 0) -> int:
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos

    def _fetch(self, start: int, n: int) -> bytes:
        end = min(self.size, start + n) - 1
        for attempt in range(4):
            try:
                req = urllib.request.Request(self.address, headers={"Range": f"bytes={start}-{end}"})
                with self._open(req, timeout=120) as r:
                    data = r.read()
                if len(data) == end - start + 1:
                    self.fetched += len(data)
                    return data
            except OSError:
                pass
            time.sleep(1 + attempt * 2)
        raise OSError("The download kept failing. Check the internet connection and try again.")

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.size - self.pos
        n = min(n, self.size - self.pos)
        if n <= 0:
            return b""
        if not (self._at <= self.pos and self.pos + n <= self._at + len(self._buf)):
            self._buf, self._at = self._fetch(self.pos, max(n, self.AHEAD)), self.pos
        i = self.pos - self._at
        self.pos += n
        return self._buf[i:i + n]

    def readinto(self, b) -> int:
        data = self.read(len(b))
        b[:len(data)] = data
        return len(data)


def wanted(name: str, gpu: tuple[float, int] | None) -> bool:
    """Is this file of Ollama's zip needed here? The NVIDIA libraries are most of the zip:
    skipped without an NVIDIA card, and only the set that matches the driver with one."""
    parts = name.replace("\\", "/").split("/")
    cuda = next((p for p in parts if p.startswith("cuda_")), None)
    if cuda is None:
        return True
    if not gpu:
        return False
    return cuda == ("cuda_v13" if gpu[1] >= 581 else "cuda_v12")


def install(progress: Progress = lambda *a: None, source=None, gpu: tuple[float, int] | None | bool = False) -> Path:
    """Download the engine into the app's folder. ``source`` is the zip (a path or open file), for tests."""
    gpu = nvidia() if gpu is False else gpu
    dest, part = home() / "ollama", home() / "ollama.part"
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True, exist_ok=True)
    progress("engine", 0.0, "Connecting...")
    if MAC and source is None:
        return _install_mac(progress, dest, part)
    src = source if source is not None else io.BufferedReader(HttpFile(ZIP_URL), 1 << 20)
    with zipfile.ZipFile(src) as z:
        members = [i for i in z.infolist() if not i.is_dir() and wanted(i.filename, gpu)]
        total = sum(i.compress_size for i in members) or 1
        free = shutil.disk_usage(home()).free
        if free < sum(i.file_size for i in members) + (1 << 30):
            raise OSError("There is not enough free disk space for the free AI.")
        done = 0
        for i in members:
            target = (part / i.filename).resolve()
            if part.resolve() not in target.parents:
                continue   # never write outside the folder, whatever the zip says
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as r, open(target, "wb") as w:
                while True:
                    block = r.read(1 << 20)
                    if not block:
                        break
                    w.write(block)
                    progress("engine", min(0.999, (done + r.tell() * i.compress_size / max(1, i.file_size)) / total),
                             f"{(done / 1e6):.0f} of {(total / 1e6):.0f} MB")
            done += i.compress_size
    if sys.platform != "win32":
        (part / "ollama").chmod(0o755) if (part / "ollama").exists() else None
    stop()
    shutil.rmtree(dest, ignore_errors=True)
    part.rename(dest)
    (dest / "VERSION").write_text(OLLAMA_VERSION, encoding="utf-8")
    progress("engine", 1.0, "")
    return dest


def _install_mac(progress: Progress, dest: Path, part: Path) -> Path:
    """On a Mac the engine is one archive (about 190 MB): download it, then unpack it."""
    import tarfile

    if shutil.disk_usage(home()).free < (2 << 30):
        raise OSError("There is not enough free disk space for the free AI.")
    archive = home() / "ollama.tgz.part"
    web = HttpFile(MAC_URL)
    with open(archive, "wb") as w:
        while web.pos < web.size:
            w.write(web.read(min(web.AHEAD, web.size - web.pos)))
            progress("engine", min(0.97, web.pos / web.size * 0.97), f"{web.pos / 1e6:.0f} of {web.size / 1e6:.0f} MB")
    with tarfile.open(archive) as t:
        t.extractall(part, filter="data")   # "data": nothing is written outside the folder
    archive.unlink(missing_ok=True)
    for exe in (part / "ollama", part / "bin" / "ollama"):
        if exe.is_file():
            exe.chmod(0o755)
    stop()
    shutil.rmtree(dest, ignore_errors=True)
    part.rename(dest)
    (dest / "VERSION").write_text(OLLAMA_VERSION, encoding="utf-8")
    progress("engine", 1.0, "")
    return dest


def start(wait: float = 40) -> str:
    """Make sure an engine is running; returns its address."""
    if url(fresh=True):
        return url()
    exe = find_exe()
    if exe is None:
        raise NotSetUp("The free AI is not set up on this computer yet.")
    home().mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "OLLAMA_HOST": f"127.0.0.1:{OWN_PORT}", "OLLAMA_NUM_PARALLEL": "1",
           "OLLAMA_MAX_LOADED_MODELS": "1"}
    env.pop("OLLAMA_ORIGINS", None)
    flags = 0x08000000 | 0x00000200 if sys.platform == "win32" else 0   # no window, its own process group
    with open(home() / "engine.log", "ab") as log:
        proc = subprocess.Popen([str(exe), "serve"], env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                creationflags=flags, close_fds=True, start_new_session=sys.platform != "win32")
    (home() / "engine.pid").write_text(str(proc.pid), encoding="utf-8")
    t0 = time.time()
    while time.time() - t0 < wait:
        if _alive(OWN_URL):
            global _url
            _url = OWN_URL
            return OWN_URL
        if proc.poll() is not None:
            break
        time.sleep(0.4)
    raise OSError("The free AI did not start. Details are in " + str(home() / "engine.log"))


def stop() -> None:
    """Stop the engine the app started (never one the person runs themselves)."""
    global _url
    pid_file = home() / "engine.pid"
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=20, **_quiet())
        else:
            import signal
            os.killpg(pid, signal.SIGTERM)
    except Exception:
        pass
    pid_file.unlink(missing_ok=True)
    _url = None


def pull(tag: str | None = None, progress: Progress = lambda *a: None) -> None:
    """Download a model (resumes where an interrupted download stopped)."""
    tag = tag or model()
    progress("model", 0.0, "Connecting...")
    layers: dict[str, tuple[int, int]] = {}
    with post("/api/pull", {"model": tag, "stream": True}, timeout=600) as r:
        for line in r:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("error"):
                raise OSError(f"The model could not be downloaded: {ev['error']}")
            if ev.get("digest") and ev.get("total"):
                layers[ev["digest"]] = (int(ev.get("completed") or 0), int(ev["total"]))
                done, total = sum(c for c, _ in layers.values()), sum(t for _, t in layers.values())
                progress("model", min(0.999, done / max(total, model_gb(tag) * 1e9 * 0.9)),
                         f"{done / 1e9:.1f} of {max(total / 1e9, model_gb(tag)):.1f} GB")
    if not has_model(tag):
        raise OSError("The model download did not finish. Try again; it continues where it stopped.")
    progress("model", 1.0, "")


def setup(progress: Progress = lambda *a: None) -> str:
    """The whole one-click setup: engine if needed, start it, model if needed. Returns the model's name."""
    if url(fresh=True) is None and find_exe() is None:
        if sys.platform != "win32" and not MAC:
            raise NotSetUp("Install the free Ollama program from https://ollama.com/download, open it, "
                           "then try again.")
        install(progress)
    progress("start", 0.0, "Starting the free AI...")
    start()
    tag = model()
    if not has_model(tag):
        need = model_gb(tag) * 2 ** 30 * 1.1
        if shutil.disk_usage(Path.home()).free < need:
            raise OSError(f"The model needs about {model_gb(tag):.0f} GB of free disk space.")
        pull(tag, progress)
    progress("done", 1.0, tag)
    return tag


def remove(models_too: bool = True) -> None:
    """Take the free AI off this computer again."""
    if models_too and url():
        for tag, _ in MODELS.values():
            try:
                req = urllib.request.Request(url() + "/api/delete", data=json.dumps({"model": tag}).encode(),
                                             headers={"Content-Type": "application/json"}, method="DELETE")
                urllib.request.urlopen(req, timeout=30).close()  # noqa: S310
            except OSError:
                pass
    stop()
    shutil.rmtree(home() / "ollama", ignore_errors=True)
