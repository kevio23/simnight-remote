"""The live coach, on a friend's own PC.

The same coach as the host's rig. It reads the whole corner, finds the earliest
mistake, and says what to change before you get there. It works from your own
laps only: nothing about it is sent anywhere, and it can't hear you (this app
has no microphone support). It's off every time the app starts.

Your best and your latest clean laps for each car and track are kept on this PC,
with a note of which tips helped you where, so the next session carries on from there:
    %LOCALAPPDATA%\\SimNightRemote\\laps
"""
from __future__ import annotations

import gzip
import itertools
import json
import os
import threading
import time
from pathlib import Path

from simnight import analysis
from simnight.coach import COACH_VARS as ALL_VARS
from simnight.coach import Coach

# Only your own car, and whether another car is beside you (so it can stay quiet)
COACH_VARS = [v for v in ALL_VARS if not v.startswith("CarIdx")]
ME = 1
KEEP = 8                      # best clean laps kept for each car and track
LATEST = 5                    # and the last few, which show your habits


def laps_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "SimNightRemote" / "laps"


class Laps:
    """Your best clean laps in one car at one track, answering as the host's
    database does, so the coach needs no changes."""

    def __init__(self, folder: Path | None = None):
        self.folder = folder or laps_dir()
        self.combo = None
        self.laps: list[dict] = []
        self._ids = itertools.count(1)

    def _file(self, combo) -> Path:
        return self.folder / f"car{combo[0]}-track{combo[1]}.json.gz"

    def _add(self, lap_time: float, trace: dict, at: float = 0.0) -> None:
        self.laps.append({"id": next(self._ids), "driver_id": ME, "driver_name": "you", "car_id": self.combo[0],
                          "lap_time": lap_time, "clean": 1, "has_trace": 1, "off_tracks": 0, "ts": at, "trace": trace})
        self.laps.sort(key=lambda l: l["lap_time"])

    def load(self, combo) -> None:
        self.combo, self.laps = combo, []
        try:
            kept = json.loads(gzip.decompress(self._file(combo).read_bytes()))
            for l in kept[:KEEP + LATEST]:
                t, tr = float(l["lap_time"]), l["trace"]
                if t > 0 and all(len(tr[k]) == analysis.N + 1 for k in analysis.CHANNELS):
                    self._add(t, tr, float(l.get("at") or 0))
        except FileNotFoundError:
            pass
        except Exception as e:                # damaged file: start again, never stop the app
            print(f"! coach: couldn't read your kept laps ({type(e).__name__})")

    def add(self, lap: dict) -> None:
        if not self.combo or not lap["clean"]:
            return
        self._add(lap["lap_time"], lap["trace"], time.time())
        last = {l["id"] for l in sorted(self.laps, key=lambda l: (l["ts"], l["id"]))[-LATEST:]}
        self.laps = [l for k, l in enumerate(self.laps) if k < KEEP or l["id"] in last]
        keep = [{"lap_time": l["lap_time"], "trace": l["trace"], "at": l["ts"]} for l in self.laps]
        threading.Thread(target=self._save, args=(self._file(self.combo), keep), daemon=True).start()

    _lock = threading.Lock()

    def _save(self, path: Path, keep: list[dict]) -> None:
        try:
            with self._lock:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".new")
                tmp.write_bytes(gzip.compress(json.dumps(keep, separators=(",", ":")).encode(), 5))
                tmp.replace(path)
        except OSError as e:
            print(f"! coach: couldn't keep that lap ({type(e).__name__})")

    # what the coach asks the host's database for
    def combo_laps(self, car, track) -> list[dict]:
        return self.laps if self.combo == (car, track) else []

    @staticmethod
    def driver(_id) -> dict:
        return {"id": ME, "name": "you"}


class NoChat:
    """Open conversation isn't part of this app."""
    status, ready = "off", False

    def start(self, model): pass
    def stop(self): pass
    def cancel(self): pass
    def forget(self): pass
    def result(self): return None
    def state(self): return {"status": "off"}


class FriendCoach(Coach):
    HELLO = "Okay, radio check. I'm with you, and I'll call the corners as we go."


