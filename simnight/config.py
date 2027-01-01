"""Settings, stored in config.json in the data folder (created on first run).

The data folder (drivers, laps, settings) lives in a fixed place on the PC,
not next to SimNight.exe, so unzipping a new version or moving the app
folder never loses anything:
    %LOCALAPPDATA%\\SimNight\\data      (when running SimNight.exe)
    <repo>/data                         (when running from source)
Set the SIMNIGHT_DATA environment variable to use another folder.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))   # running as SimNight.exe
if FROZEN:
    ROOT = Path(sys.executable).resolve().parent
    WEB_DIR = Path(getattr(sys, "_MEIPASS", ROOT)) / "web"
else:
    ROOT = Path(__file__).resolve().parent.parent
    WEB_DIR = ROOT / "web"


def _data_dir() -> Path:
    if os.environ.get("SIMNIGHT_DATA"):
        return Path(os.environ["SIMNIGHT_DATA"])
    if FROZEN and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "SimNight" / "data"
    return ROOT / "data"


DATA_DIR = _data_dir()
# Where older versions kept their data: a "data" folder beside the exe.
LEGACY_DATA_DIR = ROOT / "data"

DEFAULTS = {
    "event_name": "SHED GP",
    "event_tagline": "WALL OF SPEED",
    "port": 8770,
    # Phones need this PIN to change drivers or laps. Made up on first run.
    # Change it here any time (restart the app). Blank = no PIN.
    "host_pin": None,
    # Run below iRacing's priority so the app never slows the sim down.
    "below_normal_priority": True,
    "accent": "#FFB020",
    "hotkeys": {
        "next_driver": "<ctrl>+<alt>+n",
        "prev_driver": "<ctrl>+<alt>+p",
        "tv_next_view": "<ctrl>+<alt>+v",
        "coach": "<ctrl>+<alt>+c",       # live coach on or off
        "talk": "<ctrl>+<alt>+t",        # talk to the engineer: once to start, again to stop
    },
    "wheel": {
        "enabled": True,
        # Part of the device name, e.g. "GT3-PRO" (Racebox button box) or
        # "Podium". Blank = any device. Find names/numbers with --learn-buttons.
        "device_name_contains": "",
        "next_driver_button": None,
        "prev_driver_button": None,
        "coach_button": None,            # live coach on or off
        # Hold to talk to the engineer. Easiest set from the Host page.
        "talk_button": None,
        "talk_device": "",
    },
    # Extra [class_id, regex] pairs checked before the built-in rules.
    "extra_class_rules": [],
    # Laps slower than this % of the driver's session best are ignored for
    # consistency (out-laps after a spin, traffic, etc).
    "consistency_cutoff_pct": 107,
    "tv": {"auto_rotate_seconds": 25},
    # Optional live cockpit view in the corner of the TV's Live screen. It copies
    # part of the main screen ~10 times a second while the TV shows it, home
    # network only. crop = [left, top, width, height] as fractions of the screen.
    "cockpit_feed": {"enabled": False, "monitor": 1, "crop": [0, 0, 1, 1],
                     "width": 640, "fps": 10, "quality": 60},
    # Optional read-only page for friends away from home (see cloud/README.md).
    # The PC only pushes OUT over HTTPS; nothing from the internet can reach it.
    # The write key lives in Windows Credential Manager, never in this file.
    "cloud": {"enabled": False, "url": "", "push_seconds": 2},
    # Only laps on an unchanged iRacing setup count for the clean board: the
    # session's fixed setup or one of iRacing's own setups. Personal or changed
    # setups are shown as "doesn't count". Set count_baseline_setup to false
    # to also exclude iRacing's default "baseline" setup.
    "fixed_setup_only": True,
    "count_baseline_setup": True,
    # Friends driving on their own rigs at home (needs "cloud" above). Each
    # friend gets their own key from the Host page. false = every key stops working.
    "remote_drivers": {"enabled": False},
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: Path | None = None) -> dict:
    path = path or DATA_DIR / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    user = {}
    if path.exists():
        try:
            user = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            print(f"! config.json is not valid JSON ({e}); using defaults")
    cfg = _merge(DEFAULTS, user)
    new_pin = cfg.get("host_pin") is None
    if new_pin:
        import secrets
        cfg["host_pin"] = user["host_pin"] = f"{secrets.randbelow(10**6):06d}"
    if not path.exists():
        path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    elif new_pin and user:          # older config.json: add the PIN, keep the rest
        path.write_text(json.dumps(user, indent=2), encoding="utf-8")
    cfg["_path"] = str(path)
    return cfg


def save(cfg: dict) -> None:
    path = Path(cfg.get("_path") or DATA_DIR / "config.json")
    clean = {k: v for k, v in cfg.items() if not k.startswith("_")}
    path.write_text(json.dumps(clean, indent=2), encoding="utf-8")
