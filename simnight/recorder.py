"""Turns a stream of telemetry snapshots into finished laps.

A lap only counts when it starts and ends at the start/finish line with no
pit road, reset, tow or replay in between. Incidents (iRacing's incident
counter) and off-track moments are counted per lap: a lap with neither is
"clean" and goes on the official board.
"""
from __future__ import annotations

import bisect
import math
from typing import Callable

from . import analysis, technique
from .telemetry import OFF_TRACK

PENDING_TIMEOUT = 2.5   # seconds to wait for iRacing to post the official time


class Recorder:
    def __init__(self, on_lap: Callable[[dict], None]):
        self.on_lap = on_lap
        self.reset()
        self.pending = None

    def reset(self) -> None:
        self.stint_lap = 0            # 0 = out lap, 1 = first lap from the line
        self.samples: list[tuple] = []
        self.valid = False            # becomes True once we cross the line cleanly
        self.start_time = None
        self.start_incidents = None
        self.off_tracks = 0
        self.was_off = False
        self.lap_setup = None         # setup loaded when this lap started
        self.setup_changed = False
        self.last = None
        self.x = self.y = 0.0

    # ------------------------------------------------------------------
    def feed(self, snap: dict | None, session: dict | None) -> None:
        if self.pending and snap:
            self._check_pending(snap)
        if not snap or not session or not snap.get("IsOnTrack") or snap.get("IsReplayPlaying"):
            self.reset()
            return
        t = snap["SessionTime"]
        pct = snap["LapDistPct"]
        last = self.last
        if last is not None:
            dt = t - last["SessionTime"]
            if dt <= 0 or dt > 1.0:
                self.valid = False     # paused / stalled feed
            else:
                yaw = snap.get("Yaw") or 0.0
                vx, vy = snap.get("VelocityX") or 0.0, snap.get("VelocityY") or 0.0
                self.x += (vx * math.cos(yaw) - vy * math.sin(yaw)) * dt
                self.y += (vx * math.sin(yaw) + vy * math.cos(yaw)) * dt
            lp = last["LapDistPct"]
            crossed = lp > 0.85 and pct < 0.15
            if crossed:
                self._cross_line(last, snap, session)
            elif pct - lp > 0.05 or pct - lp < -0.02:
                self.valid = False     # teleport, reset, tow or reversing
        if self.start_time is not None and session.get("setup") != self.lap_setup:
            self.setup_changed = True
        if snap.get("OnPitRoad"):
            self.valid = False
        off = snap.get("PlayerTrackSurface") == OFF_TRACK
        if off and not self.was_off:
            self.off_tracks += 1
        self.was_off = off
        if self.start_time is not None:
            self.samples.append(self._sample(snap, pct, t - self.start_time))
        self.last = snap

    def _sample(self, s: dict, pct: float, t_lap: float) -> tuple:
        return (pct, t_lap, s.get("Speed") or 0.0, s.get("Throttle") or 0.0,
                s.get("Brake") or 0.0, float(s.get("Gear") or 0),
                s.get("SteeringWheelAngle") or 0.0, self.x, self.y,
                s.get("BrakeABSactive"), s.get("RPM"), s.get("YawRate"))      # for the coach only, not stored

    def _cross_line(self, a: dict, b: dict, session: dict) -> None:
        # interpolate the exact moment the car crossed the line
        span = (1.0 - a["LapDistPct"]) + b["LapDistPct"]
        f = (1.0 - a["LapDistPct"]) / span if span > 0 else 0.0
        t_cross = a["SessionTime"] + (b["SessionTime"] - a["SessionTime"]) * f
        if self.valid and self.start_time is not None and self.samples:
            lap_time = t_cross - self.start_time
            end = list(self._sample(b, 1.0, lap_time))
            self.samples.append(tuple(end))
            self.pending = {
                "samples": self.samples,
                "own_time": lap_time,
                "last_lap_time_before": a.get("LapLastLapTime"),
                "since": b["SessionTime"],
                "start_incidents": self.start_incidents,
                "off_tracks": self.off_tracks,
                "session": session,
                "session_num": b.get("SessionNum"),
                "setup": self.lap_setup,
                "setup_changed": self.setup_changed or session.get("setup") != self.lap_setup,
            }
        # count laps for this driver's run; crossing the line still on pit
        # road (pit lane passing the line) is part of the out lap
        if self.stint_lap or not b.get("OnPitRoad"):
            self.stint_lap += 1
        # start the next lap
        self.samples = [self._sample(b, 0.0, 0.0)]
        self.start_time = t_cross
        self.start_incidents = b.get("PlayerCarMyIncidentCount") or 0
        self.off_tracks = 1 if b.get("PlayerTrackSurface") == OFF_TRACK else 0
        self.valid = not b.get("OnPitRoad")
        self.lap_setup = session.get("setup")
        self.setup_changed = False
        # incidents can land a moment after the line; the pending lap keeps
        # its own start count and this lap is re-based when it finalises

    def _check_pending(self, snap: dict) -> None:
        p = self.pending
        llt = snap.get("LapLastLapTime")
        changed = (llt is not None and llt > 0 and llt != p["last_lap_time_before"])
        timed_out = snap["SessionTime"] - p["since"] > PENDING_TIMEOUT or \
            snap["SessionTime"] < p["since"]
        if not (changed or timed_out):
            return
        self.pending = None
        lap_time = p["own_time"]
        if changed and abs(llt - p["own_time"]) < 0.5:
            lap_time = llt                       # iRacing's official timing
        inc_now = snap.get("PlayerCarMyIncidentCount") or 0
        incidents = max(0, inc_now - (p["start_incidents"] or 0))
        # the lap in progress starts counting from here
        self.start_incidents = inc_now
        trace = analysis.resample(p["samples"], lap_time)
        if trace is None:
            return
        sess = p["session"]
        types = sess.get("session_types") or []
        sn = p["session_num"]
        stype = types[sn] if isinstance(sn, int) and 0 <= sn < len(types) else ""
        self.on_lap({
            "lap_time": round(lap_time, 4),
            "incidents": incidents,
            "off_tracks": p["off_tracks"],
            "clean": incidents == 0 and p["off_tracks"] == 0,
            "trace": trace,
            "extra": technique.extras(p["samples"]),
            "session_type": stype,
            "setup": p["setup"],
            "setup_changed": p["setup_changed"],
            "session": sess,
        })

    def new_stint(self) -> None:
        """A new driver is in the seat: their lap count starts again at the
        out lap, whatever iRacing's own session lap counter says."""
        self.stint_lap = 0

    def time_at_pct(self, p: float) -> float | None:
        """Elapsed time on the current lap when the car passed lap distance p."""
        smp = self.samples
        if not smp or smp[-1][0] < p:
            return None
        i = bisect.bisect_left(smp, p, key=lambda s: s[0])
        if i == 0:
            return smp[0][1]
        a, b = smp[i - 1], smp[i]
        span = b[0] - a[0]
        return a[1] + (b[1] - a[1]) * ((p - a[0]) / span if span > 0 else 0)

    # ------------------------------------------------------------------
    def live(self) -> dict:
        s = self.last or {}
        return {
            "pct": s.get("LapDistPct"),
            "lap_time": None if self.start_time is None else
            (s.get("SessionTime", 0) - self.start_time),
            "valid": self.valid,
            "incidents": None if self.start_incidents is None else
            max(0, (s.get("PlayerCarMyIncidentCount") or 0) - self.start_incidents),
            "off_tracks": self.off_tracks,
            "speed_kmh": round((s.get("Speed") or 0) * 3.6),
            "gear": s.get("Gear"),
            "throttle": s.get("Throttle"),
            "brake": s.get("Brake"),
            "lap": self.stint_lap,
        }
