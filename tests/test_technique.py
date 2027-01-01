"""The cause behind a slow corner: laps with one fault built in, and the coach
has to name that fault and no other."""
import itertools
import re

import pytest

from simnight import talk, technique
from simnight.analysis import N, compare_corners
from simnight.coach import make_cue, tip_lines

LEN = 5000                                                    # metres, so a step is 5 m
CORNER = {"n": "T1", "apex": 500, "start": 300, "end": 700}


def ramp(i, a, b, x, y):
    return x if i <= a else y if i >= b else x + (y - x) * (i - a) / (b - a)


def lap(on=440, peak=0.9, ease=462, off=495, vmin=30.0, pick=505, full=530, lock=1.0, dip=False, shift=0,
        lag=0.0, abs_=(), spin=(), unwind=530,
        push=False, catch=(), turn=470, late=None, hands=20, again=(), shift_at=446, low=3.0, saw=()):
    """One lap with one corner. Speeds are made to fit what the pedals do."""
    tr = {k: [] for k in ("t", "speed", "throttle", "brake", "gear", "steer", "x", "y")}
    ab, rpm, yaw = [], [], []
    for i in range(N + 1):
        br = 0.0 if i < on or i > off else peak if i <= ease else ramp(i, ease, off, peak, 0.05)
        if again and again[0] <= i <= again[1]:
            br *= 0.6
        th = 1.0 if i < on - 1 else 0.0 if i < pick else ramp(i, pick, full, 0.25, 1.0)
        if dip and pick + 10 <= i < pick + 16:
            th = 0.1
        v = 70.0 if i <= on else ramp(i, on, off + shift, 70, vmin) if i <= off + shift else \
            vmin if i <= pick else ramp(i, pick, 700 + lag, vmin, 60)
        st = lock * (ramp(i, turn, turn + hands, 0, 1) if i < turn + hands else 1.0 if i <= pick else ramp(i, pick, unwind, 1, 0))
        if saw and saw[0] <= i <= saw[1]:
            st *= 0.6
        turning = min(st, 1.0) if not push else min(st, 0.75)
        if catch and catch[0] <= i <= catch[1]:               # the rear steps out and gets caught
            st, turning = -0.4, 1.2
        if late and i < late[1]:                              # the car hasn't come round yet
            turning *= late[0]
        elif late and i < late[2]:
            turning = max(turning, late[3] if len(late) > 3 else 1.0)
        yaw.append(-turning * v / 60)                         # signs the other way round must not matter
        for k, x in zip(tr, (0, v, th, br, 4.0 if i < shift_at or i > 560 else low, st, 0, 0)):
            tr[k].append(x)
        ab.append(1.0 if abs_ and abs_[0] <= i <= abs_[1] else 0.0)
        rpm.append(v * 100 * (1.12 if spin and spin[0] <= i <= spin[1] else 1.0))
    tr["t"] = list(itertools.accumulate((LEN / N / v for v in tr["speed"][1:]), initial=0.0))
    return tr, {"abs": ab, "rpm": rpm, "yaw": yaw}


def coach(ref=None, n=3, went_off=None, skip=(), **fault):
    rt, rx = lap(**(ref or {}))
    c, rd = technique.prepare(rt, CORNER, rx, technique.wheelspin(rt, rx["rpm"]))
    rows, did, parts = [], [], []
    for _ in range(n):
        t, x = lap(**fault)
        rows.append(compare_corners(t, rt, [CORNER], LEN)[0])
        did.append(technique.measure(t, c, x, technique.wheelspin(t, x["rpm"])))
        parts.append(technique.phases(t, rt, CORNER, rd))
    return make_cue(rows, did, rd, parts, LEN / N, off=went_off, skip=skip), did[0]


