"""Through a residential proxy a bot check or a 429 rotates the video's session; home proxies keep their quarantine."""

import pytest

from pipeline.sourcing.common import SourceUnavailable
from pipeline.sourcing.youtube import RateLimited, YouTubeSource

RESI = "http://user:pass@resi-bridge-eu.rainproxy.io:1111"
HOME = "http://100.64.0.2:8899"
VIDEO = "dQw4w9WgXcQ"
BOT = "ERROR: [youtube] x: Sign in to confirm you're not a bot. Use --cookies-from-browser or --cookies"


def _source(tmp_path, proxy, **cfg):
    return YouTubeSource(root=tmp_path, cache_dir=tmp_path, config={"min_interval": 0, "cookies": "never",
                                                                    "proxy": proxy, "rate_backoff": 0, **cfg})


def test_a_bot_check_rotates_the_videos_session_instead_of_quarantining_the_proxy(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, RESI)
    yt._local.video_id = VIDEO
    first = yt.sessions.session_id(VIDEO)
    seen = []

    def flaky_ip():
        seen.append(yt._ydl().params["proxy"])
        if len(seen) < 3:
            raise RuntimeError(BOT)
        return "ok"

    assert yt._call("metadata", flaky_ip) == "ok"
    assert len(seen) == 3 and len(set(seen)) == 3                       # three connections, three sessions (IPs)
    assert f"session-{first}:" in seen[0] and f"session-{yt.sessions.session_id(VIDEO)}:" in seen[2]
    assert not yt._in_quarantine(0) and yt.blocked is None and not yt.recovering() and not yt.refused(VIDEO)
    yt.close()


def test_after_the_rotations_it_is_the_video_dropped_without_quarantine(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, RESI)
    yt._local.video_id = VIDEO
    calls = []

    def always_bot():
        calls.append(1)
        raise RuntimeError(BOT)

    with pytest.raises(RuntimeError, match="descarta"):
        yt._call("metadata", always_bot)
    # 1 + 2 rotations, + 2 because no IP known to be good was among them (29-12: 3 bad IPs in a row are common)
    assert len(calls) == 5 and yt.refused(VIDEO)
    assert not yt._in_quarantine(0) and yt.blocked is None and not yt.recovering()
    yt._local.video_id = "abcdefghijk"                                  # the proxy is still in service for the rest
    assert yt._call("metadata", lambda: "ok") == "ok"
    yt.close()


def test_a_429_rotates_with_a_pause_and_then_gives_up_without_quarantine(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, RESI, rate_backoff=7)
    yt._local.video_id = VIDEO
    naps = []
    monkeypatch.setattr("pipeline.sourcing.youtube.time.sleep", lambda s: naps.append(s))
    calls = []

    def limited():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("HTTP Error 429: Too Many Requests")
        return "ok"

    assert yt._call("download (HLS)", limited) == "ok" and naps == [7]
    calls.clear()
    with pytest.raises(RateLimited):
        yt._call("download (HLS)", lambda: calls.append(1) or (_ for _ in ()).throw(RuntimeError("HTTP Error 429: Too Many Requests")))
    assert len(calls) == 2 and not yt._in_quarantine(0) and yt.blocked is None   # one rotation left, then dropped
    assert not yt.refused(VIDEO)                                        # a 429 says nothing about the video
    yt.close()


def test_a_home_proxy_keeps_its_quarantine(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, HOME, bot_breaker_videos=1)
    yt._local.video_id = VIDEO
    with pytest.raises((RuntimeError, SourceUnavailable)):
        yt._call("metadata", lambda: (_ for _ in ()).throw(RuntimeError(BOT)))
    assert yt._in_quarantine(0) and yt.sessions.rotated == 0
    yt.close()


