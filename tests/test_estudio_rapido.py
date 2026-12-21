"""The studio was slow: «Para subir» made the list of videos once per channel (10 s on an idle machine), every visit
downloaded every picture again at full size, and one POST rebuilt every page at once."""

from __future__ import annotations

import os
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np
import pytest

from pipeline import agenda, compilacion, radar, web
from pipeline.context import video_folders


def _picture(path: Path, width: int, height: int, value: int = 90) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), np.full((height, width, 3), value, np.uint8))


@pytest.fixture
def studio(tmp_path: Path):
    (tmp_path / "config").mkdir()
    (tmp_path / "materiales" / "v1").mkdir(parents=True)
    out = tmp_path / "out" / "v1"
    _picture(out / "miniatura.jpg", 1280, 720)
    (out / "video-final.mp4").write_bytes(b"0123456789")
    server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(tmp_path, ""))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(name: str, method: str = "GET", **headers):
        url = f"http://127.0.0.1:{server.server_address[1]}/files/v1/{name}"
        request = urllib.request.Request(url, method=method, headers={k.replace("_", "-"): v for k, v in headers.items()})
        try:
            with urllib.request.urlopen(request) as answer:
                return answer.status, answer.headers, answer.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    yield tmp_path, get
    server.shutdown()
    server.server_close()


def _size(body: bytes) -> tuple[int, int]:
    image = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)
    return image.shape[1], image.shape[0]


def test_a_card_gets_a_small_picture_and_a_new_one_when_it_changes(studio):
    root, get = studio
    original = (root / "out" / "v1" / "miniatura.jpg").read_bytes()
    assert _size(get("miniatura.jpg?w=320")[2]) == (320, 180)
    assert get("miniatura.jpg")[2] == original                       # without ?w=, the file as it is
    assert get("miniatura.jpg?w=333")[2] == original                 # only the two sizes the page uses
    assert get("miniatura.jpg?w=320&download")[2] == original        # what you download is the real one
    _picture(root / "out" / "v1" / "miniatura.jpg", 1280, 720, 200)
    old = time.time() - 9999
    os.utime(root / "out" / "v1" / "miniatura.jpg", (old, old))      # another picture, even an older one
    body = get("miniatura.jpg?w=320")[2]
    assert cv2.imdecode(np.frombuffer(body, np.uint8), 1).mean() > 150
    assert len(list((root / "cache" / "web_miniaturas").iterdir())) == 1


def test_a_small_or_broken_picture_goes_as_it_is(studio):
    root, get = studio
    _picture(root / "out" / "v1" / "mini.png", 200, 100)
    (root / "out" / "v1" / "rota.jpg").write_bytes(b"no es una foto")
    for name in ("mini.png", "rota.jpg"):
        status, _, body = get(f"{name}?w=320")
        assert status == 200 and body == (root / "out" / "v1" / name).read_bytes()


def test_a_file_that_did_not_change_is_not_sent_again(studio):
    root, get = studio
    status, headers, _ = get("miniatura.jpg?w=320")
    assert status == 200 and "private" in headers["Cache-Control"]
    status, _, body = get("miniatura.jpg?w=320", If_None_Match=headers["ETag"])
    assert (status, body) == (304, b"")
    _picture(root / "out" / "v1" / "miniatura.jpg", 1280, 720, 10)
    os.utime(root / "out" / "v1" / "miniatura.jpg", (5000, 5000))
    assert get("miniatura.jpg?w=320", If_None_Match=headers["ETag"])[0] == 200


def test_the_video_still_seeks(studio):
    _, get = studio
    status, headers, body = get("video-final.mp4", Range="bytes=2-4")
    assert (status, body, headers["Content-Range"]) == (206, b"234", "bytes 2-4/10")
    etag = headers["ETag"]
    assert get("video-final.mp4", Range="bytes=2-4", If_Range=etag)[::2] == (206, b"234")
    assert get("video-final.mp4", Range="bytes=2-4", If_Range='"otro"')[::2] == (200, b"0123456789")
    status, headers, body = get("video-final.mp4", method="HEAD")
    assert (status, headers["Content-Length"], body) == (200, "10", b"")


def _settled(key: str) -> None:
    for _ in range(500):
        with web._LIVE_LOCK:
            if web._LIVE[key]["job"] is None:
                return
        time.sleep(0.01)
    raise AssertionError("the background build never ended")


def test_a_post_only_rebuilds_the_pages_somebody_is_looking_at():
    made = {"rapido-a": 0, "rapido-b": 0}

    def make(key):
        def build():
            made[key] += 1
            return made[key]
        return build

    try:
        for key in made:
            web.live(key, 60, 600, make(key))
            _settled(key)
        with web._LIVE_LOCK:
            web._LIVE["rapido-b"]["asked"] -= web.ASKED_SECONDS + 1
        web.live_changed()
        for key in made:
            _settled(key)
        assert made == {"rapido-a": 2, "rapido-b": 1}
        assert web.live("rapido-b", 60, 600, make("rapido-b")) == 2       # and opening it waits for the new one
    finally:
        with web._LIVE_LOCK:
            for key in made:
                web._LIVE.pop(key, None)


def test_an_old_answer_says_it_is_old():
    key = "rapido-viejo"
    try:
        web._ANSWER.old = False
        web.live(key, 60, 600, lambda: 1)
        _settled(key)
        assert not web._said_old()
        with web._LIVE_LOCK:
            web._LIVE[key]["at"] -= 300
        assert web.live(key, 60, 600, lambda: 2) == 1 and web._said_old()
        _settled(key)
        web._ANSWER.old = False
        assert web.live(key, 60, 600, lambda: 3) == 2 and not web._said_old()
    finally:
        web._ANSWER.old = False
        with web._LIVE_LOCK:
            web._LIVE.pop(key, None)


def test_the_compilations_list_the_videos_once_and_not_per_channel(tmp_path, monkeypatch):
    calls = []
    listed = [{"slug": f"v{n}", "channel": f"c{n % 3}", "status": "hecho", "title": f"T{n}", "doneAt": n} for n in range(6)]
    for video in listed:
        (tmp_path / "out" / video["slug"]).mkdir(parents=True)
        (tmp_path / "out" / video["slug"] / "video-final.mp4").write_bytes(b"x")
    monkeypatch.setattr(agenda, "videos", lambda root: calls.append(1) or listed)
    monkeypatch.setattr(radar, "channels", lambda root: ["c0", "c1", "c2", "sin"])
    monkeypatch.setattr(compilacion, "_views", lambda root, listed: {"v3": 9})
    rows = compilacion.status(tmp_path)
    assert calls == [1]
    assert [(r["channel"], r["videos"]) for r in rows] == [("c0", 2), ("c1", 2), ("c2", 2)]


def test_the_folders_of_the_videos(tmp_path):
    base = tmp_path / "materiales"
    for name in (".oculta/x", "vid1", "grupo/b", "grupo/a", "grupo/.h", "vacia"):
        (base / name).mkdir(parents=True)
    (base / "vid1" / "guion.txt").write_text("x")
    (base / "suelto.txt").write_text("x")
    assert [str(f.relative_to(base)) for f in video_folders(tmp_path)] == ["grupo/a", "grupo/b", "vacia", "vid1"]
    assert video_folders(tmp_path / "nada") == []