@pytest.mark.parametrize("fault,key,words", [
    ({"on": 436}, "brake_early", "before you turn in, not"),
    ({"peak": 0.65, "on": 438}, "soft_brake", "90%"),
    ({"off": 503, "ease": 467, "vmin": 27, "pick": 508}, "release_late", "sooner"),
    ({"off": 488, "vmin": 28, "pick": 505}, "release_early", "longer as you turn in"),
    ({"vmin": 28, "abs_": (440, 490)}, "abs_turn", "ease off the brake as you turn"),
    ({"dip": True, "lag": 40}, "lift", "once"),
    ({"spin": (506, 540), "lag": 40}, "spin", "gently"),
    ({"pick": 512, "full": 537, "unwind": 537}, "late_throttle", "sooner"),
    ({"full": 550, "lag": 40}, "slow_ramp", "full throttle"),
    ({"vmin": 27.5, "push": True, "lock": 1.3}, "push", "front's sliding"),
    ({"vmin": 27.5, "catch": (484, 490)}, "catch_entry", "rear's stepping out"),
    ({"lag": 40, "catch": (510, 518)}, "catch_power", "throttle"),
    ({"on": 434, "again": (444, 450), "vmin": 29}, "brake_twice", "brake once"),
    ({"vmin": 27.5, "push": True, "lock": 1.3, "hands": 6}, "fast_hands", "tiny bit of steering"),
    ({"lock": 0.8, "lag": 40, "full": 545, "unwind": 545}, "more_steer", "before you touch the throttle"),
    ({"shift_at": 462, "late": (0.7, 505, 530, 1.0), "unwind": 540, "full": 548, "lag": 30, "pick": 515}, "shift_late", "downshifts"),
    ({"low": 2.0, "spin": (506, 540), "lag": 40}, "lower_gear", "third gear, not second"),
    ({"vmin": 28, "saw": (484, 488)}, "turn_twice", "turn in once"),
    ({"vmin": 28}, "line", "I think"),
])
def test_names_the_cause(fault, key, words):
    cue, _ = coach(**fault)
    assert cue and cue["key"] == key, cue and (cue["key"], cue["why"], [c["key"] for c in cue["also"]])
    assert words in cue["say"] and len(cue["how"]) > 60 and "{" not in cue["why"] + cue["how"]


def test_abs_in_a_straight_line():
    cue, did = coach(on=437, peak=0.9, abs_=(440, 465))
    assert did["abs_s"] > 0.35 and did["abs_turn_s"] == 0
    assert "abs" in [cue["key"], *(c["key"] for c in cue["also"])]
    told = next(c for c in [cue, *cue["also"]] if c["key"] == "abs")
    assert "85%" in told["say"]                               # just under where it cuts in


def test_same_lap_gets_no_tip_and_abs_that_costs_nothing_is_left_alone():
    assert coach()[0] is None
    assert coach(abs_=(440, 470))[0] is None


def test_quick_hands_are_left_alone_when_nothing_slides():
    cue, did = coach(hands=6, on=436)
    assert did["hands_s"] < 1 and cue["key"] == "brake_early"
    assert "fast_hands" not in [c["key"] for c in cue["also"]]


def test_braking_as_you_turn_in_is_never_a_silly_distance():
    for shift in range(0, 34, 2):                             # the brake goes on nearer and nearer the turn-in
        cue, _ = coach(ref={"on": 452 + shift, "ease": 488, "turn": 468}, on=446 + shift, ease=488, turn=468)
        assert cue and cue["key"] == "brake_early"
        spots = [int(n) for n in re.findall(r"-?\d+", cue["title"])]
        assert min(spots) >= 10 and ("NOT" in cue["title"]) == (len(spots) == 2), cue["title"]


def test_more_steering_is_never_the_tip_when_a_tyre_is_sliding():
    for extra in ({"push": True, "lock": 0.9}, {"abs_": (440, 492)}, {"catch": (484, 490)}):
        cue, _ = coach(**{"lock": 0.8, "lag": 40, "full": 545, "unwind": 545, "vmin": 28, **extra})
        assert not cue or "more_steer" not in [c["key"] for c in [cue, *cue["also"]]], extra
    cue, _ = coach(lock=0.8, lag=40, full=545, unwind=545, went_off="in")
    assert not cue or cue["key"] != "more_steer"


def test_between_gears_does_not_count_as_a_gear():
    t, x = lap()
    t["gear"][446:448] = [0.0, 0.0]
    m = technique.measure(t, CORNER, x)
    assert m["gear"] == 3 and m["shift"] == 448


def test_wheelspin_needs_engine_speed():
    t, _ = lap()
    assert technique.wheelspin(t, None) is None
    m = technique.measure(t, CORNER, {"abs": None, "rpm": None, "yaw": None}, None)
    assert m["spin"] is None and m["abs_s"] is None and m["push"] is None           # unknown, never "none"


def test_extras_average_the_flicker():
    s = [(i / 4000, 0, 0, 0, 0, 0, 0, 0, 0, i % 2 == 0, 6000.0, 0.1) for i in range(4001)]
    ex = technique.extras(s)
    assert 0.3 < ex["abs"][500] < 0.7 and ex["rpm"][500] == 6000
    assert technique.extras([x[:9] + (None, None, None) for x in s]) == {"abs": None, "rpm": None, "yaw": None}


