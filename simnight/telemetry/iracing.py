"""Live telemetry from iRacing's shared memory (Windows only), via pyirsdk."""
from __future__ import annotations

import contextlib
import io
import time

from . import VARS, describe_field, describe_session


class IRacingSource:
    name = "iracing"

    def __init__(self, extra_vars: list[str] | None = None):
        try:
            import irsdk  # pyirsdk
        except ImportError as e:  # pragma: no cover
            raise SystemExit("pyirsdk is not installed. Run start.bat again.") from e
        self._irsdk = irsdk
        self.ir = irsdk.IRSDK()
        self.vars = VARS + list(extra_vars or [])
        self.connected = False
        self._next_try = 0.0
        print("  waiting for iRacing... (start a session and the screens follow along)")
        self._info_tick = -1
        self._session = None
        self.field = {}                       # the other cars, for the coach
        self.session_version = 0

    def _connect(self) -> bool:
        now = time.monotonic()
        if now < self._next_try:
            return False
        self._next_try = now + 2.0
        try:
            # pyirsdk prints a line on every failed attempt; keep the console tidy
            with contextlib.redirect_stdout(io.StringIO()):
                ok = self.ir.startup()
        except Exception:
            ok = False
        if ok and self.ir.is_connected:
            self.connected = True
            print("● iRacing connected")
        return self.connected

    def poll(self) -> dict | None:
        if not self.connected and not self._connect():
            return None
        if not (self.ir.is_initialized and self.ir.is_connected):
            self.ir.shutdown()
            self.connected = False
            self._session = None
            self._info_tick = -1
            self.session_version += 1
            print("○ iRacing disconnected")
            return None
        self.ir.freeze_var_buffer_latest()
        try:
            snap = {k: self.ir[k] for k in self.vars}
        finally:
            self.ir.unfreeze_var_buffer_latest()
        tick = self.ir.session_info_update
        if tick != self._info_tick:
            self._info_tick = tick
            info = {k: self.ir[k] for k in ("WeekendInfo", "DriverInfo", "SplitTimeInfo", "SessionInfo")}
            new = describe_session(info)
            self.field = describe_field(info)
            if new != self._session:
                self._session = new
                self.session_version += 1
        return snap

    def session(self) -> dict | None:
        return self._session

    def set_driver(self, name: str) -> None:  # demo only
        pass
