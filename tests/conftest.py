import pytest


@pytest.fixture(autouse=True)
def _own_lessons_and_engine(tmp_path, monkeypatch):
    """Each test learns into its own folder and starts with no reasoning engine chosen."""
    monkeypatch.setenv("TOOLKIT_LESSONS_DIR", str(tmp_path / "lessons"))
    monkeypatch.delenv("TOOLKIT_ENGINE", raising=False)
