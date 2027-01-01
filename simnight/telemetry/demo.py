"""A pretend iRacing for trying the app (and testing it) without the sim.

A car laps a made-up circuit with a simple physics model. Each driver has
their own pace, strong and weak corners and a chance of making a mistake,
so swapping drivers changes the lap times just like the real thing.
"""
from __future__ import annotations

import hashlib
import math
import random
import time

from . import OFF_TRACK

ON_TRACK = 3
G = 9.81

# Rough outline of the demo circuit (metres). Smoothed into a spline.
CONTROL = [(0, 0), (650, 0), (820, 60), (880, 220), (780, 380), (620, 420), (560, 560),
           (680, 720), (900, 760), (1000, 900), (900, 1060), (600, 1080), (380, 980),
           (300, 800), (120, 760), (-60, 640), (-140, 420), (-120, 180)]

CARS = {
    "gt3": {"car_id": 9101, "car_name": "Demo GT3", "car_path": "demogt3",
            "lat_g": 1.45, "acc": 6.0, "brk": 14.5, "vmax": 76.0},
    "supercars": {"car_id": 9102, "car_name": "Demo Supercar", "car_path": "demosupercar",
                  "lat_g": 1.32, "acc": 6.5, "brk": 13.0, "vmax": 78.0},
    "f1": {"car_id": 9103, "car_name": "Demo F1 W13", "car_path": "demof1",
           "lat_g": 2.6, "acc": 10.0, "brk": 30.0, "vmax": 92.0},
}
TRACK = {"track_id": 90001, "track_name": "Demo Park Circuit", "track_config": "Grand Prix"}


def _h(s: str) -> float:
    return int(hashlib.md5(s.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def _catmull(points, per_seg=120):
    out = []
    n = len(points)
    for i in range(n):
        p0, p1, p2, p3 = points[i - 1], points[i], points[(i + 1) % n], points[(i + 2) % n]
        for k in range(per_seg):
            t = k / per_seg
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * ((2 * p1[j]) + (-p0[j] + p2[j]) * t +
                                    (2 * p0[j] - 5 * p1[j] + 4 * p2[j] - p3[j]) * t2 +
                                    (-p0[j] + 3 * p1[j] - 3 * p2[j] + p3[j]) * t3)
                             for j in range(2)))
    return out


class Circuit:
    def __init__(self, scale: float = 1.15, m: int = 2400):
        raw = [(x * scale, y * scale) for x, y in _catmull(CONTROL)]
        # resample to equal spacing
        cum = [0.0]
        for a, b in zip(raw, raw[1:] + raw[:1]):
            cum.append(cum[-1] + math.dist(a, b))
        self.length = cum[-1]
        self.m = m
        self.ds = self.length / m
        pts, j = [], 0
        for i in range(m):
            d = i * self.ds
            while cum[j + 1] < d:
                j += 1
            f = (d - cum[j]) / max(1e-9, cum[j + 1] - cum[j])
            a, b = raw[j], raw[(j + 1) % len(raw)]
            pts.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
        self.pts = pts
        self.heading = [math.atan2(pts[(i + 1) % m][1] - pts[i - 1][1],
                                   pts[(i + 1) % m][0] - pts[i - 1][0]) for i in range(m)]
        curv = []
        for i in range(m):
            dh = self.heading[(i + 3) % m] - self.heading[i - 3]
            dh = (dh + math.pi) % (2 * math.pi) - math.pi
            curv.append(abs(dh) / (6 * self.ds))
        # smooth curvature a little
        self.curv = [sum(curv[(i + k) % m] for k in range(-8, 9)) / 17 for i in range(m)]

    def speed_profile(self, car: dict, corner_factor) -> list[float]:
        m, ds = self.m, self.ds
        lim = []
        for i in range(m):
            k = max(self.curv[i], 1e-5)
            v = math.sqrt(car["lat_g"] * G / k) * corner_factor(i)
            lim.append(min(v, car["vmax"]))
        v = lim[:]
        for _ in range(2):
            for i in range(m):          # acceleration limit
                v[i] = min(v[i], math.sqrt(v[i - 1] ** 2 + 2 * car["acc"] * ds))
            for i in range(m - 1, -1, -1):   # braking limit
                v[i] = min(v[i], math.sqrt(v[(i + 1) % m] ** 2 + 2 * car["brk"] * ds))
        return v


