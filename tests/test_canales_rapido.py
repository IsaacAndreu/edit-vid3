"""«Canales» with the queue running: /api/canales took 9-36 s and was kept 30 s (21-12: a partner saw the page empty).
Its last answer now goes out at once for half an hour, also after a POST, while a new one is built behind; the
owner's is built when the studio starts."""

from __future__ import annotations

import threading
import time

from pipeline import web


def _slow(monkeypatch, delay=0.4, fail_after=None):
    calls: list[tuple] = []

    def health(root, mine=None):
        time.sleep(delay)
        calls.append((str(root), tuple(mine) if mine is not None else None))
        if fail_after is not None and sum(1 for c in calls if c[0] == str(root)) > fail_after:
            raise OSError("work/ a medio escribir")
        n = sum(1 for c in calls if c[0] == str(root))     # per root: a POST rebuilds the other tests' pages too
        return {"channels": [{"channel": c} for c in (mine or ["aviacion", "atletismo", "gimnasia"])], "n": n}

    monkeypatch.setattr(web, "channels_health", health)
    return calls


def test_after_the_fresh_minute_the_old_answer_goes_out_at_once(monkeypatch, tmp_path):
    calls = _slow(monkeypatch)
    monkeypatch.setattr(web, "CHANNELS_FRESH", 0)
    assert web.channels_live(tmp_path)["n"] == 1                       # nothing yet: the first one waits
    t0 = time.monotonic()
    assert web.channels_live(tmp_path)["n"] == 1 and time.monotonic() - t0 < 0.2
    time.sleep(0.6)
    assert web.channels_live(tmp_path)["n"] == 2 and calls.count((str(tmp_path), None)) == 2   # rebuilt behind, once


def test_a_post_does_not_make_the_next_visit_wait(monkeypatch, tmp_path):
    _slow(monkeypatch)
    assert web.channels_live(tmp_path)["n"] == 1
    web.live_changed()                                                 # a partner saved something
    t0 = time.monotonic()
    assert web.channels_live(tmp_path)["n"] == 1 and time.monotonic() - t0 < 0.2
    time.sleep(0.6)
    assert web.channels_live(tmp_path)["n"] == 2


def test_a_failed_rebuild_keeps_the_last_answer(monkeypatch, tmp_path):
    _slow(monkeypatch, delay=0.05, fail_after=1)
    monkeypatch.setattr(web, "CHANNELS_FRESH", 0)
    first = web.channels_live(tmp_path)
    for _ in range(3):
        assert web.channels_live(tmp_path) == first
        time.sleep(0.1)


def test_a_partner_has_their_own_answer(monkeypatch, tmp_path):
    _slow(monkeypatch, delay=0.05)
    owner = web.channels_live(tmp_path)
    partner = web.channels_live(tmp_path, ["atletismo"])
    assert [c["channel"] for c in partner["channels"]] == ["atletismo"] and len(owner["channels"]) == 3


def test_the_studio_builds_it_as_it_starts(monkeypatch, tmp_path):
    calls = _slow(monkeypatch, delay=0.3)
    web.warm_channels(tmp_path)
    time.sleep(0.5)
    t0 = time.monotonic()
    assert web.channels_live(tmp_path)["n"] == 1 and time.monotonic() - t0 < 0.2
    monkeypatch.setattr(web, "channels_health", lambda root, mine=None: 1 / 0)
    web.warm_channels(tmp_path / "otro")                               # never raises
    time.sleep(0.1)
    assert threading.active_count() >= 1


def test_both_routes_and_the_server_use_it():
    import inspect

    source = inspect.getsource(web)
    assert source.count("channels_live(root") >= 2 and 'cached(f"canales' not in source
    assert "warm_channels(root)" in inspect.getsource(web.serve)
