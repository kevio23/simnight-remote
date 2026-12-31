from simnight.launch import claim, wait_for_sim


def test_waits_until_iracing_is_there():
    replies, naps = [None, None, {"Speed": 0}], []

    class Source:
        def poll(self):
            return replies.pop(0)
    wait_for_sim(Source(), every=2, sleep=naps.append)
    assert naps == [2, 2] and replies == []


def test_only_one_copy_at_a_time():
    import sys
    assert claim("SimNightTest") is True
    assert claim("SimNightTest") is (sys.platform != "win32")
