"""Where a faster car in your session gains on you, corner by corner.

iRacing shares every car's position and steering angle with apps, many times a
second. It doesn't share anyone else's throttle or brake. So this times the
other cars in your class through each corner and works out their speed from how
quickly their position moves. Where the speed starts to drop is where they
brake, and where it picks up again is where they're back on the throttle.

Your own laps go through exactly the same sums, so the two are compared like for
like, and the difference is then applied to where you really brake. Positions of
other cars come over the network, so a braking or throttle point is only used
when that car's laps agree with each other to within AGREE metres.

Only kept in memory for the session, by car slot. No names, nothing saved or sent.
"""
from __future__ import annotations

import statistics

from .analysis import N, smooth
from .technique import _metres, _step
from .talk import many

LAPS = 3                      # best laps kept for each car
MIN_GAIN = 0.08               # seconds: other cars' positions are a little rough
AGREE = 15                    # metres


def speeds(t: list[float], length: float) -> list[float]:
    """Speed (m/s) at each step from the times alone, smoothed."""
    w, m = 4, length / N
    v = [(min(N, i + w) - max(0, i - w)) * m / max(1e-3, t[min(N, i + w)] - t[max(0, i - w)]) for i in range(N + 1)]
    return smooth(v, 2)


def shape(t: list[float], c: dict, length: float, steer: list[float] | None = None) -> dict:
    """What can be seen of one pass through a corner from its times and steering."""
    v = speeds(t, length)
    lo, hi = max(c["start"], c["apex"] - 20), min(c["end"], c["apex"] + 20)
    slow = min(range(lo, hi + 1), key=v.__getitem__)
    top = max(range(c["start"], slow + 1), key=v.__getitem__)
    drop = v[top] - v[slow]
    # slowing down for real: a tenth of the way from top speed to slowest
    brake = next((i for i in range(top, slow) if v[i] < v[top] - drop * 0.1), None) if drop > 3 else None
    end = max(range(slow, c["end"] + 1), key=v.__getitem__)
    rise = v[end] - v[slow]
    go = next((i for i in range(slow, end) if v[i] > v[slow] + rise * 0.1), None) if rise > 3 else None
    lock = max(smooth([abs(x) for x in steer[max(0, slow - 20):slow + 11]], 2)) if steer else None
    return {"go": go, "lock": lock, "time": t[c["end"]] - t[c["start"]], "vmin": v[slow] * 3.6, "brake": brake,
            "out": v[min(N, slow + (c["end"] - slow) * 2 // 3)] * 3.6}


class Rivals:
    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.cars = {}                        # car slot -> lap being timed
        self.best = {}                        # car slot -> [(lap time, times, steering at each step)], best first

    def feed(self, snap: dict, field: dict | None) -> None:
        """field: car slot -> {"same_class", "same_car"}, without your own car."""
        pcts, now = snap.get("CarIdxLapDistPct"), snap["SessionTime"]
        if not pcts or not field:
            return
        pits, where = snap.get("CarIdxOnPitRoad") or [], snap.get("CarIdxTrackSurface") or []
        steer = snap.get("CarIdxSteer") or []
        for idx, who in field.items():
            if not who["same_class"] or idx >= len(pcts):
                continue
            p, c = pcts[idx], self.cars.get(idx)
            st = (steer[idx] or 0.0) if idx < len(steer) else 0.0
            if p is None or p < 0 or (idx < len(pits) and pits[idx]) or (idx < len(where) and where[idx] == 0):
                self.cars.pop(idx, None)      # not on track, in the pits, or a wheel off: forget this lap
                continue
            if c is None:
                self.cars[idx] = {"p": p, "at": now, "t": None}
                continue
            if p == c["p"]:
                if now - c["at"] > 1.0:       # stopped sending
                    self.cars.pop(idx)
                continue
            step, gap = p - c["p"], now - c["at"]
            if step < -0.5:                   # over the line
                step += 1.0
                f = (1.0 - c["p"]) / step if step else 0.0
                self._mark(c, 1.0 + 1e-9, c["at"] + gap * f, st)
                if c["t"] is not None and len(c["t"]) == N + 1:
                    self._keep(idx, [x - c["t"][0] for x in c["t"]], c["st"])
                c.update(p=0.0, at=c["at"] + gap * f, t=[c["at"] + gap * f], st=[st])
            elif step < 0 or step > 0.02 or gap <= 0 or gap > 1.0:
                self.cars[idx] = {"p": p, "at": now, "t": None}        # a reset, a tow or a gap in the data
                continue
            if now > c["at"]:
                self._mark(c, p, now, st)
            c["p"], c["at"] = p, now

    @staticmethod
    def _mark(c: dict, p: float, now: float, steer: float) -> None:
        """Fill in the time at every step passed since last seen."""
        t = c["t"]
        if t is None or p <= c["p"]:
            return
        while len(t) <= N and len(t) / N <= p:
            t.append(c["at"] + (now - c["at"]) * (len(t) / N - c["p"]) / (p - c["p"]))
            c["st"].append(steer)

    def _keep(self, idx: int, t: list[float], steer: list[float]) -> None:
        laps = self.best.setdefault(idx, [])
        laps.append((t[N], t, steer if any(steer) else None))
        laps.sort(key=lambda x: x[0])
        del laps[LAPS:]

    def quickest(self, field: dict | None) -> tuple[int, bool] | None:
        """(car slot, is it the same car as yours). The same car if there's one to learn from."""
        for same in (True, False):
            c = [i for i, w in (field or {}).items() if i in self.best and len(self.best[i]) >= 2
                 and w["same_class"] and (w["same_car"] or not same)]
            if c:
                i = min(c, key=lambda i: self.best[i][0][0])
                return i, bool(field[i]["same_car"])
        return None

    def compare(self, field, mine: list[dict], corners: list[dict], length: float) -> dict | None:
        """You (traces of your last few laps) against the quickest car's best laps."""
        q = self.quickest(field)
        if not q or len(mine) < 2 or not length:
            return None
        idx, same = q
        theirs = self.best[idx]
        out = {"gap": round(statistics.median(tr["t"][N] for tr in mine) - statistics.median(x[0] for x in theirs), 2),
               "same_car": same, "laps": len(theirs), "corners": []}
        for c in corners:
            a = [shape(tr["t"], c, length, tr["steer"]) for tr in mine]
            b = [shape(t, c, length, st) for _, t, st in theirs]

            def mid(seen, k):
                v = [x[k] for x in seen if x[k] is not None]
                return statistics.median(v) if len(v) * 2 > len(seen) else None

            def later(k):                     # metres further round than you, if their laps agree
                x, y, v = mid(a, k), mid(b, k), [z[k] for z in b if z[k] is not None]
                if x is None or y is None or (max(v) - min(v)) * length / N > AGREE:
                    return None
                return round((y - x) * length / N)
            la, lb = mid(a, "lock"), mid(b, "lock")
            out["corners"].append({
                "n": c["n"], "gain": round(mid(a, "time") - mid(b, "time"), 3),
                "vmin": round(mid(b, "vmin") - mid(a, "vmin")), "out": round(mid(b, "out") - mid(a, "out")),
                "brake_m": later("brake"), "go_m": later("go"),
                # steering only means the same thing in the same car
                "steer": round(1 - lb / la, 2) if same and la and lb and la > 0.2 else None})
        return out


def describe(r: dict) -> list[str]:
    """What the quicker car does differently in a corner, as short phrases."""
    c, near = [], lambda m: _metres(abs(5 * round(m / 5)))
    if r["brake_m"] is not None and 10 <= abs(r["brake_m"]) <= 100:
        c.append(f"brakes {near(r['brake_m'])} {'later' if r['brake_m'] > 0 else 'earlier'}")
    if r["vmin"] >= 4:
        c.append(f"carries {r['vmin']} km/h more through the middle")
    if r.get("go_m") is not None and -100 <= r["go_m"] <= -10:
        c.append(f"is back on the throttle {near(r['go_m'])} sooner")
    if r.get("steer") is not None and r["steer"] >= 0.12 and r["vmin"] > -2:
        c.append(f"uses {round(r['steer'] * 100)}% less steering")
    if r["out"] >= 4:
        c.append(f"is {r['out']} km/h quicker on the way out")
    return c


def cue(r: dict, me: dict, m_per_bin: float) -> dict | None:
    """A tip from the quickest car, for a corner where your own laps don't show one.
    me: technique.summary of your laps, to turn their difference into your numbers."""
    c = describe(r)
    if r["gain"] < MIN_GAIN or not c:
        return None
    # your front tyres are already full up: braking later or rolling in faster would only make it worse
    full = (me.get("push") or 0) >= 0.15 or (me.get("catch") or 0) >= 0.15 or (me.get("abs_turn_s") or 0) >= 0.15 or me.get("lift") is not None
    step, title = None, "QUICKEST CAR GAINS HERE"
    now = 5 * round((me["turn"] - me["on"]) * m_per_bin / 5) if me.get("on") is not None and me.get("turn") is not None else None
    if r["brake_m"] is not None and 10 <= r["brake_m"] <= 100 and now is not None and not full:
        step = _step(r["brake_m"], 10)
        then, short = now - step, "brake a touch later, like the quickest car"
        title = f"BRAKE AT {then} M, NOT {now}" if then >= 10 else f"BRAKE {step} M LATER"
        say = (f"brake {then} m before you turn in, not {now}" if then >= 10 else f"brake {_metres(step)} later") + ", the quickest car does"
        how = f"Move your braking point {_metres(step)} further on, with the same pressure. If you still make the apex, go a bit more next time."
    elif (r.get("steer") or 0) >= 0.12 and r["vmin"] > -2:
        title = "LESS STEERING"
        say, short = "use less steering, the quickest car turns less and goes quicker", "a bit less steering"
        how = "You're probably asking too much of the front tyres. Turn in once, a little slower with your hands, with a touch of brake on, and let it come round."
    elif r["vmin"] >= 4 and not full:
        title = "LET IT ROLL"
        say, short = f"ease off the brake sooner, the quickest car carries {r['vmin']} km/h more", "let it roll through the middle"
        how = "Keep your braking point, but start letting the pedal up sooner, and smoothly, so the car rolls through the middle."
    elif r.get("go_m") is not None and r["go_m"] <= -10:
        # their throttle is early because their car is turned early. I can't see that, so never say "power sooner"
        title = "TURN IT SOONER"
        say, short = "get it turned by the apex, that's how the quickest car is on the throttle first", "get it turned sooner"
        how = "Trail a light brake in to the apex so the nose keeps turning, and look at the exit early. Only go to the throttle once it points there, " \
              "and it'll come sooner by itself."
    else:
        say, short = f"the quickest car {c[0]} here", "the quickest car gains on you here"
        how = "Give up a little on the way in, get the car turned, and be first on the throttle."
    return {"key": "rival", "title": title, "say": say, "short": short, "sure": False, "step": step, "part": "mid",
            "why": f"The quickest car in your class gains about {many(max(1, round(r['gain'] * 10)), 'tenth')} here. It "
                   + " and ".join(c[:2]) + ".",
            "how": how + " I work out their pedals from their speed, so treat the distances as close, not exact.",
            "also": [], "loss": r["gain"], "brake_step": step, "brake_m": None}
