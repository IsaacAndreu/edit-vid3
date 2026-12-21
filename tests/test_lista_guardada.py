"""The calendar (/api/agenda, 41 s), «Canales» (14-58 s) and the days of «Para subir» (7.6 s) all start from
agenda.videos, made again on every visit on the loaded server (21-12). Now it is kept until one of the files it is
built from changes: checked in the background, rebuilt there, and a request only waits for the very first build (or
a few seconds after a POST). With imperfect data: a broken current.json, a broken config.yaml, a dead run."""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline import agenda, organizar, web

REPO = Path(__file__).resolve().parents[1]


def _settle(key: str) -> None:
    for _ in range(500):
        with web._LIVE_LOCK:
            if web._LIVE.get(key, {}).get("job") is None:
                return
        time.sleep(0.01)
    raise AssertionError("the background build never ended")


class Kept(unittest.TestCase):
    def setUp(self) -> None:
        self.key = f"prueba-kept-{id(self)}"
        self.made = 0
        self.sig = "a"

    def tearDown(self) -> None:
        _settle(self.key)
        with web._LIVE_LOCK:
            web._LIVE.pop(self.key, None)

    def make(self) -> int:
        self.made += 1
        return self.made

    def ask(self, check: float = 0, rebuild: float = 3600, wait: float = 0.2) -> int:
        return web.kept(self.key, self.make, lambda: self.sig, check, rebuild, wait)

    def test_rebuilt_only_when_its_files_change(self) -> None:
        self.assertEqual(self.ask(), 1)                 # the first one waits
        for _ in range(5):
            self.assertEqual(self.ask(), 1)
            _settle(self.key)
        self.assertEqual(self.made, 1)                  # checked five times, same signature: never rebuilt
        self.sig = "b"
        self.assertEqual(self.ask(), 1)                 # the old answer at once…
        _settle(self.key)
        self.assertEqual(self.ask(), 2)                 # …and the new one as soon as it is built

    def test_rebuilt_anyway_when_old(self) -> None:
        self.ask(rebuild=0)
        self.ask(rebuild=0)
        _settle(self.key)
        self.assertEqual(self.made, 2)

    def test_not_checked_before_its_time(self) -> None:
        self.ask(check=3600)
        calls = []
        with patch.object(web, "_live_start", side_effect=lambda *a: calls.append(a)):
            for _ in range(3):
                self.assertEqual(self.ask(check=3600), 1)
        self.assertEqual(calls, [])

    def test_a_signature_that_fails_rebuilds(self) -> None:
        self.ask()

        def broken() -> str:
            raise OSError("disco")

        web.kept(self.key, self.make, broken, 0, 3600, 0.2)
        _settle(self.key)
        self.assertEqual(self.made, 2)

    def test_after_a_post_waits_a_little_then_answers_the_old(self) -> None:
        self.ask()
        gate = threading.Event()
        quick = self.make

        def slow() -> int:
            gate.wait(5)
            return quick()

        self.make = slow                                 # type: ignore[method-assign]
        self.ask()                                       # checked (same signature): the slow builder is stored
        _settle(self.key)
        self.sig = "c"
        web.live_changed()
        started = time.monotonic()
        self.assertEqual(self.ask(check=3600), 1)
        self.assertLess(time.monotonic() - started, 2)
        gate.set()
        _settle(self.key)
        self.assertEqual(self.ask(check=3600), 2)

    def test_after_a_post_a_quick_rebuild_shows_at_once(self) -> None:
        self.ask()
        self.sig = "d"
        web.live_changed()
        self.assertEqual(self.ask(wait=2), 2)


class StudioVideos(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = root = Path(self.tmp.name)
        shutil.copy(REPO / "config.yaml", root / "config.yaml")
        shutil.copytree(REPO / "canales", root / "canales")
        group = root / "materiales" / "motor"
        group.mkdir(parents=True)
        (group / "config.yaml").write_text("canal: motor\n")
        for slug in ("listo", "sin-voz", "roto"):
            (group / slug).mkdir()
            (group / slug / "guion.txt").write_text("Texto.")
        (group / "listo" / "voz.mp3").write_bytes(b"0")
        (group / "roto" / "voz.mp3").write_bytes(b"0")
        (group / "roto" / "config.yaml").write_text("canal: [roto\n")
        (root / "work" / "roto").mkdir(parents=True)
        (root / "work" / "roto" / "current.json").write_text("{a medias")
        self.key = f"videos:{root}"
        self.check = patch.object(web, "VIDEOS_CHECK", 0)
        self.check.start()

    def tearDown(self) -> None:
        self.check.stop()
        _settle(self.key)
        with web._LIVE_LOCK:
            web._LIVE.pop(self.key, None)
        self.tmp.cleanup()

    def status(self) -> dict[str, str]:
        return {v["slug"]: v["status"] for v in web.studio_videos(self.root)}

    def test_made_once_and_kept_while_nothing_changes(self) -> None:
        calls = []
        real = agenda.videos
        with patch.object(agenda, "videos", side_effect=lambda root: calls.append(1) or real(root)):
            first = self.status()
            for _ in range(4):
                self.assertEqual(self.status(), first)
                _settle(self.key)
        self.assertEqual(len(calls), 1)
        self.assertEqual(first["sin-voz"], "falta voz")
        self.assertEqual(first["roto"], "en cola")

    def test_a_new_file_changes_it(self) -> None:
        self.assertEqual(self.status()["sin-voz"], "falta voz")
        (self.root / "materiales" / "motor" / "sin-voz" / "voz.mp3").write_bytes(b"0")
        self.status()
        _settle(self.key)
        self.assertEqual(self.status()["sin-voz"], "en cola")

    def test_a_run_that_dies_changes_it(self) -> None:
        current = self.root / "work" / "listo" / "current.json"
        current.parent.mkdir(parents=True)
        alive = threading.Event()
        with patch.object(web, "running", side_effect=lambda c: c if c and not alive.is_set() else None):
            current.write_text(json.dumps({"stage": "render", "pid": 1}))
            self.assertEqual(self.status()["listo"], "haciendo")
            alive.set()                                       # the process ended; current.json stays behind
            self.status()
            _settle(self.key)
            self.assertEqual(self.status()["listo"], "en cola")

    def test_callers_get_their_own_copy(self) -> None:
        web.studio_videos(self.root)[0]["status"] = "estropeado"
        self.assertNotIn("estropeado", self.status().values())

    def test_upload_dates_and_calendar_reuse_it(self) -> None:
        calls = []
        real = agenda.videos
        with patch.object(agenda, "videos", side_effect=lambda root: calls.append(1) or real(root)):
            organizar.upload_dates(self.root, listed=web.studio_videos(self.root))
            web.partner_agenda(self.root, ["motor"])
            web.channels_health(self.root)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
