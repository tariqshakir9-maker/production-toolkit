"""Where Clearline keeps the fal.ai key on this computer.

Same approach as Scriptline's `toolkit/keystore.py`: the key goes into the computer's own
password store (Windows Credential Manager, the Mac Keychain) through the `keyring`
library. Where no such store exists it falls back to Clearline's settings file. Nothing
here ever sends the key anywhere.

`settings` is optional everywhere: leave it out and Clearline's own settings file
(`clearline.home`) is read and, when the fallback is used, saved.
"""
from __future__ import annotations

import re

SERVICE = "Clearline"
ACCOUNT = "fal.ai key"
SETTINGS_FIELD = "fal_key"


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


def _own_settings():
    try:
        from clearline import home
        return home.load_settings(), home.save_settings
    except Exception:
        return {}, None


def load_key(settings: dict | None = None) -> str:
    """The saved key ("" when none). A key found in the settings file is moved into the
    safe store when one works."""
    save = None
    if settings is None:
        settings, save = _own_settings()
    old = (settings.get(SETTINGS_FIELD) or "").strip()
    kr = _keyring()
    if kr is not None:
        try:
            if old:
                kr.set_password(SERVICE, ACCOUNT, old)
                settings.pop(SETTINGS_FIELD, None)
                if save:
                    save(settings)
                return old
            return (kr.get_password(SERVICE, ACCOUNT) or "").strip()
        except Exception:
            pass
    return old


def save_key(key: str, settings: dict | None = None) -> None:
    """Keep the key (or forget it when key is empty). Never leaves a copy in the settings
    file when the safe store works."""
    key = (key or "").strip()
    save = None
    if settings is None:
        settings, save = _own_settings()
    kr = _keyring()
    done = False
    if kr is not None:
        try:
            if key:
                kr.set_password(SERVICE, ACCOUNT, key)
            elif kr.get_password(SERVICE, ACCOUNT):
                kr.delete_password(SERVICE, ACCOUNT)
            settings.pop(SETTINGS_FIELD, None)
            done = True
        except Exception:
            pass
    if not done:
        if key:
            settings[SETTINGS_FIELD] = key
        else:
            settings.pop(SETTINGS_FIELD, None)
    if save:
        save(settings)


# fal.ai keys are "<key id>:<secret>" (today a UUID, a colon, then a 32-character hex secret);
# kept a little loose so a change in the id style does not lock anyone out.
_KEY = re.compile(r"^[0-9A-Za-z_-]{8,}:[0-9A-Za-z_-]{16,}$")


def looks_like_key(text: str) -> bool:
    """True when the text has the shape of a fal.ai key (no network call)."""
    t = (text or "").strip()
    return bool(_KEY.match(t))
