"""One Windows hotkey, Ctrl+Alt+C, to switch the coach on or off while iRacing has
the screen. It asks Windows to report that one combination (RegisterHotKey). It
can't see any other key you press."""
from __future__ import annotations

import threading

_CTRL_ALT_NO_REPEAT, _WM_HOTKEY = 0x0001 | 0x0002 | 0x4000, 0x0312


def start(pressed) -> None:   # pragma: no cover - Windows only
    def run():
        import ctypes
        from ctypes import wintypes
        user = ctypes.WinDLL("user32", use_last_error=True)
        if not user.RegisterHotKey(None, 1, _CTRL_ALT_NO_REPEAT, ord("C")):
            print("! Ctrl+Alt+C is used by another program, so switch the coach on from the window (press C)")
            return
        msg = wintypes.MSG()
        while user.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == _WM_HOTKEY:
                pressed()
    threading.Thread(target=run, name="hotkey", daemon=True).start()
