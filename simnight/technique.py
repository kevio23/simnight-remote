"""Why a corner costs you time, and what to do with your hands and feet about it.

Each lap is broken down corner by corner into what the driver did: where the
brake went on, how hard, where it came off, time spent in the ABS, coasting,
steering, how much of the corner's turning was done by then, where the throttle
went on and whether it stayed on. That's set against the reference lap.

The corner is read from the start, because most time lost on the way out was lost
on the way in. Each difference that an earlier one explains is put down to that
earlier one (LEADS_TO), and the tip is for the root. Getting on the power sooner
is only ever suggested when the car is turned as far, with the steering as open,
as it was on the reference lap at that same spot. A car that hasn't finished
turning goes straight on when it gets power.

What iRacing gives apps, and what it doesn't:
  - pedals, steering, speed, gear, engine speed and "ABS is working": measured
  - how far the car has turned: worked out from the path it drove
  - whether traction control is cutting in: NOT given. Driven wheels turning
    faster than the road shows up as engine speed against road speed, so
    wheelspin can be worked out. Called "likely" wherever it's used
  - understeer and oversteer: worked out from steering against how fast the car
    is really rotating. More steering without more turning is the front sliding.
    Steering the opposite way to the turn is the rear sliding
  - where you are across the road: not given. Any tip about the line says "I think"
"""
from __future__ import annotations

import math
import statistics

from .analysis import N, _brake_start, smooth
from .talk import many

OFF = 0.05            # a pedal below this is released
SPIN = 0.05           # driven wheels this much faster than the road = spinning up
GEARS = dict(enumerate("first second third fourth fifth sixth seventh eighth".split(), 1))
MIN_PHASE = 0.03      # seconds lost in one part of a corner worth explaining
BEHIND = 0.05         # share of the corner's turning still to do, more than the reference

# What an earlier mistake causes later in the same corner. Worked out from how
# coaches and race engineers trace a slow exit back to its start.
POWER = {"lift", "late_throttle", "slow_ramp", "unwind"}
LEADS_TO = {
    "soft_brake": {"brake_early", "fast_in", "release_late", "abs_turn"},
    "brake_late": {"fast_in", "release_late", "abs", "abs_turn", "push", "lock", "turned_late", "power_early"} | POWER,
    "fast_in": {"release_late", "abs_turn", "push", "lock", "turned_late", "power_early"} | POWER,
    "shift_late": {"release_late", "push", "more_steer", "lock", "turned_late", "power_early"} | POWER,
    "brake_twice": {"brake_early", "fast_in", "release_late", "release_early", "abs_turn"},
    "abs": {"release_late"},
    "abs_turn": {"abs", "release_late", "push", "lock", "turned_late", "power_early"} | POWER,
    "turn_early": {"push", "lock", "turned_late", "power_early", "catch_power", "spin"} | POWER,
    "release_late": {"push", "lock", "turned_late"} | POWER,
    "release_early": {"coast", "push", "lock", "turned_late", "power_early", "catch_power", "spin"} | POWER,
    "catch_entry": {"coast", "turned_late", "power_early"} | POWER,
    "fast_hands": {"push", "catch_entry", "lock", "turned_late", "power_early"} | POWER,
    "push": {"lock", "turned_late", "power_early"} | POWER,
    "lock": {"turned_late"} | POWER,
    "turn_twice": {"more_steer", "push", "lock", "turned_late", "power_early"} | POWER,
    "more_steer": {"turned_late", "power_early"} | POWER,
    "power_early": {"push", "lock", "turned_late", "catch_power", "spin"} | POWER,
    "turned_late": {"lock", "catch_power", "spin"} | POWER,
    "catch_power": {"spin"} | POWER,
    "spin": POWER,
    "lift": {"late_throttle", "slow_ramp", "unwind"},
    "brake_early": {"coast"},
}
for _k in ("brake_late", "fast_in", "abs_turn", "turn_early", "release_late", "release_early", "catch_entry", "fast_hands", "push"):
    LEADS_TO[_k].add("more_steer")        # not turning it enough is only the root when nothing before it was wrong
LEADS_TO["lower_gear"] = {"spin", "catch_power"} | POWER
ORDER = list(LEADS_TO)[:-1]               # round the corner, start to finish
# Tips that ask for more speed. Dropped where you've just gone off, or where trying one made you slower.
BRAVER = {"brake_early", "release_late", "late_throttle", "slow_ramp", "line", "rival"}


