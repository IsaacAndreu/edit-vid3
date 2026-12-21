"""A source video whose extraction does not pass is dropped: never analysed window by window (pati1_4, 21-12:
8 h in analysis, 635 windows, after «the whole video at 360p could not be downloaded: not a bot»)."""

from __future__ import annotations

import numpy as np
import pytest

from pipeline import analysis
from pipeline.budget import ProxyDown
from pipeline.context import RunContext
from pipeline.schemas import ShotCandidates, ShotsFile
from pipeline.sourcing.youtube import Refused, YouTubeSource
from tests.test_analysis_adaptive import FakeClip, FakeYouTube, _candidate, _shot

VIDEO = "pati1_4AbCd"
BOT = ("ERROR: [youtube] pati1_4AbCd: Sign in to confirm you’re not a bot. Use --cookies-from-browser   "
       "(caused by  'yt-dlp metadata: YouTube pide «no eres un bot» desde 3 IPs')")


def _source(tmp_path):
    return YouTubeSource(root=tmp_path, cache_dir=tmp_path, config={"min_interval": 0, "cookies": "never",
                                                                    "proxy": "", "rate_backoff": 0})


def test_a_bot_check_on_the_extraction_drops_the_video_and_refuses_it(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path)
    monkeypatch.setattr(yt, "_fresh_full_info", lambda v: (_ for _ in ()).throw(RuntimeError(BOT)))
    monkeypatch.setattr(yt, "_fetch_whole", lambda *a: pytest.fail("no whole download without an extraction"))
    with pytest.raises(Refused, match="extracción no pasó"):
        yt.prefetch_sections(VIDEO)
    assert yt.refused_why(VIDEO) == "bot"                      # no window asks for it again
    yt.close()


def test_another_failure_drops_it_without_a_refusal_but_the_proxy_down_still_stops_the_stage(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path)
    monkeypatch.setattr(yt, "_fresh_full_info", lambda v: (_ for _ in ()).throw(TimeoutError("read timed out  ")))
    with pytest.raises(Refused):
        yt.prefetch_sections(VIDEO)
    assert yt.refused_why(VIDEO) is None                       # a slow answer says nothing about the video
    monkeypatch.setattr(yt, "_fresh_full_info", lambda v: (_ for _ in ()).throw(ProxyDown("proxy caído")))
    with pytest.raises(ProxyDown):
        yt.prefetch_sections(VIDEO)
    yt.close()


def test_a_whole_download_that_fails_after_a_good_extraction_still_goes_by_windows(tmp_path, monkeypatch):
    import json

    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    yt = _source(tmp_path)
    info = tmp_path / "info.json"
    info.write_text(json.dumps({"formats": [{"format_id": "18", "protocol": "https", "height": 360}]}))
    monkeypatch.setattr(yt, "_fresh_full_info", lambda v: info)
    monkeypatch.setattr(yt, "_fetch_whole", lambda *a: (_ for _ in ()).throw(RuntimeError("HTTP Error 403")))
    assert yt.prefetch_sections(VIDEO) is False
    yt.close()


class RefusingYouTube(FakeYouTube):
    def prefetch_sections(self, video):
        if video == "00000000001":
            raise Refused(f"{video}: la extracción no pasó (no eres un bot); se descarta")
        return False


def test_the_analysis_skips_every_window_of_a_dropped_video(tmp_path, monkeypatch):
    ctx = RunContext.create("v", root=tmp_path, config={"analysis": {"fine_windows": 4, "whole_video_windows": 1,
                                                                     "extra_windows_with_entities": 0}})
    shots = [_shot(1)]
    ctx.write_json("shots.json", ShotsFile.model_validate({
        "slug": "v", "title": "v", "durationSeconds": 4.0, "chapters": [{"title": "c", "startWord": 0, "fromScript": False}],
        "shots": [s.model_dump() for s in shots]}).model_dump(by_alias=True))
    ctx.write_json("candidates/s001.json", ShotCandidates(shotId="s001", specHash="h", queries={},
                                                          candidates=[_candidate(1), _candidate(2)]).model_dump())
    monkeypatch.setattr(analysis, "make_models", lambda ctx: (FakeClip(), None))
    monkeypatch.setattr(analysis, "video_features", lambda clip, c, root, cfg: (
        np.array([20.0, 60.0, 120.0, 160.0]), np.full((4, 4), 0.9, np.float32)))
    fake = RefusingYouTube(tmp_path)
    monkeypatch.setattr(analysis, "youtube_source", lambda ctx: fake)
    monkeypatch.setattr(analysis, "fine_options", lambda window_path, window, needed, **_: [
        {"start": window[0], "end": window[0] + needed, "scores": {"clip": 0.3}, "phash": "0" * 16, "discarded": None}])
    monkeypatch.setattr(analysis, "_write_summary", lambda ctx, shots: None)
    analysis.analyse(ctx)
    assert fake.downloaded and "yt:00000000001" not in fake.downloaded
