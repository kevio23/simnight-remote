"""Lap maths: resampling, deltas, sectors, corners and coaching notes.

A recorded lap is stored as a "trace": every channel resampled onto N+1
evenly spaced points around the lap (distance 0.0 -> 1.0), so any two laps
can be compared point by point.
"""
from __future__ import annotations

import math
import statistics

N = 1000  # resample bins per lap
CHANNELS = ("t", "speed", "throttle", "brake", "gear", "steer", "x", "y")


# ---------------------------------------------------------------- helpers
def interp(xs: list[float], ys: list[float], x: float) -> float:
    """Linear interpolation on increasing xs (clamped at the ends)."""
    if not xs:
        return 0.0
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    lo, hi = 0, len(xs) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid
    span = xs[hi] - xs[lo]
    f = 0.0 if span <= 0 else (x - xs[lo]) / span
    return ys[lo] + (ys[hi] - ys[lo]) * f


def trace_time_at(trace: dict, pct: float) -> float:
    """Elapsed lap time at a lap distance fraction (0..1)."""
    t = trace["t"]
    f = max(0.0, min(1.0, pct)) * N
    i = int(f)
    if i >= N:
        return t[N]
    return t[i] + (t[i + 1] - t[i]) * (f - i)


def smooth(vals: list[float], w: int) -> list[float]:
    out, n = [], len(vals)
    for i in range(n):
        a, b = max(0, i - w), min(n, i + w + 1)
        out.append(sum(vals[a:b]) / (b - a))
    return out


def fmt_lap(sec: float | None) -> str:
    if sec is None or sec <= 0 or math.isnan(sec):
        return "--:--.---"
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m}:{s:06.3f}" if m else f"{s:.3f}"


# ------------------------------------------------------------- resampling
def resample(samples: list[tuple], lap_time: float) -> dict | None:
    """Turn raw samples into a trace.

    samples: (pct, t, speed, throttle, brake, gear, steer, x, y) in the
    order they were read. Returns None if the lap has big gaps (tow, reset).
    """
    pts = []
    last_pct = -1.0
    for s in samples:
        if s[0] > last_pct:          # drop anything going backwards
            pts.append(s)
            last_pct = s[0]
    if len(pts) < 50:
        return None
    pcts = [p[0] for p in pts]
    if pcts[0] > 0.03 or pcts[-1] < 0.97:
        return None
    gaps = max(b - a for a, b in zip(pcts, pcts[1:]))
    if gaps > 0.04:                  # teleport / reset / tow
        return None
    cols = list(zip(*pts))
    out: dict[str, list[float]] = {}
    grid = [i / N for i in range(N + 1)]
    for ci, name in enumerate(CHANNELS, start=1):
        ys = list(cols[ci])
        out[name] = [interp(pcts, ys, g) for g in grid]
    # pin time to exactly 0 at the line and the official lap time at the end
    t0 = out["t"][0]
    measured = max(1e-6, out["t"][N] - t0)
    scale = lap_time / measured if lap_time > 0 else 1.0
    out["t"] = [(v - t0) * scale for v in out["t"]]
    out["t"][0] = 0.0
    out["t"][N] = lap_time if lap_time > 0 else out["t"][N]
    # make time strictly increasing (protects later interpolation)
    for i in range(1, N + 1):
        if out["t"][i] <= out["t"][i - 1]:
            out["t"][i] = out["t"][i - 1] + 1e-4
    out = {k: [round(v, 4) for v in vals] for k, vals in out.items()}
    return out


def close_track_map(trace: dict) -> list[list[float]]:
    """Normalised x/y track outline from a lap, with drift spread out so the
    loop closes. Returns [[x, y], ...] scaled into a 0..1000 box."""
    xs, ys = trace["x"], trace["y"]
    ex, ey = xs[-1] - xs[0], ys[-1] - ys[0]
    pts = []
    for i in range(N + 1):
        f = i / N
        pts.append((xs[i] - ex * f, ys[i] - ey * f))
    minx = min(p[0] for p in pts); maxx = max(p[0] for p in pts)
    miny = min(p[1] for p in pts); maxy = max(p[1] for p in pts)
    span = max(maxx - minx, maxy - miny, 1e-6)
    # y flipped so north is up on screen
    return [[round((p[0] - minx) / span * 1000, 1),
             round((maxy - p[1]) / span * 1000, 1)] for p in pts[::2]]