def test_lines_are_sayable():
    for fault in ({"on": 436}, {"peak": 0.65, "on": 438}, {"abs_": (440, 490), "vmin": 28}, {"low": 2.0, "spin": (506, 540), "lag": 40},
                  {"lock": 0.8, "lag": 40, "full": 545, "unwind": 545},
                  {"shift_at": 462, "late": (0.7, 505, 530, 1.0), "unwind": 540, "full": 548, "lag": 30, "pick": 515}):
        for line in tip_lines(coach(**fault)[0]):
            assert not any(ch.isdigit() or ch in "%{}" for ch in line) and "ABS" not in line
            assert len(line.split()) < 24
    assert talk.spoken("about 10 m, 85%, 1.2 seconds, 1 km/h") == \
        "about ten metres, eighty five percent, one point two seconds, one kilometre an hour"


# ------------------------------------------------------------ talking about it
def info(**fault):
    cue, did = coach(**fault)
    return {"laps": 5, "ref_who": "your best", "topic": None, "tc": 4.0,
            "corners": [{"n": "T1", "cue": cue, "rank": 1, "hist": [0.1], "did": did}]}


def test_follow_up_questions():
    i = info(vmin=28, abs_=(440, 490))
    assert "still in the A B S" in talk.answer("corners", i) and i["topic"] == ("T1", "abs_turn")
    assert "foot comes off" in talk.answer("how", i)
    assert "after you start turning" in talk.answer("why", i)
    assert "still in it while you're turning" in talk.answer("abs", i)
    assert "foot comes off" in talk.answer("how", i)
    assert "start turning" in talk.answer("rotation", i)
    i = info(spin=(506, 540), lag=40)
    tc = talk.answer("tc", i)
    assert "doesn't tell me" in tc and "twelve percent" in tc and "you're on four now" in tc
    assert "two steps" in talk.answer("how", i)
    i["said"] = "what about corner one"
    assert "corner one on my map" in talk.answer("corner", i)
    i["said"] = "and turn 9?"
    assert "only count one corner on" in talk.answer("corner", i)
    i["said"] = "am I in the ABS too much?"
    assert "hardly touching" in talk.answer("abs", i)
    assert talk.answer("else", i).startswith("That's the lot")


def test_understeer_and_oversteer():
    i = info(vmin=27.5, push=True, lock=1.3)
    said = talk.answer("slide", i)
    assert "front slides most in corner one" in said and "percent more steering" in said
    assert "until it bites" in talk.answer("how", i)
    i = info(lag=40, catch=(510, 518))
    assert "rear slides most" in talk.answer("slide", i) and "before you add throttle" in talk.answer("how", i)
    assert "balanced" in talk.answer("slide", info(on=436))


def test_steering_without_rotation_data_is_only_a_guess():
    t, x = lap(vmin=27.5, lock=1.3)
    rt, _ = lap()
    rd, me = (technique.measure(k, CORNER) for k in (rt, t))
    row = compare_corners(t, rt, [CORNER], LEN)[0]
    cue = make_cue([row] * 3, [me] * 3, rd, [technique.phases(t, rt, CORNER, rd)] * 3, LEN / N)
    assert cue["key"] == "lock" and "I think" in cue["say"]


def test_says_so_when_it_cannot_know():
    i = info()
    i["corners"][0]["did"] = {"abs_s": None, "spin": None}
    assert "not getting any A B S" in talk.answer("abs", i)
    assert "can't work it out" in talk.answer("tc", i)
    i["laps"] = 1
    assert "couple more laps" in talk.answer("brake", i)


@pytest.mark.parametrize("said,kind", [
    ("How?", "how"), ("How do I do that?", "how"), ("How do I fix it?", "how"), ("how do I avoid that", "how"),
    ("How do I carry more speed through the corner?", "how"),
    ("Why?", "why"), ("What do you mean?", "why"), ("I don't understand", "why"), ("explain that", "why"),
    ("Am I going into ABS too much?", "abs"), ("am I locking up", "abs"), ("How do I stop going into the A.B.S.?", "abs"),
    ("Is my traction control too much?", "tc"), ("am I getting wheel spin", "tc"),
    ("Is traction control cutting in because I'm not getting enough grip", "tc"),
    ("How do I get more rotation?", "rotation"), ("The car won't turn", "rotation"), ("I've got understeer", "slide"), ("Am I getting oversteer?", "slide"), ("the rear is stepping out", "slide"),
    ("Am I braking too late?", "brake"), ("how's my breaking", "brake"),
    ("Am I applying throttle too quickly?", "throttle"), ("Am I accelerating too early", "throttle"),
    ("What else?", "else"), ("What about corner five?", "corner"), ("tell me about turn 3", "corner"),
    # and the old ones still mean what they did
    ("How do I save fuel", "fuel"), ("How's the fuel", "fuel"), ("how many laps to go", "left"),
    ("Where am I losing time in the corners", "corners"), ("No more talking", "quiet"), ("be quiet", "quiet"),
    ("stop talking", "quiet"), ("Do I stop this lap", "pit"), ("How are the tyres", "tyres"),
])
def test_understands_driving_questions(said, kind):
    assert talk.understand(said) == kind


