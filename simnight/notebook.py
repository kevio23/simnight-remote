"""What the engineer remembers about a driver, from one session to the next: what
they've told her, how they like to be coached, and which tips worked where.

Kept in SimNight's own database on this PC, one notebook per driver. It never goes
to the TV, the 4th screen or the hosted page. Deleting a driver deletes it.
"""
from __future__ import annotations

import time

from .analysis import N

MAX_NOTES, MAX_TIPS, MAX_PLACES, NOTE_CHARS = 40, 30, 60, 200
LEVELS = ("brief", "normal", "full")


def key(driver_id: int | None) -> str:
    return f"coach_notebook:{driver_id or 0}"


class Notebook:
    def __init__(self, db, driver_id: int | None):
        self.db, self.driver_id = db, driver_id
        d = db.get_setting(key(driver_id), {}) or {}
        self.notes: list[dict] = d.get("notes") or []       # {"id", "text", "at"}
        self.detail: str = d.get("detail") if d.get("detail") in LEVELS else "normal"
        self.places: dict = d.get("places") or {}           # "car:track" -> what's known there

    def save(self) -> None:
        if len(self.places) > MAX_PLACES:
            for k in sorted(self.places, key=lambda k: self.places[k].get("at", 0))[:-MAX_PLACES]:
                del self.places[k]
        self.db.set_setting(key(self.driver_id), {"notes": self.notes, "detail": self.detail, "places": self.places})

    # ------------------------------------------------------- what they said
    def remember(self, text: str) -> bool:
        text = " ".join(str(text or "").split())[:NOTE_CHARS]
        if not text:
            return False
        self.notes = [n for n in self.notes if n["text"].lower() != text.lower()]
        self.notes.append({"id": max((n["id"] for n in self.notes), default=0) + 1, "text": text, "at": time.time()})
        del self.notes[:-MAX_NOTES]
        self.save()
        return True

    def forget(self, note_id) -> bool:
        left = [n for n in self.notes if n["id"] != note_id]
        gone, self.notes = len(left) < len(self.notes), left
        if gone:
            self.save()
        return gone

    def clear(self) -> None:
        self.notes, self.detail, self.places = [], "normal", {}
        self.save()

    def set_detail(self, level: str) -> bool:
        if level not in LEVELS:
            return False
        self.detail = level
        self.save()
        return True

    # ------------------------------------------- one car at one track. Corners are
    # kept by where they are round the lap, because their numbers can change.
    def place(self, car_id, track_id, car: str = "", track: str = "", make: bool = False) -> dict:
        k = f"{car_id}:{track_id}"
        p = self.places.get(k) or {"car": car, "track": track, "focus": None, "skip": [], "tips": [], "at": 0}
        if make:
            p["at"] = time.time()
            self.places[k] = p
        return p

    @staticmethod
    def add_tip(place: dict, at: float, cue: dict, gain: float | None, verdict: str) -> None:
        """verdict: "worked", "worse" (measured) or "no good" (the driver said so)."""
        place["tips"] = [t for t in place["tips"] if not (t["key"] == cue["key"] and abs(t["pct"] - at) < 0.01)]
        place["tips"].append({"pct": round(at, 4), "key": cue["key"], "tip": cue["short"], "verdict": verdict,
                              "gain": None if gain is None else round(gain, 2), "at": time.time()})
        del place["tips"][:-MAX_TIPS]

    def patterns(self) -> list[str]:
        """Tips that come up in three or more corners anywhere: this driver's habits."""
        seen: dict = {}
        for p in self.places.values():
            for t in p["tips"]:
                seen.setdefault(t["key"], []).append(t)
        out = []
        for ts in sorted(seen.values(), key=len, reverse=True):
            if len(ts) >= 3:
                good = sum(t["verdict"] == "worked" for t in ts)
                out.append(f"\"{ts[-1]['tip']}\" has come up in {len(ts)} corners and helped in {good}")
        return out[:5]


def inside(pct: float, corner: dict) -> bool:
    return corner["start"] <= pct * N < corner["end"]
