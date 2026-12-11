"""The app was renamed from Production Toolkit to Scriptline: nothing a user had may be lost."""
from toolkit import learning


def test_old_settings_and_lessons_come_along(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("TOOLKIT_LESSONS_DIR", raising=False)
    old = tmp_path / "ProductionToolkit"
    (old / "lessons").mkdir(parents=True)
    (old / "settings.json").write_text('{"outdir": "D:/work"}', encoding="utf-8")
    (old / "lessons" / "mine.json").write_text("{}", encoding="utf-8")
    home = learning.app_home()
    assert home == tmp_path / "Scriptline"
    assert (home / "settings.json").read_text(encoding="utf-8") == '{"outdir": "D:/work"}'
    assert (learning.store_dir() / "mine.json").is_file()
    assert (old / "settings.json").is_file()  # copied, not moved: the old version still works


def test_new_computer_starts_clean(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert learning.app_home() == tmp_path / "Scriptline" and not (tmp_path / "Scriptline").exists()


def test_the_name_is_scriptline_everywhere_the_user_sees():
    from toolkit import gui, keystore
    assert gui.APP_NAME == "Scriptline" and keystore.SERVICE == "Scriptline"
