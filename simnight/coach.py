"""The live coach: a tip before the corners where you lose time, plus fuel and
tyre calls for longer races. Off every time the app starts.

It only reads telemetry. Crew Chief stays the spotter (cars beside you, flags,
race calls); the coach goes quiet whenever iRacing says a car is alongside.

What iRacing gives apps live, and what it doesn't:
  - fuel level: live, so laps left and litres to add are calculated
  - tyre wear: only refreshed at a pit stop. Until then the tyres are judged by
    how much pace you've lost since they were fresh, and labelled an estimate
"""
from __future__ import annotations

import math
import statistics
import time
from collections import deque

from . import analysis, notebook, rivals, talk, technique
try:
    from . import brain                       # open conversation. The friends' app is built without it
except ImportError:
    brain = None
from .analysis import N
from .config import DATA_DIR
from .telemetry import OFF_TRACK

# Extra telemetry the coach reads (all in iRacing's official live feed)
COACH_VARS = [
    "FuelLevel", "CarLeftRight", "SessionState", "SessionTimeRemain", "SessionLapsTotal",
    "PlayerCarPosition", "TrackTempCrew",
    "BrakeABSactive", "RPM", "YawRate", "dcTractionControl",
    "CarIdxLapDistPct", "CarIdxOnPitRoad", "CarIdxTrackSurface", "CarIdxSteer",
    "LFTiresUsed", "RFTiresUsed", "LRTiresUsed", "RRTiresUsed",
] + [f"{c}wear{p}" for c in ("LF", "RF", "LR", "RR") for p in "LMR"]

RACING = 4                    # irsdk SessionState.racing
UNLIMITED_LAPS = 32000        # iRacing uses 32767 for "no lap limit"
UNLIMITED_TIME = 600000       # and 604800 s for "no time limit"
MIN_LOSS = 0.05               # seconds in a corner worth a tip
SLOW = 0.03                   # and each lap that counts towards it
DID = ("abs_s", "abs_turn_s", "abs_at", "spin", "spin_s", "push", "catch", "r_at_pick", "r_pick", "vmin", "v_turn")
HABIT_LAPS = 3                # never correct anything seen on fewer laps than this

DEFAULTS = {"voice": "top3", "against": "fastest", "engineer": "race", "volume": 90, "radio": True,
            "ai": False, "ai_model": "sonnet"}
CHOICES = {"voice": ("off", "top3", "all"), "against": ("fastest", "next", "p1"),
           "engineer": ("race", "always", "off"), "radio": (True, False),
           "ai": (False, True), "ai_model": brain.MODELS if brain else ()}


# how a question shows on the 4th screen
ASKED = {"fuel": "Fuel?", "add": "How much fuel to add?", "pit": "When do I stop?", "tyres": "Tyres?",
         "position": "Position?", "left": "How long to go?", "lap": "My pace?", "corners": "Where am I losing time?",
         "incidents": "Incidents?", "quiet": "No more talking", "talk": "Talk to me again", "repeat": "Say again?",
         "check": "Radio check", "how": "How do I do that?", "why": "Why?", "abs": "ABS?", "tc": "Traction control?",
         "rotation": "More rotation?", "slide": "Understeer or oversteer?", "brake": "My braking?", "throttle": "My throttle?", "else": "What else?",
         "corner": "That corner?", "rival": "How are they faster?", "thanks": "Thanks", "open": "Open question", "": "Nothing heard",
         "means": "What does that mean?", "told": "A word with the engineer"}
HOLD_S = 12                   # after an answer, seconds before the next tip, so you can talk back