def test_a_residential_metadata_proxy_retries_from_another_session(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    monkeypatch.delenv("YOUTUBE_METADATA_PROXY", raising=False)
    yt = YouTubeSource(root=tmp_path, cache_dir=tmp_path, config={"min_interval": 0, "cookies": "never",
                                                                  "metadata_proxy": "http://m:w@gate.example:7000"})
    seen = []

    def extract(url, extra):
        seen.append(yt._ydl(extra).params["proxy"])
        if len(seen) == 1:
            raise RuntimeError(BOT)
        return {"title": "t", "channel": "c", "formats": []}

    monkeypatch.setattr(yt, "_extract", extract)
    yt.info(VIDEO)
    assert len(seen) == 2 and seen[0] != seen[1] and yt.sessions.rotated == 1   # the retry left from another IP
    yt.close()


def test_a_502_on_the_proxy_tunnel_rotates_the_session_instead_of_pausing_the_proxy(tmp_path, monkeypatch):
    from pipeline.sourcing.youtube import tunnel_failure

    assert tunnel_failure("unable to connect to proxy', oserror('tunnel connection failed: 502 bad gateway')") == "502"
    assert tunnel_failure("tunnel connection failed: 407 proxy authentication required") is None
    assert tunnel_failure("http error 403") is None
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, RESI)
    yt._local.video_id = VIDEO
    seen = []

    def dead_node():
        seen.append(yt._ydl().params["proxy"])
        if len(seen) < 3:
            raise RuntimeError("[youtube] x: Unable to download API page: ('Unable to connect to proxy', "
                               "OSError('Tunnel connection failed: 502 Bad Gateway'))")
        return "ok"

    monkeypatch.setattr("time.sleep", lambda s: None)
    assert yt._call("metadata", dead_node) == "ok"
    # the same session once more first (27-11: most 502s pass), then a new one; the proxy never rests
    assert seen[0] == seen[1] != seen[2] and yt.sessions.rotated == 1 and yt._resting[0] == 0.0
    from pipeline.budget import ProxyDown

    calls = []
    yt._local.video_id = "abcdefghijk"
    with pytest.raises(ProxyDown):               # every session fails the tunnel: the proxy is down, this video waits
        yt._call("metadata", lambda: calls.append(1) or (_ for _ in ()).throw(RuntimeError("Tunnel connection failed: 502 Bad Gateway")))
    # three sessions of its own, twice each (29-12: the one before the «ok» above does not count); no quarantine
    assert len(calls) == 6 and not yt._in_quarantine(0)


def test_a_home_proxy_tunnel_failure_still_means_the_proxy_is_down(tmp_path, monkeypatch):
    from pipeline.budget import ProxyDown

    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, HOME)
    monkeypatch.setattr("pipeline.sourcing.youtube.proxy_reachable", lambda proxy, timeout=5.0: True)
    with pytest.raises(ProxyDown):
        yt._call("metadata", lambda: (_ for _ in ()).throw(RuntimeError("Unable to connect to proxy: Tunnel connection failed: 502 Bad Gateway")))


def test_a_refused_video_comes_back_after_hours_through_a_residential_proxy_not_days(tmp_path, monkeypatch):
    import json

    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, RESI)
    yt._refuse(VIDEO)
    assert yt.refused(VIDEO)
    data = json.loads(yt._refused_path().read_text())
    data[VIDEO] -= 4 * 3600                                       # four hours ago: another session may try it
    yt._refused_path().write_text(json.dumps(data))
    yt._refused_cache = None
    assert not yt.refused(VIDEO)
    home = _source(tmp_path / "h", HOME)
    home._refuse(VIDEO)
    data = json.loads(home._refused_path().read_text())
    data[VIDEO] -= 4 * 3600
    home._refused_path().write_text(json.dumps(data))
    home._refused_cache = None
    assert home.refused(VIDEO)                                    # at home the week stays


