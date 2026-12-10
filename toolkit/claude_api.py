"""The reasoning engine behind every "thinking" step: Claude, or a free local model.

- ``claude`` (default when ANTHROPIC_API_KEY is set): the best results.
- ``local``: an open-source model running on this computer through Ollama
  (https://ollama.com). Free and offline once downloaded, but weaker, slower on a
  computer without a graphics card, and it reads less of a long script at once.
- neither: the machine drafts plus the lessons the app has learned.

Pick with TOOLKIT_ENGINE=claude|local (the app sets this). When Claude runs this
toolkit in a chat session it does these steps itself and none of this is called.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

DEFAULT_MODEL = "claude-opus-5-5"
LOCAL_MODEL = "qwen3:8b"
OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")


def engine() -> str:
    """'claude', 'local' or '' (no reasoning engine: machine draft + learned lessons)."""
    choice = os.environ.get("TOOLKIT_ENGINE", "").lower()
    if choice == "local":
        return "local"
    if choice in ("", "claude") and (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        return "claude"
    return ""


def engine_name() -> str:
    return {"claude": "Claude", "local": f"the local model ({local_model()})"}.get(engine(), "no engine")


def local_model() -> str:
    return os.environ.get("TOOLKIT_LOCAL_MODEL", LOCAL_MODEL)


def ask(prompt: str, model: str | None = None, max_tokens: int = 32000, effort: str = "high") -> str:
    if engine() == "local":
        return ask_local(prompt)
    return ask_claude(prompt, model, max_tokens, effort)


def ask_claude(prompt: str, model: str | None = None, max_tokens: int = 32000, effort: str = "high") -> str:
    import anthropic

    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        raise RuntimeError("ANTHROPIC_API_KEY is not set. Without it, Claude does this step "
                           "in the chat instead (see CLAUDE.md).")
    client = anthropic.Anthropic()
    with client.beta.messages.stream(
        model=model or os.environ.get("TOOLKIT_CLAUDE_MODEL", DEFAULT_MODEL),
        max_tokens=max_tokens,
        output_config={"effort": effort},
        # If the request is declined by a safety check, let the API retry on a fallback model.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason == "refusal":
        raise RuntimeError("Claude declined this request; do this step in a Claude session instead.")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("Claude's answer was cut off (max_tokens); try a smaller batch.")
    return "".join(b.text for b in msg.content if b.type == "text")


# ------------------------------------------------------------------ local model (Ollama)
def _post(path: str, body: dict, timeout: float = 3600):
    req = urllib.request.Request(OLLAMA + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 (local Ollama server only)


def local_status() -> str:
    """'ready', 'no-model' (Ollama runs but the model is not downloaded) or 'no-ollama'."""
    try:
        with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=3) as r:  # noqa: S310
            names = {m.get("name", "") for m in json.load(r).get("models", [])}
    except (OSError, ValueError):
        return "no-ollama"
    want = local_model()
    return "ready" if want in names or f"{want}:latest" in names else "no-model"


def prepare_local(log=print) -> None:
    """Make sure Ollama is running and the model is downloaded (a few GB, once)."""
    status = local_status()
    if status == "no-ollama":
        raise RuntimeError("The local model needs the free Ollama program. Install it from "
                           "https://ollama.com/download, open it once, then press Start again.")
    if status == "no-model":
        log(f"Downloading the local model {local_model()} (about 5 GB, only the first time)...")
        last = -10
        with _post("/api/pull", {"model": local_model(), "stream": True}) as r:
            for line in r:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("error"):
                    raise RuntimeError(f"Ollama could not download the model: {ev['error']}")
                if ev.get("total") and ev.get("completed"):
                    pct = int(100 * ev["completed"] / ev["total"])
                    if pct >= last + 10:
                        log(f"  {pct}%")
                        last = pct
        log("  Local model ready.")


def ask_local(prompt: str) -> str:
    body = {"model": local_model(), "stream": False, "think": False,
            "messages": [{"role": "user", "content": prompt}],
            "options": {"num_ctx": int(os.environ.get("TOOLKIT_LOCAL_CONTEXT", 32768)), "temperature": 0.2}}
    try:
        with _post("/api/chat", body) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"The local model failed: {e.read().decode(errors='replace')[:300]}") from e
    except OSError as e:
        raise RuntimeError("Could not reach Ollama. Open the Ollama program and try again.") from e
    if data.get("error"):
        raise RuntimeError(f"The local model failed: {data['error']}")
    text = data.get("message", {}).get("content", "")
    if "</think>" in text:  # some models still write their thinking first
        text = text.split("</think>", 1)[1]
    return text.strip()
