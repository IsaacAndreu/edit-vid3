"""A 502 of the proxy's tunnel is asked again once in the same session before rotating; and when several sessions
fail the tunnel one after another, the proxy itself is down: no more rotations are spent on it."""

from __future__ import annotations

import pytest

from pipeline.budget import ProxyDown
from tests.test_hls_local import VIDEO, _source

TUNNEL = "yt-dlp download (HLS): Unable to connect to proxy: Tunnel connection failed: 502 Bad Gateway"


@pytest.fixture
def yt(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    monkeypatch.setattr("time.sleep", lambda s: None)
    source = _source(tmp_path)
    source._local.video_id = VIDEO
    return source


def test_one_502_is_asked_again_in_the_same_session(yt):
    tries = []

    def fn():
        tries.append(yt.sessions.session_id(yt._session_key()))
        if len(tries) == 1:
            raise RuntimeError(TUNNEL)
        return "ok"

    assert yt._call("download (HLS)", fn) == "ok"
    assert len(tries) == 2 and tries[0] == tries[1] and yt.sessions.rotated == 0


def test_a_502_again_in_that_session_rotates(yt):
    tries = []

    def fn():
        tries.append(yt.sessions.session_id(yt._session_key()))
        if len(tries) <= 2:
            raise RuntimeError(TUNNEL)
        return "ok"

    assert yt._call("download (HLS)", fn) == "ok"
    assert tries[0] == tries[1] != tries[2] and yt.sessions.rotated == 1


def test_when_every_session_fails_the_tunnel_the_proxy_is_down(yt):
    def fn():
        raise RuntimeError(TUNNEL)

    with pytest.raises(ProxyDown):
        yt._call("download (HLS)", fn)
    assert yt.sessions.rotated <= 2                       # not every rotation spent on a proxy that is down


def _fails_twice_then(answer):
    tries = []

    def fn():
        tries.append(1)
        if len(tries) <= 2:
            raise RuntimeError(TUNNEL)
        return answer()

    return fn


def test_exit_nodes_that_fail_between_answers_are_not_the_proxy_down(yt):
    """29-12: GYM2027 stopped as «proxy caído o sin saldo» with 26 of its 47 requests answered."""

    for n in range(6):                                    # six sessions fail within the 5 minutes, each then answered
        yt._local.video_id = f"video{n:06d}"
        assert yt._call("metadata", _fails_twice_then(lambda: "ok")) == "ok"


def test_a_refusal_of_youtube_also_says_the_tunnel_opens(yt):
    def bot():
        raise RuntimeError("Sign in to confirm you're not a bot")

    for n in range(4):
        yt._local.video_id = f"video{n:06d}"
        with pytest.raises(RuntimeError) as failed:
            yt._call("metadata", _fails_twice_then(bot))
        assert not isinstance(failed.value, ProxyDown)