class Coaching:
    """Stands in for the host app around the coach. Used on the telemetry thread,
    except press() and next_voice(), which only leave a note for it."""

    current_driver_id = ME

    def __init__(self, load_config, save_config, voice=None, folder: Path | None = None):
        self._load, self._save = load_config, save_config
        self.cfg, self.source = {}, None      # no source: the coach never looks at other cars
        self.db = self
        self.laps = Laps(folder)
        self.session = self.snap = self.recorder = None
        self._todo: list[str] = []
        self._failed = False
        self.coach = FriendCoach(self, voice=voice, chat=NoChat())
        self.coach.listener = None            # there's no microphone here
        self.coach.opts["engineer"] = "off"   # corners only: no fuel, stop or tyre calls
        if self.coach.opts["voice"] not in ("off", "top3"):
            self.coach.opts["voice"] = "top3"

    # ------------------------------------------------ from the window or the hotkey
    def press(self) -> None:
        self._todo.append("on")

    def next_voice(self) -> None:
        self._todo.append("voice")

    # ------------------------------------------------ on the telemetry thread
    def _safely(self, fn, *args) -> None:
        """The coach is an extra: a fault in it must never cost anyone a lap."""
        try:
            fn(*args)
        except Exception as e:
            if not self._failed:
                self._failed = True
                print(f"! coach: {type(e).__name__}: {e}")

    def tick(self, snap, session, recorder) -> None:
        self._safely(self._tick, snap, session, recorder)

    def _tick(self, snap, session, recorder) -> None:
        self.snap, self.session, self.recorder = snap, session, recorder
        combo = (session["car_id"], session["track_id"]) if session else None
        if combo and combo != self.laps.combo:
            self.laps.load(combo)
            self.coach.new_session()
            self.coach.refresh()
        while self._todo:
            if self._todo.pop(0) == "on":
                self.coach.toggle()
            else:
                self.coach.set(voice="off" if self.coach.opts["voice"] != "off" else "top3")
                if self.coach.opts["voice"] == "off":
                    self.coach.voice.stop()
        self.coach.tick()

    def on_lap(self, lap: dict) -> None:
        self._safely(self._on_lap, lap)

    def _on_lap(self, lap: dict) -> None:
        self.laps.add(lap)
        self.coach.on_lap(lap)

    def ui(self) -> dict | None:
        """For the window: what's coming up and what to work on."""
        try:
            return self._ui()
        except Exception as e:
            self._safely(self._raise, e)
            return None

    @staticmethod
    def _raise(e):
        raise e

    def _ui(self) -> dict:
        c = self.coach
        work = sorted((p for p in c.plan if p["cue"]), key=lambda p: p["rank"])[:3]
        live = c.cue_live
        nxt = c.plan[live["i"]] if live and live["i"] < len(c.plan) else None
        return {"on": c.on, "voice": c.opts["voice"] != "off", "voice_ok": c.voice.available,
                "natural": getattr(c.voice, "speaker", None) is not None,
                "status": c.status(), "ready": c.ref is not None, "laps": len(c.recent),
                "next": nxt and {"n": nxt["n"], "dist": live["dist"],
                                 "cue": nxt["cue"] and {k: nxt["cue"][k] for k in ("title", "why", "loss")}},
                "work": [{"n": p["n"], **{k: p["cue"][k] for k in ("title", "how", "loss")}} for p in work],
                "last": c.last_corner}

    # ------------------------------------------------ what the coach asks the host app for
    def push_state(self) -> None: pass

    def _book(self) -> Path:
        return self.laps.folder / "notebook.json"     # which tips helped where. Too big for the settings file

    def get_setting(self, key, default=None):
        if key.startswith("coach_notebook"):
            try:
                return json.loads(self._book().read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return default
        return self._load().get(key, default)

    def set_setting(self, key, value) -> None:
        if key.startswith("coach_notebook"):
            p = self._book()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.with_suffix(".new").write_text(json.dumps(value), encoding="utf-8")
            p.with_suffix(".new").replace(p)
            return
        cfg = self._load()
        cfg[key] = value
        self._save(cfg)

    def combo_laps(self, car, track): return self.laps.combo_laps(car, track)
    def driver(self, _id): return self.laps.driver(_id)

    def sim_combo(self) -> dict | None:
        s = self.session
        return {"class_key": s["car_id"], "track_id": s["track_id"]} if s else None

    def _refs(self, car, track) -> dict:
        return {"order": [ME] if self.laps.combo_laps(car, track) else []}

    def _traced_best(self, laps, refs, who): return laps[0] if laps else None
    def _trace(self, refs, lap_id): return self._trace_once(lap_id)

    def _trace_once(self, lap_id) -> dict | None:
        return next((l["trace"] for l in self.laps.laps if l["id"] == lap_id), None)
