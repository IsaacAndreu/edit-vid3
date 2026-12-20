"""Bloque F, punto 8: el radar diario con tope propio y keep_for_queue, por turnos, y la caché de búsquedas por día."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from pipeline import radar, ytapi
from pipeline.context import RunContext


class Answer:
    status_code = 200
    text = ""

    def json(self):
        return {"items": []}


@pytest.fixture
def api(tmp_path):
    (tmp_path / "config.yaml").write_text("lab: {units_per_key: 10000}\n")
    ctx = RunContext.create("_radar", root=tmp_path)
    ctx.env = lambda name, required=False: "clave-de-prueba" if name == "YOUTUBE_API_KEY" else ""
    sent = []
    session = SimpleNamespace(get=lambda url, params=None, **k: sent.append(params) or Answer())
    client = ytapi.YouTubeAPI(ctx, session=session)
    client.sent = sent
    return client


def test_the_radar_stops_at_its_own_cap(api):
    api.guard = ytapi.daily_cap(api, cap=250, keep=0)
    api.search("a")
    api.search("b")
    with pytest.raises(ytapi.NoKeysLeft, match="Cuota.*250"):
        api.search("c")
    assert api.quota()["used"] == 200                        # the refused one spent nothing
    api.search("a")                                          # a cached answer costs nothing: no cap on it


def test_the_radar_leaves_keep_for_queue(api):
    api.guard = ytapi.daily_cap(api, cap=0, keep=9_850)
    api.search("a")
    with pytest.raises(ytapi.NoKeysLeft, match="keep_for_queue"):
        api.search("b")


def test_published_after_is_to_the_day_so_the_cache_hits(api):
    api.search("a", days=30)
    api.search("a", days=30)
    assert len(api.sent) == 1 and api.sent[0]["publishedAfter"].endswith("T00:00:00Z")


def test_channels_take_turns():
    names = ["a", "b", "c", "d"]
    assert radar.in_turn(names, {"a": "2026-12-19", "b": "2026-12-18", "d": "2026-12-19"}) == ["c", "b", "a", "d"]
