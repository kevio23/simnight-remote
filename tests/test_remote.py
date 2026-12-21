import json

import pytest

from simnight import setups
from simnight.recorder import Recorder
from simnight.telemetry.demo import DemoSource
from simnight_remote.app import TRACE_POINTS, Driver, account_tag


def demo_driver(seconds):
    src = DemoSource(seed=3)

    def poll():
        src.step(1 / 60)
        return src.snapshot()
    src.poll = poll
    drv = Driver(src, "snr_" + "1" * 64)
    for _ in range(int(seconds / (1 / 60))):
        drv.tick()
    return src, drv


@pytest.mark.parametrize("setup,changed,ok", [
    ({"load_type": "fixed", "modified": False, "fixed_session": True}, False, True),
    ({"load_type": "iracing", "modified": False, "fixed_session": False}, False, True),
    ({"load_type": "iracing", "modified": True, "fixed_session": False}, False, False),
    ({"load_type": "user", "modified": False, "fixed_session": False}, False, False),
    ({"load_type": "iracing", "modified": False, "fixed_session": False}, True, False),
    (None, False, False),
])
def test_setup_rule(setup, changed, ok):
    assert setups.check(setup, changed)[0] is ok


def test_setup_change_mid_lap_is_noticed():
    src = DemoSource(seed=5)
    found = []
    rec = Recorder(found.append)
    for i in range(int(260 / (1 / 60))):
        src.step(1 / 60)
        if i == int(150 / (1 / 60)):
            src.setup = {"load_type": "user", "modified": False, "fixed_session": False}
        rec.feed(src.snapshot(), src.session())
    assert found[0]["setup_changed"] is False
    assert any(l["setup_changed"] for l in found[1:])


def test_payloads_hold_only_the_fixed_fields():
    _, drv = demo_driver(200)
    live = drv.live_payload()
    assert set(live) == {"v", "on_track", "track_id", "track", "car_id", "car", "lap", "pct", "lap_time",
                         "last", "best", "delta", "speed", "gear", "pit", "valid", "setup_ok", "acct"}
    lap = drv.ready_laps[0]["payload"]
    assert len(lap["speed"]) == TRACE_POINTS and abs(sum(lap["sectors"]) - lap["lap_time"]) < 0.01
    body = json.dumps([live, lap])
    assert "100001" not in body          # the demo's account number is never sent
    tr = lap["trace"]                    # the full telemetry trace, for the host's coaching screens
    assert set(tr) == {"t", "speed", "throttle", "brake", "gear", "steer", "x", "y"}
    assert all(len(v) == 1001 for v in tr.values()) and abs(tr["t"][-1] - lap["lap_time"]) < 0.001
    assert len(json.dumps(lap)) < 96 * 1024


def test_lap_resent_without_trace_for_an_older_viewer_service():
    import asyncio
    import time
    from simnight_remote.app import Sender

    class Drv:
        ready_laps = [{"payload": {"lap_time": 90.0, "trace": {"t": [0]}}, "ready": time.monotonic() - 1,
                       "tries": 0, "label": "1:30.000"}]
        def live_payload(self): return None

    sent, replies = [], [(413, {}), (200, {"status": "accepted"})]
    snd = Sender("https://x.workers.dev", "snr_" + "1" * 64)
    snd.last_live = time.monotonic()

    async def post(http, path, body):
        sent.append(dict(body))
        return replies.pop(0)
    snd.post = post
    drv = Drv()
    asyncio.run(snd.step(None, drv))
    asyncio.run(snd.step(None, drv))
    assert "trace" in sent[0] and "trace" not in sent[1] and drv.ready_laps == []


def test_account_fingerprint():
    key = "snr_" + "1" * 64
    tag = account_tag(key, 845527)
    assert len(tag) == 64 and tag == account_tag(key, "845527")
    assert tag != account_tag(key, 845528) and tag != account_tag("snr_" + "2" * 64, 845527)
    assert account_tag(key, None) is None


def test_rig_window_state():
    _, drv = demo_driver(200)
    u = drv.ui_state()
    assert u["connected"] and u["setup_ok"] is True and u["last"] is not None


def test_window_picks_their_head_to_head():
    pytest.importorskip("tkinter")
    from types import SimpleNamespace
    from simnight_remote.window import RigWindow
    a = {"track_id": 1, "drivers": [{"name": "Kev"}, {"name": "Ash"}]}
    b = {"track_id": 2, "drivers": [{"name": "Kev"}, {"name": "Sam"}]}
    c = {"track_id": 2, "drivers": [{"name": "Jess"}, {"name": "Ash"}]}
    fake = SimpleNamespace(me="Jess", sender=SimpleNamespace(board={"snapshot": {"h2h": [a, b, c]}}))
    assert RigWindow.pick_h2h(fake, {"track_id": 2}) is c
    assert RigWindow.pick_h2h(fake, {"track_id": 1}) is a
    assert RigWindow.pick_h2h(fake, {"track_id": 9}) is c
    fake.sender.board = {}
    assert RigWindow.pick_h2h(fake, {"track_id": 1}) is None