class DemoSource:
    name = "demo"

    def __init__(self, car_class: str = "gt3", speed: float = 1.0, seed: int | None = None,
                 race_minutes: float = 0):
        self.circuit = Circuit()
        self.car_class = car_class
        self.car = CARS[car_class]
        self.speed = speed
        self.rng = random.Random(seed)
        self.driver = "Guest"
        self.skill_bonus = 0.0
        self.session_version = 1
        self.setup = {"load_type": "iracing", "modified": False, "fixed_session": False}
        self._t_wall = None
        # start on the back straight so the first (out) lap is partial
        self.dist = self.circuit.length * 0.86
        self.t = 0.0
        self.lap = 0
        self.lap_start_t = 0.0
        self.last_lap_time = -1.0
        self._pending_last = None
        self.incidents = 0
        self.surface = ON_TRACK
        self.v = 30.0
        # fuel, tyres and traffic for the coach
        self.race_s = race_minutes * 60
        self.tank = 45.0
        self.fuel = self.tank
        self.tyre_laps = 0
        self.sets = 1
        self.wear = 1.0                       # as iRacing shows it: only updated at a stop
        self.pit = False
        self.beside = 1
        self._new_lap_plan()

    # ---------------------------------------------------------------- setup
    def set_driver(self, name: str) -> None:
        self.driver = name or "Guest"
        self._new_lap_plan()

    def set_car_class(self, car_class: str) -> None:
        if car_class in CARS and car_class != self.car_class:
            self.car_class = car_class
            self.car = CARS[car_class]
            self.session_version += 1
            self._new_lap_plan()

    def _new_lap_plan(self):
        name = self.driver
        skill = 0.90 + 0.09 * _h(name + "skill") + self.skill_bonus  # 0.90..0.99
        phase = _h(name + "phase") * 2 * math.pi
        waves = 3 + int(_h(name + "w") * 3)
        noise = [self.rng.gauss(0, 0.011) for _ in range(12)]
        m = self.circuit.m
        fade = 1 - 0.0012 * self.tyre_laps if self.race_s else 1.0   # tyres going off

        def factor(i):
            f = i / m
            local = 0.025 * (0.5 + 0.5 * math.sin(2 * math.pi * waves * f + phase))
            return fade * (skill - local + noise[int(f * 12) % 12])

        self.profile = self.circuit.speed_profile(self.car, factor)
        self.mistake = None
        if self.rng.random() < 0.12 + 0.2 * (1 - _h(name + "tidy")):
            at = self.rng.uniform(0.1, 0.9)
            cut = self.rng.random() < 0.4      # a cut is faster but not clean
            self.mistake = {"at": at, "len": 0.006 if cut else 0.025, "hit": False, "cut": cut,
                            "inc": 1 if cut or self.rng.random() < 0.7 else 2}

    # ---------------------------------------------------------------- sim
    def step(self, dt: float) -> None:
        c = self.circuit
        L = c.length
        pct = (self.dist % L) / L
        i = int(pct * c.m) % c.m
        target = self.profile[i]
        surface = ON_TRACK
        if self.mistake:
            mk = self.mistake
            if mk["at"] <= pct <= mk["at"] + mk["len"]:
                if mk["cut"]:
                    self.dist += target * dt * 0.25   # straight-lines a kerb
                else:
                    target *= 0.55
                surface = OFF_TRACK
                if not mk["hit"]:
                    mk["hit"] = True
                    self.incidents += mk["inc"]
        if self.race_s:
            per_lap = 2.6
            if not self.pit and pct > 0.96 and self.fuel < per_lap * 1.3:
                self.pit = True               # stop: worn tyres are read, new ones go on
                self.wear = round(1 - 0.011 * self.tyre_laps, 3)
            elif self.pit and 0.03 < pct < 0.5:
                self.pit, self.fuel, self.tyre_laps, self.wear = False, self.tank, 0, 1.0
                self.sets += 1
                self._new_lap_plan()
            if self.pit:
                target = min(target, 22.0)
            self.fuel = max(0.0, self.fuel - per_lap * target * dt / L)
            # a car comes alongside for a few seconds now and then
            self.beside = 2 if (self.t % 47) < 3 else 1
        self.surface = surface
        prev_v = self.v
        self.v = target
        self.accel = (self.v - prev_v) / dt if dt > 0 else 0.0
        self.dist += self.v * dt
        self.t += dt
        if self._pending_last and self.t >= self._pending_last[0]:
            self.last_lap_time = self._pending_last[1]
            self._pending_last = None
        new_lap = int(self.dist // L)
        if new_lap > self.lap:
            # exact crossing time
            over = (self.dist - new_lap * L) / max(self.v, 1e-3)
            cross_t = self.t - over
            lap_time = cross_t - self.lap_start_t
            if self.lap > 0:
                # iRacing posts the official time a moment after the line
                self._pending_last = (self.t + 0.4, round(lap_time, 4))
            self.lap = new_lap
            self.tyre_laps += 1
            self.lap_start_t = cross_t
            self._new_lap_plan()

    def snapshot(self) -> dict:
        c = self.circuit
        L = c.length
        pct = (self.dist % L) / L
        i = int(pct * c.m) % c.m
        acc = getattr(self, "accel", 0.0)
        thr = 1.0 if acc > 0.3 else (0.35 if acc > -0.3 else 0.0)
        brk = min(1.0, max(0.0, -acc / self.car["brk"])) if acc < -0.3 else 0.0
        gear = max(1, min(6, 1 + int(self.v / (self.car["vmax"] / 6.2))))
        h_next = c.heading[(i + 6) % c.m]
        steer = (h_next - c.heading[i] + math.pi) % (2 * math.pi) - math.pi
        return {
            "SessionTime": self.t, "SessionNum": 0, "IsOnTrack": True, "IsReplayPlaying": False,
            "Lap": self.lap + 1, "LapCompleted": self.lap, "LapDistPct": pct,
            "LapCurrentLapTime": self.t - self.lap_start_t, "LapLastLapTime": self.last_lap_time,
            "Speed": self.v, "Throttle": thr, "Brake": brk, "Gear": gear,
            "BrakeABSactive": brk > 0.9, "RPM": self.v / gear * 420 * (1.07 if 0.3 < acc and self.v < 35 else 1.0),
            "dcTractionControl": 4.0, "SteeringWheelAngle": steer * 8, "YawRate": steer / (6 * c.ds) * self.v, "Yaw": c.heading[i],
            "VelocityX": self.v, "VelocityY": 0.0,
            "PlayerTrackSurface": self.surface, "OnPitRoad": self.pit,
            "PlayerCarMyIncidentCount": self.incidents,
            "FuelLevel": self.fuel, "CarLeftRight": self.beside, "TrackTempCrew": 31.0,
            "SessionState": 4, "PlayerCarPosition": 6 if self.race_s else 0,
            "SessionLapsTotal": 32767,
            "SessionTimeRemain": max(0.0, self.race_s - self.t) if self.race_s else 604800.0,
            **{f"{c}TiresUsed": self.sets for c in ("LF", "RF", "LR", "RR")},
            **{f"{c}wear{p}": self.wear for c in ("LF", "RF", "LR", "RR") for p in "LMR"},
        }

    # ------------------------------------------------------------ interface
    def poll(self) -> dict:
        now = time.monotonic()
        if self._t_wall is None:
            self._t_wall = now
        elapsed = min(0.5, now - self._t_wall) * self.speed
        self._t_wall = now
        # sub-step so physics stays stable at high demo speeds
        steps = max(1, int(elapsed / (1 / 60)))
        for _ in range(steps):
            self.step(elapsed / steps)
        return self.snapshot()

    def session(self) -> dict:
        return {
            **TRACK,
            "track_len_m": round(self.circuit.length, 1),
            "sectors": [0.0, 0.31, 0.64],
            "car_id": self.car["car_id"], "car_name": self.car["car_name"],
            "car_path": self.car["car_path"], "car_class_short": "",
            "session_types": ["Race" if self.race_s else "Offline Testing"],
            "setup": self.setup,
            "fuel_max_l": self.tank, "fuel_kg_per_l": 0.75,
            "account": 100001,
        }