def test_a_timeout_rotates_the_session_once_through_a_residential_proxy(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    monkeypatch.setattr("pipeline.sourcing.youtube.proxy_reachable", lambda proxy, timeout=5.0: True)   # the proxy is up
    yt = _source(tmp_path, RESI)
    yt._local.video_id = VIDEO
    seen = []

    def slow_ip():
        seen.append(yt._ydl().params["proxy"])
        if len(seen) == 1:
            raise RuntimeError("ERROR: [youtube] x: Unable to download API page: HTTPSConnectionPool(host='www.youtube.com', "
                               "port=443): Read timed out. (read timeout=20)")
        return "ok"

    assert yt._call("metadata", slow_ip) == "ok"
    assert len(seen) == 2 and len(set(seen)) == 2                       # the second try leaves from another IP
    assert yt.sessions.rotated == 1 and not yt.refused(VIDEO)
    calls = []

    def always_slow():
        calls.append(1)
        raise RuntimeError("Read timed out. (read timeout=20)")

    with pytest.raises(RuntimeError, match="timed out"):                 # one rotation, not a loop of them
        yt._call("metadata", always_slow)
    assert len(calls) == 2
    yt.close()


def test_a_video_youtube_refuses_to_proxies_is_dropped_at_the_first_answer(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, RESI)
    yt._local.video_id = VIDEO
    calls = []

    def vpn():
        calls.append(1)
        raise RuntimeError("ERROR: [youtube] x: Unavailable with a VPN or proxy. This channel doesn't make "
                           "regionally-restricted content")

    with pytest.raises(RuntimeError, match="IP de un proxy"):
        yt._call("metadata", vpn)
    assert len(calls) == 1 and yt.refused_why(VIDEO) == "vpn" and yt.sessions.rotated == 0
    with pytest.raises(RuntimeError, match="no se vuelve a pedir"):      # the next shot does not ask again
        yt.info(VIDEO)
    assert len(calls) == 1
    yt.close()


def test_refusals_with_a_reason_keep_the_week_and_old_entries_still_read(tmp_path, monkeypatch):
    import json

    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, RESI)
    yt._refuse(VIDEO, "sin-hls")
    yt._refuse("abcdefghijk")
    data = json.loads(yt._refused_path().read_text())
    data[VIDEO]["at"] -= 4 * 3600                                 # four hours: the bot refusal lapses, this one holds
    data["abcdefghijk"] -= 4 * 3600
    data["zzzzzzzzzzz"] = data["abcdefghijk"] + 4 * 3600          # a legacy float entry, fresh
    yt._refused_path().write_text(json.dumps(data))
    yt._refused_cache = None
    assert yt.refused_why(VIDEO) == "sin-hls" and yt.refused_why("abcdefghijk") is None and yt.refused_why("zzzzzzzzzzz") == "bot"


def test_a_response_yt_dlp_cannot_parse_is_asked_once_more_from_another_ip(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, RESI)
    yt._local.video_id = VIDEO
    seen = []

    def broken_then_fine():
        seen.append(yt._ydl().params["proxy"])
        if len(seen) == 1:
            raise TypeError("sequence item 52: expected str instance, NoneType found")
        return "ok"

    assert yt._call("metadata", broken_then_fine) == "ok"
    assert len(seen) == 2 and len(set(seen)) == 2 and yt.sessions.rotated == 1

    def always_broken():
        seen.append(1)
        raise KeyError("formats")

    with pytest.raises(RuntimeError, match="formats"):                  # one more try, not a loop
        yt._call("metadata", always_broken)
    assert len(seen) == 4
    yt.close()


def test_a_geo_blocked_video_is_dropped_at_the_first_answer(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, RESI)
    yt._local.video_id = VIDEO
    calls = []

    def geo():
        calls.append(1)
        raise RuntimeError("ERROR: [youtube] x: The uploader has not made this video available in your country. "
                           "This video is available in Andorra, United Arab Emirates")

    with pytest.raises(RuntimeError, match="país del proxy"):
        yt._call("metadata", geo)
    assert len(calls) == 1 and yt.refused_why(VIDEO) == "geo" and yt.sessions.rotated == 0
    with pytest.raises(RuntimeError, match="no se vuelve a pedir"):
        yt.info(VIDEO)
    yt.close()


