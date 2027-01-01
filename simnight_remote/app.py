"""SimNight Remote: send your laps and live data to the host's leaderboard.

    SimNightRemote.exe                 first run asks for the address and your key
    SimNightRemote.exe --replace-key   paste a new key from the host
    SimNightRemote.exe --forget-key    remove your key from this PC
    SimNightRemote.exe --wait          wait quietly until iRacing is running, then start
    SimNightRemote.exe --demo --dry-run --seconds 30
                                       try it without iRacing; prints what it would send

Your key is kept in Windows Credential Manager ("SimNight/RemoteDriverKey"),
never in a file or on screen. The address is kept in
%LOCALAPPDATA%\\SimNightRemote\\remote.json.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import threading
import getpass
import hashlib
import hmac
import json
import os
import re
import sys
import time
from pathlib import Path

if os.environ.get("LOCALAPPDATA"):       # the coach's voice goes in this app's own folder, not the shed PC app's
    os.environ.setdefault("SIMNIGHT_DATA", str(Path(os.environ["LOCALAPPDATA"]) / "SimNightRemote" / "data"))

from simnight import analysis, credstore, launch, setups
from simnight.recorder import Recorder

from . import VERSION
from .coaching import COACH_VARS, Coaching

APP = "SimNightRemote"
CRED_TARGET = "SimNight/RemoteDriverKey"
ENV_KEY = "SIMNIGHT_REMOTE_KEY"
KEY_RE = re.compile(r"^snr_[0-9a-f]{64}$")
LIVE_EVERY = 3.0            # seconds between live updates on track
LIVE_EVERY_PITS = 10.0      # ...and in the pits
MIN_LIVE_GAP = 1.6          # the service refuses updates closer than 1.5 s
TRACE_POINTS = 100
LAP_DEADLINE = 12.0
BOARD_EVERY = 10.0          # seconds between leaderboard refreshes for the rig window
ACCOUNT_MSG = ("This key is locked to a different iRacing account, so it can't be used here. "
               "Each friend needs their own key from the host.")         # the service refuses laps sent long after they finished


def config_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "SimNightRemote" / "remote.json"


def load_config() -> dict:
    p = config_path()
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(cfg: dict) -> None:
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def read_key() -> str | None:
    key = os.environ.get(ENV_KEY, "").strip()
    return key or credstore.read(CRED_TARGET)


def lower_priority() -> None:
    """Run below iRacing so this app never takes CPU time from the sim."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00004000)   # BELOW_NORMAL_PRIORITY_CLASS
    except Exception as e:
        print(f"! couldn't lower process priority: {e}")


def account_tag(key: str, account) -> str | None:
    """A fingerprint of the iRacing account this PC is signed in to. Keyed with
    the driver key, so the leaderboard can tell it's the same account each time
    without ever learning the account number. The key only works with the
    account it was first used with."""
    if not key or not account:
        return None
    return hmac.new(key.encode(), f"iracing-account:{int(account)}".encode(), hashlib.sha256).hexdigest()


def _clip(v, lo, hi):
    return v if isinstance(v, (int, float)) and lo <= v <= hi else None


