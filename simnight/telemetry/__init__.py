"""Telemetry sources. Each source exposes:

    poll() -> dict | None      latest telemetry values (iRacing variable names),
                               or None when the sim isn't running
    session() -> dict | None   parsed session info (track, car, sectors)
    session_version -> int     changes whenever session() changes
"""
from __future__ import annotations

import re

from ..setups import read_setup

# Telemetry variables we read every tick (all exist in iRacing's live feed).
VARS = [
    "SessionTime", "SessionNum", "IsOnTrack", "IsReplayPlaying",
    "Lap", "LapCompleted", "LapDistPct", "LapCurrentLapTime", "LapLastLapTime",
    "Speed", "Throttle", "Brake", "Gear", "SteeringWheelAngle",
    "Yaw", "VelocityX", "VelocityY",
    "PlayerTrackSurface", "OnPitRoad", "PlayerCarMyIncidentCount",
]

OFF_TRACK = 0   # irsdk TrkLoc.off_track


def _tank_litres(di: dict) -> float | None:
    size, share = di.get("DriverCarFuelMaxLtr"), di.get("DriverCarMaxFuelPct")
    if not isinstance(size, (int, float)) or size <= 0:
        return None
    return round(size * (share if isinstance(share, (int, float)) and 0 < share <= 1 else 1), 1)


def describe_field(info: dict | None) -> dict:
    """The other cars in the session, by iRacing's car slot: only whether each is
    in your class and the same car. No names or account details."""
    di = (info or {}).get("DriverInfo") or {}
    cars = {d.get("CarIdx"): d for d in di.get("Drivers") or []}
    me = cars.get(di.get("DriverCarIdx"))
    if not me:
        return {}
    return {i: {"same_class": d.get("CarClassID") == me.get("CarClassID"), "same_car": d.get("CarID") == me.get("CarID")}
            for i, d in cars.items()
            if isinstance(i, int) and d is not me and not d.get("CarIsPaceCar") and not d.get("IsSpectator")}


def describe_session(info: dict | None) -> dict | None:
    """Pull the bits we need out of iRacing's session info YAML."""
    if not info:
        return None
    wk = info.get("WeekendInfo") or {}
    di = info.get("DriverInfo") or {}
    me_idx = di.get("DriverCarIdx")
    me = None
    for d in di.get("Drivers") or []:
        if d.get("CarIdx") == me_idx:
            me = d
            break
    if me is None or wk.get("TrackID") is None:
        return None
    length_m = None
    m = re.search(r"([\d.]+)\s*(km|mi)", str(wk.get("TrackLength", "")))
    if m:
        length_m = float(m.group(1)) * (1000 if m.group(2) == "km" else 1609.344)
    sectors = [s.get("SectorStartPct") for s in
               ((info.get("SplitTimeInfo") or {}).get("Sectors") or [])
               if isinstance(s.get("SectorStartPct"), (int, float))]
    sessions = (info.get("SessionInfo") or {}).get("Sessions") or []
    return {
        "track_id": int(wk["TrackID"]),
        "track_name": wk.get("TrackDisplayName") or wk.get("TrackName") or "Unknown track",
        "track_config": wk.get("TrackConfigName") or "",
        "track_len_m": length_m,
        "sectors": sectors,
        "car_id": int(me.get("CarID") or 0),
        "car_name": me.get("CarScreenName") or me.get("CarPath") or "Unknown car",
        "car_path": me.get("CarPath") or "",
        "car_class_short": me.get("CarClassShortName") or "",
        # indexed by the SessionNum telemetry value
        "session_types": [str(x.get("SessionType", "")) for x in sessions],
        # which setup is loaded (see setups.py); changes here bump the session
        "setup": read_setup(info),
        # for the coach's fuel sums: what the tank holds in this session, and fuel weight
        "fuel_max_l": _tank_litres(di),
        "fuel_kg_per_l": di.get("DriverCarFuelKgPerLtr"),
        # the iRacing account running the sim. Never stored or sent as-is:
        # the friends' app sends only a keyed fingerprint of it (see simnight_remote)
        "account": di.get("DriverUserID"),
    }
