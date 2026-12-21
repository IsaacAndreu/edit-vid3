"""The 720p copies to watch a video in the studio were made by the studio when a video's page was opened, and
competed with the queue (21-12): nice 19 counts only inside its own service, and the studio's weighs 800 against the
queue's 60. Now the watcher (the queue's service) makes them, one at a time at the lowest priority, once when a video
finishes; opening an older video only asks for it. Without a watcher the studio still makes it. Imperfect data: a
video whose render is still going, a broken final file, a leftover request of a copy already made, out/_ folders."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from pipeline import previa, web


def _final(out: Path, ok: bool = True, age_days: float = 0) -> None:
    out.mkdir(parents=True, exist_ok=True)
    final = out / "video-final.mp4"
    if ok:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30:duration=1",
                        "-f", "lavfi", "-i", "sine=duration=1", "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
                        str(final)], check=True)
    else:
        final.write_bytes(b"no es un mp4")
    if age_days:
        then = time.time() - age_days * 86400
        os.utime(final, (then, then))


def _alive(root: Path) -> None:
    (root / "out").mkdir(parents=True, exist_ok=True)
    (root / "out" / "_vigilar.latido").write_text("ahora")


def test_with_the_watcher_the_studio_only_asks(tmp_path, monkeypatch):
    _alive(tmp_path)
    _final(tmp_path / "out" / "viejo", age_days=30)
    started = []
    monkeypatch.setattr(previa, "make", lambda root, slug, timeout=0: started.append(slug) or False)
    assert web.ensure_preview(tmp_path, "viejo") is False
    time.sleep(0.3)
    assert started == []                                      # no ffmpeg in the studio
    assert (tmp_path / "out" / "viejo" / previa.REQUEST).is_file()


def test_without_a_watcher_the_studio_still_makes_it_one_at_a_time(tmp_path, monkeypatch):
    for slug in ("a", "b"):
        _final(tmp_path / "out" / slug, age_days=30)
    gate = []
    monkeypatch.setattr(previa, "make", lambda root, slug, timeout=0: gate.append(slug) or time.sleep(0.5) or False)
    web.ensure_preview(tmp_path, "a")
    web.ensure_preview(tmp_path, "b")
    time.sleep(0.2)
    assert gate == ["a"]
    time.sleep(0.6)


def test_what_the_watcher_makes_and_in_which_order(tmp_path):
    root = tmp_path
    _final(root / "out" / "pedido", age_days=40)
    (root / "out" / "pedido" / previa.REQUEST).write_text("x")
    _final(root / "out" / "recien", age_days=1)
    _final(root / "out" / "antiguo", age_days=40)
    _final(root / "out" / "renderizando", age_days=0)
    (root / "out" / "renderizando" / ".haciendo").write_text("x")
    _final(root / "out" / "_errores", age_days=0)
    hecho = root / "out" / "hecho"
    _final(hecho, age_days=1)
    (hecho / previa.PREVIEW).write_bytes(b"x")
    (hecho / previa.REQUEST).write_text("x")                 # a leftover request: cleared
    assert previa.due(root, recent_days=3) == ["pedido", "recien"]
    assert not (hecho / previa.REQUEST).exists()


def test_the_watcher_makes_them_and_a_broken_one_does_not_stop_the_rest(tmp_path):
    _final(tmp_path / "out" / "roto", ok=False)
    _final(tmp_path / "out" / "bueno")
    assert previa.in_background(tmp_path, recent_days=3) is True
    assert previa.in_background(tmp_path, recent_days=3) is False          # one thread at a time
    deadline = time.time() + 60
    while previa._RUNNING["on"] and time.time() < deadline:
        time.sleep(0.2)
    assert previa.ready(tmp_path / "out" / "bueno")
    assert not (tmp_path / "out" / "roto" / previa.PREVIEW).exists()
    assert not (tmp_path / "out" / "roto" / ".preview.tmp.mp4").exists()
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=height",
                            "-of", "csv=p=0", str(tmp_path / "out" / "bueno" / previa.PREVIEW)], capture_output=True, text=True)
    assert probe.stdout.strip() == "720"


def test_lowest_priority_where_the_system_has_it():
    cmd = previa.low_priority()
    if os.name == "posix":
        assert cmd[-3:] == ["nice", "-n", "19"]


def test_the_watcher_starts_it():
    source = (Path(__file__).resolve().parents[1] / "main.py").read_text("utf-8")
    assert "previa.in_background(root, days)" in source and "\n    previews()\n" in source