# ------------------------------------------------------------------ payloads
class Driver:
    """Turns telemetry into the two messages the service accepts."""

    def __init__(self, source, key: str | None = None, coaching: Coaching | None = None):
        self.coaching = coaching
        self.source = source
        self.key = key or "dry-run"
        self.session = None
        self._version = None
        self.snap = None
        self.recorder = Recorder(self._on_lap)
        self.ready_laps: list[dict] = []      # finished laps waiting to be sent
        self.last_lap = None
        self.best_lap = None
        self.best_trace = None
        self.notes: list[str] = []            # messages for the console
        self.ui: dict = {"connected": False}  # latest state for the rig window

    def tick(self) -> None:
        snap = self.source.poll()
        if self.source.session_version != self._version:
            self._version = self.source.session_version
            self.session = self.source.session()
        self.snap = snap
        self.recorder.feed(snap, self.session)
        if self.coaching:
            self.coaching.tick(snap, self.session, self.recorder)

    def _on_lap(self, lap: dict) -> None:
        if self.coaching:
            self.coaching.on_lap(lap)
        sess = lap["session"]
        self.last_lap = lap["lap_time"]
        payload = lap_payload(lap, sess, account_tag(self.key, sess.get("account")))
        if payload is None:
            self.notes.append(f"Lap {analysis.fmt_lap(lap['lap_time'])} can't be sent: iRacing didn't give the track length or account")
            return
        ok, _ = setups.check(lap.get("setup"), lap.get("setup_changed", False))
        if lap["clean"] and ok and (self.best_lap is None or lap["lap_time"] < self.best_lap):
            self.best_lap, self.best_trace = lap["lap_time"], lap["trace"]
        self.ready_laps.append({"payload": payload, "ready": time.monotonic(), "tries": 0,
                                "label": analysis.fmt_lap(lap["lap_time"])})

    def ui_state(self) -> dict:
        """What the rig window shows. Built on the telemetry thread, read by the window."""
        s, snap = self.session or {}, self.snap
        coach = self.coaching.ui() if self.coaching else None
        if not snap:
            return {"connected": False, "coach": coach}
        lv = self.recorder.live()
        cur = lv.get("lap_time")
        delta = None
        if self.best_trace and cur is not None and lv.get("pct") is not None and lv.get("valid"):
            delta = cur - analysis.trace_time_at(self.best_trace, lv["pct"])
        ok, why = setups.check(s.get("setup"))
        return {"connected": True, "coach": coach, "on_track": bool(snap.get("IsOnTrack")),
                "track": s.get("track_name") or "", "config": s.get("track_config") or "",
                "track_id": s.get("track_id"),
                "car": s.get("car_name") or "", "lap_time": cur, "delta": delta,
                "last": self.last_lap, "best": self.best_lap,
                "speed": round((snap.get("Speed") or 0) * 3.6), "gear": snap.get("Gear"),
                "valid": bool(lv.get("valid")), "incidents": lv.get("incidents") or 0,
                "off_tracks": lv.get("off_tracks") or 0, "pit": bool(snap.get("OnPitRoad")),
                "setup_ok": ok, "setup_why": why}

    def live_payload(self) -> dict | None:
        s, snap = self.session, self.snap
        acct = account_tag(self.key, (s or {}).get("account"))
        if not s or not snap or not s.get("track_id") or not s.get("car_id") or not acct:
            return None
        lv = self.recorder.live()
        cur = _clip(lv.get("lap_time"), 0, 1200)
        delta = None
        if self.best_trace and cur is not None and lv.get("pct") is not None and lv.get("valid"):
            delta = _clip(round(cur - analysis.trace_time_at(self.best_trace, lv["pct"]), 3), -100, 100)
        speed = int(max(0, min(500, round((snap.get("Speed") or 0) * 3.6))))
        gear = int(max(-1, min(10, int(snap.get("Gear") or 0))))
        return {
            "v": 1, "on_track": bool(snap.get("IsOnTrack")),
            "track_id": int(s["track_id"]), "track": str(s.get("track_name") or "")[:60],
            "car_id": int(s["car_id"]), "car": str(s.get("car_name") or "")[:40],
            "lap": int(max(0, min(100000, lv.get("lap") or 0))),
            "pct": round(float(max(0.0, min(1.0, snap.get("LapDistPct") or 0.0))), 4),
            "lap_time": None if cur is None else round(cur, 3),
            "last": _clip(self.last_lap, 0, 1200), "best": _clip(self.best_lap, 0, 1200),
            "delta": delta, "speed": speed, "gear": gear,
            "pit": bool(snap.get("OnPitRoad")), "valid": bool(lv.get("valid")),
            "setup_ok": setups.check(s.get("setup"))[0],
            "acct": acct,
        }


def lap_payload(lap: dict, sess: dict, acct: str | None) -> dict | None:
    trace = lap["trace"]
    length = sess.get("track_len_m")
    if not length or not trace or not acct:
        return None
    splits = analysis.pick_sector_splits(sess.get("sectors"))
    sectors = analysis.sector_times(trace, splits)
    n = len(trace["speed"]) - 1
    speed = [int(max(0, min(500, round(trace["speed"][round(i * n / TRACE_POINTS)] * 3.6))))
             for i in range(TRACE_POINTS)]
    st = lap.get("setup") or {}
    return {
        "v": 1, "track_id": int(sess["track_id"]), "track": str(sess.get("track_name") or "")[:60],
        "config": str(sess.get("track_config") or "")[:40], "track_len_m": round(float(length), 1),
        "splits": [float(x) for x in splits], "car_id": int(sess["car_id"]),
        "car": str(sess.get("car_name") or "")[:40], "car_path": str(sess.get("car_path") or "")[:60],
        "car_class": str(sess.get("car_class_short") or "")[:20],
        "lap_time": round(float(lap["lap_time"]), 4), "sectors": sectors,
        "incidents": int(min(999, lap["incidents"])), "off_tracks": int(min(999, lap["off_tracks"])),
        "setup": {"type": str(st.get("load_type") or "unknown")[:12], "modified": bool(st.get("modified")),
                  "fixed_session": bool(st.get("fixed_session")),
                  "changed": bool(lap.get("setup_changed"))},
        "speed": speed,
        "trace": full_trace(trace),
        "acct": acct,
    }


