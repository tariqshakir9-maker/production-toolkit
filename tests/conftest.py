import pytest


@pytest.fixture(autouse=True)
def _own_lessons_and_engine(tmp_path, monkeypatch):
    """Each test learns into its own folder and starts with no reasoning engine chosen."""
    monkeypatch.setenv("TOOLKIT_LESSONS_DIR", str(tmp_path / "lessons"))
    monkeypatch.delenv("TOOLKIT_ENGINE", raising=False)
    monkeypatch.setenv("TOOLKIT_AI_DIR", str(tmp_path / "ai"))      # never the real free AI
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")         # nothing listens there



try:
    import faster_whisper.utils as _fw
except Exception:   # an install without the listening tools: nothing to keep from downloading
    _fw = None


@pytest.fixture(autouse=True)
def _no_model_download(monkeypatch):
    """Tests never download Cutline's 1.6 GB listening model: it counts as already on the computer, and
    its name goes straight to Whisper (which the tests replace)."""
    if _fw is not None:
        monkeypatch.setattr(_fw, "download_model", lambda name, *a, **kw: name)
