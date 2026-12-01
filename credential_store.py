"""Persist OTOBANANA credentials outside the repository on Windows."""

import ctypes
import json
import os
import sys
import tempfile
from ctypes import wintypes


_APP_NAME = "OtobananaApp"
_ENTROPY = b"OtobananaApp session v1"
_encrypt = None
_decrypt = None


def configure_cipher(encrypt, decrypt):
    """Install the embedded platform's credential cipher before loading state."""
    global _encrypt, _decrypt
    if not callable(encrypt) or not callable(decrypt):
        raise ValueError("Both credential cipher callbacks are required")
    _encrypt, _decrypt = encrypt, decrypt


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _blob(data):
    buffer = ctypes.create_string_buffer(data)
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))), buffer


def _dpapi(data, encrypt):
    if os.name != "nt":
        raise OSError("Windows DPAPI is required")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    operation = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    operation.argtypes = [ctypes.POINTER(_DataBlob), ctypes.c_void_p,
                          ctypes.POINTER(_DataBlob), ctypes.c_void_p,
                          ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    operation.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    source, source_buffer = _blob(data)
    entropy, entropy_buffer = _blob(_ENTROPY)
    result = _DataBlob()
    if not operation(ctypes.byref(source), None, ctypes.byref(entropy),
                     None, None, 0x1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree(result.pbData)


def credential_path(resource_dir):
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, _APP_NAME, "session.dat")
    if getattr(sys, "frozen", False):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, _APP_NAME, "otobanana_token.json")
    return os.path.join(resource_dir, "otobanana_token.json")


def legacy_paths(resource_dir):
    if os.name != "nt":
        return []
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return [os.path.join(resource_dir, "otobanana_token.json"),
            os.path.join(base, _APP_NAME, "otobanana_token.json")]


def load(path):
    with open(path, "rb") as stream:
        payload = stream.read()
    if _decrypt is not None:
        payload = _decrypt(payload)
    elif os.name == "nt":
        payload = _dpapi(payload, encrypt=False)
    return json.loads(payload.decode("utf-8"))


def save(path, value):
    payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
    if _encrypt is not None:
        payload = _encrypt(payload)
    elif os.name == "nt":
        payload = _dpapi(payload, encrypt=True)
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".session-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)