# ---------------------------------------------------------------- sectors
def pick_sector_splits(iracing_starts: list[float] | None) -> list[float]:
    """Three sectors. Uses iRacing's sector lines nearest to 1/3 and 2/3,
    or equal thirds if the track doesn't publish any."""
    starts = sorted(s for s in (iracing_starts or []) if 0.02 < s < 0.98)
    if len(starts) < 2:
        return [0.0, 1 / 3, 2 / 3]
    a = min(starts, key=lambda s: abs(s - 1 / 3))
    rest = [s for s in starts if s > a + 0.05]
    if not rest:
        return [0.0, 1 / 3, 2 / 3]
    b = min(rest, key=lambda s: abs(s - 2 / 3))
    return [0.0, round(a, 4), round(b, 4)]


def sector_times(trace: dict, splits: list[float]) -> list[float]:
    bounds = list(splits) + [1.0]
    return [round(trace_time_at(trace, bounds[i + 1]) - trace_time_at(trace, bounds[i]), 3)
            for i in range(len(splits))]


# ---------------------------------------------------------------- corners
def find_corners(trace: dict) -> list[dict]:
    """Find corners as clear dips in the speed trace of a (fast) lap."""
    sp = smooth(trace["speed"], 6)
    n = len(sp)
    apexes = []
    for i in range(n):
        a, b = max(0, i - 20), min(n, i + 21)
        if sp[i] > min(sp[a:b]):
            continue
        before = max(sp[max(0, i - 80):i + 1])
        after = max(sp[i:min(n, i + 80)])
        if before >= sp[i] * 1.07 and after >= sp[i] * 1.04:
            if apexes and i - apexes[-1] < 25:
                if sp[i] < sp[apexes[-1]]:
                    apexes[-1] = i
                continue
            apexes.append(i)
    corners = []
    for k, ap in enumerate(apexes):
        start = 0 if k == 0 else (apexes[k - 1] + ap) // 2
        end = N if k == len(apexes) - 1 else (ap + apexes[k + 1]) // 2
        corners.append({"n": f"T{k + 1}", "apex": ap, "start": start, "end": end})
    return corners


def _brake_start(trace: dict, apex: int, start: int) -> int | None:
    """Where the braking zone for this corner begins (None if the corner is
    taken without braking)."""
    br = trace["brake"]
    i = apex
    limit = max(start, apex - 60)      # braking must end near the apex
    while i > limit and br[i] < 0.1:
        i -= 1
    if br[i] < 0.1:
        return None
    while i > start and br[i - 1] >= 0.1:
        i -= 1
    return i


