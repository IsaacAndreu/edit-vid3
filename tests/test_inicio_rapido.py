"""Inicio (/api/overview) took up to 30 s on the loaded server (21-12): after every POST the next visit waited for
the whole page to be built again. Now it waits a few seconds at most and otherwise sends the last answer, it is
built as the studio starts, and the stage files of each video are read once. Imperfect data: stage files that are
not maps, odd seconds, half-written JSON."""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline import web

REPO = Path(__file__).resolve().parents[1]


def _settle(key: str) -> None:
    for _ in range(500):
        with web._LIVE_LOCK:
            if web._LIVE.get(key, {}).get("job") is None:
                return
        time.sleep(0.01)
    raise AssertionError("the background build never ended")


class OverviewWait(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.key = f"overview:{self.root}"
        self.built = 0
        self.gate = threading.Event()
        self.gate.set()

        def fake(root: Path) -> dict:
            self.gate.wait(5)
            self.built += 1
            return {"n": self.built}

        self.patches = [patch.object(web, "overview", side_effect=fake), patch.object(web, "OVERVIEW_WAIT", 0.2)]
        for p in self.patches:
            p.start()

    def tearDown(self) -> None:
        self.gate.set()
        _settle(self.key)
        for p in self.patches:
            p.stop()
        with web._LIVE_LOCK:
            web._LIVE.pop(self.key, None)
        self.tmp.cleanup()

    def test_first_visit_waits_for_it(self) -> None:
        self.assertEqual(web.overview_live(self.root), {"n": 1})

    def test_after_a_post_a_slow_build_does_not_hold_the_page(self) -> None:
        web.overview_live(self.root)
        self.gate.clear()
        web.live_changed()
        started = time.monotonic()
        self.assertEqual(web.overview_live(self.root), {"n": 1})
        self.assertLess(time.monotonic() - started, 2)
        self.gate.set()
        _settle(self.key)
        self.assertEqual(web.overview_live(self.root), {"n": 2})

    def test_after_a_post_a_quick_build_shows_at_once(self) -> None:
        web.overview_live(self.root)
        with patch.object(web, "OVERVIEW_WAIT", 3):
            web.live_changed()
            self.assertEqual(web.overview_live(self.root), {"n": 2})

    def test_built_as_the_studio_starts(self) -> None:
        with patch.object(web, "channels_live", side_effect=RuntimeError("roto")):   # one failing does not stop the other
            web.warm_channels(self.root)
            for _ in range(300):
                if self.built:
                    break
                time.sleep(0.01)
        _settle(self.key)
        self.assertEqual(self.built, 1)
        with web._LIVE_LOCK:
            self.assertTrue(web._LIVE[self.key]["ok"])


class StageSeconds(unittest.TestCase):
    def test_minutes_with_odd_stage_files_read_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy(REPO / "config.yaml", root / "config.yaml")
            shutil.copytree(REPO / "canales", root / "canales")
            folder = root / "materiales" / "uno"
            folder.mkdir(parents=True)
            (folder / "guion.txt").write_text("Texto.")
            stages = root / "work" / "uno" / ".stages"
            stages.mkdir(parents=True)
            (stages / "a.json").write_text(json.dumps({"seconds": 300}))
            (stages / "b.json").write_text(json.dumps({"seconds": "x"}))
            (stages / "c.json").write_text("[1, 2]")
            (stages / "d.json").write_text("{a medias")
            (stages / "e.json").write_text(json.dumps({"seconds": 300}))
            self.assertEqual(web.video_summary(root, folder, {})["minutes"], 10)
            opened = []
            real = web._json
            with patch.object(web, "_json", side_effect=lambda p: opened.append(p) or real(p)):
                web.video_summary(root, folder, {})
            self.assertFalse([p for p in opened if p.parent == stages])


if __name__ == "__main__":
    unittest.main()
