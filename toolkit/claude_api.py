"""Optional Claude API helper, used only for unattended runs.

When Claude runs this toolkit in a chat session it writes coverage and
translations itself and none of this is called. Credentials come from the
environment (ANTHROPIC_API_KEY or an `ant auth login` profile).
"""
from __future__ import annotations

import os

DEFAULT_MODEL = "claude-opus-5-5"


def ask(prompt: str, model: str | None = None, max_tokens: int = 32000, effort: str = "high") -> str:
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
