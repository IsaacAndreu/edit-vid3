"""A YouTube block is a wait for the whole queue (ytpause), not a failure of the video: no «❌», no ERROR held 6 h
in out/_vigilar.json, nothing for the breaker. 12-13: «YouTube ha bloqueado las búsquedas a mitad» was recorded as
ERROR and counted with the real failures toward the breaker's pause."""

from __future__ import annotations

import sys

import pytest

import main
from pipeline import cortacircuitos
from pipeline.ytpause import YouTubeBlocked
from tests.test_cortacircuitos import _stage

BLOCK = ("YouTube ha bloqueado las búsquedas a mitad (31 de 64 planos sin candidatos). Suele pasar al pedir demasiado "
         "a la vez: baja sourcing.youtube.concurrency y espera unas horas; el vídeo se reintenta solo y vuelve a buscar.")


def test_it_is_not_a_failure():
    assert not main.is_failure(YouTubeBlocked(BLOCK))
    assert main.is_failure(RuntimeError(BLOCK.replace("YouTube", "Wikimedia")))      # other errors stay failures


def test_the_sequential_queue_waits_and_the_breaker_never_counts_it(monkeypatch, tmp_path):
    ran, told = [], []

    def run_one(slug, **kw):
        ran.append(slug)
        if slug in ("gym21", "elcasodefernanda", "gym1.2"):
            raise YouTubeBlocked(BLOCK)
        raise KeyError("x")                                   # a real bug once, to see it is still counted

    monkeypatch.setattr(main, "pending_slugs", lambda root: ["gym21", "elcasodefernanda", "gym1.2", "malo"])
    monkeypatch.setattr(main, "parallel_videos", lambda root: 1)
    monkeypatch.setattr(main, "run_one", run_one)
    monkeypatch.setattr(main, "waits_for_youtube", lambda root, slug: False)
    monkeypatch.setattr(main, "on_hold", lambda root, slug: False)
    monkeypatch.setattr(main, "api_dry", lambda root, slug: None)
    monkeypatch.setattr(main, "_write_report", lambda root, r: None)
    monkeypatch.setattr(main, "notify", lambda root, text: told.append(text))
    from pipeline import dub

    monkeypatch.setattr(dub, "pending", lambda root: [])
    failures = main.run_queue(force=set(), until=None, review=False, root=tmp_path, check=False)
    statuses = {slug: status for slug, status, _, _ in main.LAST_RESULTS}
    assert statuses == {"gym21": "espera YouTube", "elcasodefernanda": "espera YouTube", "gym1.2": "espera YouTube",
                        "malo": "ERROR"}
    assert failures == 1 and not (tmp_path / "out" / "_pausa").is_file()


def test_the_slug_process_exits_as_a_youtube_wait(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text("canal: ''\n", encoding="utf-8")
    (tmp_path / "materiales" / "v1").mkdir(parents=True)
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["main.py", "--slug", "v1"])

    def blocked(*a, **k):
        raise YouTubeBlocked(BLOCK)

    monkeypatch.setattr(main, "run_one", blocked)
    exits = []

    def fake_exit(code):
        exits.append(code)
        raise SystemExit(code)

    monkeypatch.setattr(main.os, "_exit", fake_exit)
    with pytest.raises(SystemExit):
        main.main()
    assert exits == [main.YOUTUBE_EXIT]
    assert main.exit_status(tmp_path, "v1", main.YOUTUBE_EXIT, [], None, 0) == "espera YouTube"


def test_the_breaker_ignores_a_block_that_reaches_it_anyway(tmp_path):
    tail = ['  File "/opt/video-app/edit-vid3/pipeline/sourcing/__init__.py", line 641, in run',
            "pipeline.ytpause.YouTubeBlocked: " + BLOCK]
    for slug in ("a", "b", "c", "d"):
        _stage(tmp_path, slug, "sourcing")
        assert cortacircuitos.Breaker(tmp_path).failed(slug, "Error: " + BLOCK, tail) is None
