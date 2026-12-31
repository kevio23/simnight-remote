"""Small launch helpers shared by SimNight and SimNight Remote.

With --wait the app sits idle until iRacing's telemetry appears, then carries on
as normal. "Start With iRacing - ON.bat" puts an ordinary shortcut to that in the
user's Windows Startup folder. The apps themselves never change what Windows
starts, and never copy or start other programs.
"""
from __future__ import annotations

import sys
import time

ERROR_ALREADY_EXISTS = 183

_held = []                  # kept open for as long as this process lives


def wait_for_sim(source, every: float = 2.0, sleep=time.sleep) -> None:
    """Return once iRacing's telemetry is live. Opens no port and sends nothing."""
    while source.poll() is None:
        sleep(every)


def claim(app: str) -> bool:
    """False if this app is already running for this Windows user."""
    if sys.platform != "win32":
        return True
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = w.HANDLE
    k.CreateMutexW.argtypes = [w.LPVOID, w.BOOL, w.LPCWSTR]
    k.CloseHandle.argtypes = [w.HANDLE]
    h = k.CreateMutexW(None, False, f"Local\\{app}.App")
    err = ctypes.get_last_error()
    if not h:
        return True                                     # can't tell: carry on
    if err == ERROR_ALREADY_EXISTS:
        k.CloseHandle(h)
        return False
    _held.append(h)
    return True


def pause(app: str, text: str) -> None:
    """Keep a problem readable: a message box if we were started minimised by the
    startup shortcut, otherwise the console stays open."""
    if "--wait" in sys.argv:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text.strip(), app, 0x30)     # warning icon
    elif getattr(sys, "frozen", False):
        input("Press Enter to close...")
