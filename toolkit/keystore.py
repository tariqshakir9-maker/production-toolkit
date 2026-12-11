"""Where the Claude API key is kept on this computer.

On Windows the key goes into Windows Credential Manager (the same safe place browsers
and Office keep passwords), through the `keyring` library. Where no such store exists
it falls back to the app's settings file. Nothing here ever sends the key anywhere.
"""
from __future__ import annotations

SERVICE = "Scriptline"
OLD_SERVICE = "Production Toolkit"  # the app's earlier name: a key saved under it is moved over
ACCOUNT = "Claude API key"


def _keyring():
    try:
        import keyring
        from keyring.backends import fail

        if isinstance(keyring.get_keyring(), fail.Keyring):
            return None
        return keyring
    except Exception:  # no usable store: use the settings file
        return None


def secure_store_available() -> bool:
    return _keyring() is not None


def load_key(settings: dict) -> str:
    """The saved key. A key from an older version's settings file is moved into the safe store."""
    kr = _keyring()
    old = (settings.get("api_key") or "").strip()
    if kr is not None:
        try:
            if old:
                kr.set_password(SERVICE, ACCOUNT, old)
                settings.pop("api_key", None)
                return old
            key = kr.get_password(SERVICE, ACCOUNT) or ""
            if not key:
                key = kr.get_password(OLD_SERVICE, ACCOUNT) or ""
                if key:
                    kr.set_password(SERVICE, ACCOUNT, key)
                    kr.delete_password(OLD_SERVICE, ACCOUNT)
            return key
        except Exception:
            pass
    return old


def save_key(settings: dict, key: str) -> None:
    """Keep the key (or forget it when key is empty). Never leaves a copy in the settings file
    when the safe store works."""
    key = key.strip()
    kr = _keyring()
    if kr is not None:
        try:
            if key:
                kr.set_password(SERVICE, ACCOUNT, key)
            elif kr.get_password(SERVICE, ACCOUNT):
                kr.delete_password(SERVICE, ACCOUNT)
            settings.pop("api_key", None)
            return
        except Exception:
            pass
    if key:
        settings["api_key"] = key
    else:
        settings.pop("api_key", None)


def looks_like_key(text: str) -> bool:
    t = text.strip()
    return t.startswith("sk-ant-") and len(t) > 40 and " " not in t
