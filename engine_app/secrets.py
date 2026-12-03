"""Keep mailbox passwords on this computer, encrypted at rest.

Windows DPAPI ties the key to the signed-in Windows account, so the JSON file
alone is useless on another machine. If DPAPI is not available (a non-Windows
box), a local Fernet key is kept beside the settings file instead.
"""
import base64
import os

from . import paths

DPAPI_PREFIX = "dpapi:"
FERNET_PREFIX = "fernet:"
KEY_PATH = os.path.join(paths.STATE_DIR, ".secret.key")

_win32crypt = None
try:  # pywin32 is present on this computer
    import win32crypt as _win32crypt  # type: ignore
except Exception:  # noqa: BLE001 - fall back to Fernet
    _win32crypt = None

_fernet = None


def _get_fernet():
    global _fernet
    if _fernet is not None:
        return _fernet
    try:
        from cryptography.fernet import Fernet
    except Exception:  # noqa: BLE001
        return None
    key = b""
    try:
        with open(KEY_PATH, "rb") as fh:
            key = fh.read().strip()
    except OSError:
        key = b""
    if not key:
        os.makedirs(paths.STATE_DIR, exist_ok=True)
        key = Fernet.generate_key()
        tmp = KEY_PATH + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(key)
        os.replace(tmp, KEY_PATH)
        try:
            os.chmod(KEY_PATH, 0o600)
        except OSError:
            pass
    try:
        _fernet = Fernet(key)
    except Exception:  # noqa: BLE001
        _fernet = None
    return _fernet


def is_sealed(value):
    text = str(value or "")
    return text.startswith(DPAPI_PREFIX) or text.startswith(FERNET_PREFIX)


def seal(value):
    """Encrypt a secret. Empty stays empty; already sealed values pass through."""
    text = str(value or "")
    if not text or is_sealed(text):
        return text
    raw = text.encode("utf-8")
    if _win32crypt is not None:
        try:
            blob = _win32crypt.CryptProtectData(raw, "lead-studio", None, None, None, 0)
            return DPAPI_PREFIX + base64.b64encode(blob).decode("ascii")
        except Exception:  # noqa: BLE001 - fall through to Fernet
            pass
    fernet = _get_fernet()
    if fernet is not None:
        try:
            return FERNET_PREFIX + fernet.encrypt(raw).decode("ascii")
        except Exception:  # noqa: BLE001
            pass
    return text


def open(value):  # noqa: A001 - mirrors the seal name
    """Decrypt a sealed secret; plaintext passes through unchanged."""
    text = str(value or "")
    if not text:
        return ""
    if text.startswith(DPAPI_PREFIX):
        if _win32crypt is None:
            return ""
        try:
            blob = base64.b64decode(text[len(DPAPI_PREFIX):])
            return _win32crypt.CryptUnprotectData(blob, None, None, None, 0)[1].decode("utf-8")
        except Exception:  # noqa: BLE001
            return ""
    if text.startswith(FERNET_PREFIX):
        fernet = _get_fernet()
        if fernet is None:
            return ""
        try:
            return fernet.decrypt(text[len(FERNET_PREFIX):].encode("ascii")).decode("utf-8")
        except Exception:  # noqa: BLE001
            return ""
    return text
