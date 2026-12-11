from toolkit import keystore


class FakeStore:
    def __init__(self):
        self.d = {}

    def get_password(self, s, a):
        return self.d.get((s, a))

    def set_password(self, s, a, v):
        self.d[(s, a)] = v

    def delete_password(self, s, a):
        self.d.pop((s, a))


def test_key_moves_out_of_settings_file(monkeypatch):
    store = FakeStore()
    monkeypatch.setattr(keystore, "_keyring", lambda: store)
    settings = {"api_key": "sk-ant-old"}
    assert keystore.load_key(settings) == "sk-ant-old"
    assert "api_key" not in settings and store.get_password(keystore.SERVICE, keystore.ACCOUNT) == "sk-ant-old"
    keystore.save_key(settings, "")
    assert keystore.load_key(settings) == "" and "api_key" not in settings


def test_without_secure_store_uses_settings(monkeypatch):
    monkeypatch.setattr(keystore, "_keyring", lambda: None)
    settings = {}
    keystore.save_key(settings, " sk-ant-new ")
    assert settings["api_key"] == "sk-ant-new" and keystore.load_key(settings) == "sk-ant-new"


def test_looks_like_key():
    assert keystore.looks_like_key("sk-ant-api03-" + "x" * 40)
    assert not keystore.looks_like_key("hello") and not keystore.looks_like_key("sk-ant-short")


def test_key_saved_under_the_old_app_name_is_moved_over(monkeypatch):
    store = FakeStore()
    store.set_password(keystore.OLD_SERVICE, keystore.ACCOUNT, "sk-ant-from-before")
    monkeypatch.setattr(keystore, "_keyring", lambda: store)
    assert keystore.load_key({}) == "sk-ant-from-before"
    assert store.get_password(keystore.SERVICE, keystore.ACCOUNT) == "sk-ant-from-before"
    assert store.get_password(keystore.OLD_SERVICE, keystore.ACCOUNT) is None