def _med(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


def usually(hits: list[bool]) -> bool:
    return bool(hits) and sum(hits) * 3 >= len(hits) * 2


def habit(rows: list[dict]) -> float | None:
    """Seconds usually lost in one corner, if it's a habit and not a one-off:
    slower than the reference in at least two of every three laps. Each item is a row
    from analysis.compare_corners."""
    if len(rows) < HABIT_LAPS or not usually([r["dt"] > SLOW for r in rows]):
        return None
    loss = _med([r["dt"] for r in rows])
    return loss if loss >= MIN_LOSS else None


def make_cue(rows: list[dict], did: list[dict], ref_did: dict, parts: list[dict], m_per_bin: float,
             who: str = "your best", off: str | None = None, skip=(), linked: bool = False, keep: str | None = None) -> dict | None:
    """The tip for one corner: the main cause of the time lost there, and what
    to do about it. `did` and `ref_did` come from technique.measure, `parts`
    from technique.phases, for the same laps as `rows`."""
    loss = habit(rows)
    if loss is None:
        return None
    usual = {k: _med([p[k] for p in parts]) for k in ("in", "mid", "out")}
    on = [m["on"] for m in did if m["on"] is not None]
    causes = technique.explain(technique.summary(did), ref_did, usual, m_per_bin, loss,
                               lambda test: usually([bool(test(m)) for m in did]),
                               varies=(max(on) - min(on)) * m_per_bin if len(on) >= 4 else 0.0,
                               off=off, skip=skip, linked=linked)
    if not causes:
        return None
    if off is None:                           # one change at a time: stay with the last tip while it still holds
        causes.sort(key=lambda c: c["key"] != keep)
    for c in causes:
        c["why"] = talk.cap(c["why"].replace("{ref}", who))
    brake = _med([r["brake_m"] for r in rows])
    return {**causes[0], "also": causes[1:3], "loss": round(loss, 3), "brake_step": causes[0]["step"],
            "brake_m": None if brake is None else round(brake)}


def tip_lines(cue: dict, detail: str = "normal", early: bool = False) -> list[str]:
    """What's said before the corner, best first: in full, then a quicker version.
    early: said one corner ahead, because there's no time in between."""
    lead = "Corner after next" if early else "Next corner"
    say, short = (talk.spoken(f"{lead}, {cue[k]}.") for k in ("say", "short"))
    if detail == "brief":
        return [short]
    return [say, short] if detail != "full" or not cue.get("how") else [f"{say} {talk.spoken(cue['how'])}", say, short]


class Engineer:
    """Fuel and tyres. Runs quietly all the time (it's a few sums a lap), so the
    numbers are ready when the coach is switched on part way through a race."""

    SPARE_LAPS = 1.0

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.fuel_laps = deque(maxlen=5)      # (lap number, litres, seconds)
        self.session_num = None
        self.last = None
        self.start = None                     # (SessionTime, FuelLevel) at the line
        self.lap_ok = False
        self.flag_lap = None                  # expected last lap of a timed race
        self.wear = None                      # measured at the last stop
        self.wear_seen = None
        self.sets_seen = None
        self.pit_laps = None
        self._fresh_tyres()

    def _fresh_tyres(self) -> None:
        self.tyre_laps = 0
        self.pace = []                        # (tyre lap, fuel-corrected seconds, apex km/h)
        self.temp0 = None

    # ------------------------------------------------------------ feed
    def feed(self, s: dict | None, race: bool) -> None:
        if not s or s.get("IsReplayPlaying"):
            self.last = None
            self.lap_ok = False
            return
        if s.get("SessionNum") != self.session_num:
            self.session_num = s.get("SessionNum")
            self.last, self.lap_ok, self.pit_laps = None, False, None
            self.flag_lap = None
            self._fresh_tyres()
        if not s.get("IsOnTrack"):
            self.last, self.lap_ok = None, False
            if not race:                      # back to the garage: a new set next time
                self._fresh_tyres()
            return
        pit = bool(s.get("OnPitRoad"))
        if pit and not (self.last and self.last.get("OnPitRoad")):
            self.pit_laps = self.tyre_laps
        self._tyre_readings(s)
        last, self.last = self.last, s
        if pit:
            self.lap_ok = False
        if last is None:
            return
        a, b = last["LapDistPct"], s["LapDistPct"]
        if a > 0.85 and b < 0.15:
            t, fuel = s["SessionTime"], s.get("FuelLevel")
            if self.lap_ok and self.start and fuel is not None:
                used, secs = self.start[1] - fuel, t - self.start[0]
                best = min((x[2] for x in self.fuel_laps), default=secs)
                if used > 0.05 and secs < best * 1.15:     # skip caution and spin laps
                    self.fuel_laps.append((last.get("Lap"), used, secs))
            if self.start is not None:
                self.tyre_laps += 1
            self.start = (t, fuel) if fuel is not None else None
            self.lap_ok = not pit
        elif abs(b - a) > 0.05:
            self.lap_ok, self.start = False, None          # tow or reset

    def _tyre_readings(self, s: dict) -> None:
        wear = {}
        for c in ("LF", "RF", "LR", "RR"):
            v = [s.get(f"{c}wear{p}") for p in "LMR"]
            if any(x is None for x in v):
                wear = None
                break
            wear[c] = min(v)
        if wear and wear != self.wear_seen:
            first, self.wear_seen = self.wear_seen is None, wear
            laps = self.pit_laps if self.pit_laps is not None else self.tyre_laps
            # a refresh back to full tread is the new set going on, not a reading
            if not first and laps and min(wear.values()) < 0.999:
                self.wear = {"laps": laps, "left": {k: round(v * 100) for k, v in wear.items()},
                             "per_lap": round(max(1 - v for v in wear.values()) / laps * 100, 2)}
        sets = [s.get(f"{c}TiresUsed") for c in ("LF", "RF", "LR", "RR")]
        if all(isinstance(x, (int, float)) for x in sets):
            if self.sets_seen is not None and sum(sets) > sum(self.sets_seen):
                self._fresh_tyres()
            self.sets_seen = sets

    def on_lap(self, lap: dict, apex: float | None, kg_per_l: float | None) -> None:
        """A full lap was recorded: add it to the tyre pace history."""
        if lap["off_tracks"] or not self.last or self.last.get("FuelLevel") is None:
            return
        t = lap["lap_time"]
        # A heavier car is slower: lap time changes by roughly 0.3% for each 1%
        # of weight. Typical car 1300 kg. A rule of thumb, hence "estimate".
        fuel_s = t * 0.3 * self.last["FuelLevel"] * (kg_per_l or 0.75) / 1300
        if self.temp0 is None:
            self.temp0 = self.last.get("TrackTempCrew")
        self.pace.append((max(1, self.tyre_laps), t - fuel_s, apex))

    # ------------------------------------------------------------ sums
    def fuel(self) -> dict | None:
        s = self.last
        if not s or s.get("FuelLevel") is None:
            return None
        out = {"litres": round(s["FuelLevel"], 1), "avg": None, "laps_left": None,
               "recent": [{"lap": n, "l": round(u, 2)} for n, u, _ in self.fuel_laps]}
        if len(self.fuel_laps) >= 2:
            avg = sum(x[1] for x in self.fuel_laps) / len(self.fuel_laps)
            out["avg"], out["laps_left"] = round(avg, 2), round(s["FuelLevel"] / avg, 1)
        return out

    def lap_seconds(self) -> float | None:
        return sum(x[2] for x in self.fuel_laps) / len(self.fuel_laps) if self.fuel_laps else None

    def laps_to_go(self) -> float | None:
        """Laps from here to the flag, including the rest of this one."""
        s, avg = self.last, self.lap_seconds()
        if not s:
            return None
        pct, c = s["LapDistPct"], []
        done = max(0, s.get("LapCompleted") or 0)
        total, left = s.get("SessionLapsTotal"), s.get("SessionTimeRemain")
        if total is not None and 0 < total < UNLIMITED_LAPS:
            c.append(max(0.0, total - done - pct))
        if left is not None and 0 <= left < UNLIMITED_TIME and avg:
            # You finish the lap you're on when time runs out. Hold the count while it
            # sits near the edge of a lap, so the plan doesn't flick between two answers.
            x = done + pct + left / avg
            if self.flag_lap is None or not self.flag_lap - 1.15 < x <= self.flag_lap + 0.05:
                self.flag_lap = math.ceil(x)
            c.append(max(0.0, max(self.flag_lap, done + math.ceil(pct)) - done - pct))
        return min(c) if c else None

    def plan(self, tank: float | None) -> dict | None:
        """When to stop and how much to add. Only in a race that's under way."""
        s, togo = self.last, self.laps_to_go()
        if not s or s.get("SessionState") != RACING or togo is None or len(self.fuel_laps) < 2 \
                or s.get("FuelLevel") is None:
            return None
        avg = sum(x[1] for x in self.fuel_laps) / len(self.fuel_laps)
        fuel, pct, lap = s["FuelLevel"], s["LapDistPct"], s.get("Lap") or 0
        need = togo * avg
        short = need + self.SPARE_LAPS * avg - fuel
        out = {"togo": math.ceil(togo - 1e-6), "need": round(need, 1), "lap": lap}
        if short <= 0:
            return {**out, "kind": "none"}
        if need <= fuel:
            return {**out, "kind": "tight"}
        latest = lap + math.floor(pct + fuel / avg - 0.15) - 1     # 0.15: get back to the pits
        stops = math.ceil(short / tank) if tank else 1
        out.update({"kind": "stop", "stops": stops, "latest": max(lap, latest), "now": latest <= lap,
                    "add": math.ceil(short), "fill": stops > 1, "open": lap})
        if tank and stops == 1:
            # first lap you can stop on and still take on enough for the rest
            out["open"] = max(lap, math.ceil(lap - 1 + togo + pct - (tank / avg - self.SPARE_LAPS) - 1e-6))
        elif stops > 1:
            out["add"] = math.floor(tank)
        return out

    def tyres(self) -> dict:
        out = {"laps": self.tyre_laps, "loss": None, "status": "learning", "apex": None,
               "history": [], "measured": self.wear, "temp_change": None}
        if len(self.pace) >= 6:
            best = min(p[1] for p in self.pace)
            p = [x for x in self.pace if x[1] < best * 1.05]       # drop traffic and mistakes
            if len(p) >= 6:
                k = min(8, max(3, len(p) // 3))
                early, late = p[:k], p[-k:]
                base = _med([x[1] for x in early])
                loss = _med([x[1] for x in late]) - base
                # Nobody laps to the tenth. Only call it once the loss stands clear of
                # this driver's normal lap-to-lap spread.
                spread = _med([abs(x[1] - y[1]) for x, y in zip(p, p[1:])]) / 0.954
                clear = max(0.15, 3 * spread * math.sqrt(2 / k))
                a0, a1 = _med([x[2] for x in early]), _med([x[2] for x in late])
                out.update({"loss": round(loss, 2),
                            "status": "good" if loss < clear else "fading" if loss < max(0.5, clear) else "going off",
                            "apex": None if a0 is None or a1 is None else round(a1 - a0, 1),
                            "history": [[x[0], round(x[1] - base, 3)] for x in p[-40:]]})
        now = (self.last or {}).get("TrackTempCrew")
        if self.temp0 is not None and now is not None and abs(now - self.temp0) >= 4:
            out["temp_change"] = round(now - self.temp0)
        if self.wear:
            out["left_estimate"] = max(0, round(100 - self.wear["per_lap"] * self.tyre_laps))
        return out


class Coach:
    HELLO = talk.HELLO

    def __init__(self, core, voice=None, listener=None, chat=None):
        self.core = core
        self.on = False                       # always off when the app starts
        self.opts = {**DEFAULTS, **{k: v for k, v in core.db.get_setting("coach", {}).items() if k in DEFAULTS}}
        if self.opts["against"] not in CHOICES["against"]:
            self.opts["against"] = DEFAULTS["against"]     # "my best" became "fastest"
        self.rivals = rivals.Rivals()
        if voice is None:
            from . import speech
            from .voice import Voice
            voice = Voice()
            if speech.available():
                pack = speech.pack_dir()
                small, big = speech.Listener(pack), speech.ears_dir()
                listener = speech.Listener(pack, ears=big) if big else small
                voice.use(speech.Speaker(pack, self.opts["radio"], ears=small))
        self.listener = listener              # None: no voice pack, so it can't hear you
        self.chat = chat or brain.Chat(DATA_DIR / "ai-chat")     # not running until it's wanted
        self.chat_was = self.chat.status
        self.asking = None                    # (what to say if no answer comes, when to say "one moment")
        self.quiet = False                    # "no more talking": only the box call gets through
        self.reply = None                     # (text, give up at) an answer waiting to be said
        self.replying_until = 0.0
        self.last_said = None
        self.hold_until = 0.0                 # no tips before this: you're in a conversation
        self.talked = deque(maxlen=10)        # what she heard and said back, for the Host page on this PC
        self._book = None
        self.voice = voice
        voice.volume = self.opts["volume"]
        self.engineer = Engineer()
        self.traces = {}                      # lap id -> trace, for the fastest way through each corner
        self.heard = deque(maxlen=8)
        self.reset()

    # -------------------------------------------------------- switches
    def toggle(self, on: bool | None = None) -> bool:
        self.on = (not self.on) if on is None else bool(on)
        self.heard.clear()
        self.pending = self.said_plan = self.said_tyres = None
        self.spoken.clear()
        self.told.clear()
        self.quiet, self.reply, self.asking, self.hold_until = False, None, None, 0.0
        self._chat_switch()
        if self.on:
            self.voice.prepare(self._usual_lines())
            if hasattr(self.listener, "warm"):
                self.listener.warm()
            self._seed()
            self.refresh()
            self._say(self._hello())
        else:
            if self.listener:
                self.listener.release()
                if hasattr(self.listener, "unload"):
                    self.listener.unload()
            self.voice.stop()
            self.voice.rest()
        self.core.push_state()
        return self.on

    def set(self, **kw) -> None:
        for k, allowed in CHOICES.items():
            if kw.get(k) in allowed and isinstance(kw[k], type(allowed[0])):
                self.opts[k] = kw[k]
        sp = getattr(self.voice, "speaker", None)
        if sp is not None and sp.radio != self.opts["radio"]:
            sp.radio = self.opts["radio"]
        if isinstance(kw.get("volume"), (int, float)) and not isinstance(kw["volume"], bool):
            self.opts["volume"] = int(max(10, min(100, kw["volume"])))
            self.voice.volume = self.opts["volume"]
        self.core.db.set_setting("coach", self.opts)
        self._chat_switch()
        self.refresh()
        self.core.push_state()

    def _chat_switch(self) -> None:
        """The AI only runs while the coach is on and it's been switched on."""
        if self.on and self.opts["ai"]:
            self.chat.start(self.opts["ai_model"])
        else:
            self.chat.stop()
            self.asking = None

    def test_voice(self) -> bool:
        return self.voice.say("This is your engineer. Next corner, start easing off the brake a little sooner and let it roll.")

    def test_chat(self) -> bool:
        """Ask Claude something from the Host page, to hear it and see how long it takes."""
        if not self.on or not self.chat.ready or self.asking:
            return False
        self._ask_ai("How do I get the car to rotate in a slow corner without losing the rear?", None)
        return True

    def state(self) -> dict:
        return {"on": self.on, "voice_ok": self.voice.available, "natural": getattr(self.voice, "speaker", None) is not None,
                "can_talk": self.listener is not None, "ears": bool(getattr(self.listener, "ears", None)), "quiet": self.quiet,
                "chat": self.chat.state(),
                "talk_button": (self.core.cfg.get("wheel") or {}).get("talk_button"), **self.opts}

    @classmethod
    def _usual_lines(cls) -> list[str]:
        return [cls.HELLO, "Yeah that was better through there.", talk.QUIET, talk.TALK, talk.NOTHING, talk.ALONE, talk.LOST, talk.WAIT]

    def _get_ready(self) -> None:
        """Have the next lap's tips made, and the answers to "how?" and "why?"."""
        if not self.on or getattr(self.voice, "speaker", None) is None:
            return                            # Windows' own voice needs no time to prepare
        work = sorted((p for p in self.plan if p["cue"]), key=lambda p: p["rank"])
        work = [p for p in work if self._wanted(p)]
        lines = [x for p in work for x in tip_lines(p["cue"], self.book.detail, self._tight(p))]
        lines += [talk.spoken(p["cue"][k]) for p in work[:3] for k in ("how", "why")]
        self.voice.prepare(lines + self._usual_lines())

    # ---------------------------------------------------- two-way radio
    def talk_press(self) -> bool:
        """Talk button down. The mic only ever opens while the coach is on."""
        if not self.on or not self.listener:
            return False
        self.voice.stop()                     # you're talking, so the engineer isn't
        self.pending = self.reply = self.asking = None
        self.chat.cancel()
        self.listener.press()
        return True

    def talk_toggle(self) -> None:
        """For the keyboard, where a shortcut can't be held."""
        if self.listener and self.listener.listening:
            self.talk_release()
        else:
            self.talk_press()

    def talk_release(self) -> None:
        if self.listener:
            self.listener.release()

    def _radio(self) -> None:
        """Pick up what was said and answer it. Runs every tick, in the car or not."""
        now = time.monotonic()
        if self.listener:
            said = self.listener.words()
            if said is not None and self.on:
                self.answer(said)
        if self.chat.status != self.chat_was:
            self.chat_was = self.chat.status
            self.core.push_state()            # the Host page shows whether it's ready
        if self.asking:
            self._chat_answer(now)
        if self.reply:
            text, until = self.reply
            if now > until:
                self.reply = None
            elif self._say(text):
                self.reply = None
                self.replying_until = now + self.voice.seconds(text) + 2.0
                self.hold_until = now + self.voice.seconds(text) + HOLD_S

    def answer(self, said: str) -> str:
        kind = talk.understand(said)
        if kind == "quiet":
            self.quiet, self.pending, text = True, None, talk.QUIET
        elif kind == "talk":
            self.quiet, text = False, talk.TALK
        elif kind == "repeat":
            text = self.last_said or talk.NOTHING
        elif kind == "":
            text = talk.NOTHING
        elif self.chat.ready and kind in (None, "told"):
            return self._ask_ai(said, None, kind or "open")
        elif kind is None:
            text = talk.NOT_READY if self.opts["ai"] else talk.ALONE
        elif kind == "told":
            text = self._told(said)
        else:
            snap, was = self.core.snap or {}, self.topic
            info = {**self.info(), **self._where(), "ref_s": self.ref_time if self.ref else None, "ref_who": self.ref_label}
            info.update(said=said, topic=self.topic, tc=snap.get("dcTractionControl"))
            text = talk.answer(kind, info, snap.get("LapLastLapTime"), snap.get("PlayerCarMyIncidentCount"))
            if self.chat.ready and talk.is_open(said, kind):
                self.topic = was              # the built-in guess at the corner isn't what gets said
                return self._ask_ai(said, text, kind)
            self.topic = info["topic"]
        self.talked.append({"you": said, "her": text})
        # what was asked, not the words themselves: screens on the home network see this
        self.heard.append({"you": ASKED.get(kind or "", "Not understood")})
        self.reply = (text, time.monotonic() + 8)
        self.core.push_state()
        return text

    def _ask_ai(self, said: str, builtin: str | None, kind: str = "open") -> str:
        """Hand an open question to Claude. The built-in answer waits in case nothing comes back."""
        info = {**self.info(), **self._where(), "ref_who": self.ref_label, "topic": self.topic}
        s, snap = self.core.session or {}, self.core.snap or {}
        speed, last = snap.get("Speed"), snap.get("LapLastLapTime") or 0
        where = {"track": s.get("track_name"), "car": s.get("car_name"),
                 "session": "race" if info["race"] else "practice or qualifying",
                 "on track": "yes" if snap.get("IsOnTrack") else "no",
                 "speed now": f"{speed * 3.6:.0f} km/h" if isinstance(speed, (int, float)) else None,
                 "last lap": f"{last:.2f} s" if last > 0 else None,
                 "lap being compared with": f"{self.ref_time:.2f} s" if self.ref else None,
                 "traction control setting": snap.get("dcTractionControl")}
        self.chat.ask(said, brain.numbers(info, where, self.last_said, builtin if kind != "told" else None, self._book_lines()))
        self.asking = (said, kind, builtin or talk.LOST, time.monotonic() + 2.5)
        self.heard.append({"you": ASKED.get(kind, ASKED["open"])})
        self.core.push_state()
        return ""

    def _chat_answer(self, now: float) -> None:
        got = self.chat.result()
        said, kind, builtin, wait_at = self.asking
        if got is None:
            if now > wait_at and self.voice.ready(talk.WAIT) and self._say(talk.WAIT, keep=False):
                self.asking = (said, kind, builtin, float("inf"))
                self.replying_until = now + self.voice.seconds(talk.WAIT) + 1.0
            return
        self.asking = None
        text = got[0]
        if text:
            for a in got[1]:
                self.act(a)
        else:
            text = self._told(said) if kind == "told" else f"{talk.PARTLY} {builtin}" if kind in talk.TECHNIQUE else builtin
        self.talked.append({"you": said, "her": text})
        self.reply = (talk.spoken(text), now + 8)
        self.core.push_state()

    # --------------------------------------------- what she remembers, and changes
    @property
    def book(self) -> notebook.Notebook:
        did = self.core.current_driver_id
        if self._book is None or self._book.driver_id != did:
            self._book = notebook.Notebook(self.core.db, did)
        return self._book

    def _place(self, make: bool = False) -> dict:
        """What's remembered about this car at this track."""
        s = self.core.session or {}
        return self.book.place(s.get("car_id"), s.get("track_id"), s.get("car_name") or "", s.get("track_name") or "", make)

    def _corner_at(self, pct: float | None) -> int | None:
        return None if pct is None else next((i for i, c in enumerate(self.corners) if notebook.inside(pct, c)), None)

    def _corner_n(self, n) -> int | None:
        """A corner number as she counts them -> its place in the list."""
        try:
            return next((i for i, c in enumerate(self.corners) if c["n"] == f"T{int(n)}"), None)
        except (TypeError, ValueError):
            return None

    def _pct(self, i: int) -> float:
        return self.corners[i]["apex"] / N

    def _where(self) -> dict:
        """The corners you mean by "that one" and "the next one"."""
        just, live = self.last_corner, self.cue_live
        if live and live["i"] < len(self.corners):
            i = live["i"]
            # past the apex of the one she was counting down to, that's the one you just drove
            return {"next": int(self.corners[i]["n"][1:]),
                    "just": int(self.corners[i - 1]["n"][1:]) if self.lap_n or i else just and int(just["n"][1:])}
        return {"next": None, "just": int(just["n"][1:]) if just else None}

    def _wanted(self, p: dict) -> bool:
        """Should this corner's tip be spoken, given what the driver's asked for?"""
        place = self._place()
        focus = self._corner_at(place["focus"])
        if focus is not None:
            return p["i"] == focus
        if any(self._corner_at(x) == p["i"] for x in place["skip"]):
            return False
        return self.opts["voice"] == "all" or p["rank"] <= 3

    def act(self, a: dict) -> bool:
        """One change to how she coaches, asked for by the driver. This is everything
        open conversation can change: nothing outside the coach."""
        do, book = a.get("do"), self.book
        if do == "remember":
            return isinstance(a.get("text"), str) and book.remember(a["text"])
        if do == "forget":
            return book.forget(a.get("id"))
        if do == "detail":
            ok = isinstance(a.get("level"), str) and book.set_detail(a["level"])
            self._get_ready()
            return ok
        if do == "tips" and a.get("which") in ("top3", "all"):
            self.set(voice=a["which"])
            return True
        if do in ("quiet", "talk"):
            self.quiet = do == "quiet"
            return True
        if do == "ignore_lap":
            if a.get("which") == "current":
                self.spoiled.add(self.lap_n)
            elif self.recent and not self.recent[-1].get("old"):
                self.recent[-1].update(ok=False, off_at=None)
                self.refresh()
            return True
        place = self._place(make=True)
        if do == "focus" and "corner" in a and a["corner"] is None:
            place["focus"] = None
            book.save()
            self._get_ready()
            return True
        i = self._corner_n(a.get("corner"))
        if i is None:
            return False
        at = self._pct(i)
        rest = [x for x in place["skip"] if self._corner_at(x) != i]
        if do == "focus":
            place["focus"], place["skip"] = at, rest
        elif do == "skip":
            place["skip"] = [*rest, at]
            if self._corner_at(place["focus"]) == i:
                place["focus"] = None
        elif do == "unskip":
            place["skip"] = rest
        elif do == "drop_tip":
            cue = next((p["cue"] for p in self.plan if p["i"] == i), None)
            if not cue:
                return False
            self.trial.pop(i, None)
            book.add_tip(place, at, cue, None, "no good")
            book.save()
            self.refresh()
            return True
        else:
            return False
        book.save()
        self._get_ready()
        return True

    def _told(self, said: str) -> str:
        """Something the driver told her, without Claude to follow it."""
        do, detail = talk.told(said)
        n = talk.which_corner(said, self._where())
        if n is None and self.topic:
            n = int(self.topic[0][1:])
        if do == "remember":
            self.act({"do": "remember", "text": detail})
            return "Okay, I've made a note of that."
        if do == "detail":
            self.act({"do": "detail", "level": detail})
            return "Okay, I'll keep it short from now on." if detail == "brief" else "Okay, I'll explain things a bit more from now on."
        if do == "all":
            self.act({"do": "focus", "corner": None})
            return "Okay, back to looking at the whole lap."
        if do == "mistake":
            early = ((self.core.snap or {}).get("LapDistPct") or 0) < 0.25      # just over the line: they mean the one before
            self.act({"do": "ignore_lap", "which": "last" if early or "last lap" in said.lower() else "current"})
            return "No worries, I won't count that lap."
        if do in ("skip", "focus"):
            if n is None or not self.act({"do": do, "corner": n}):
                return "Which corner do you mean? Give me the number on my map."
            return f"Okay, no more tips for corner {talk.num(n)}." if do == "skip" \
                else f"Okay, let's just work on corner {talk.num(n)}. I'll leave the rest alone."
        if do == "worse":
            if n is not None and self.act({"do": "drop_tip", "corner": n}):
                return f"Okay, I'll drop that tip for corner {talk.num(n)} and look for something else."
            return "Okay, thanks for telling me. I'll keep watching."
        return "Good to hear. Keep doing that."

    def _book_lines(self) -> list[str]:
        """The notebook, as Claude gets it."""
        book, place = self.book, self._place()
        num = lambda pct: (lambda i: None if i is None else self.corners[i]["n"][1:])(self._corner_at(pct))
        out = [f"note {n['id']}: {n['text']}" for n in book.notes[-25:]]
        out.append(f"detail: {book.detail}. Tips on: {'the three worst corners' if self.opts['voice'] == 'top3' else self.opts['voice']}"
                   + (". You're in quiet mode, as they asked" if self.quiet else ""))
        if num(place["focus"]):
            out.append(f"only giving tips on corner {num(place['focus'])}, as they asked")
        skip = [x for x in map(num, place["skip"]) if x]
        if skip:
            out.append(f"no tips on corner {', '.join(skip)}, as they asked")
        for t in place["tips"][-8:]:
            if num(t["pct"]):
                how = {"worked": f"worked, {t['gain'] or 0:.2f} s quicker there", "worse": f"made it {abs(t['gain'] or 0):.2f} s slower, so you dropped it",
                       "no good": "they said it doesn't suit them"}[t["verdict"]]
                out.append(f"tried in corner {num(t['pct'])}: {t['tip']}. Result: {how}")
        return out + [f"pattern: {p}" for p in book.patterns()]

    def _hello(self) -> str:
        """Pick up where you left off, if you've been here before."""
        place = self._place()
        i = self._corner_at(place["focus"])
        if i is not None:
            return f"Okay, radio check. We're still working on corner {talk.num(self.corners[i]['n'][1:])}, so let's pick up from there."
        good = [t for t in place["tips"] if t["verdict"] == "worked" and self._corner_at(t["pct"]) is not None]
        if good and time.time() - good[-1]["at"] > 3600:
            i = self._corner_at(good[-1]["pct"])
            return f"Okay, radio check. Last time here you found time in corner {talk.num(self.corners[i]['n'][1:])}, so let's build on that."
        if self.recent and self.recent[-1].get("old") and any(p["cue"] for p in self.plan):
            return "Okay, radio check. I've been through your last laps here, so I'll have tips for you from the first lap."
        if self.core.session and len(self.recent) < HABIT_LAPS:
            return "Okay, radio check. Give me about three laps here, and then I'll start on your corners."
        return self.HELLO

    def status(self) -> str:
        """Why there are, or aren't, corner tips right now."""
        if not self.on:
            return "The coach is off."
        if self.quiet:
            return "Quiet, because you asked. Say \"talk to me again\" to bring the tips back."
        if self.opts["voice"] == "off":
            return "Spoken corner tips are set to NONE."
        cues = [p for p in self.plan if p["cue"]]
        say = [p for p in cues if self._wanted(p)]
        if say:
            return f"Tips ready for {', '.join(p['n'] for p in say)}, from your last {len(self.recent)} laps."
        if cues:
            return "There are tips, but only for corners you've asked to leave out."
        if len(self.recent) < HABIT_LAPS:
            return f"Learning your corners: {len(self.recent)} of {HABIT_LAPS} full laps so far. Out laps, resets and pit laps don't count."
        return "Nothing you do lap after lap is costing time at the moment."

    def _seed(self) -> None:
        """Start from this driver's last laps in this car at this track, so the first tip
        doesn't wait for three new ones. New laps push them out."""
        s, sc = self.core.session or {}, self.core.sim_combo()
        if self.seeded or not sc or self.core.current_driver_id is None:
            return
        self.seeded = True
        if self.recent:
            return
        month = time.time() - 30 * 86400
        laps = [l for l in self.core.db.combo_laps(sc["class_key"], sc["track_id"])
                if l["driver_id"] == self.core.current_driver_id and l["car_id"] == s.get("car_id") and l["has_trace"]
                and l["ts"] > month and not l["off_tracks"]]
        for k, l in enumerate(sorted(laps, key=lambda l: -l["ts"])[:self.recent.maxlen][::-1]):
            tr = self.core._trace_once(l["id"])
            if tr:
                self.recent.append({"trace": tr, "time": l["lap_time"], "ok": True, "extra": None, "n": k - 100, "spin": None,
                                    "off_at": [], "old": True})
        if self.recent:
            self.refresh()

    def notebook(self) -> dict:
        """For the Host page on this PC only."""
        b = self.book
        return {"driver": (self.core.db.driver(b.driver_id) or {}).get("name"), "notes": b.notes[::-1], "detail": b.detail,
                "status": self.status(), "places": [{"car": p["car"], "track": p["track"], "tips": len(p["tips"]), "worked": sum(t["verdict"] == "worked" for t in p["tips"])}
                           for p in sorted(b.places.values(), key=lambda p: -p["at"]) if p["tips"]][:8],
                "patterns": b.patterns(), "talked": list(self.talked)[::-1]}

    def forget(self, note_id=None) -> None:
        if note_id is None:
            self.book.clear()
            self.talked.clear()
            self.chat.forget()
            self.refresh()
        else:
            self.book.forget(note_id)

    # ------------------------------------------------------- lap data
    def reset(self) -> None:
        """New driver, car or track: forget the last driver's habits."""
        if self._book is not None and self._book.driver_id != self.core.current_driver_id:
            self.chat.forget()                # a new person: none of the last one's conversation
            self.talked.clear()
            self._book = None
        self.spoiled = set()                  # laps the driver said not to count
        self.judged = set()                   # (corner, tip) whose result is already in the notebook
        self.recent = deque(maxlen=5)
        self.ref = None
        self.ref_label = None
        self.seeded = False                   # the last session's laps have been looked up
        self.corners = []
        self.was_plan = []                    # the plan before this one
        self.plan = []                        # one entry per corner, with its cue
        self.last_corner = None
        self.rival = None                     # you against the quickest car in the session
        self.lap_n = 0
        self.spoken = set()
        self.offs = deque(maxlen=12)          # (lap, step round the lap, "power" or "in") each time you went off
        self.was_off = False                  # as of the last reading
        self.trial = {}                       # corner -> (tip, lap it was first given, seconds you took before it)
        self.dropped = {}                     # corner -> tips that made you slower there
        self.tip_words = {}                   # tip -> how it was last said
        self.told = {}                        # corner -> (tip, times said in a row, lap)
        self.topic = None                     # the corner being talked about, for "how?" and "why?"
        self.pending = None                   # (text, expires at) waiting for a quiet moment
        self.said_plan = self.said_tyres = self.tyre_since = None
        self.beside_until = 0.0
        self.prev_pct = None
        self.cue_live = None

    def new_session(self) -> None:
        self.reset()
        self.engineer.reset()
        self.rivals.reset()
        self.traces = {}

    def on_lap(self, lap: dict) -> None:
        tr, ex = lap["trace"], lap.get("extra")
        n = self.lap_n - 1
        off_at = [at for when, at, _ in self.offs if when == n]
        self.recent.append({"trace": tr, "time": lap["lap_time"],
                            # where it went off, if that's known: the other corners still count
                            "off_at": None if n in self.spoiled or lap["off_tracks"] and not off_at else off_at, "ok": not lap["off_tracks"] and self.lap_n - 1 not in self.spoiled, "extra": ex, "n": self.lap_n - 1,
                            "spin": technique.wheelspin(tr, ex and ex["rpm"])})
        self.refresh()
        apex = None
        if self.corners:
            v = [min(tr["speed"][max(0, c["apex"] - 15):c["apex"] + 16]) * 3.6 for c in self.corners]
            apex = sum(v) / len(v)
        self.engineer.on_lap(lap, apex, (self.core.session or {}).get("fuel_kg_per_l"))

    def _pick_ref(self) -> tuple[dict | None, str | None, float | None]:
        core, sc = self.core, self.core.sim_combo()
        did = core.current_driver_id
        ok = [r for r in self._laps() if r["ok"]]
        # In a race, your record was set on fresher tyres and less fuel. Chasing it
        # would give bad tips, so compare with your best of the last few laps.
        lately = self._lately()
        if sc and not (lately and ok):
            refs = core._refs(sc["class_key"], sc["track_id"])
            laps = core.db.combo_laps(sc["class_key"], sc["track_id"])
            order, who = refs["order"], []
            if self.opts["against"] != "fastest":
                ahead = order[:order.index(did)] if did in order else [x for x in order if x != did]
                who = ahead[::-1] if self.opts["against"] == "next" else ahead
            for x in who + ([did] if did is not None else []):
                lap = core._traced_best(laps, refs, x)
                tr = lap and core._trace(refs, lap["id"])
                if tr:
                    name = "your best lap" if x == did else (core.db.driver(x) or {}).get("name", "?")
                    return tr, name, lap["lap_time"]
        # nothing on the board yet (or a personal setup): your best lap this run
        if ok:
            b = min(ok, key=lambda r: r["time"])
            return b["trace"], "your best of the last few laps", b["time"]
        part = [r for r in self._laps() if r.get("off_at")]
        if part:                              # never a clean lap yet: the best one will do, except where it went off
            b = min(part, key=lambda r: r["time"])
            return b["trace"], "your best of the last few laps", b["time"]
        return None, None, None

    def _laps(self) -> list[dict]:
        """The laps to judge habits from. In a race, only this race's."""
        return [r for r in self.recent if not (r.get("old") and self._race())]

    def _counts(self, r: dict, i: int) -> bool:
        """Can this lap be used for this corner? Going off spoils that corner and the
        next one, not the whole lap."""
        if r["ok"]:
            return True
        at = r.get("off_at")
        return bool(at) and not any(c["start"] <= x < c["end"] for x in at for c in self.corners[max(0, i - 1):i + 1])

    def _tight(self, p: dict) -> bool:
        """Is there no time for this corner's tip after the corner before it?"""
        return bool(p["cue"]) and p["room"] < self.voice.seconds(tip_lines(p["cue"], "brief")[0]) + 1.5

    def _lately(self) -> bool:
        return self._race() and self.opts["against"] == "fastest"

    def _passes(self) -> list[tuple]:
        """(trace, whose, extra) of laps that may hold the fastest way through a
        corner: this run's, plus the best recorded laps in this car and track."""
        mine = [(r["trace"], "your quickest run", r) for r in self._laps() if r["ok"]]
        # chasing a place you already hold is the same as chasing the fastest way
        if self._lately() or self.opts["against"] != "fastest" and not (self.ref_label or "").startswith("your best"):
            return mine if self._lately() else []
        sc = self.core.sim_combo()
        if not sc:
            return mine
        did, car = self.core.current_driver_id, (self.core.session or {}).get("car_id")
        laps = [l for l in self.core.db.combo_laps(sc["class_key"], sc["track_id"])
                if l["clean"] and l["has_trace"] and l["car_id"] == car]
        laps.sort(key=lambda l: l["lap_time"])
        own = [l for l in laps if l["driver_id"] == did][:12]
        others, seen = [], {}
        for l in laps:
            seen[l["driver_id"]] = seen.get(l["driver_id"], 0) + 1
            if l["driver_id"] != did and seen[l["driver_id"]] <= 3:
                others.append(l)
        new = 0
        for l in own + others[:12]:
            if l["id"] not in self.traces:
                if new >= 6:                  # a few at a time, so telemetry never waits
                    continue
                new += 1
                self.traces[l["id"]] = self.core._trace_once(l["id"])
            tr = self.traces[l["id"]]
            if tr:
                mine.append((tr, "your quickest run" if l["driver_id"] == did
                             else f"{l['driver_name'] or 'the other driver'}'s quickest run", {}))
        return mine

    def _leads_into(self, i: int) -> bool:
        """Is the next corner on you before you've used the throttle? Then the two
        are one: a quick exit from this one only spoils the next."""
        if i + 1 >= len(self.corners):
            return False
        c, nxt, t = self.corners[i], self.corners[i + 1], self.ref["t"]
        full = next((k for k in range(c["apex"], c["end"]) if self.ref["throttle"][k] >= 0.95), None)
        b = analysis._brake_start(self.ref, nxt["apex"], nxt["start"])
        return full is None or t[nxt["apex"] - 5 if b is None else b] - t[full] < 1.0

    def _gone_off(self, snap: dict, pct: float) -> None:
        """Remember where and how you left the road. A lap that ends in the gravel never
        gets finished, so this can't wait for the lap to be recorded."""
        was, self.was_off = self.was_off, snap.get("PlayerTrackSurface") == OFF_TRACK
        if not self.was_off or was or (snap.get("Speed") or 0) < 8:
            return
        s = self.core.recorder.samples[-60:]
        power = len(s) > 10 and _med([x[3] for x in s]) >= 0.3 and max(x[4] for x in s[-30:]) < 0.1
        self.offs.append((self.lap_n, pct * N, "power" if power else "in"))
        self.refresh()

    def _offs_at(self, i: int, c: dict) -> str | None:
        """Going off once is a mistake. Twice, or straight after being told to go quicker there, is a lesson."""
        here = [how for lap, at, how in self.offs if c["start"] <= at < c["end"] and lap >= self.lap_n - 4]
        if not here:
            return None
        key, _, when = self.told.get(i, (None, 0, -9))
        tried = key in technique.BRAVER and self.lap_n - when <= 7
        return here[-1] if len(here) > 1 or tried else "once"

    def _did_it_help(self, i: int, c: dict, laps: list[dict]) -> float | None:
        """Did the laps since a tip was given get quicker there? Either way it goes in the
        notebook, and a "go quicker" tip that made you slower is dropped.
        Returns the seconds you usually take through the corner."""
        took = [(r["n"], r["trace"]["t"][c["end"]] - r["trace"]["t"][c["start"]]) for r in laps]
        key, when, before = self.trial.get(i, (None, 0, None))
        since = [s for n, s in took if n >= when]
        gain = before - _med(since) if before and len(since) >= 2 else None
        if gain is not None and gain < -0.05 and key in technique.BRAVER:
            self.dropped.setdefault(i, set()).add(key)
            del self.trial[i]
            self._note_result(i, key, gain, "worse")
        elif gain is not None and gain >= 0.08 and len(since) >= HABIT_LAPS and (i, key) not in self.judged:
            self._note_result(i, key, gain, "worked")
        return _med([s for _, s in took])

    def _note_result(self, i: int, key: str, gain: float, verdict: str) -> None:
        """Write down how a tip went, and tell the driver once."""
        self.judged.add((i, key))
        place = self._place(make=True)
        self.book.add_tip(place, self._pct(i), {"key": key, "short": self.tip_words.get(key, key.replace("_", " "))}, gain, verdict)
        self.book.save()
        n = talk.num(self.corners[i]["n"][1:])
        if self.on and not self.quiet and self.opts["voice"] != "off" and self.core.snap:
            text = f"That's working. You're about {talk.many(max(1, round(gain * 10)), 'tenth')} quicker through corner {n} since we started on it, so keep that." \
                if verdict == "worked" else f"That last tip hasn't helped in corner {n}, so I've dropped it. Tell me what the car's doing there if you can."
            self.pending = (text, self.core.snap["SessionTime"] + 45)

    def _not_again(self, i: int) -> set:
        """Tips the notebook says don't suit this driver in this corner."""
        month = time.time() - 30 * 86400
        return {t["key"] for t in self._place()["tips"]
                if t["verdict"] != "worked" and t["at"] > month and self._corner_at(t["pct"]) == i}

    def _fastest_through(self, c: dict, passes: list[tuple], end: int | None = None) -> tuple:
        """The quickest pass through one corner (or two that run together, up to
        `end`). Not one that arrived with a tow or threw away the exit: that only
        moves the time somewhere else."""
        s, e = c["start"], end or c["end"]
        best, label, own = self.ref, self.ref_label, next((r for r in self.recent if r["trace"] is self.ref), {})
        took = self.ref["t"][e] - self.ref["t"][s] - 0.01
        for tr, who, r in passes:
            t = tr["t"][e] - tr["t"][s]
            if t < took and tr["speed"][e] >= self.ref["speed"][e] - 0.8 and tr["speed"][s] <= self.ref["speed"][s] + 1.5:
                best, label, own, took = tr, who, r, t
        return best, label, own

    def refresh(self) -> None:
        self.ref, self.ref_label, self.ref_time = self._pick_ref()
        self.plan = []
        if not self.ref:
            self.corners = []
            return
        before, self.corners = len(self.corners), analysis.find_corners(self.ref)
        if before != len(self.corners):
            self.trial, self.dropped, self.judged = {}, {}, set()         # the corners are numbered differently now
        length = (self.core.session or {}).get("track_len_m") or 0
        best = min((r["time"] for r in self._laps()), default=0)
        everything = [r for r in self._laps() if r["trace"] is not self.ref and (r["time"] <= best * 1.07 or r.get("off_at"))]
        spoilt_ref = next((r for r in self._laps() if r["trace"] is self.ref and not r["ok"]), None)
        was = {p["i"]: p["cue"]["key"] for p in self.was_plan if p["cue"]}
        passes = self._passes()
        field = getattr(self.core.source, "field", None)
        self.rival = self.rivals.compare(field, [r["trace"] for r in everything if r["ok"]], self.corners, length) if self.on else None
        for i, c in enumerate(self.corners):
            linked = self._leads_into(i)
            laps = [r for r in everything if self._counts(r, i)]
            both = self.corners[i + 1]["end"] if linked else c["end"]
            ref, label, own = self._fastest_through(c, passes, both)
            brake = analysis._brake_start(ref, c["apex"], c["start"])
            if brake is None:                 # no braking: talk about it 2 s before the apex
                t = self.ref["t"][c["apex"]] - 2.0
                brake = next((k for k in range(c["start"], c["apex"]) if self.ref["t"][k] >= t), c["start"])
                no_brake = True
            else:
                no_brake = False
            mine = [analysis.compare_corners(r["trace"], ref, [c], length)[0] for r in laps]
            marked, ref_did = technique.prepare(ref, c, own.get("extra"), own.get("spin"))
            did = [technique.measure(r["trace"], marked, r["extra"], r["spin"]) for r in laps]
            parts = [technique.phases(r["trace"], ref, c, ref_did) for r in laps]
            usual = technique.summary(did)
            took, off, skip = self._did_it_help(i, c, laps), self._offs_at(i, c), {*self.dropped.get(i, ()), *self._not_again(i)}
            cue = make_cue(mine, did, ref_did, parts, length / N, label, off, skip, linked,
                           was.get(i) if self.told.get(i, (None,))[0] == was.get(i) else None)
            if cue and spoilt_ref and not self._counts(spoilt_ref, i):
                cue = None
            if cue and linked and off in (None, "once"):
                pair = [(r["trace"]["t"][both] - r["trace"]["t"][c["start"]]) - (ref["t"][both] - ref["t"][c["start"]]) for r in laps]
                if _med(pair) <= SLOW:
                    cue = None                # slower here, but you get it back in the next one
            if cue is None and off in ("power", "in"):
                cue = technique.off_cue(off)
            if cue is None and off is None and "rival" not in skip and self.rival and len(laps) >= HABIT_LAPS:
                cue = rivals.cue(self.rival["corners"][i], usual, length / N)
            t, back = self.ref["t"], self.corners[i - 1]["apex"]
            self.plan.append({"n": c["n"], "i": i, "act": brake, "no_brake": no_brake,
                              # seconds between the corner before and this one's braking point
                              "room": round(t[brake] - t[back] + (0 if i else t[N]), 1),
                              "map_idx": c["apex"] // 2,
                              "cue": cue, "ref": ref, "ref_who": label, "took": took, "linked": linked,
                              "did": {k: usual.get(k) for k in DID},
                              "ref_did": {k: ref_did[k] for k in ("r_at_pick", "vmin", "v_turn")},
                              "hist": [r["dt"] for r in mine]})
        worst = sorted((p for p in self.plan if p["cue"]), key=lambda p: -p["cue"]["loss"])
        for k, p in enumerate(worst):
            p["rank"] = k + 1
        self.was_plan = self.plan
        self._get_ready()

    # ----------------------------------------------------------- ticks
    def _race(self) -> bool:
        s, snap = self.core.session or {}, self.core.snap or {}
        types, n = s.get("session_types") or [], snap.get("SessionNum")
        return isinstance(n, int) and 0 <= n < len(types) and "race" in types[n].lower()

    def tick(self) -> None:
        self._radio()
        self._seed()
        snap = self.core.snap
        self.engineer.feed(snap, self._race())
        if self.on and snap:
            self.rivals.feed(snap, getattr(self.core.source, "field", None))
        self.cue_live = None
        if not snap or not snap.get("IsOnTrack") or snap.get("IsReplayPlaying"):
            self.prev_pct = None
            self.pending = None
            return
        t, pct = snap["SessionTime"], snap["LapDistPct"]
        if (snap.get("CarLeftRight") or 0) >= 2:      # 2+ = a car on the left, right or both
            self.beside_until = t + 1.5
            if self.on and self.voice.busy and time.monotonic() > self.replying_until:   # you asked, so finish
                self.voice.stop()
        elif self.beside_until > t + 1.5:             # session clock went back
            self.beside_until = 0.0
        prev, self.prev_pct = self.prev_pct, pct
        if prev is not None and prev > 0.85 and pct < 0.15:
            self.lap_n += 1
            self.spoken = {k for k in self.spoken if k[0] >= self.lap_n}
        if not self.on:
            return
        if prev is not None:
            self._gone_off(snap, pct)
            self._finished_corner(prev, pct)
        self._next_corner(snap, pct)
        self._engineer_calls(snap, t)

    def _quiet(self, snap: dict) -> bool:
        return (bool(self.listener and self.listener.listening) or self.reply is not None or self.asking is not None
                or self.beside_until > snap["SessionTime"] or bool(snap.get("OnPitRoad"))
                or snap.get("PlayerTrackSurface") == 0)

    def _talking(self) -> bool:
        """You've just been talking with her: leave room for you to answer."""
        return time.monotonic() < self.hold_until

    def _next_corner(self, snap: dict, pct: float) -> None:
        if not self.plan:
            return
        pos = pct * N
        p = next((p for p in self.plan if p["act"] > pos), None)
        wrap = p is None
        p = p or self.plan[0]
        total = self.ref["t"][N]
        act_t = self.ref["t"][p["act"]] + (total if wrap else 0)
        secs = max(0.0, act_t - analysis.trace_time_at(self.ref, pct))
        length = (self.core.session or {}).get("track_len_m") or 0
        dist = ((p["act"] + (N if wrap else 0)) - pos) / N * length
        prev_act = self.plan[p["i"] - 1]["act"] - (N if p["i"] == 0 and not wrap else 0)
        self.cue_live = {"i": p["i"], "dist": round(dist), "secs": round(secs, 1),
                         "gap_m": round((p["act"] + (N if wrap else 0) - prev_act) / N * length)}
        if self.quiet or self.opts["voice"] == "off" or self._talking():
            return
        # Say it once the previous corner's apex is behind you, early enough to
        # finish talking before the braking point. Otherwise only the screen shows it.
        before = self.corners[p["i"] - 1]["apex"] if len(self.corners) > 1 else None
        if before is not None and not (pos > before or (p["i"] == 0 and not wrap)):
            return
        lap = self.lap_n + (1 if wrap else 0)
        if self._tip(snap, p, lap, secs) or len(self.plan) < 2:
            return
        # The one after may follow too closely to have its own moment, so it gets this one
        k = (p["i"] + 1) % len(self.plan)
        if self._tight(self.plan[k]):
            self._tip(snap, self.plan[k], lap + (k == 0), secs, early=True)

    def _tip(self, snap: dict, p: dict, lap: int, secs: float, early: bool = False) -> bool:
        """Say this corner's tip if it's due and it fits. True if the moment is this corner's."""
        cue = p["cue"]
        if not cue or not self._wanted(p) or self._tight(p) != early:
            return False
        # If there isn't time for all of it, the short version.
        for text in tip_lines(cue, self.book.detail, early):
            if self.voice.ready(text) and self.voice.seconds(text) + 0.8 <= secs:
                break
        else:
            return False
        key = (lap, p["i"])                                  # once per corner per lap
        if key in self.spoken:
            return True
        # The same words every lap turn into noise, so after two laps a tip is only
        # repeated every third lap. And never flip from "later" to "earlier" at once.
        old, times, when = self.told.get(p["i"], (None, 0, -9))
        same, since = old == cue["key"], lap - when
        if since < 3 and (times >= 2 if same else {old, cue["key"]} == {"brake_early", "brake_late"}):
            return False
        if secs <= self.voice.seconds(text) + 3.0 and not self._quiet(snap) and self._say(text):
            self.spoken.add(key)
            self.topic = (p["n"], cue["key"])
            self.tip_words[cue["key"]] = cue["short"]
            self.told[p["i"]] = (cue["key"], times + 1 if same else 1, lap)
            if self.trial.get(p["i"], (None,))[0] != cue["key"]:
                self.trial[p["i"]] = (cue["key"], lap, p.get("took"))
        return True

    def _finished_corner(self, prev: float, pct: float) -> None:
        for p in self.plan:
            c = self.corners[p["i"]]
            end = c["end"] / N
            if c["end"] >= N or not (prev < end <= pct):
                continue
            rec = self.core.recorder
            a, b = rec.time_at_pct(c["start"] / N), rec.time_at_pct(end)
            if a is None or b is None or (rec.samples and rec.samples[0][0] > c["start"] / N + 0.005):
                return
            ref = p["ref"]
            dt = (b - a) - (ref["t"][c["end"]] - ref["t"][c["start"]])
            lo, hi = (c["apex"] - 15) / N, (c["apex"] + 15) / N
            sp = [s[2] for s in rec.samples if lo <= s[0] <= hi]
            ap = None
            if sp:
                ap = (min(sp) - min(ref["speed"][max(0, c["apex"] - 15):c["apex"] + 16])) * 3.6
            usual = _med(p["hist"][-3:])
            better = p["cue"] is not None and usual is not None and dt <= usual - 0.05
            self.last_corner = {"n": p["n"], "dt": round(dt, 2), "apex": None if ap is None else round(ap),
                                "better": better}
            if better and not self.quiet and self.opts["voice"] != "off" and self.pending is None:
                self.pending = ("Yeah that was better through there.", self.core.snap["SessionTime"] + 2.5)
            return

    # -------------------------------------------------- fuel and tyres
    def _engineer_calls(self, snap: dict, t: float) -> None:
        race = self._race()
        if self.opts["engineer"] == "always" or (self.opts["engineer"] == "race" and race):
            text = self._plan_call() or self._tyre_call()
            if text and self.quiet and "box" not in text:
                text = None                   # asked for quiet: only the stop gets through
            if text:
                self.pending = (text, t + 60)
        if not self.pending:
            return
        text, until = self.pending
        if self._talking() and "box" not in text:
            return                            # it waits, or runs out
        if t > until or until - t > 61:
            self.pending = None
            return
        room = self.cue_live is None or self.cue_live["secs"] > self.voice.seconds(text) + 2.0
        easy = (snap.get("Throttle") or 0) > 0.7 and (snap.get("Brake") or 0) < 0.05
        if room and easy and not self._quiet(snap) and self._say(text):
            self.pending = None

    def _plan_call(self) -> str | None:
        e = self.engineer
        p = e.plan((self.core.session or {}).get("fuel_max_l"))
        if not p or len(e.fuel_laps) < 3:
            return None
        old = self.said_plan
        if p["kind"] == "stop":
            left = p["latest"] - p["lap"]
            stage = "now" if p["now"] else "soon" if left <= 2 else "plan"
            if old and old["kind"] == "stop" and old["stage"] == stage and (
                    stage != "plan" or abs(old["latest"] - p["latest"]) < 2):
                return None
            # don't step back from "soon" to "plan" because the average wobbled
            if old and old["kind"] == "stop" and stage == "plan" and left <= 3:
                return None
            self.said_plan = {"kind": "stop", "stage": stage, "latest": p["latest"]}
            add = talk.refuel(p)
            if stage == "now":
                return f"Okay, box this lap, box this lap, and {add}."
            return f"{'Okay, fuel plan, we' if stage == 'plan' else 'Your stop is coming up, so we'}'ll box by lap {talk.num(p['latest'])}, and {add}."
        if old and old["kind"] == p["kind"]:
            return None
        self.said_plan = {"kind": p["kind"]}
        return "Fuel's looking good, you're fine to the end." if p["kind"] == "none" \
            else "Fuel's a bit tight, so save a little where you can."

    def _tyre_call(self) -> str | None:
        ty = self.engineer.tyres()
        # hold off until it has lasted into the next lap, so one slow lap can't set it off
        if ty["status"] not in ("fading", "going off"):
            self.tyre_since = None
        elif self.tyre_since is None:
            self.tyre_since = ty["laps"]
        if self.tyre_since is not None and ty["laps"] <= self.tyre_since:
            return None
        if ty["status"] in ("learning", "good"):
            if ty["status"] == "learning":
                self.said_tyres = None
            return None
        if self.said_tyres == ty["status"] or self.said_tyres == "going off":
            return None
        self.said_tyres = ty["status"]
        lost = f"about {talk.many(max(1, round(ty['loss'] * 10)), 'tenth')} a lap"
        return f"I think the tyres are {'just starting to go off a little' if ty['status'] == 'fading' else 'going off now'}, {lost}."

    def _say(self, text: str, keep: bool = True) -> bool:
        if self.voice.available and not self.voice.say(text):
            return False                      # still talking: try again next tick
        if not keep:
            return True                       # only filling a pause
        self.last_said = text
        self.heard.append(text.replace("A B S", "ABS"))
        return True

    # -------------------------------------------------------- messages
    def live(self) -> dict:
        """Small, 10 times a second while the coach is on."""
        s = self.core.snap or {}
        return {"type": "coach", "cue": self.cue_live, "pct": s.get("LapDistPct"),
                "on_track": bool(s.get("IsOnTrack")),
                "listening": bool(self.listener and self.listener.listening),
                "beside": self.beside_until > (s.get("SessionTime") or 0)}

    def info(self) -> dict:
        """Everything the coach and race pages show, once a second."""
        e, s = self.engineer, self.core.snap or {}
        rt = s.get("SessionTimeRemain")
        avg = e.lap_seconds()
        return {"type": "coachinfo", "race": self._race(), "ref": self.ref_label,
                "ref_time": analysis.fmt_lap(self.ref_time) if self.ref else None,
                "laps": len(self._laps()), "rival": self.rival,
                "corners": [{k: v for k, v in p.items() if k != "ref"} for p in self.plan], "last": self.last_corner,
                "heard": list(self.heard), "quiet": self.quiet,
                "listening": bool(self.listener and self.listener.listening),
                "mic_error": self.listener.error if self.listener else None, "fuel": e.fuel(),
                "plan": e.plan((self.core.session or {}).get("fuel_max_l")), "tyres": e.tyres(),
                "tank": (self.core.session or {}).get("fuel_max_l"),
                "session": {"time_left": rt if rt is not None and 0 <= rt < UNLIMITED_TIME else None,
                            "lap": s.get("Lap"), "position": s.get("PlayerCarPosition") or None,
                            "avg": analysis.fmt_lap(avg) if avg else None}}
