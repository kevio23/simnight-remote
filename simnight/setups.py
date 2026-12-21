"""Which car setups count for the leaderboard.

iRacing reports the loaded setup in its session info (official telemetry SDK):

    WeekendInfo.WeekendOptions.IsFixedSetup   1 = the session forces a fixed setup
    DriverInfo.DriverSetupLoadTypeName        where the setup came from:
                                              "fixed"    the session's fixed setup
                                              "iracing"  one of iRacing's own setups
                                              "baseline" iRacing's default setup
                                              "user"     a personal setup file
    DriverInfo.DriverSetupIsModified          1 = changed since it was loaded

A modified iRacing setup shows up either as DriverSetupIsModified 1 or, once
it's saved, as a "user" setup. Either way it doesn't count. Adjustments made
from the cockpit while driving (brake bias, traction control and so on) are
allowed, as in iRacing's own fixed-setup series.
"""
from __future__ import annotations

IRACING_MADE = ("fixed", "iracing")


def read_setup(info: dict | None) -> dict | None:
    """The setup fields from iRacing's session info, or None if missing."""
    if not info:
        return None
    di = info.get("DriverInfo") or {}
    opts = (info.get("WeekendInfo") or {}).get("WeekendOptions") or {}
    load_type = di.get("DriverSetupLoadTypeName")
    if load_type is None:
        return None
    return {
        "load_type": str(load_type).strip().lower()[:12],
        "modified": bool(_int(di.get("DriverSetupIsModified"))),
        "fixed_session": bool(_int(opts.get("IsFixedSetup"))),
    }


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def check(setup: dict | None, changed: bool = False, allow_baseline: bool = True) -> tuple[bool, str]:
    """(counts, reason). The reason is shown when a lap doesn't count."""
    if changed:
        return False, "setup changed during the lap"
    if not setup:
        return False, "setup unknown"
    if setup.get("modified"):
        return False, "iRacing setup was changed"
    lt = setup.get("load_type") or ""
    if setup.get("fixed_session") or lt in IRACING_MADE:
        return True, ""
    if lt == "baseline":
        return (True, "") if allow_baseline else (False, "baseline setup")
    if lt == "user":
        return False, "personal setup"
    return False, f"setup type '{lt or '?'}'"