# ------------------------------------------------ the whole corner, from the start
LATE = {"late": (0.7, 505, 530, 1.0), "unwind": 540, "full": 548, "lag": 30}       # the car comes round late, so the power is late


@pytest.mark.parametrize("fault,root", [
    ({**LATE, "off": 484}, "release_early"),                  # let go of the brake too soon, so it never turned
    ({**LATE, "on": 444, "vmin": 28}, "brake_late"),          # still slowing down when it should be turning
    ({**LATE, "ease": 466, "shift": 4}, "fast_in"),
    ({**LATE, "abs_": (440, 492)}, "abs_turn"),
    (LATE, "power_early"),                                    # on the throttle at the usual place, but not turned yet
    ({"turn": 462, "dip": True, "lag": 40, "unwind": 545, "full": 540}, "turn_early"),
])
def test_a_slow_exit_is_traced_back_to_where_it_started(fault, root):
    cue, _ = coach(**fault)
    assert cue["key"] == root, (cue["key"], cue["why"])
    assert {"slow_ramp", "lift"} & set(cue["covers"])         # the late power is explained, not coached
    told = " ".join(c[k] for c in [cue, *cue["also"]] for k in ("title", "say", "short"))
    assert "SOONER" not in told and "throttle a" not in told


def test_never_says_power_sooner_before_the_car_has_turned():
    """What put a driver off the road: full throttle was late because the car hadn't rotated, and the tip was to get to it sooner."""
    for share, until, off, pick, full, lock in itertools.product((0.6, 0.8), (505, 515), (484, 495), (498, 505, 514), (540, 556), (1.0, 1.25)):
        cue, did = coach(late=(share, until, 535, 1.0), off=off, pick=pick, full=full, unwind=full, lag=35, lock=lock)
        for c in [cue, *cue["also"]] if cue else []:
            assert c["key"] not in ("late_throttle", "slow_ramp"), (did["r_at_pick"], c["why"])


def test_power_sooner_only_when_it_is_turned_and_gripping():
    assert coach(full=550, lag=40)[0]["key"] == "slow_ramp"
    for extra in ({"push": True, "lock": 1.3}, {"spin": (506, 540)}, {"catch": (510, 518)}, {"dip": True}, {"unwind": 550}):
        cue, _ = coach(full=550, lag=40, **extra)
        assert not cue or not {"slow_ramp", "late_throttle"} & {c["key"] for c in [cue, *cue["also"]]}, extra
    t, x = lap(full=550, lag=40)                              # no way to tell how far it's turned: say nothing
    rt, rx = lap()
    x["yaw"] = rx["yaw"] = None
    c, rd = technique.prepare(rt, CORNER, rx)
    me = technique.measure(t, c, x)
    row = compare_corners(t, rt, [CORNER], LEN)[0]
    assert me["r_at_pick"] is None and make_cue([row] * 3, [me] * 3, rd, [technique.phases(t, rt, c, rd)] * 3, LEN / N) is None


def test_going_off_stops_the_go_quicker_tips():
    for fault in ({"on": 436}, {"full": 550, "lag": 40}, {"off": 503, "ease": 467, "vmin": 27, "pick": 508}, {"vmin": 28}):
        assert coach(**fault)[0]["key"] in technique.BRAVER
        cue, _ = coach(went_off="once", **fault)
        assert not cue or cue["key"] not in technique.BRAVER
    cue, _ = coach(went_off="power", full=550, lag=40)
    assert cue["key"] == "power_early" and "went off there on the power" in cue["why"]


def test_rotation_comes_from_the_path_driven():
    import math
    t, x = lap()
    h = px = py = 0.0
    for i in range(N + 1):                                    # the same turning, as a path
        t["x"][i], t["y"][i] = px, py
        px, py = px + 5 * math.cos(h), py + 5 * math.sin(h)
        h += x["yaw"][i] / t["speed"][i] * 5
    a = technique.prepare(t, CORNER, None)[1]
    b = technique.prepare(lap()[0], CORNER, x)[1]
    assert a["r_at_pick"] == pytest.approx(b["r_at_pick"], abs=0.03) and a["r_at_slow"] == pytest.approx(b["r_at_slow"], abs=0.03)


def test_asking_about_the_throttle_gets_the_real_reason():
    i = info(**{**LATE, "off": 484})
    said = talk.answer("throttle", i)
    assert "off the brake" in said and "of the turning instead of" in said and "brake on" in said
    assert "nose" in talk.answer("how", i)