# name: (decimals, min, max) - the same limits the viewer service checks
TRACE_CHANNELS = {"t": (4, 0, 1200), "speed": (2, 0, 120), "throttle": (3, 0, 1), "brake": (3, 0, 1),
                  "gear": (0, -1, 10), "steer": (3, -20, 20), "x": (1, -1e5, 1e5), "y": (1, -1e5, 1e5)}


def full_trace(trace: dict) -> dict:
    """The lap's full telemetry trace (1,001 points), as the shed rig keeps its
    own laps, so head to head and the coaching work for laps driven at home.
    Rounded to keep it about 50 KB."""
    out = {}
    for k, (nd, lo, hi) in TRACE_CHANNELS.items():
        vals = [min(hi, max(lo, float(v))) for v in trace[k]]
        out[k] = [round(v, nd) if nd else int(round(v)) for v in vals]
    return out


# ------------------------------------------------------------------ sending
class Sender:
    def __init__(self, url: str, key: str | None, dry_run: bool = False):
        self.url = url.rstrip("/")
        self.key = key
        self.dry_run = dry_run
        self.last_live = 0.0
        self._online = None
        self.log = collections.deque(maxlen=6)    # recent messages, for the rig window
        self.board = None                         # the leaderboard, as the viewer page shows it
        self._last_board = 0.0

    def say(self, text: str) -> None:
        print(text)
        self.log.appendleft(text.strip())

    def _status(self, ok: bool, why: str = "") -> None:
        if ok != self._online:
            self.say("● connected to the leaderboard" if ok else f"○ can't reach the leaderboard ({why}); trying again quietly")
            self._online = ok

    async def post(self, http, path: str, body: dict) -> tuple[int, dict]:
        if self.dry_run:
            print(f"  would send {path}: {json.dumps(body)[:160]}…")
            return 200, {"status": "accepted"} if path == "lap" else {"ok": True}
        async with http.post(f"{self.url}/api/driver/{path}", data=json.dumps(body, separators=(",", ":")),
                             headers={"Content-Type": "application/json",
                                      "Authorization": f"Bearer {self.key}"}) as r:
            try:
                data = await r.json(content_type=None)
            except Exception:
                data = {}
            return r.status, data if isinstance(data, dict) else {}

    @property
    def online(self) -> bool:
        return bool(self._online)

    async def fetch_board(self, http) -> None:
        """The same leaderboard friends see on the viewer page (read with the driver key)."""
        if self.dry_run or time.monotonic() - self._last_board < BOARD_EVERY:
            return
        self._last_board = time.monotonic()
        async with http.get(f"{self.url}/api/driver/board",
                            headers={"Authorization": f"Bearer {self.key}"}) as r:
            if r.status == 200:
                data = await r.json(content_type=None)
                if isinstance(data, dict):
                    self.board = data

    async def step(self, http, drv: Driver) -> None:
        now = time.monotonic()
        live = drv.live_payload()
        lap = drv.ready_laps[0] if drv.ready_laps else None
        if lap and now - lap["ready"] > LAP_DEADLINE:
            drv.ready_laps.pop(0)
            self.say(f"  lap {lap['label']} not sent: couldn't reach the leaderboard in time")
            return
        # a lap goes right after a live update that shows the car past the line
        if lap and self.last_live > lap["ready"]:
            status, data = await self.post(http, "lap", lap["payload"])
            if status == 200:
                drv.ready_laps.pop(0)
                if data.get("status") == "accepted":
                    self.say(f"  lap {lap['label']} sent to the leaderboard")
                else:
                    self.say(f"  lap {lap['label']} not counted: {str(data.get('reason') or 'rejected')[:80]}")
            elif status == 403 and data.get("error") == "account":
                raise SystemExit(ACCOUNT_MSG)
            elif status in (413, 422) and "trace" in lap["payload"]:
                # the host's viewer service hasn't been updated for full traces yet:
                # send the lap again without it, so it still counts
                lap["payload"].pop("trace")
            elif status in (401, 403, 413, 422):
                drv.ready_laps.pop(0)
                self.say(f"  lap {lap['label']} refused ({status})")
            else:
                lap["tries"] += 1
            return
        if live is None:
            return
        every = LIVE_EVERY if live["on_track"] else LIVE_EVERY_PITS
        due = now - self.last_live >= every or (lap and now - self.last_live >= MIN_LIVE_GAP)
        if not due:
            return
        status, data = await self.post(http, "live", live)
        if status == 403 and data.get("error") == "account":
            raise SystemExit(ACCOUNT_MSG)
        if status == 200:
            self.last_live = now
            self._status(True)
        elif status == 401:
            raise SystemExit("Your key isn't accepted any more. Ask the host for a new one, then run "
                             "SimNightRemote.exe --replace-key")
        elif status == 403:
            self._status(False, "the host has paused drivers from home")
        elif status == 429:
            self.last_live = now
        else:
            self._status(False, f"HTTP {status}")


