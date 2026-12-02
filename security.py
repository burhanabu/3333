"""Encryption key protection, encryption helpers and PIN hashing. (No Qt here.)

Design
------
* A random 256-bit key is generated on first run and stored in ``key.bin``,
  wrapped with Windows DPAPI (CryptProtectData). Only the same Windows user
  account on the same PC can unwrap it, so copying the data folder elsewhere
  yields unreadable files. Nothing needs to be typed or remembered.
* All workbook files and the index are encrypted with Fernet (AES-128-CBC +
  HMAC-SHA256, authenticated).
* The PIN is NEVER stored in plain text: PBKDF2-HMAC-SHA256 with a random salt.
  The PIN is only a *gate* for the user interface; it is not the encryption key.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

_PBKDF2_ITERATIONS = 200_000
_DPAPI_TAG = b"DPAPI1"
_PLAIN_TAG = b"PLAIN1"  # non-Windows development/test fallback ONLY


class KeyUnavailableError(Exception):
    """The encryption key exists but cannot be unwrapped (different PC / user)."""


class DecryptionError(Exception):
    """A stored file is damaged or was encrypted with a different key."""


def atomic_write(path: Path, data: bytes) -> None:
    """Write ``data`` so that a crash never leaves a half-written file."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# --------------------------------------------------------------------- DPAPI
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    def _dpapi(data: bytes, protect: bool) -> bytes:
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = _DataBlob()
        fn = _crypt32.CryptProtectData if protect else _crypt32.CryptUnprotectData
        ok = fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
        if not ok:
            raise OSError("Windows DPAPI call failed")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            _kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def _protect(raw: bytes) -> bytes:
    if sys.platform == "win32":
        return _DPAPI_TAG + _dpapi(raw, True)
    return _PLAIN_TAG + raw


def _unprotect(blob: bytes) -> bytes:
    if blob.startswith(_DPAPI_TAG):
        if sys.platform != "win32":
            raise KeyUnavailableError("This data was created on Windows and cannot be opened here.")
        try:
            return _dpapi(blob[len(_DPAPI_TAG):], False)
        except OSError as exc:
            raise KeyUnavailableError(
                "The encryption key could not be unlocked. The data folder was probably "
                "copied from another PC or Windows user account, so it cannot be read."
            ) from exc
    if blob.startswith(_PLAIN_TAG):
        return blob[len(_PLAIN_TAG):]
    raise KeyUnavailableError("The key file is damaged.")


class Crypto:
    """Encrypts / decrypts bytes with the DPAPI-protected key."""

    def __init__(self, data_dir: Path):
        key_path = Path(data_dir) / "key.bin"
        if key_path.exists():
            raw = _unprotect(key_path.read_bytes())  # never overwrite an existing key
        else:
            raw = secrets.token_bytes(32)
            atomic_write(key_path, _protect(raw))
        if len(raw) != 32:
            raise KeyUnavailableError("The key file is damaged.")
        self._fernet = Fernet(base64.urlsafe_b64encode(raw))

    def encrypt(self, data: bytes) -> bytes:
        return self._fernet.encrypt(data)

    def decrypt(self, token: bytes) -> bytes:
        try:
            return self._fernet.decrypt(token)
        except InvalidToken as exc:
            raise DecryptionError("A stored file is damaged or cannot be decrypted.") from exc


# ----------------------------------------------------------------------- PIN
def _hash_pin(pin: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iterations)


class PinManager:
    """Stores a salted PBKDF2 hash of the PIN (never the PIN itself)."""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "pin.json"

    def _load(self):
        try:
            rec = json.loads(self.path.read_bytes())
            return base64.b64decode(rec["salt"]), base64.b64decode(rec["hash"]), int(rec["iter"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def is_set(self) -> bool:
        return self._load() is not None

    def set_pin(self, pin: str) -> None:
        salt = secrets.token_bytes(16)
        record = {
            "v": 1,
            "iter": _PBKDF2_ITERATIONS,
            "salt": base64.b64encode(salt).decode(),
            "hash": base64.b64encode(_hash_pin(pin, salt, _PBKDF2_ITERATIONS)).decode(),
        }
        atomic_write(self.path, json.dumps(record).encode())

    def verify(self, pin: str) -> bool:
        rec = self._load()
        if rec is None:
            return False
        salt, expected, iters = rec
        return hmac.compare_digest(_hash_pin(pin, salt, iters), expected)