def _med(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


# ------------------------------------------------------------- measuring
def extras(samples: list[tuple]) -> dict | None:
    """ABS and wheelspin around the lap, in the same N+1 steps as a trace.

    samples: as analysis.resample takes, with (abs, rpm, yaw rate) after
    the trace channels. ABS flickers many times a second, so each step holds its average."""
    if not samples or len(samples[0]) < 12:
        return None
    ab, rp, yw, n = [0.0] * (N + 1), [0.0] * (N + 1), [0.0] * (N + 1), [0] * (N + 1)
    has_abs = any(s[9] is not None for s in samples)
    for s in samples:
        i = min(N, max(0, int(s[0] * N + 0.5)))
        ab[i] += 1.0 if s[9] else 0.0
        rp[i] += s[10] or 0.0
        yw[i] += s[11] or 0.0
        n[i] += 1
    last = (0.0, 0.0, 0.0)
    for i in range(N + 1):                       # a step nothing landed in copies the one before
        last = (ab[i] / n[i], rp[i] / n[i], yw[i] / n[i]) if n[i] else last
        ab[i], rp[i], yw[i] = last
    return {"abs": ab if has_abs else None, "rpm": rp if max(rp) > 0 else None,
            "yaw": yw if any(s[11] is not None for s in samples) else None}


def wheelspin(tr: dict, rpm: list[float] | None) -> list[float] | None:
    """How much faster the driven wheels turn than the road, per step (0.08 = 8%).
    In one gear, engine speed divided by road speed is fixed unless the tyres
    slip. What's normal is learned from the calmest quarter of the lap per gear."""
    if not rpm:
        return None
    gear, sp = tr["gear"], tr["speed"]

    def steady(i):                               # clutch in and the gear settled
        return all(gear[k] == gear[i] for k in range(max(0, i - 2), min(N, i + 2) + 1)) and gear[i] >= 1 and sp[i] > 12
    by = {}
    for i in range(N + 1):
        if steady(i) and tr["brake"][i] < OFF:
            by.setdefault(gear[i], []).append(rpm[i] / sp[i])
    normal = {g: sorted(v)[len(v) // 4] for g, v in by.items() if len(v) >= 12}
    return [max(0.0, rpm[i] / sp[i] / normal[gear[i]] - 1) if steady(i) and normal.get(gear[i]) else 0.0
            for i in range(N + 1)]


def sliding(tr: dict, yaw: list[float], a: int, b: int) -> dict:
    """Front and rear slides between two steps of the lap.

    How tightly the car is really turning is its rotation divided by its speed.
      push   steering added that got no extra turning, as a share (0.2 = 20%)
      catch  seconds spent steering against the way the car is rotating"""
    st = smooth(tr["steer"], 2)
    way = 1 if sum(x * y for x, y in zip(st, yaw)) >= 0 else -1      # which way round the signs are
    bend = smooth([way * y / max(5.0, v) for y, v in zip(yaw, tr["speed"])], 2)
    push = catch = 0.0
    most = max((abs(st[i]) for i in range(a, b + 1)), default=0.0)
    for i in range(a, b + 1):
        if abs(yaw[i]) > 0.15 and tr["speed"][i] > 10 and st[i] * bend[i] < 0 and abs(st[i]) > 0.1:
            catch += tr["t"][min(N, i + 1)] - tr["t"][i]
        if abs(st[i]) < max(0.1, most * 0.5):
            continue
        for j in range(i + 3, min(b, i + 12) + 1):
            if st[i] * st[j] > 0 and abs(bend[j]) <= abs(bend[i]) * 1.02:
                push = max(push, abs(st[j]) / abs(st[i]) - 1)
    return {"push": push, "catch": catch}


def turned(tr: dict, ex: dict | None, a: int, b: int) -> list[float] | None:
    """How far the car has turned since step a, in radians, at each step to b.
    From the path it drove, or its rotation where there's no path."""
    x, y = tr["x"], tr["y"]
    if abs(x[b] - x[a]) + abs(y[b] - y[a]) > 5:
        way = [math.atan2(y[min(N, i + 1)] - y[max(0, i - 1)], x[min(N, i + 1)] - x[max(0, i - 1)]) for i in range(a, b + 1)]
        step = [(q - p + math.pi) % (2 * math.pi) - math.pi for p, q in zip(way, way[1:])]
    elif ex and ex.get("yaw"):
        step = [ex["yaw"][i] * (tr["t"][i + 1] - tr["t"][i]) for i in range(a, b)]
    else:
        return None
    out = [0.0]
    for d in step:
        out.append(out[-1] + d)
    return out


def arc(tr: dict, c: dict, ex: dict | None = None) -> tuple[int, int] | None:
    """The steps the road is turning through for this corner, a little either side."""
    s, e = c["start"], c["end"]
    far = turned(tr, ex, s, e)
    if not far:
        return None
    d = smooth([q - p for p, q in zip(far, far[1:])], 2)
    lo, hi = max(0, c["apex"] - s - 12), min(len(d), c["apex"] - s + 13)
    if hi - lo < 5:
        return None
    way = 1 if sum(d[lo:hi]) >= 0 else -1
    d = [way * v for v in d]
    top = max(range(lo, hi), key=d.__getitem__)

    def edge(i, step):
        gap, k, last = 0, i, i
        while 0 <= k < len(d) and gap <= 3:          # a short straight bit in the middle is still one corner
            if d[k] > d[top] * 0.12:
                last, gap = k, 0
            else:
                gap += 1
            k += step
        return last
    a, b = max(0, edge(top, -1) - 4), min(e - s, edge(top, 1) + 5)
    return (s + a, s + b) if way * (far[b] - far[a]) > 0.2 else None     # under 11 degrees: a kink


def prepare(ref: dict, c: dict, ex: dict | None = None, spin: list[float] | None = None) -> tuple[dict, dict]:
    """The corner with the reference lap's own marks on it, and what the reference did.
    Your laps are then measured at the same spots on the road."""
    c = {**c, "arc": arc(ref, c, ex)}
    far = turned(ref, ex, *c["arc"]) if c["arc"] else None
    c["far"] = abs(far[-1]) if far else None                     # the road turns the same amount on every lap
    rd = measure(ref, c, ex, spin)
    c["at"] = {k: rd[k] for k in ("turn", "slow", "pick", "full")}
    c["need"] = rd["r_pick"]
    return c, measure(ref, c, ex, spin)


def measure(tr: dict, c: dict, ex: dict | None = None, spin: list[float] | None = None) -> dict:
    """What the driver did in one corner. Positions are steps around the lap.

    r_...  share of the corner's turning done (0.6 = 60%) at your throttle, and at
           the spots where the reference was slowest, on the throttle and flat out
    s_...  steering on at those same spots
    ready  the step where you'd turned as far as the reference had at its throttle"""
    t, sp, th, br = tr["t"], tr["speed"], tr["throttle"], tr["brake"]
    st = [abs(x) for x in tr["steer"]]
    s, e, ap = c["start"], c["end"], c["apex"]
    lo, hi = max(s, ap - 15), min(e, ap + 15)
    slow = min(range(lo, hi + 1), key=sp.__getitem__)
    out = {"slow": slow, "vmin": sp[slow] * 3.6, "on": None, "peak": None, "ease": None, "off": None,
           "abs_s": None, "abs_turn_s": None, "abs_at": None, "spin": None, "spin_s": None, "lift": None,
           "push": None, "catch": None, "catch_on": None, "again": None, "rel_s": None, "dip": None, "hands_s": None, "ready": None, "shift": None, "gear": None, "sawing": None, "v_turn": None,
           **{k: None for k in ("r_pick", "r_at_slow", "r_at_pick", "r_at_full", "s_at_pick", "s_at_full")}}
    on = _brake_start(tr, ap, s)
    if on is not None:
        top = max(range(on, max(on, slow) + 1), key=br.__getitem__)
        off = top
        while off < min(e, slow + 20) and br[off + 1] >= OFF:
            off += 1
        ease = top
        while ease < off and br[ease] > br[top] * 0.6:
            ease += 1
        # eased off and then pushed again, in one braking zone: how big the dip was
        dip, high, low = 0.0, br[on], br[on]
        for i in range(on, off + 1):
            if br[i] > high and low >= high - 0.05:
                high = low = br[i]
            low = min(low, br[i])
            dip = max(dip, min(high, br[i]) - low)
        out.update(on=on, peak=br[top], ease=ease, off=off, rel_s=t[off] - t[ease], dip=dip)
        # the first gear down, and the lowest one used. 0 is between gears
        gears = [(i, tr["gear"][i]) for i in range(on, e + 1) if (tr["gear"][i] or 0) >= 1]
        if gears:
            out["shift"] = next((i for i, g in gears if g < gears[0][1]), None)
            out["gear"] = min(g for i, g in gears if i <= max(slow, out["off"]) + 10)
    lock = max(st[max(s, slow - 15):min(e, slow + 10) + 1])
    out["lock"] = lock
    # where you start turning: braking points are given as metres before it
    out["turn"] = next((i for i in range(on if on is not None else lo, slow) if st[i] >= max(0.05, lock * 0.35)), max(s, slow - 8))
    if lock > 0.1:                               # how long the hands take to wind the steering on
        full_on = next((i for i in range(out["turn"], e + 1) if st[i] >= lock * 0.85), None)
        begin = out["turn"]
        while begin > s and st[begin - 1] < st[begin] and st[begin] > lock * 0.1:
            begin -= 1
        # turned, backed off, and turned again before the steering was fully on: how big the dip was
        peak_at = max(range(out["turn"], min(e, slow + 10) + 1), key=st.__getitem__)
        high, saw = 0.0, 0.0
        for i in range(out["turn"], peak_at + 1):
            high = max(high, st[i])
            saw = max(saw, high - st[i])
        out["sawing"] = saw / lock
        out["hands_s"] = None if full_on is None else t[full_on] - t[begin]
    first = out["off"] if on is not None else max(s, slow - 10)
    pick = next((i for i in range(first, e) if th[i] >= 0.2 and br[i] < OFF and min(th[i:min(e, i + 3) + 1]) >= 0.1), None)
    out["pick"] = pick
    out["full"] = None if pick is None else next((i for i in range(pick, e + 1) if th[i] >= 0.95), None)
    out["coast"] = sum(t[i + 1] - t[i] for i in range(first, pick if pick is not None else min(e, slow + 10))
                       if th[i] < OFF and br[i] < OFF)
    if pick is not None:
        out["steer_pick"] = sum(st[pick:pick + 6]) / len(st[pick:pick + 6])
        # on the power, off it again, back on: only counts if it's the same gear
        # (not a shift) and the throttle comes back (not braking for the next corner)
        high, end = th[pick], min(e, pick + int((e - pick) * 0.7))
        for i in range(pick, end):
            if th[i] > high:
                high = th[i]
            if high >= 0.4 and high - th[i] >= 0.2 and len(set(tr["gear"][max(s, i - 2):i + 3])) == 1:
                back = next((k for k in range(i, e) if th[k] >= high - 0.05), None)
                if back is not None and max(br[i:back + 1]) < OFF:
                    out["lift"] = high - min(th[i:back + 1])
                    break
    if on is not None:                           # off the brake, then back on it before the throttle
        out["again"] = max(br[out["off"] + 1:(pick if pick is not None else min(e, slow + 10)) + 1], default=0.0) >= 0.1
    at, road = c.get("at") or out, c.get("arc")
    out["v_turn"] = sp[at["turn"]] * 3.6
    for k in ("pick", "full"):
        if at[k] is not None:
            out["s_at_" + k] = st[at[k]]
    far = turned(tr, ex, *road) if road else None
    if far:
        whole = math.copysign(c["far"], far[-1])

        def share(i):
            return max(0.0, min(1.0, far[max(0, min(road[1] - road[0], i - road[0]))] / whole))
        out["r_pick"] = None if pick is None else share(pick)
        for k in ("slow", "pick", "full"):
            out["r_at_" + k] = None if at[k] is None else share(at[k])
        if c.get("need") is not None:
            out["ready"] = next((i for i in range(road[0], road[1] + 1) if share(i) >= c["need"] - 0.01), road[1])
    if ex and ex.get("yaw"):
        out.update(sliding(tr, ex["yaw"], max(s, out["turn"]), min(e, slow + 25)))
        if out["catch"] >= 0.1:                  # was the throttle on when the rear went?
            way = [i for i in range(max(s, out["turn"]), min(e, slow + 25) + 1) if i >= (pick if pick is not None else e)]
            late = sliding(tr, ex["yaw"], way[0], way[-1])["catch"] if way else 0.0
            out["catch_on"] = late >= out["catch"] / 2
    if ex and ex.get("abs") and on is not None:
        a = ex["abs"]
        zone = range(on, out["off"] + 1)
        out["abs_s"] = sum(a[i] * (t[min(N, i + 1)] - t[i]) for i in zone)
        out["abs_turn_s"] = sum(a[i] * (t[min(N, i + 1)] - t[i]) for i in zone if st[i] >= lock * 0.5 and st[i] > 0.1)
        level = sorted(br[i] for i in zone if a[i] >= 0.5)
        out["abs_at"] = level[len(level) // 5] if level else None
    if spin and pick is not None:
        zone = [i for i in range(pick, e) if t[i] - t[pick] <= 3.0 and th[i] > 0.3]
        out["spin"] = sorted(spin[i] for i in zone)[int(len(zone) * 0.85)] if zone else 0.0
        out["spin_s"] = sum(t[i + 1] - t[i] for i in zone if spin[i] >= SPIN)
    return out


def phases(me: dict, ref: dict, c: dict, rm: dict) -> dict:
    """Seconds lost (+) on the way in, in the middle and on the way out."""
    s, e, ap = c["start"], c["end"], c["apex"]
    a = max(s, min(rm["ease"] if rm["ease"] is not None else ap - 8, ap))
    b = min(e, max(rm["pick"] if rm["pick"] is not None else ap + 5, a + 1))

    def lost(x, y):
        return (me["t"][y] - me["t"][x]) - (ref["t"][y] - ref["t"][x])
    return {"in": lost(s, a), "mid": lost(a, b), "out": lost(b, e)}


def summary(ms: list[dict]) -> dict:
    """The usual (middle) value of each thing over the last few laps."""
    return {k: _med([m.get(k) for m in ms]) for k in (ms[0] if ms else {})}


# ------------------------------------------------------------ explaining
def _step(m: float, most: int = 15) -> int:
    """A change worth trying, in round metres. Never a big jump at once."""
    return max(5, min(most, 5 * round(m / 5)))


def _metres(m: float) -> str:
    return f"about {round(m)} m"


def _secs(s: float) -> str:
    tenths = max(1, round(s * 10))
    return many(tenths, "tenth") + " of a second" if tenths < 10 else f"{tenths / 10:.1f} seconds"


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


def _round5(x: float) -> float:
    return round(x * 20) / 20


def off_cue(how: str) -> dict:
    """For a corner you keep going off at, when there aren't enough good laps to compare."""
    if how == "power":
        c = {"key": "power_early", "title": "TURN FIRST, THEN POWER", "say": "wait until it points at the exit, then squeeze the throttle on",
             "short": "turn first, then throttle", "part": "out", "why": "You've gone off there on the power. Power before the car's turned makes it run wide.",
             "how": "Hold off the throttle a moment longer, with a little brake on until the apex so it keeps turning. When the nose points at "
                    "the exit and your hands start to open, squeeze it on once. If you have to hold the steering or lift, it was still too soon."}
    else:
        c = {"key": "fast_in", "title": "SLOWER IN", "say": "brake a touch earlier and get it turned before you push on", "short": "a bit slower in",
             "part": "in", "why": "You've gone off there more than once on the way in.",
             "how": "Brake about 10 m sooner and get most of it done in a straight line. Ease off as you turn in, and make the apex three laps in a row "
                    "before you try for more."}
    return {**c, "sure": False, "step": None, "covers": [], "score": 0.3, "also": [], "loss": 0.3, "brake_step": None, "brake_m": None}


def explain(me: dict, ref: dict, ph: dict, m_per_bin: float, loss: float, often=None,
            varies: float = 0.0, off: str | None = None, skip=(), linked: bool = False) -> list[dict]:
    """Causes found in one corner, the root of most of the time first. `me` is
    summary() of the recent laps, `ref` is what prepare() gave for the lap you're
    compared with. Each cause has:
      key, title   short name, and what the 4th screen shows
      say, short   the tip, and a quicker version for when there's little time
      why          the measured difference, and what it leads to (shown, and said when you ask why)
      how          what to do in detail, said when you ask how
      covers       later differences this one explains, so they don't get a tip
      sure         False when it's worked out rather than measured
    `often(test)` says whether most of the laps show it, not just the average.
    varies: metres your braking point moves about. off: you've gone off here lately:
    "once", or if it isn't a one-off, on the "power" or on the way "in". skip: tips that have already made you slower.
    linked: another corner follows straight away, so this exit isn't for speed."""
    often = often or (lambda test: True)
    found = {}

    def add(part, weight, key, title, say, short, why, how, sure=True, step=None, score=None):
        if key in skip or (off and key in BRAVER):
            return
        cost = ph[part]
        if part == "mid" and slower >= 1.5:      # too slow in the middle is paid for on the way out too
            cost = max(cost, cost + ph["out"])
        found[key] = {"key": key, "title": title, "say": say, "short": short, "why": why, "how": how, "sure": sure,
                      "step": step, "part": part, "cost": max(0.0, cost), "covers": [],
                      "score": max(0.0, cost) * weight if score is None else score}

    def later(k):                                # + = you do it further round than the reference
        return None if me.get(k) is None or ref.get(k) is None else (me[k] - ref[k]) * m_per_bin

    def both(k):
        return me.get(k) is not None and ref.get(k) is not None
    slower = ref["vmin"] - me["vmin"]            # + = you're slower at the slowest point
    on, ease, rel, pick, full, turn_in = (later(k) for k in ("on", "ease", "off", "pick", "full", "turn"))
    target = None if me.get("abs_at") is None else _round5(me["abs_at"] - 0.05)
    squeeze = f"about {_pct(target)}" if target and 0.4 <= target <= 0.95 else "just under where it cuts in"
    push, catch = me.get("push"), me.get("catch")
    tight, quick = ref["vmin"] < 110, ref["vmin"] >= 160                 # kinds of corner, in km/h

    def spots(d):
        """(where you brake now, where to try), in metres before the turn-in. None
        where you brake about as you turn in: then it's just so much sooner or later."""
        now = 5 * round((ref["turn"] - me["on"]) * m_per_bin / 5)
        return (now, now - d) if min(now, now - d) >= 10 else None

    def brake_words(d, size, which, usual):
        """title, tip and what you do now, for moving the braking point."""
        at = spots(d)
        if at:
            return (f"BRAKE AT {at[1]} M, NOT {at[0]}", f"brake {at[1]} m before you turn in, not {at[0]}",
                    f"You usually brake {at[0]} m before you turn in, {_metres(usual)} {which} than {{ref}}")
        side = "later" if d > 0 else "sooner"
        return (f"BRAKE {size} M {side.upper()}", f"brake {_metres(size)} {side}",
                f"You usually brake {_metres(usual)} {which} than {{ref}}")

    # ---- has the car turned as far as the reference had, at the same spot on the road?
    def short_of(k):
        """None: can't tell. True: it still had more turning to do, or more steering on."""
        if not both("r_at_" + k) or not both("s_at_" + k):
            return None
        return ref["r_at_" + k] - me["r_at_" + k] >= (BEHIND if k == "pick" else 0.04) \
            or me["s_at_" + k] > ref["s_at_" + k] + 0.15 * max(0.1, ref["lock"])
    behind, behind_full = short_of("pick"), short_of("full")
    under = bool(behind) and both("r_at_pick") and ref["r_at_pick"] - me["r_at_pick"] >= BEHIND \
        and often(lambda m: m["r_at_pick"] is not None and ref["r_at_pick"] - m["r_at_pick"] >= BEHIND * 0.6)
    sliding_ = (push or 0) >= 0.15 and push > (ref.get("push") or 0) + 0.05 and often(lambda m: (m["push"] or 0) >= 0.1)
    lifts = me.get("lift") is not None and often(lambda m: m["lift"] is not None) and ref.get("lift") is None
    trouble = bool(under or sliding_ or lifts or off in ("power", "in"))
    trouble_in = off == "in"                     # it ran wide on the way in: more steering isn't the answer

    # ---- on the way in
    ab, turn = me.get("abs_s"), me.get("abs_turn_s")
    abs_turning = turn is not None and turn >= 0.15 and often(lambda m: (m["abs_turn_s"] or 0) >= 0.1)
    if on is not None and -150 < on <= -5 and often(lambda m: m["on"] is not None and m["on"] < ref["on"]) \
            and not (sliding_ or abs_turning or (catch or 0) >= 0.15):   # the tyres are already full up
        d = _step(-on, 10)
        title, say, now = brake_words(d, d, "earlier", -on)
        add("in", 1.0, "brake_early", title, say, "brake a touch later", now + ".",
            f"Pick something at the side of the road {_metres(d)} past where you brake now, and hit the same pressure there. "
            "As soon as you're on the brake, look at where you want to be off it. "
            "My distances are to where you turn in, so they won't match the boards exactly. If you miss the apex, go back half way, and only move it again once it feels easy.", step=d)
    if on is not None and 8 <= on < 150 and (slower >= 2 or trouble) and often(lambda m: m["on"] is not None and m["on"] > ref["on"]):
        d = _step(on, 10)
        title, say, now = brake_words(-d, d, "later", on)
        add("in", 1.1, "brake_late", title, say, "brake a touch earlier", now
            + (f", and then you're {round(slower)} km/h slower in the middle." if slower >= 2 else "."),
            f"Brake {_metres(d)} sooner, so you can be easing off the brake as you turn in "
            "instead of still slowing the car down at the apex.", step=-d, score=loss * 1.1)
    if both("peak") and ref["peak"] - me["peak"] >= 0.08 and often(lambda m: (m["peak"] or 0) < ref["peak"] - 0.05) \
            and not (ab or 0) > 0.3:
        want = _pct(_round5(ref["peak"]))
        add("in", 1.15, "soft_brake", "HIT THE BRAKE HARDER",
            f"hit the brake harder at first, up to about {want}, then ease it off", "harder first hit on the brake",
            f"You only get to {_pct(me['peak'])} brake, and {{ref}} got to {_pct(ref['peak'])}.",
            f"Get to about {want} straight away, while the car's straight and quick, because that's when it can take it. "
            "Then bleed it off as the speed comes down.")
    if (me.get("dip") or 0) >= 0.2 and (ref.get("dip") or 0) < 0.1 and often(lambda m: (m["dip"] or 0) >= 0.15):
        add("in", 1.1, "brake_twice", "BRAKE ONCE", "brake once, hard at first, then only ever ease off", "one push of the brake",
            f"You push the brake, ease off about {_pct(me['dip'])}, then push it again. {{ref}} does it in one go.",
            "Easing off and going again usually means you started too soon, or you weren't sure of the speed. Hit it once, then let it "
            "fade in one long release. If you do have to brake again while it's turning, take some steering off first. Look at the spot where you want to be off the brake, not where you start. Once that's tidy, "
            "you can start a few metres later.")
    shift = later("shift")
    if shift is not None and 10 <= shift - max(0, on or 0) <= 150 and me.get("gear") == ref.get("gear") and (under or sliding_) \
            and not (catch or 0) >= 0.1 and often(lambda m: m["shift"] is not None and (m["shift"] - ref["shift"]) * m_per_bin >= 5):
        d = _step(shift - max(0, on or 0))
        add("in", 0.95, "shift_late", f"DOWNSHIFT {d} M SOONER", f"start your downshifts {_metres(d)} sooner, and let the engine help it turn",
            "downshift a touch sooner", f"Your first downshift is {_metres(shift)} later than {{ref}}, and the car turns less after it.",
            "Go down a gear as soon as you're on the brake and the revs allow it. Engine braking slows the rear wheels, and that helps "
            "the car turn without more steering. Space the shifts out, and finish them before you ease off the brake. If the rear "
            "feels loose, you've gone down too soon, so wait a touch.", sure=False)
    hot = me["v_turn"] - ref["v_turn"] if both("v_turn") else 0
    if hot >= 4 and trouble and not (on is not None and on >= 8) and often(lambda m: m["v_turn"] is not None and m["v_turn"] - ref["v_turn"] >= 2.5):
        add("in", 1.1, "fast_in", "SLOWER IN", f"be about {round(hot)} km/h slower when you turn in, and let it turn", "a bit slower in",
            f"You turn in {round(hot)} km/h faster than {{ref}}, and the front tyres can't turn the car at that speed.",
            "Brake at the same place, but get more of the slowing done while the car's straight. Then ease off as you turn. "
            "A little slower in gets the car pointed at the exit sooner, and that's worth more.", score=loss * 1.05)
    if ab is not None and me["off"] is not None and ab >= 0.35 and often(lambda m: (m["abs_s"] or 0) >= 0.25):
        add("in", 0.9, "abs", "LESS ABS", f"squeeze the brake to {squeeze}, you're sitting in the ABS",
            "a bit less brake, you're in the ABS",
            f"You're in the ABS for about {_secs(ab)} there.",
            f"Hit the brake, but hold it at {squeeze} instead of pushing through. As the car slows it has less grip from "
            "the air, so keep easing off. A flicker of ABS at the start is fine, a long buzz isn't.")
    if abs_turning:
        add("mid", 1.2, "abs_turn", "OUT OF ABS BEFORE YOU TURN", "ease off the brake as you turn, you're still in the ABS",
            "ease the brake as you turn", f"You're still in the ABS for about {_secs(turn)} after you start turning.",
            "The front tyres can brake or turn, but not do all of both. As your hands go on, your foot comes off, at the same "
            "rate. That stops the ABS, and it's what makes the car rotate.")
    if turn_in is not None and -60 <= turn_in <= -8 and ref["lock"] > 0.1 and often(lambda m: (m["turn"] - ref["turn"]) * m_per_bin <= -5) \
            and (lifts or off == "power" or (behind_full and not under)):
        d = _step(-turn_in, 10)
        add("mid", 1.1, "turn_early", f"TURN IN {d} M LATER", f"turn in {_metres(d)} later, so it points at the exit", "turn in a touch later",
            f"You turn in {_metres(-turn_in)} sooner than {{ref}}, so you reach the inside too soon and run out of road on the way out.",
            "Keep your braking point. Stay straight a moment longer while the brake comes off, look at the apex, then turn once. "
            "You'll clip the apex later, and you can open the steering instead of holding it on.")

    # ---- in the middle
    hang = max((x for x in (ease, rel) if x is not None), default=None)
    if hang is not None and hang >= 8 and slower >= 1.5 and not (on is not None and on >= 8):
        d = _step(hang)
        add("mid", 1.1, "release_late", f"OFF THE BRAKE {d} M SOONER",
            f"start easing off the brake {_metres(d)} sooner and let it roll", "off the brake a touch sooner",
            f"You hold the brake {_metres(hang)} longer than {{ref}}, so you're {max(1, round(slower))} "
            "km/h slower in the middle.",
            f"Keep your braking point the same. Just start letting the pedal come up {_metres(d)} sooner, "
            "smoothly, all the way to the apex. Don't let go of it in one go.")
    snap = both("rel_s") and ref["rel_s"] >= 0.3 and me["rel_s"] <= ref["rel_s"] * 0.5 and under \
        and often(lambda m: m["rel_s"] is not None and m["rel_s"] <= ref["rel_s"] * 0.6)
    if (rel is not None and rel <= -8 and often(lambda m: m["off"] is not None and m["off"] < ref["off"])) or snap \
            or (me.get("again") and not ref.get("again") and often(lambda m: bool(m["again"]))):
        d = _step(-rel) if rel is not None and rel <= -8 else None
        add("mid", 1.05, "release_early", "TRAIL THE BRAKE IN LONGER",
            f"keep a little brake on for {_metres(d)} longer as you turn in" if d else "let the brake off slowly as you turn in, not all at once",
            "trail the brake in longer" if d else "slower off the brake",
            f"You're fully off the brake {_metres(-rel)} sooner than {{ref}}." if d else
            "You let the brake go too soon, and then have to brake again." if me.get("again") and not ref.get("again") else
            f"You let go of the brake in about {_secs(me['rel_s'])}, and {{ref}} took about {_secs(ref['rel_s'])}.",
            ("Just a light brush is enough in a corner this quick. Let it off gently as you turn, so the nose stays down. " if quick else
             "Hold about 10% brake as you start to turn, and let it fade away by the apex. That keeps weight on the "
             "front tyres, so the nose bites and the car rotates without more steering. ") +
            "If it still won't turn by the apex, you've slowed too much, so then move the whole braking zone a car length later.")
    if me["coast"] - ref["coast"] >= 0.15 and often(lambda m: m["coast"] - ref["coast"] >= 0.1):
        add("mid", 1.0, "coast", "DON'T COAST", "don't coast, let the brake off slower so it lasts to the apex", "no coasting",
            f"You're on neither pedal for about {_secs(me['coast'])}, and {{ref}} had "
            + (f"about {_secs(ref['coast'])}." if ref["coast"] >= 0.05 else "almost none."),
            "Let the brake last a bit longer, right to the apex. A brush is enough, about 5%. Fill the gap with brake, not with early throttle, because "
            "the brake is what keeps the nose turning. Coasting means you slowed down too early.")
    if both("hands_s") and ref["hands_s"] >= 0.3 and me["hands_s"] <= ref["hands_s"] * 0.6 and ref["hands_s"] - me["hands_s"] >= 0.15 \
            and (sliding_ or under or (me["lock"] >= ref["lock"] * 1.15 and slower > -1) or ((catch or 0) >= 0.15 and not me.get("catch_on"))) \
            and often(lambda m: m["hands_s"] is not None and m["hands_s"] <= ref["hands_s"] * 0.75):
        add("mid", 1.2, "fast_hands", "SLOWER HANDS IN", "start with a tiny bit of steering, then wind the rest on smoothly", "slower hands as you turn in",
            f"You wind the steering on in about {_secs(me['hands_s'])}, and {{ref}} takes about {_secs(ref['hands_s'])}. "
            "The tyres don't get time to load up, so they slide.",
            "Make the first bit of steering tiny, a few car lengths before the real turn. That leans the car onto the outside tyres. "
            "Then wind the rest on as the brake comes off, at the same rate. Slow hands going in. Save quick hands for catching a slide.")
    if (me.get("sawing") or 0) >= 0.15 and (ref.get("sawing") or 0) < 0.08 and not (catch or 0) >= 0.1 \
            and often(lambda m: (m["sawing"] or 0) >= 0.1):
        add("mid", 1.15, "turn_twice", "TURN IN ONCE", "turn in once, with one long smooth turn of the wheel", "one turn of the wheel",
            f"You turn in, take about {_pct(me['sawing'])} of the steering back off, then turn again. {{ref}} does it in one go.",
            "Every time you back off, the front lets go of the corner and has to load up again. Pick the apex before you turn, and wind the "
            "steering on in one long, slow movement as the brake comes off. Like pouring from one cup into the other.")
    if sliding_:
        add("mid", 1.15, "push", "FRONT'S SLIDING", "less steering, the front's sliding, so wait for it to bite",
            "less steering, the front's sliding",
            f"You add {min(99, round(push * 100))}% more steering and the car doesn't turn any tighter. That's understeer.",
            "Once the front slides, more steering only scrubs speed. Take a little lock off until it bites. To stop it "
            "happening, turn in slower with your hands, and keep a touch of brake on so there's weight on the front tyres.")
    if catch is not None and catch >= 0.15 and often(lambda m: (m["catch"] or 0) >= 0.1):
        if me.get("catch_on"):
            add("out", 1.25, "catch_power", "REAR'S SLIDING ON POWER", "be gentler on the throttle, the rear's stepping out",
                "gentler throttle, the rear's sliding",
                f"You're steering the other way to catch the rear for about {_secs(catch)} as you get on the power. That's oversteer.",
                "Wait until the steering is opening before you add throttle, and build it over a longer stretch. If it still goes, "
                "one click more traction control is fair enough.")
        else:
            add("mid", 1.2, "catch_entry", "REAR'S SLIDING ON ENTRY", "come off the brake more smoothly, the rear's stepping out",
                "smoother off the brake", f"You're steering the other way to catch the rear for about {_secs(catch)} on the way in. "
                "That's oversteer.",
                "There's too much brake on while you turn, so the rear goes light. Do more of the braking in a straight line, and "
                "let the pedal up smoothly as you turn in. Moving the brake bias forward a little helps too.")
    if ref["lock"] > 0.1 and not (push or 0) >= 0.15 and me["lock"] >= ref["lock"] * 1.15 and slower > -1 and often(lambda m: m["lock"] >= ref["lock"] * 1.08):
        add("mid", 0.95, "lock", "LESS STEERING", "use less steering, I think the front's sliding", "less steering",
            f"You're using {min(99, round((me['lock'] / ref['lock'] - 1) * 100))}% more steering than {{ref}}, "
            "and not going any faster.",
            "If you add steering and it doesn't turn any more, the front tyres are past their best. Take a little lock off, "
            "keep a touch of brake on as you turn in, and wait for the nose to come round.", sure=False)

    if under and ref["lock"] > 0.1 and me["lock"] <= ref["lock"] * 0.9 and often(lambda m: m["lock"] <= ref["lock"] * 0.94) \
            and not ((push or 0) >= 0.1 or abs_turning or (catch or 0) >= 0.1 or trouble_in):
        add("mid", 1.1, "more_steer", "TURN IT MORE, THEN POWER", "add a bit more steering in the middle, just before you touch the throttle",
            "a bit more steering in the middle",
            f"You use {min(99, round((1 - me['lock'] / ref['lock']) * 100))}% less steering than {{ref}}, and the front isn't sliding, so it's got more turn in it.",
            "Finish the turning first. Wind on a little more, smoothly, as the last of the brake comes off, and wait for the nose to point "
            "at the exit. Then open the steering and squeeze the throttle. The extra steering goes before the throttle, never with it. "
            "If the wheel goes light, the front's had enough.", sure=False)

    # ---- is it turned before the throttle goes on?
    def share(x):
        return _pct(_round5(x))
    early = both("r_pick") and ref["r_pick"] - me["r_pick"] >= 0.08 and often(lambda m: m["r_pick"] is not None and m["r_pick"] <= ref["r_pick"] - BEHIND)
    wait = None if me.get("ready") is None or me.get("pick") is None else (me["ready"] - me["pick"]) * m_per_bin
    rear = bool(me.get("catch_on")) or (me.get("spin") or 0) >= SPIN
    if off == "power" or (early and (lifts or sliding_ or rear or behind_full or (full or 0) >= 10)):
        d = _step(wait) if wait is not None and wait >= 5 else None
        add("out", 1.3, "power_early", "TURN FIRST, THEN POWER", "wait until it points at the exit, then squeeze the throttle on",
            "turn first, then throttle",
            (f"You go to the throttle with {share(me['r_pick'])} of the turning done, and {{ref}} had done {share(ref['r_pick'])}. " if early else "")
            + ("You went off there on the power. " if off == "power" else "") + "Power before it's turned makes the car run wide.",
            (f"Hold off the throttle for {_metres(d)} more. " if d else "Hold off the throttle a moment longer. ") +
            "Keep a little brake on until the apex so it keeps turning. When the nose points at the exit and your hands start to "
            "open, squeeze it on once. If you have to hold the steering or lift, it was still too soon.",
            step=d, score=max(loss, 0.1) * 1.3 if off == "power" else None)
    if under:
        add("mid", 0.9, "turned_late", "TURN IT SOONER", "get it turned by the apex, before you think about throttle", "get it turned first",
            f"When {{ref}} goes to the throttle, it's done {share(ref['r_at_pick'])} of the turning. At that same spot you've done {share(me['r_at_pick'])}.",
            ("Breathe off the throttle a touch before you turn, so the nose bites, then turn once and smoothly. " if me.get("on") is None or quick else
             "Carry a light brake in towards the apex and let it fade as your hands go on. ") +
            "Look at the exit early. The throttle comes sooner by itself once the car's pointing there, so don't go looking for it.", sure=False)

    # ---- on the way out
    if lifts:
        add("out", 1.3, "lift", "ONE SQUEEZE OF THROTTLE", "wait a moment, then squeeze the throttle once and keep it in",
            "one squeeze of throttle", "You get on the throttle, then have to come back off it.",
            "You're asking for power while there's still too much steering on. Wait until you can start opening the steering, "
            "then squeeze it on in one go. Later and once beats early and twice.")
    sp, sp_s = me.get("spin"), me.get("spin_s")
    if sp is not None and sp >= SPIN and sp_s >= 0.25 and often(lambda m: (m["spin_s"] or 0) >= 0.2):
        add("out", 1.15, "spin", "SQUEEZE THE THROTTLE", "squeeze the throttle on more gently, the tyres are spinning up",
            "gentler on the throttle",
            f"Your driven wheels turn up to {min(99, round(sp * 100))}% faster than the road for about {_secs(sp_s)}. "
            "Traction control is likely cutting in there, but iRacing doesn't tell me that directly.",
            "Take the throttle in two steps. Get to about half, open the steering, then feed in the rest. If you go straight "
            "to full, traction control cuts the power and you accelerate slower.", sure=False)
    low, high = me.get("gear"), ref.get("gear")
    if low and high and low == high - 1 and ((sp or 0) >= SPIN or me.get("catch_on") or (full or 0) >= 10) \
            and often(lambda m: m["gear"] is not None and m["gear"] < high):
        g, now = GEARS.get(int(high)), GEARS.get(int(low))
        if g and now:
            add("out", 1.2, "lower_gear", f"TAKE IT IN {g.upper()} GEAR", f"take this one in {g} gear, not {now}", f"stay in {g} gear",
                f"You go down to {now}, and {{ref}} stays in {g}.",
                f"{g.capitalize()} gear sends less of a shove to the driven tyres, so they grip and you can get to full throttle sooner. "
                "It'll feel a bit lazy at first. Look at the speed at the end of the straight, not how it sounds.")
    # Sooner on the power: still worked out when the car isn't turned, because it's a sign
    # of whatever came before. But then it's only ever part of that story, never a tip.
    late = pick is not None and pick - max(0, rel or 0) >= 8 and often(lambda m: m["pick"] is not None and m["pick"] > ref["pick"])
    slides = sliding_ or rear or (catch or 0) >= 0.1 or lifts
    if late:
        d = _step(pick - max(0, rel or 0))
        add("out", 1.0, "late_throttle", f"ON THE POWER {d} M SOONER", f"it's turned by then, so start the throttle {_metres(d)} sooner",
            "throttle a touch sooner", f"You pick up the throttle {_metres(pick)} later than {{ref}}, and the car's already turned just as far there.",
            "The car's ready for it. Start with a light throttle and build it as the steering comes off. "
            "If you have to add steering or lift, go back to where you had it.")
    elif full is not None and 10 <= full <= 100 and often(lambda m: m["full"] is not None and m["full"] > ref["full"]):
        d = _step(full, 10)                       # small steps: this is the one that puts you off the road
        add("out", 0.95, "slow_ramp", f"FULL POWER {d} M SOONER", f"the steering's open, so get to full throttle {_metres(d)} sooner",
            "full throttle sooner", f"You reach full throttle {_metres(full)} later than {{ref}}, with the car turned just as far and the steering just as open.",
            ("You've got grip to spare there, because the wheels aren't spinning. " if sp is not None else "") +
            "Feed the throttle in quicker as the steering opens. If the car starts to run wide, that's too soon, so go back to what you had.")
    for k, still_turning in (("late_throttle", behind), ("slow_ramp", bool(behind) or behind_full is not False)):
        if k in found and (still_turning is not False or slides or linked):
            found[k]["sign"] = True
    if both("steer_pick") and ref["steer_pick"] > 0.05 and me["steer_pick"] > 0.2 \
            and me["steer_pick"] / ref["steer_pick"] >= max(1.25, 1.1 * me["lock"] / max(0.01, ref["lock"])):
        add("out", 0.9, "unwind", "OPEN THE STEERING", "open the steering as you add throttle", "open the steering",
            "You've still got more steering on than {ref} when you go to the throttle.",
            "Think of a string from the steering wheel to the throttle. You can only push the pedal as far as the wheel lets it. Every bit of steering you take off gives the tyres room to take more throttle.")

    # ---- walk round the corner: whatever an earlier mistake explains belongs to that mistake
    linkable = bool(behind or behind_full or sliding_)                   # did the trouble really carry through to the exit?
    for k in ORDER:
        if k not in found:
            continue
        for x in list(found):
            if x in LEADS_TO[k] and x != k and found[x] is not None and (x not in POWER or linkable or k in ("power_early", "lift", "spin", "catch_power")):
                a, b = found[k], found.pop(x)
                a["covers"] += [x, *b["covers"]]
                # time in one part of the corner counts once, however many signs there are of it
                a["lost"] = {**b.get("lost", {b["part"]: b["cost"]}), **a.get("lost", {a["part"]: a["cost"]})}
                a["score"] = max(a["score"], b["score"], sum(a["lost"].values()) * 1.05)
    out = [c for c in found.values() if not c.pop("sign", False)]
    worth = [c for c in out if c["score"] >= MIN_PHASE or c["score"] >= loss * 0.6]
    for c in worth:
        if c["key"] == "power_early":
            pass                                 # it already says so
        elif "turned_late" in c["covers"] and both("r_at_pick"):
            c["why"] += f" So where {{ref}} gets on the throttle, your car has done {share(me['r_at_pick'])} of the turning instead of {share(ref['r_at_pick'])}, and the power has to wait."
        elif POWER & set(c["covers"]) and c["part"] != "out":
            c["why"] += " That's also what holds up your throttle on the way out."
        c.pop("lost", None), c.pop("cost")
    # Braking later comes last: it's the smallest gain and the easiest way to spoil the rest.
    best = max((c["score"] for c in worth if c["key"] != "brake_early"), default=0)
    for c in worth:
        if c["key"] == "brake_early" and best >= c["score"] * 0.4:
            c["score"] = best * 0.99

    # ---- nothing the same every lap, or nothing in the pedals and steering
    if not worth and varies >= 15 and "vary" not in skip:
        worth.append({"key": "vary", "title": "SAME BRAKING POINT", "say": "pick one braking point and hit it every lap", "sure": True,
                      "short": "same braking point every lap", "step": None, "part": "in", "score": loss, "covers": [],
                      "why": f"Your braking point moves about by {_metres(5 * round(varies / 5))} from lap to lap, so the rest of the corner is never the same twice.",
                      "how": "Choose one thing at the side of the road and brake there every time, even if it feels early. Once three laps in a row "
                             "feel the same, we can work on going faster."})
    if not worth and slower >= 3 and not off and "line" not in skip and not under:
        worth.append({"key": "line", "title": "TRY A WIDER LINE", "say": "I think you need a wider entry", "sure": False, "covers": [],
                      "short": "try a wider entry", "step": None, "part": "mid", "score": loss,
                      "why": f"You're {round(slower)} km/h slower in the middle, but your pedals match {{ref}}, "
                             "so it's probably your line.",
                      "how": "Start from the very edge of the road, turn in once, and clip the apex. A wider arc carries more speed "
                             "with the same grip. I can't see your line exactly, so judge this one by feel."})
    return sorted(worth, key=lambda c: -c["score"])
