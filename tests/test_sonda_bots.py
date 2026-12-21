"""pipeline/sonda_bots.py: the bot rate per client from a new and from a used session, without touching the queue's
sessions or refusals, and with the session's visitor data for the arm without the watch page."""

from __future__ import annotations

import json
import os

from pipeline import sonda_bots

RESI = "http://user:pass@resi.example.io:1111"


def _cache(root, n):
    for i in range(n):
        folder = root / "cache" / "videos" / f"vid{i:08d}"
        folder.mkdir(parents=True)
        (folder / "ytdlp-info.json").write_text("{}")
        os.utime(folder / "ytdlp-info.json", (1_000_000 + i, 1_000_000 + i))
    (root / "cache" / "videos" / ".rechazados.json").write_text(json.dumps(
        {"vid00000009": {"at": 1, "why": "no-disponible"}, "vid00000008": 2}))   # gone: never asked; bot: asked


def test_new_and_used_sessions_per_client_without_touching_the_queue(tmp_path, monkeypatch):
    monkeypatch.setenv("YOUTUBE_PROXY", RESI)
    _cache(tmp_path, 10)
    (tmp_path / "config.yaml").write_text("sourcing:\n  youtube:\n    player_client: [default, web_safari]\n    po_token: off\n")
    asked = []

    def fake(source, way, session, client, video, visitor):
        asked.append((session, client, video, visitor))
        bot = client == "mweb" and len([a for a in asked if a[0] == session]) == 1   # mweb: bot on a new IP only
        return {"ok": not bot, "outcome": "bot" if bot else "ok", "bytes": 300_000 if visitor else 1_000_000,
                "hosts": {}, "seconds": 0.1, "visitor": f"CgtV{session}"}

    rows = sonda_bots.run(tmp_path, blocks=2, per_session=3, clients=["default,web_safari", "mweb"],
                          extract=fake, pause=0)
    assert "vid00000009" not in {r["video"] for r in rows}                # a gone video is not asked for
    assert len(rows) == 12 and len({r["session"] for r in rows}) == 4      # 2 blocks × 2 clients, own sessions
    light = [a for a in asked if a[3]]
    assert light and all(a[3] == f"CgtV{a[0]}" for a in light)             # the visitor data of its own session
    table = {(s["client"], s["arm"]): s for s in sonda_bots.summary(rows)}
    assert table[("mweb", "nueva")]["botPct"] == 100 and table[("mweb", "usada")]["botPct"] == 0
    assert table[("todos", "nueva")]["n"] == 4 and table[("todos", "usada tras un bot")]["n"] >= 1
    assert table[("todos", "usada sin página")]["mbMedian"] == 0.3
    assert not list((tmp_path / "cache" / "videos").glob("*/.sesion.json"))   # never a video's session of the queue
    refusals = json.loads((tmp_path / "cache" / "videos" / ".rechazados.json").read_text())
    assert set(refusals) == {"vid00000009", "vid00000008"}                 # nothing refused by the bench
    text = sonda_bots.markdown(rows, "hoy")
    assert "| mweb | nueva | 2 | 2 | 100 %" in text
    assert (tmp_path / "out" / "_sonda_bots.jsonl").read_text().count("\n") == 12


def test_wilson_interval_is_wide_on_few_requests():
    low, high = sonda_bots.wilson(7, 10)
    assert 0.35 < low < 0.45 and 0.88 < high < 0.94
    assert sonda_bots.wilson(0, 0) == (0.0, 0.0)


def test_the_proxy_comes_from_dot_env_as_in_the_pipeline(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    monkeypatch.delenv("YOUTUBE_METADATA_PROXY", raising=False)
    (tmp_path / "config.yaml").write_text("sourcing:\n  youtube:\n    po_token: off\n")
    (tmp_path / ".env").write_text(f"YOUTUBE_PROXY={RESI}\n")
    try:
        source = sonda_bots._source(tmp_path)
        assert sonda_bots.residential_way(source) == RESI
        source.close()
    finally:
        os.environ.pop("YOUTUBE_PROXY", None)
