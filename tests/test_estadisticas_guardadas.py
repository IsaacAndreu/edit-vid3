"""«Canales» and «Estadísticas» read what each finished video took from a dozen files per video, on every visit, and
the «Errores» labels once per video (21-12: 1.2 of 1.7 s with 450 videos; 14-58 s on the loaded server). Now each
file is read once and again only when it changes. With imperfect data: a broken stage file, labels that are not
dicts, journal lines that are not JSON or not objects."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline import estadisticas, feedback, gasto


def _touch_later(path: Path) -> None:
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


def _video(root: Path, slug: str, usd: float) -> None:
    work, out = root / "work" / slug, root / "out" / slug
    (work / ".stages").mkdir(parents=True)
    out.mkdir(parents=True)
    (work / "costs.json").write_text(json.dumps({"totalUsd": usd}))
    (work / ".stages" / "a.json").write_text(json.dumps({"seconds": 120}))
    (work / ".stages" / "b.json").write_text("{roto")                       # half written
    (work / "timeline.json").write_text(json.dumps({"fps": 30, "durationInFrames": 1800}))
    (out / "manifest.json").write_text(json.dumps({"shots": [{"source": "youtube", "media": "x"}, {"source": "", "media": ""}]}))


class ProductionKept(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for slug, usd in (("uno", 0.5), ("uno-b", 1.25)):
            _video(self.root, slug, usd)
        labels = self.root / feedback.LABELS
        labels.parent.mkdir(parents=True)
        labels.write_text(json.dumps({"uno/s001": {"verdict": "incorrecta"}, "uno/s002": {"verdict": "correcta"},
                                      "uno-b/s001": {"verdict": "dudosa"}, "uno/s003": "no es un dict",
                                      "sin-barra": {"verdict": "correcta"}, "uno/s004": {"verdict": "rara"}}))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_same_figures_as_before(self) -> None:
        made = estadisticas.production(self.root, "uno")
        self.assertEqual(made["usd"], 0.5)
        self.assertEqual(made["minutes"], 2)
        self.assertEqual(made["duration"], 60)
        self.assertEqual(made["shots"], 2)
        self.assertEqual(made["mix"], {"youtube": 1, "gráficos": 1})
        self.assertEqual(made["labels"], {"correcta": 1, "incorrecta": 1, "dudosa": 0})
        self.assertEqual(estadisticas.production(self.root, "uno-b")["labels"], {"correcta": 0, "incorrecta": 0, "dudosa": 1})
        self.assertEqual(estadisticas.production(self.root, "nada")["labels"], {"correcta": 0, "incorrecta": 0, "dudosa": 0})

    def test_labels_read_once_for_many_videos(self) -> None:
        reads = []
        real = feedback.labels
        with patch.object(feedback, "labels", side_effect=lambda root: reads.append(root) or real(root)):
            for _ in range(3):
                for slug in ("uno", "uno-b", "nada"):
                    estadisticas.production(self.root, slug)
        self.assertLessEqual(len(reads), 1)

    def test_files_read_again_only_when_they_change(self) -> None:
        estadisticas.production(self.root, "uno")
        opened = []
        real = estadisticas._read
        with patch.object(estadisticas, "_read", side_effect=lambda p: opened.append(p) or real(p)):
            estadisticas.production(self.root, "uno")
            self.assertEqual(opened, [])
            costs = self.root / "work" / "uno" / "costs.json"
            costs.write_text(json.dumps({"totalUsd": 3}))
            _touch_later(costs)
            self.assertEqual(estadisticas.production(self.root, "uno")["usd"], 3)
            (self.root / "work" / "uno" / ".stages" / "c.json").write_text(json.dumps({"seconds": 600}))
            self.assertEqual(estadisticas.production(self.root, "uno")["minutes"], 12)
        labels = self.root / feedback.LABELS
        labels.write_text(json.dumps({"uno/s009": {"verdict": "dudosa"}}))
        _touch_later(labels)
        self.assertEqual(estadisticas.production(self.root, "uno")["labels"], {"correcta": 0, "incorrecta": 0, "dudosa": 1})

    def test_a_caller_cannot_spoil_the_kept_copy(self) -> None:
        made = estadisticas.production(self.root, "uno")
        made["mix"]["youtube"] = 99
        made["labels"]["correcta"] = 99
        again = estadisticas.production(self.root, "uno")
        self.assertEqual(again["mix"]["youtube"], 1)
        self.assertEqual(again["labels"]["correcta"], 1)


class QuotaKept(unittest.TestCase):
    def test_journal_added_up_once_per_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            journal = root / "cache" / "ytapi"
            journal.mkdir(parents=True)
            day = journal / "registro-2026-12-20.jsonl"
            day.write_text("\n".join([json.dumps({"slug": "uno", "units": 100, "endpoint": "search"}),
                                      "no es json", "[1, 2]", json.dumps({"slug": "uno", "units": "x"}),
                                      json.dumps({"slug": "uno", "units": 1, "endpoint": "videos"}),
                                      json.dumps({"units": 0})]))
            summary = root / "work" / "viejo" / "candidates" / "_summary.json"
            summary.parent.mkdir(parents=True)
            summary.write_text(json.dumps({"youtubeRequests": {"search-api": 2}}))
            broken = root / "work" / "roto" / "candidates" / "_summary.json"
            broken.parent.mkdir(parents=True)
            broken.write_text(json.dumps({"youtubeRequests": ["no", "dict"]}))
            first = gasto.youtube_quota(root)
            self.assertEqual(first["uno"], {"searches": 1, "units": 101, "estimated": False})
            self.assertEqual(first["viejo"], {"searches": 2, "units": 202, "estimated": True})
            self.assertNotIn("roto", first)
            reads = []
            real = Path.read_text
            with patch.object(Path, "read_text", lambda self, *a, **k: reads.append(self) or real(self, *a, **k)):
                self.assertEqual(gasto.youtube_quota(root), first)
                self.assertEqual(reads, [])
                with day.open("a") as f:
                    f.write("\n" + json.dumps({"slug": "uno", "units": 100, "endpoint": "search"}))
                _touch_later(day)
                self.assertEqual(gasto.youtube_quota(root)["uno"], {"searches": 2, "units": 201, "estimated": False})


class ChannelKept(unittest.TestCase):
    def test_channel_of_each_video_without_copying_the_config_each_time(self) -> None:
        from pipeline import context, web

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.yaml").write_text("canal: general\nmucho: [" + ", ".join(str(i) for i in range(2000)) + "]\n")
            group = root / "materiales" / "motor"
            (group / "v1").mkdir(parents=True)
            (group / "v2").mkdir()
            (root / "materiales" / "suelto").mkdir()
            (group / "config.yaml").write_text("canal: motor\n")
            (group / "v2" / "config.yaml").write_text("canal: [roto\n")             # broken YAML: the group's
            self.assertEqual(web._channel_of(root, group / "v1"), "motor")
            self.assertEqual(web._channel_of(root, group / "v2"), "motor")
            self.assertEqual(web._channel_of(root, root / "materiales" / "suelto"), "general")
            parsed = []
            real = context.load_config
            with patch.object(web, "load_config", side_effect=lambda p=None: parsed.append(p) or real(p)):
                for _ in range(50):
                    web._channel_of(root, root / "materiales" / "suelto")
                    web._channel_of(root, group / "v1")
                self.assertEqual(parsed, [])
                (group / "v1" / "config.yaml").write_text("canal: otro\n")
                self.assertEqual(web._channel_of(root, group / "v1"), "otro")


if __name__ == "__main__":
    unittest.main()
