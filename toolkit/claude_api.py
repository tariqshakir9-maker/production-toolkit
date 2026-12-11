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

DEFAULT_MODEL = "claude-opus-5-5"


def engine() -> str:
    """'claude', 'local' or '' (no reasoning engine: machine draft + learned lessons)."""
    choice = os.environ.get("TOOLKIT_ENGINE", "").lower()
    if choice == "local":
        return "local"
    if choice in ("", "claude") and (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        return "claude"
    return ""


def engine_name() -> str:
    return {"claude": "Claude", "local": "the free AI on this computer"}.get(engine(), "no engine")


def local_model() -> str:
    from . import local_ai
    return local_ai.model()


def batch(for_claude: int, for_local: int) -> int:
    """How many items go in one request: the free AI reads much less at once than Claude."""
    return for_local if engine() == "local" else for_claude


def workers(for_claude: int) -> int:
    """How many requests run side by side: the free AI answers one at a time."""
    return 1 if engine() == "local" else for_claude


def ask(prompt: str, model: str | None = None, max_tokens: int = 32000, effort: str = "high",
        schema: dict | None = None, answer: int = 4096) -> str:
    """Ask the engine in use. ``schema`` (JSON Schema) and ``answer`` (the longest reply, in tokens)
    only matter to the free AI: they keep a small model's reply in shape and its memory use low."""
    if engine() == "local":
        return ask_local(prompt, schema, answer)
    return ask_claude(prompt, model, max_tokens, effort)


def ask_list(prompt: str, item: dict, model: str | None = None, answer: int = 4096) -> list[dict]:
    """Ask for a JSON list of objects shaped like ``item`` (a JSON Schema for one entry)."""
    schema = {"type": "object", "properties": {"items": {"type": "array", "items": item}}, "required": ["items"]}
    last: Exception | None = None
    local = engine() == "local"
    if local:
        prompt += '\n\nGive the list inside a JSON object: {"items": [ ... ]}. Use {"items": []} for an empty list.'
    for attempt in range(2 if local else 1):
        text = ask(prompt, model, schema=schema, answer=answer)
        try:
            found = json.loads(text[text.index("["): text.rindex("]") + 1])
            return [f for f in found if isinstance(f, dict)]
        except ValueError as e:   # no list in the reply, or a broken one
            last = e
    raise RuntimeError(f"{engine_name()[0].upper() + engine_name()[1:]} did not answer in the expected form.") from last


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


# ------------------------------------------------------------------ the free AI on this computer
def local_status() -> str:
    """'ready', 'no-model' (the engine is here but the model is not downloaded) or 'no-ollama'."""
    from . import local_ai
    return {"no-engine": "no-ollama"}.get(local_ai.status(), local_ai.status())


def prepare_local(log=print) -> None:
    """Make sure the free AI is running and its model is here (a one-time download)."""
    from . import local_ai

    if local_ai.url(fresh=True) and local_ai.has_model():
        return
    seen = {"stage": "", "pct": -10}

    def progress(stage: str, part: float, detail: str) -> None:
        if stage != seen["stage"]:
            seen.update(stage=stage, pct=-10)
            if stage == "engine":
                log("Getting the free AI ready: downloading its engine (only the first time)...")
            elif stage == "model":
                log(f"Getting the free AI ready: downloading the model, about {local_ai.model_gb():.1f} GB "
                    f"(only the first time)...")
        pct = int(part * 100)
        if stage in ("engine", "model") and pct >= seen["pct"] + 10 and pct < 100:
            log(f"  {pct}%  {detail}")
            seen["pct"] = pct
    try:
        local_ai.setup(progress)
    except local_ai.NotSetUp as e:
        raise RuntimeError(str(e)) from e
    except OSError as e:
        raise RuntimeError(f"The free AI could not be set up: {e}") from e
    log("  The free AI is ready.")


def ask_local(prompt: str, schema: dict | None = None, answer: int = 4096) -> str:
    from . import local_ai

    try:
        ctx = local_ai.context_for(prompt, answer)
    except ValueError as e:
        raise RuntimeError(str(e)) from e
    body = {"model": local_ai.model(), "stream": False, "think": False,
            "messages": [{"role": "user", "content": prompt}],
            "options": {"num_ctx": ctx, "temperature": 0.2, "num_predict": answer}}
    if schema:
        body["format"] = schema
    try:
        local_ai.start()
        with local_ai.post("/api/chat", body) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"The free AI failed: {e.read().decode(errors='replace')[:300]}") from e
    except local_ai.NotSetUp as e:
        raise RuntimeError(str(e)) from e
    except OSError as e:
        raise RuntimeError(f"Could not reach the free AI on this computer: {e}") from e
    if data.get("error"):
        raise RuntimeError(f"The free AI failed: {data['error']}")
    local_ai.timings.append({"read": data.get("prompt_eval_count", 0), "wrote": data.get("eval_count", 0),
                             "read_s": data.get("prompt_eval_duration", 0) / 1e9,
                             "wrote_s": data.get("eval_duration", 0) / 1e9,
                             "load_s": data.get("load_duration", 0) / 1e9, "context": ctx,
                             "chars": len(data.get("message", {}).get("content", ""))})
    text = data.get("message", {}).get("content", "")
    if "</think>" in text:  # some models still write their thinking first
        text = text.split("</think>", 1)[1]
    return text.strip()
