"""Speaking one line at a time, and the fallback voice: Windows' own built-in
speech (SAPI 5), called directly. The natural voice is in speech.py.

For the fallback, nothing to install, nothing downloaded, no extra program started, and nothing
leaves the PC. It speaks through Windows' default sound output. On anything
that isn't Windows, or if speech isn't available, the app runs without a voice.
"""
from __future__ import annotations

import sys
import threading
import time

# ISpVoice method positions, from sapi.h (IUnknown 0-2, ISpNotifySource 3-9,
# ISpEventSource 10-12, then ISpVoice from 13)
_RELEASE, _SPEAK, _SET_RATE, _GET_RATE = 2, 20, 28, 29
_SET_VOLUME, _GET_VOLUME, _WAIT_UNTIL_DONE = 30, 31, 32
_ASYNC, _PURGE, _NOT_XML = 1, 2, 16
_CLSID_SPVOICE = "{96749377-3391-11D2-9EE3-00C04F797396}"
_IID_ISPVOICE = "{6C44DF74-72B9-4992-A1EC-EF996E0422D4}"


class SapiVoice:   # pragma: no cover - Windows only, tested by the Windows build
    """One SAPI voice. Create, use and close it on the same thread."""

    def __init__(self):
        import ctypes
        self._c = ctypes
        ole = ctypes.WinDLL("ole32")
        ole.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ole.CLSIDFromString.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        ole.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                         ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        ole.CoInitializeEx(None, 0)
        cls, iid = (ctypes.c_byte * 16)(), (ctypes.c_byte * 16)()
        ole.CLSIDFromString(_CLSID_SPVOICE, cls)
        ole.CLSIDFromString(_IID_ISPVOICE, iid)
        self._p = ctypes.c_void_p()
        hr = ole.CoCreateInstance(cls, None, 0x17, iid, ctypes.byref(self._p))
        if hr < 0 or not self._p:
            raise OSError(f"Windows speech isn't available (0x{hr & 0xFFFFFFFF:08X})")

    def _call(self, index: int, types: list, *args) -> int:
        c = self._c
        vtbl = c.cast(self._p, c.POINTER(c.POINTER(c.c_void_p)))[0]
        hr = c.WINFUNCTYPE(c.c_long, c.c_void_p, *types)(vtbl[index])(self._p, *args)
        if hr < 0:
            raise OSError(f"Windows speech error 0x{hr & 0xFFFFFFFF:08X}")
        return hr

    def set(self, rate: int, volume: int) -> None:
        self._call(_SET_RATE, [self._c.c_long], rate)
        self._call(_SET_VOLUME, [self._c.c_ushort], volume)

    def get(self) -> tuple[int, int]:
        r, v = self._c.c_long(), self._c.c_ushort()
        self._call(_GET_RATE, [self._c.c_void_p], self._c.byref(r))
        self._call(_GET_VOLUME, [self._c.c_void_p], self._c.byref(v))
        return r.value, v.value

    def speak(self, text: str) -> None:
        self._call(_SPEAK, [self._c.c_wchar_p, self._c.c_uint32, self._c.c_void_p],
                   text, _ASYNC | _NOT_XML, None)

    def silence(self) -> None:
        self._call(_SPEAK, [self._c.c_wchar_p, self._c.c_uint32, self._c.c_void_p],
                   None, _ASYNC | _PURGE, None)

    def done(self, ms: int) -> bool:
        return self._call(_WAIT_UNTIL_DONE, [self._c.c_uint32], ms) == 0

    def close(self) -> None:
        c = self._c
        vtbl = c.cast(self._p, c.POINTER(c.POINTER(c.c_void_p)))[0]
        c.WINFUNCTYPE(c.c_ulong, c.c_void_p)(vtbl[_RELEASE])(self._p)


class Voice:
    """Says one line at a time on its own thread, so speech never holds up
    telemetry. A line that can't be said straight away is dropped, not queued:
    late advice is worse than none."""

    speaker = None            # speech.Speaker, when the natural voice is in use

    def __init__(self, engine=None, rate: int = 2, volume: int = 90):
        self._engine = engine or (SapiVoice if sys.platform == "win32" else None)
        self.available = self._engine is not None
        self.rate, self.volume = rate, volume
        self._cv = threading.Condition()
        self._text = None
        self._speaking = False
        self._stop = False
        self._thread = None
        self._batch = None

    @staticmethod
    def seconds(text: str) -> float:
        """Roughly how long a line takes to say."""
        return 0.5 + 0.33 * len(text.split())

    @property
    def busy(self) -> bool:
        return self._speaking or self._text is not None

    def say(self, text: str) -> bool:
        if not self.available or self.busy:
            return False
        with self._cv:
            self._text, self._stop = text, False
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="voice", daemon=True)
                self._thread.start()
            self._cv.notify()
        return True

    def use(self, speaker) -> None:
        """Switch to the natural voice."""
        from .speech import NaturalVoice
        natural = NaturalVoice(speaker)
        self.speaker, self._engine, self.available = speaker, (lambda: natural), True

    def ready(self, text: str) -> bool:
        """Can this be said without a pause to work it out first?"""
        return self.speaker is None or self.speaker.ready(text)

    def prepare(self, lines) -> None:
        """Work out these lines ahead of time, so they're instant on track."""
        sp, lines = self.speaker, list(lines)
        if sp is None:
            return
        self._batch = batch = object()

        def go():
            for text in lines:
                if self._batch is not batch:
                    return                    # switched off, or another voice was picked
                try:
                    sp.make(text)
                except Exception as e:
                    print(f"! engineer voice: {e}")
                    return
        threading.Thread(target=go, name="prepare", daemon=True).start()

    def rest(self) -> None:
        """The coach is off: let go of the memory the voice uses."""
        self._batch = None
        if self.speaker is not None:
            threading.Thread(target=self.speaker.unload, daemon=True).start()

    def stop(self) -> None:
        """Go quiet now (a car is beside you, or the coach was switched off)."""
        with self._cv:
            self._stop, self._text = True, None

    def _run(self) -> None:
        fails = 0
        while True:
            with self._cv:
                while self._text is None:
                    self._cv.wait()
                text, self._text, self._speaking = self._text, None, True
            v = None
            try:
                v = self._engine()       # made fresh, so it follows the default sound output
                v.set(self.rate, self.volume)
                v.speak(text)
                until = time.monotonic() + 20
                while not v.done(50) and time.monotonic() < until:
                    if self._stop:
                        v.silence()
                        break
                fails = 0
            except Exception as e:
                fails += 1
                if fails == 1:
                    print(f"! coach voice: {e}")
                if fails >= 5:           # give up quietly; the screens still coach
                    self.available = False
            finally:
                if v is not None:
                    try:
                        v.close()
                    except Exception:
                        pass
                self._speaking = False
            if not self.available:
                return
