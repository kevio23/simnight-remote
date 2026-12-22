import pytest

from simnight import autostart
from simnight.autostart import GONE_AFTER, Trigger, is_iracing


@pytest.mark.parametrize("name,expect", [
    ("iRacingUI.exe", True), ("iRacingSim64DX11.exe", True), ("IRACINGSIM64DX12.EXE", True),
    ("iRacingService64.exe", False), ("iRacingLocalServer64.exe", False),   # not the game being opened
    ("SimNight.exe", False), ("notiRacingUI.exe", False),
])
def test_which_programs_count_as_iracing(name, expect):
    assert is_iracing(name) is expect


def test_opens_once_per_iracing_start():
    t = Trigger()
    assert [t.update(r) for r in (False, True, True, True)] == [False, True, False, False]
    # a short gap (iRacing restarting its window) isn't a new start
    assert [t.update(r) for r in (False, True)] == [False, False]
    for _ in range(GONE_AFTER):
        assert t.update(False) is False
    assert t.update(True) is True


def test_opens_if_iracing_was_already_running():
    assert Trigger().update(True) is True


def test_only_for_the_packaged_app(capsys):
    assert autostart.command("SimNight", "on") == 1
    assert "packaged" in capsys.readouterr().out
    autostart.refresh("SimNight")       # does nothing from source
