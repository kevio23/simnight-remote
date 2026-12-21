"""Windows Credential Manager (generic credentials), via the Windows API.

Keys stored here never touch config files, logs or the console. Elsewhere
than Windows these do nothing and return None/False.
"""
from __future__ import annotations

import sys

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2


def _api():
    import ctypes
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                    ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                    ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD),
                    ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                    ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]
    return ctypes, CREDENTIAL, ctypes.windll.advapi32


def read(target: str) -> str | None:
    if sys.platform != "win32":
        return None
    try:
        ctypes, CREDENTIAL, advapi = _api()
        pcred = ctypes.POINTER(CREDENTIAL)()
        if not advapi.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
            return None
        try:
            c = pcred.contents
            blob = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize)
        finally:
            advapi.CredFree(pcred)
        # cmdkey and write() store the secret as UTF-16
        for enc in ("utf-16-le", "utf-8"):
            try:
                key = blob.decode(enc).strip("\x00").strip()
                if key.isprintable():
                    return key or None
            except UnicodeDecodeError:
                pass
    except Exception:
        return None
    return None


def write(target: str, user: str, secret: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        ctypes, CREDENTIAL, advapi = _api()
        data = secret.encode("utf-16-le")
        buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        cred = CREDENTIAL()
        cred.Type = CRED_TYPE_GENERIC
        cred.TargetName = target
        cred.UserName = user
        cred.CredentialBlobSize = len(data)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = CRED_PERSIST_LOCAL_MACHINE
        return bool(advapi.CredWriteW(ctypes.byref(cred), 0))
    except Exception:
        return False


def delete(target: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        _, _, advapi = _api()
        return bool(advapi.CredDeleteW(target, CRED_TYPE_GENERIC, 0))
    except Exception:
        return False
