import pytest


@pytest.fixture(autouse=True)
def _own_lessons_and_engine(tmp_path, monkeypatch):
    """Each test learns into its own folder and starts with no reasoning engine chosen."""
    monkeypatch.setenv("TOOLKIT_LESSONS_DIR", str(tmp_path / "lessons"))
    monkeypatch.delenv("TOOLKIT_ENGINE", raising=False)
    monkeypatch.setenv("TOOLKIT_AI_DIR", str(tmp_path / "ai"))      # never the real free AI
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")         # nothing listens there
