"""The live coach in the friends' app: one driver, their own laps, nothing sent."""
import ast
import pathlib
import time

from simnight.telemetry.demo import DemoSource
from simnight_remote.app import Driver
from simnight_remote.coaching import COACH_VARS, KEEP, LATEST, Coaching


class Voice:
    available, busy, speaker = True, False, None

    def __init__(self): self.said = []
    def say(self, text): self.said.append(text); return True
    def ready(self, text): return True
    def prepare(self, lines): pass
    def rest(self): pass
    def stop(self): pass
    def seconds(self, text): return 1.0


def rig(tmp_path, seed=3, cfg=None):
    cfg = {} if cfg is None else cfg
    src = DemoSource(seed=seed)

    def poll():
        src.step(1 / 30)
        return src.snapshot()
    src.poll = poll
    c = Coaching(lambda: dict(cfg), lambda new: (cfg.clear(), cfg.update(new)), voice=Voice(), folder=tmp_path)
    return Driver(src, "snr_" + "1" * 64, c), c, cfg


def drive(drv, seconds):
    for _ in range(seconds * 30):
        drv.tick()


def test_off_until_switched_on_then_coaches_from_your_own_laps(tmp_path, capsys):
    drv, c, cfg = rig(tmp_path)
    drive(drv, 300)
    assert not c.coach.on and not c.coach.voice.said and not drv.ui_state()["coach"]["on"]
    c.press()
    drive(drv, 450)
    ui = drv.ui_state()["coach"]
    assert ui["on"] and ui["ready"] and ui["laps"] >= 3 and ui["work"]
    assert all({"n", "title", "how", "loss"} <= set(w) for w in ui["work"])
    assert c.coach.voice.said[0] == c.coach.HELLO and "whenever you need" not in c.coach.HELLO
    assert len(c.coach.voice.said) > 3
    assert c.coach.opts["engineer"] == "off" and c.coach.listener is None
    assert not any("fuel" in s or "tyre" in s and "stop" in s for s in c.coach.voice.said)
    c.press()
    drive(drv, 1)
    assert not drv.ui_state()["coach"]["on"]
    assert "! coach" not in capsys.readouterr().out

    # your laps are kept for next time
    for _ in range(50):
        if list(tmp_path.glob("*.json.gz")):
            break
        time.sleep(0.1)
    time.sleep(0.3)
    best = min(l["lap_time"] for l in c.laps.laps)
    assert len(c.laps.laps) <= KEEP + LATEST
    drv2, c2, _ = rig(tmp_path, seed=9)
    c2.press()
    drive(drv2, 2)
    assert drv2.ui_state()["coach"]["ready"] and c2.laps.laps[0]["lap_time"] == best
    # and the first tips come from them, not from three new ones
    assert len(c2.coach.recent) >= 3 and all(r["old"] for r in c2.coach.recent) and any(p["hist"] for p in c2.coach.plan)


def test_first_time_at_a_track_she_says_what_she_needs(tmp_path):
    drv, c, _ = rig(tmp_path)
    drive(drv, 1)
    c.press()
    drive(drv, 1)
    assert "three laps" in c.coach.voice.said[0] and "0 of 3" in drv.ui_state()["coach"]["status"]


def test_what_worked_is_kept_out_of_the_settings_file(tmp_path):
    drv, c, cfg = rig(tmp_path)
    drive(drv, 1)
    c.coach.act({"do": "detail", "level": "brief"})
    assert "notebook" not in str(cfg) and (tmp_path / "notebook.json").exists()
    _, c2, _ = rig(tmp_path)
    assert c2.coach.book.detail == "brief"


def test_nothing_about_the_coach_is_sent(tmp_path):
    drv, c, _ = rig(tmp_path)
    c.press()
    drive(drv, 200)
    plain = Driver(drv.source, "snr_" + "1" * 64)
    drive(plain, 200)
    assert set(drv.live_payload()) == set(plain.live_payload())
    assert set(drv.ready_laps[0]["payload"]) == set(plain.ready_laps[0]["payload"])


def test_a_fault_in_the_coach_never_costs_a_lap(tmp_path, capsys):
    drv, c, _ = rig(tmp_path)

    def broken(*a):
        raise RuntimeError("x")
    c.coach.tick = c.coach.on_lap = broken
    drive(drv, 200)
    assert drv.ready_laps and capsys.readouterr().out.count("! coach") == 1


def test_damaged_laps_file(tmp_path):
    (tmp_path / "car9101-track90001.json.gz").write_bytes(b"not gzip")
    drv, c, _ = rig(tmp_path)
    drive(drv, 2)
    assert c.laps.laps == []


def test_voice_choice_is_remembered(tmp_path):
    drv, c, cfg = rig(tmp_path)
    cfg["url"] = "https://x"
    c.next_voice()
    drive(drv, 1)
    assert not drv.ui_state()["coach"]["voice"] and cfg["url"] == "https://x"
    drv, c, _ = rig(tmp_path, cfg=cfg)
    drive(drv, 1)
    assert not drv.ui_state()["coach"]["voice"] and not c.coach.on


def test_only_your_own_car_is_read_and_there_is_no_microphone():
    assert not [v for v in COACH_VARS if v.startswith("CarIdx")]
    root = pathlib.Path(__file__).parent.parent
    for f in [*root.glob("simnight_remote/*.py"), root / "simnight" / "coach.py"]:
        names = {a.name for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))) if isinstance(n, ast.Import) for a in n.names}
        assert "sounddevice" not in names and "pynput" not in names
    assert "sounddevice" not in (root / "requirements.txt").read_text()
