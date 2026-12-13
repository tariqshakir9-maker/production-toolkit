import pytest


@pytest.fixture(autouse=True)
def _own_lessons_and_engine(tmp_path, monkeypatch):
    """Each test learns into its own folder and starts with no reasoning engine chosen."""
    monkeypatch.setenv("TOOLKIT_LESSONS_DIR", str(tmp_path / "lessons"))
    monkeypatch.delenv("TOOLKIT_ENGINE", raising=False)
    monkeypatch.setenv("TOOLKIT_AI_DIR", str(tmp_path / "ai"))      # never the real free AI
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")         # nothing listens there



@pytest.fixture(autouse=True)
def _no_model_download(monkeypatch):
    """Tests never download Cutline's 1.6 GB listening model: it counts as already on the computer, and
    its name goes straight to Whisper (which the tests replace)."""
    monkeypatch.setattr("faster_whisper.utils.download_model", lambda name, *a, **kw: name)
