"""An exit IP that answered serves the next videos too; a refused one is for nobody, and a video is not lost because
the IPs it got were bad (29-12, pipeline/sonda_bots.py: the answer is the IP's)."""

from __future__ import annotations

import json
import time

import pytest

from pipeline.sourcing.proxy_sessions import GOOD_FILE, ProxySessions
from tests.test_hls_local import _source

BOT = "Sign in to confirm you're not a bot"


def vid(n):
    return f"video{n:06d}"


def _sessions(path, **kw):
    return ProxySessions(path, **{"max_videos": 3, **kw})


def test_a_good_ip_is_shared_up_to_its_limit_and_across_processes(tmp_path):
    one = _sessions(tmp_path)
    good = one.session_id(vid(1))
    assert one.session_id(vid(2)) != good                    # nothing known of it yet
    one.answered(vid(1))
    other = _sessions(tmp_path)
    assert other.session_id(vid(3)) == other.session_id(vid(4)) == good
    assert other.session_id(vid(5)) != good                  # three videos already
    assert other.matches(vid(3), good)                       # its links belong to that IP


def test_a_refused_ip_goes_to_nobody_else_even_if_a_late_answer_arrives(tmp_path):
    s = _sessions(tmp_path)
    bad = s.session_id(vid(1))
    s.answered(vid(1))
    assert s.session_id(vid(2)) == bad
    assert s.rotate(vid(2), bad=True, bot=True) != bad
    s.answered(vid(1))
    _sessions(tmp_path).answered(vid(1))
    assert s.session_id(vid(3)) != bad


def test_an_ip_about_to_run_out_is_not_handed_out(tmp_path):
    s = _sessions(tmp_path)
    good = s.session_id(vid(1))
    s.answered(vid(1))
    rows = json.loads((tmp_path / GOOD_FILE).read_text())
    rows[good]["started"] = time.time() - 20 * 60
    (tmp_path / GOOD_FILE).write_text(json.dumps(rows))
    assert s.session_id(vid(2)) != good
    s.answered(vid(2))
    assert s.session_id(vid(3)) == s.session_id(vid(2))


def test_more_ips_only_while_none_known_to_be_good_refused_the_video(tmp_path):
    s = _sessions(tmp_path)
    s.session_id(vid(1))
    assert [bool(s.rotate(vid(1), bad=True, bot=True)) for _ in range(5)] == [True] * 4 + [False]
    s.session_id(vid(2))
    s.answered(vid(2))
    s.session_id(vid(3))                                     # leaves from a good IP and is refused: it is the video
    assert [bool(s.rotate(vid(3), bad=True, bot=True)) for _ in range(3)] == [True, True, False]


def test_with_one_video_per_ip_it_is_as_before(tmp_path):
    s = ProxySessions(tmp_path)
    s.session_id(vid(1))
    s.answered(vid(1))
    assert s.session_id(vid(2)) != s.session_id(vid(1)) and not (tmp_path / GOOD_FILE).exists()
    assert [bool(s.rotate(vid(1), bad=True, bot=True)) for _ in range(3)] == [True, True, False]


@pytest.fixture
def yt(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    monkeypatch.setattr("time.sleep", lambda s: None)
    return _source(tmp_path)


def test_after_bad_ips_the_video_is_kept_and_the_next_ones_take_the_good_one(yt):
    asked = []

    def ask(refused=0):
        tries = []

        def fn():
            tries.append(1)
            asked.append(yt.sessions.session_id(yt._session_key()))
            if len(tries) <= refused:
                raise RuntimeError(BOT)
            return "ok"

        return fn

    yt._local.video_id = vid(1)
    assert yt._call("metadata", ask(refused=4)) == "ok"       # four refused IPs: before, dropped at the third
    good = asked[-1]
    assert len(set(asked)) == 5
    for n in (2, 3):
        yt._local.video_id = vid(n)
        assert yt._call("metadata", ask()) == "ok" and asked[-1] == good


def test_a_search_does_not_make_an_ip_good(yt):
    yt._local.video_id = None
    yt._call("search", lambda: "ok")
    used = yt.sessions.session_id("search")
    yt._local.video_id = vid(1)
    assert yt.sessions.session_id(yt._session_key()) != used


def test_a_good_ip_that_stops_answering_is_retired(yt, monkeypatch):
    monkeypatch.setattr("pipeline.sourcing.youtube.proxy_reachable", lambda *a, **k: True)   # the proxy itself is up
    yt._local.video_id = vid(1)
    yt._call("metadata", lambda: "ok")
    good = yt.sessions.session_id(vid(1))
    yt._local.video_id = vid(2)
    tries = []

    def slow_once():
        tries.append(yt.sessions.session_id(vid(2)))
        if len(tries) == 1:
            raise RuntimeError("The read operation timed out")
        return "ok"

    assert yt._call("metadata", slow_once) == "ok" and tries[0] == good != tries[1]
    assert yt.sessions.session_id(vid(3)) == tries[1]          # the next one takes the one that answered