def test_candidates_that_could_never_be_downloaded_are_dropped_at_the_search(tmp_path, monkeypatch):
    from pipeline.schemas import Storyboard
    from pipeline.sourcing.youtube import whole_estimate_mb
    from tests.test_sourcing import BROLL

    board = Storyboard(sheets=["cache/sb/000.jpg"], columns=3, rows=3, tileWidth=320, tileHeight=180, interval=5.0, frames=9)
    base = {"title": "t", "channel": "c", "uploader": None, "license": "youtube-standard", "width": 1920, "height": 1080,
            "maxHeight": 1080, "storyboard": {"fps": 0.2, "width": 320}}
    infos = {"AAAAAAAAAAA": {**base, "id": "AAAAAAAAAAA", "duration": 900, "hls": False, "wholeMb": 60.0},   # too long
             "BBBBBBBBBBB": {**base, "id": "BBBBBBBBBBB", "duration": 300, "hls": False, "wholeMb": 147.0},  # too heavy
             "CCCCCCCCCCC": {**base, "id": "CCCCCCCCCCC", "duration": 300, "hls": False, "wholeMb": 40.0},   # small: whole is fine
             "DDDDDDDDDDD": {**base, "id": "DDDDDDDDDDD", "duration": 3000, "hls": True},                    # HLS: ranges
             "EEEEEEEEEEE": {**base, "id": "EEEEEEEEEEE", "duration": 3000}}                                 # old cache: unknown
    entries = [{"id": v, "title": "t", "channel": "c", "duration": 300, "url": ""} for v in infos]
    for proxy, expected in ((RESI, ["yt:CCCCCCCCCCC", "yt:DDDDDDDDDDD", "yt:EEEEEEEEEEE"]), (HOME, [f"yt:{v}" for v in infos])):
        monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
        yt = _source(tmp_path / proxy[-4:], proxy, videos_per_shot=9)
        monkeypatch.setattr(yt, "search", lambda query: entries)
        monkeypatch.setattr(yt, "info", lambda v: infos[v])
        monkeypatch.setattr(yt, "storyboard", lambda info: board)
        notes = []
        found = yt.candidates(BROLL, notes)
        assert [c.id for c in found] == expected
        if proxy == RESI:
            assert yt.refused_why("AAAAAAAAAAA") == "sin-hls" and yt.refused_why("BBBBBBBBBBB") == "sin-hls"
            assert any("dura 15 min" in n for n in notes) and any("pesa 147 MB" in n for n in notes)
        yt.close()
    formats = [{"format_id": "137", "vcodec": "avc1", "acodec": "none", "height": 1080, "filesize": 300e6},
               {"format_id": "136", "vcodec": "avc1", "acodec": "none", "height": 720, "filesize_approx": 120e6},
               {"format_id": "18", "vcodec": "avc1", "acodec": "mp4a", "height": 360, "filesize": 50e6},
               {"format_id": "140", "vcodec": "none", "acodec": "mp4a", "filesize": 9e6},
               {"format_id": "sb0", "vcodec": "none", "acodec": "none", "height": 90, "filesize": 1e6}]
    # what the HD download takes: the 720p (not the 1080p, not the small 360p) + the smallest audio
    assert whole_estimate_mb(formats) == 129.0
    assert whole_estimate_mb(formats[2:]) == 50.0                       # only a progressive 360p: it carries its audio
    tiny = {"format_id": "160", "vcodec": "avc1", "acodec": "none", "height": 144, "filesize": 3e6}
    assert whole_estimate_mb([tiny, *formats]) == 129.0                 # elcrimendepazos: not the 144p
    assert whole_estimate_mb([{"format_id": "x", "vcodec": "avc1", "height": 720}]) is None