async def whoami(url: str, key: str) -> tuple[int, dict]:
    import aiohttp
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as http:
        async with http.get(f"{url.rstrip('/')}/api/driver/me",
                            headers={"Authorization": f"Bearer {key}"}) as r:
            try:
                data = await r.json(content_type=None)
            except Exception:
                data = {}
            return r.status, data if isinstance(data, dict) else {}


async def run_loop(drv: Driver, sender: Sender, seconds: float | None = None,
                   stop: threading.Event | None = None) -> None:
    import aiohttp
    start = time.monotonic()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as http:
        next_send = 0.0
        while (seconds is None or time.monotonic() - start < seconds) and not (stop and stop.is_set()):
            drv.tick()
            for n in drv.notes:
                sender.say("  " + n)
            drv.notes.clear()
            now = time.monotonic()
            if now >= next_send:
                next_send = now + 0.25
                drv.ui = drv.ui_state()
                try:
                    await sender.step(http, drv)
                    await sender.fetch_board(http)
                except SystemExit:
                    raise
                except Exception as e:      # offline: carry on quietly, iRacing comes first
                    sender._status(False, type(e).__name__)
            await asyncio.sleep(1 / 30)


# ------------------------------------------------------------------ setup
def ask_url(cfg: dict) -> str:
    while True:
        url = input("Paste the leaderboard address the host gave you (starts with https://): ").strip()
        if url.startswith("https://") and "." in url and " " not in url:
            url = url.split("/v/")[0].rstrip("/")     # never keep a viewer link here
            cfg["url"] = url
            save_config(cfg)
            return url
        print("  That doesn't look right. It should start with https://")