def compare_corners(me: dict, ref: dict, corners: list[dict],
                    track_len_m: float) -> list[dict]:
    m_per_bin = track_len_m / N if track_len_m else 0
    out = []
    for c in corners:
        s, e, ap = c["start"], c["end"], c["apex"]
        dt = (me["t"][e] - me["t"][s]) - (ref["t"][e] - ref["t"][s])
        w = 15
        a, b = max(0, ap - w), min(N, ap + w)
        vmin_me = min(me["speed"][a:b + 1]) * 3.6
        vmin_ref = min(ref["speed"][a:b + 1]) * 3.6
        ex = min(N, ap + (e - ap) * 2 // 3)
        vex_me, vex_ref = me["speed"][ex] * 3.6, ref["speed"][ex] * 3.6
        bm, br = _brake_start(me, ap, s), _brake_start(ref, ap, s)
        brake_m = None
        if bm is not None and br is not None and m_per_bin:
            brake_m = (br - bm) * m_per_bin   # +ve = I brake earlier
            if abs(brake_m) > 150:            # different braking zones, not comparable
                brake_m = None
        out.append({
            "n": c["n"], "dt": round(dt, 3),
            "apex_kmh": round(vmin_me - vmin_ref, 1),
            "exit_kmh": round(vex_me - vex_ref, 1),
            "brake_m": None if brake_m is None else round(brake_m),
            "why": corner_note(dt, brake_m, vmin_me - vmin_ref, vex_me - vex_ref),
        })
    return out


def corner_note(dt: float, brake_m: float | None, apex: float, exit_: float) -> str:
    if abs(dt) < 0.015:
        return "Matched"
    if dt > 0:   # losing time
        cands = []
        if brake_m is not None and brake_m >= 5:
            cands.append((brake_m / 5, f"Brakes {brake_m:.0f} m early"))
        if brake_m is not None and brake_m <= -8 and apex < -2:
            cands.append((-brake_m / 6, f"Brakes {-brake_m:.0f} m late, overshoots"))
        if apex <= -2:
            cands.append((-apex / 2, f"Apex speed {apex:.0f} km/h"))
        if exit_ <= -2:
            cands.append((-exit_ / 2, f"Exit speed {exit_:.0f} km/h"))
        if not cands:
            return "Lift / line costs time"
        return max(cands)[1].replace("-", "−")
    cands = []
    if brake_m is not None and brake_m <= -5:
        cands.append((-brake_m / 5, f"Brakes {-brake_m:.0f} m later"))
    if apex >= 2:
        cands.append((apex / 2, f"Apex speed +{apex:.0f} km/h"))
    if exit_ >= 2:
        cands.append((exit_ / 2, f"Exit speed +{exit_:.0f} km/h"))
    return max(cands)[1] if cands else "Cleaner line"


def mini_segments(me: dict, ref: dict, count: int = 60) -> list[float]:
    """Time gained/lost (+ = slower) in equal slices of the lap."""
    out = []
    step = N / count
    for k in range(count):
        s, e = int(k * step), int((k + 1) * step)
        out.append(round((me["t"][e] - me["t"][s]) - (ref["t"][e] - ref["t"][s]), 4))
    return out


def optimal_lap(best: dict, laps_t: list[list[float]], corners: list[dict]) -> dict | None:
    """Optimal lap: your fastest time through every corner (corner zones
    cover the whole lap end to end), added up across all your clean laps
    with a trace. Also how much your best lap loses in each corner to that."""
    zones = [(c["n"], c["start"], c["end"]) for c in corners]
    if not zones:                       # no clear corners: ten equal slices
        zones = [(f"Part {k + 1}", k * N // 10, (k + 1) * N // 10) for k in range(10)]
    ts = [t for t in laps_t if t and len(t) == N + 1]
    if not ts or len(best.get("t") or []) != N + 1:
        return None
    zs = []
    for n, s, e in zones:
        mine = best["t"][e] - best["t"][s]
        times = [t[e] - t[s] for t in ts]
        k = min(range(len(times)), key=times.__getitem__)
        top = min(times[k], mine)
        zs.append({"n": n, "best": round(top, 3), "loss": round(mine - top, 3),
                   "from": k if times[k] < mine else None})
    return {"time": round(sum(z["best"] for z in zs), 3), "laps": len(ts), "zones": zs}


def fastest_by_segment(ts: list[list[float]], count: int = 50) -> list[int]:
    """For each of `count` equal slices of the lap, the index of the trace
    (in ts) that went through it quickest."""
    out = []
    step = N / count
    for k in range(count):
        s, e = int(k * step), int((k + 1) * step)
        out.append(min(range(len(ts)), key=lambda i: ts[i][e] - ts[i][s]))
    return out


def speed_window(me: dict, ref: dict, corner: dict, pad: int = 10) -> dict:
    s = max(0, corner["start"] - pad)
    e = min(N, corner["end"] + pad)
    return {
        "me": [round(v * 3.6, 1) for v in me["speed"][s:e + 1]],
        "ref": [round(v * 3.6, 1) for v in ref["speed"][s:e + 1]],
        "me_brake": [round(v, 2) for v in me["brake"][s:e + 1]],
        "ref_brake": [round(v, 2) for v in ref["brake"][s:e + 1]],
        "apex": corner["apex"] - s,
    }


# ------------------------------------------------------------ consistency
def consistency(times: list[float], cutoff_pct: float = 107) -> dict:
    if not times:
        return {"avg": None, "spread": None, "count": 0}
    best = min(times)
    keep = [t for t in times if t <= best * cutoff_pct / 100]
    avg = sum(keep) / len(keep)
    spread = statistics.pstdev(keep) if len(keep) > 1 else 0.0
    return {"avg": round(avg, 3), "spread": round(spread, 3), "count": len(keep)}