def test_an_old_cached_info_gets_its_hls_from_the_full_info_on_disk(tmp_path, monkeypatch):
    """Infos cached before «hls» existed slipped past the search-time filter (gimnasia2: 23 shots on one video)."""
    import json

    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, RESI)
    slim = {"id": VIDEO, "title": "t", "channel": "c", "duration": 900, "storyboard": {"fps": 0.2, "width": 320}}
    yt._info_path(VIDEO).parent.mkdir(parents=True, exist_ok=True)
    yt._info_path(VIDEO).write_text(json.dumps(slim))
    formats = [{"format_id": "18", "vcodec": "avc1", "acodec": "mp4a", "height": 360, "protocol": "https", "filesize": 150e6}]
    full = {"formats": formats, "_edit_vid3_clients": ["some", "other"]}
    yt._full_info_path(VIDEO).write_text(json.dumps(full))
    monkeypatch.setattr(yt, "_call", lambda *a, **k: pytest.fail("no request: the info is cached"))
    assert "hls" not in yt.info(VIDEO)                                  # other player clients: left unknown
    yt._full_info_path(VIDEO).write_text(json.dumps({**full, "_edit_vid3_clients": yt._clients()}))
    info = yt.info(VIDEO)
    assert info["hls"] is False and info["wholeMb"] == 150.0 and yt._undownloadable(info)
    assert json.loads(yt._info_path(VIDEO).read_text())["hls"] is False   # written back: once per video
    yt.close()


def test_the_analysis_takes_its_windows_by_hls_instead_of_the_whole_360p_file_through_a_paid_proxy(tmp_path, monkeypatch):
    """gimnasia2: the whole-video prefetch was 1.7 of the 2.8 GB the proxy carried."""
    import json

    for proxy, extra, whole in ((RESI, {}, False), (RESI, {"prefetch_whole_residential": True}, True), (HOME, {}, True)):
        monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
        yt = _source(tmp_path / f"{proxy[-4:]}{len(extra)}", proxy, **extra)
        info = tmp_path / f"info{proxy[-4:]}{len(extra)}.json"
        info.write_text(json.dumps({"formats": [{"format_id": "93", "protocol": "m3u8_native", "height": 360}]}))
        monkeypatch.setattr(yt, "_fresh_full_info", lambda v, info=info: info)
        asked = []
        monkeypatch.setattr(yt, "_fetch_whole", lambda *a: asked.append(a) or tmp_path / "full_a360.mp4")
        assert yt.prefetch_sections(VIDEO) is whole and bool(asked) is whole
        yt.close()
    yt = _source(tmp_path / "nohls", RESI)                                # no HLS: whole is the only way anyway
    info = tmp_path / "nohls.json"
    info.write_text(json.dumps({"formats": [{"format_id": "18", "protocol": "https", "height": 360}]}))
    monkeypatch.setattr(yt, "_fresh_full_info", lambda v: info)
    monkeypatch.setattr(yt, "_fetch_whole", lambda *a: tmp_path / "full_a360.mp4")
    assert yt.prefetch_sections(VIDEO) is True
    yt.close()


def test_an_info_cached_with_the_old_size_estimate_is_measured_again(tmp_path, monkeypatch):
    """elcrimendepazos: «wholeMb» of version 1 was the 144p's few MB; the search let 258 MB videos through."""
    import json

    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path, RESI)
    old = {"id": VIDEO, "title": "t", "channel": "c", "duration": 300, "storyboard": {"fps": 0.2, "width": 320},
           "hls": False, "wholeMb": 3.0}
    yt._info_path(VIDEO).parent.mkdir(parents=True, exist_ok=True)
    yt._info_path(VIDEO).write_text(json.dumps(old))
    formats = [{"format_id": "160", "vcodec": "avc1", "acodec": "none", "height": 144, "protocol": "https", "filesize": 3e6},
               {"format_id": "136", "vcodec": "avc1", "acodec": "none", "height": 720, "protocol": "https", "filesize": 258e6}]
    yt._full_info_path(VIDEO).write_text(json.dumps({"formats": formats, "_edit_vid3_clients": yt._clients()}))
    monkeypatch.setattr(yt, "_call", lambda *a, **k: pytest.fail("no request: the info is cached"))
    info = yt.info(VIDEO)
    assert info["wholeMb"] == 258.0 and "pesa 258 MB" in yt._undownloadable(info)
    yt.close()