def ask_key() -> str:
    while True:
        key = getpass.getpass("Paste your driver key (it won't show as you paste): ").strip()
        if KEY_RE.match(key):
            if credstore.write(CRED_TARGET, "simnight-remote", key):
                print("  Key saved in Windows Credential Manager.")
            else:
                print("  Couldn't save the key in Windows Credential Manager; using it for this run only.")
            return key
        print("  That isn't a driver key. It starts with snr_ and is 68 characters long.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="SimNightRemote", description="Send your laps to the host's leaderboard")
    ap.add_argument("--replace-key", action="store_true", help="paste a new key from the host")
    ap.add_argument("--forget-key", action="store_true", help="remove your key from this PC")
    ap.add_argument("--url", help="leaderboard address (saved for next time)")
    ap.add_argument("--demo", action="store_true", help="use a pretend car instead of iRacing")
    ap.add_argument("--demo-speed", type=float, default=1.0, help=argparse.SUPPRESS)
    ap.add_argument("--dry-run", action="store_true", help="print what would be sent; send nothing")
    ap.add_argument("--seconds", type=float, help="stop after this many seconds")
    ap.add_argument("--no-window", action="store_true", help="don't open the rig window (console only)")
    ap.add_argument("--wait", action="store_true", help="wait quietly until iRacing is running, then start")
    ap.add_argument("--auto", dest="wait", action="store_true", help=argparse.SUPPRESS)   # what v0.1.7's helper passes
    ap.add_argument("--coach", action="store_true", help="switch the live coach on at the start (it's off otherwise)")
    ap.add_argument("--voice-check", action="store_true", help="check that the coach's natural voice works, then stop")
    ap.add_argument("--version", action="store_true")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if args.version:
        print(f"SimNight Remote {VERSION}")
        return 0
    if args.voice_check:
        from simnight.speech import check
        return check()
    if args.forget_key:
        credstore.delete(CRED_TARGET)
        print("Key removed from this PC.")
        return 0
    if args.demo and not args.dry_run:
        print("Demo laps aren't real, so --demo only works with --dry-run.")
        return 1

    print(f"SimNight Remote {VERSION}. Keep this window open while you race; close it to stop.")
    cfg = load_config()
    if args.url:
        cfg["url"] = args.url.strip().rstrip("/")
        save_config(cfg)
    url, key, me_name, source = cfg.get("url", ""), None, None, None
    if not args.dry_run:
        key = None if args.replace_key else read_key()
        if args.wait and not (key and url.startswith("https://")):
            raise SystemExit("SimNight Remote isn't set up yet. Double-click SimNightRemote.exe once to "
                             "add the leaderboard address and your key.")
        if args.wait and sys.platform == "win32":
            from simnight.telemetry.iracing import IRacingSource
            source = IRacingSource(COACH_VARS)
            lower_priority()
            launch.wait_for_sim(source)
        if not launch.claim(APP):               # two copies would send every lap twice
            if args.wait:
                return 0                        # already opened by hand
            raise SystemExit("SimNight Remote is already open. Look for its window on the taskbar.")
        if not url.startswith("https://"):
            url = ask_url(cfg)
        if not key:
            key = ask_key()
        try:
            status, me = asyncio.run(whoami(url, key))
        except Exception as e:
            status, me = 0, {}
            print(f"  Can't reach the leaderboard right now ({type(e).__name__}). I'll keep trying while you drive.")
        if status == 401:
            raise SystemExit("The leaderboard doesn't recognise your key. Ask the host for a new one and run "
                             "SimNightRemote.exe --replace-key")
        if status == 403:
            print("  The host has paused drivers from home for now. I'll keep trying.")
        if status == 200:
            me_name = str(me.get("name") or "")[:24] or None
            print(f"  Driving as: {me_name}")

    lower_priority()                              # never take CPU time from iRacing
    if args.demo:
        from simnight.telemetry.demo import DemoSource
        source = DemoSource(seed=3, speed=args.demo_speed)
    else:
        if sys.platform != "win32":
            print("iRacing only runs on Windows. Use --demo --dry-run to try the app.")
            return 1
        if source is None:
            from simnight.telemetry.iracing import IRacingSource
            source = IRacingSource(COACH_VARS)
    drv = Driver(source, key, Coaching(load_config, save_config))
    if args.coach:
        drv.coaching.press()
    if sys.platform == "win32" and not args.demo:
        from .hotkey import start as start_hotkey
        start_hotkey(drv.coaching.press)
    sender = Sender(url, key, dry_run=args.dry_run)
    if args.no_window:
        try:
            asyncio.run(run_loop(drv, sender, args.seconds))
        except KeyboardInterrupt:
            print("Bye!")
        return 0
    # The rig window runs on the main thread; telemetry and sending on another.
    stop, failed = threading.Event(), []

    def worker():
        try:
            asyncio.run(run_loop(drv, sender, args.seconds, stop))
        except SystemExit as e:
            failed.append(str(e.code))
            sender.say(str(e.code))
        except Exception as e:
            failed.append(repr(e))
        finally:
            stop.set()
    t = threading.Thread(target=worker, name="telemetry", daemon=True)
    t.start()
    from .window import RigWindow
    RigWindow(drv, sender, me_name, stop, load_config, save_config, show=args.wait).run()
    stop.set()
    t.join(timeout=3)
    if failed:
        raise SystemExit(failed[0])
    return 0


def run() -> int:
    """Entry for the packaged exe: keep the window open if something fails."""
    try:
        return main()
    except SystemExit as e:
        if e.code in (None, 0):
            raise
        text = e.code if isinstance(e.code, str) else f"Exited with code {e.code}"
        print(text)
        launch.pause("SimNight Remote", text)
        return 1
    except Exception as e:
        import traceback
        traceback.print_exc()
        launch.pause("SimNight Remote", f"SimNight Remote stopped: {type(e).__name__}: {e}")
        return 1
