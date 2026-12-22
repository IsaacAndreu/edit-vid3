"""The test copy: same script and voice, made again, and it never gets out (upload, dub, calendar, compilation)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from pipeline import agenda, compilacion, housekeeping, judge, prueba, youtube_upload
from pipeline.context import RunContext, video_folders


def _done(root: Path, slug: str) -> None:
    (root / "out" / slug).mkdir(parents=True, exist_ok=True)
    (root / "out" / slug / "video-final.mp4").write_bytes(b"v")
    (root / "out" / slug / "youtube.txt").write_text("1. Un título cualquiera de gimnasia")
    (root / "work" / slug).mkdir(parents=True, exist_ok=True)
    (root / "work" / slug / "timeline.json").write_text("{}")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "config.yaml").write_text("canal: gimnasia\nshorts: {enabled: true}\nrevisor: {enabled: true, model: m}\n")
    (tmp_path / "canales").mkdir()
    (tmp_path / "canales" / "gimnasia.yaml").write_text(
        "dubbing: {enabled: true, languages: [pt], voices: {pt: {voice_id: x}}}\n")
    folder = tmp_path / "materiales" / "gimnasia" / "hecho"
    folder.mkdir(parents=True)
    (tmp_path / "materiales" / "gimnasia" / "config.yaml").write_text("canal: gimnasia\n")
    for name in ("guion.txt", "voz.mp3", "titulo.txt", "voz.original.mp3", "referencias.txt", "guion-pt.txt", "voz-pt.mp3",
                 ".rehacer", ".doblar-pt"):
        (folder / name).write_text("Un título cualquiera de gimnasia")
    (folder / "config.yaml").write_text("quotes: {count: 3}\n")
    _done(tmp_path, "hecho")
    return tmp_path


def test_the_copy_has_the_same_script_voice_and_settings_and_nothing_else(root):
    made = prueba.create(root, "hecho")
    folder = root / "materiales" / "gimnasia" / "hecho-prueba"
    assert made["video"] == "hecho-prueba" and folder in video_folders(root)
    assert {p.name for p in folder.iterdir()} == {"guion.txt", "voz.mp3", "titulo.txt", "voz.original.mp3", "referencias.txt",
                                                  "config.yaml"}
    cfg = RunContext.create("hecho-prueba", root=root).config
    assert cfg["canal"] == "gimnasia" and cfg["quotes"]["count"] == 3 and cfg["prueba"] == {"de": "hecho"}
    assert cfg["shorts"]["enabled"] is False
    import main

    assert "hecho-prueba" in main.pending_slugs(root)          # the queue takes it by itself
    assert yaml.safe_load((root / "materiales/gimnasia/hecho/config.yaml").read_text()) == {"quotes": {"count": 3}}
    with pytest.raises(ValueError, match="Ya existe"):
        prueba.create(root, "hecho")
    with pytest.raises(ValueError, match="ya es una copia"):
        prueba.create(root, "hecho-prueba")


def test_only_a_finished_video_still_on_disk_and_on_the_list(root):
    (root / "out/hecho" / housekeeping.REMOVED).write_text("{}")
    with pytest.raises(ValueError, match="no está terminado"):
        prueba.create(root, "hecho")
    (root / "out/hecho" / housekeeping.REMOVED).unlink()
    (root / "materiales/_hechos").mkdir()
    (root / "materiales/gimnasia/hecho").rename(root / "materiales/_hechos/hecho")
    with pytest.raises(ValueError, match="quitado de la lista"):
        prueba.create(root, "hecho")


def test_it_never_leaves_the_server(root, monkeypatch):
    from pipeline import doblaje, mychannel, ytapi

    prueba.create(root, "hecho")
    _done(root, "hecho-prueba")
    assert youtube_upload.backlog(root, "gimnasia", {"backlog_all": True}) == ["hecho"]
    with pytest.raises(youtube_upload.UploadError, match="copia de prueba"):
        youtube_upload.upload(root, "hecho-prueba")
    assert "pt" in doblaje.settings(RunContext.create("hecho", root=root))["languages"]
    assert doblaje.settings(RunContext.create("hecho-prueba", root=root))["languages"] == []
    assert [v["slug"] for v in agenda.videos(root)] == ["hecho"]
    assert [v["slug"] for v in compilacion.candidates(root, "gimnasia")] == ["hecho"]

    class Api:                                       # the original is on the channel under this title
        keys = ["k"]
        __init__ = lambda self, ctx: None
        channel = lambda self, handle: {"uploads": "u"}
        uploads = lambda self, playlist, n: [{"title": "Un título cualquiera de gimnasia", "url": "https://y/1"}]
    monkeypatch.setattr(mychannel, "handle_for", lambda *a: "@x")
    monkeypatch.setattr(ytapi, "YouTubeAPI", Api)
    assert housekeeping.find_uploads(root) == ["hecho"]
    import shutil

    shutil.rmtree(root / "materiales/gimnasia/hecho-prueba")        # deleted: its finished video still does not go up
    assert prueba.is_copy(root, "hecho-prueba")


def test_a_video_of_yours_called_prueba_is_an_ordinary_one(root):
    folder = root / "materiales/gimnasia/salto-prueba"
    folder.mkdir()
    (folder / "guion.txt").write_text("x")
    assert not prueba.is_copy(root, "salto-prueba")


def test_it_may_use_the_clips_of_its_original_and_leaves_its_own_free(root):
    prueba.create(root, "hecho")
    copy, other = RunContext.create("hecho-prueba", root=root), RunContext.create("otro", root=root)
    row = lambda cid: [{"candidateId": cid, "sourceStart": 1.0, "sourceEnd": 3.0, "source": "youtube"}]
    judge.register_used(RunContext.create("hecho", root=root), row("yt:a"))
    judge.register_used(RunContext.create("mas", root=root), row("yt:b"))
    judge.register_used(copy, row("yt:c"))
    assert set(judge.used_elsewhere(copy)) == {"yt:b"}
    assert set(judge.used_elsewhere(other)) == {"yt:a", "yt:b"}


def test_the_report_uses_one_reviewer_for_both_and_says_what_is_missing(root):
    prueba.create(root, "hecho")
    with pytest.raises(ValueError, match="aún no está terminado"):
        prueba.report(root, "hecho-prueba")
    _done(root, "hecho-prueba")
    asked = []

    def review(_root, slug, model, max_usd):
        asked.append((slug, model))
        bad = ["repetido", "toma_repetida", "no_tiene_que_ver"] if slug == "hecho" else ["no_tiene_que_ver"]
        return {"shots": 50, "asText": 2, "flagged": [{"problem": p} for p in bad], "stoppedAtBudget": slug == "hecho"}
    result = prueba.report(root, "hecho-prueba", review=review)
    assert asked == [("hecho", "m"), ("hecho-prueba", "m")]
    rows = {r["label"].split(" (")[0]: (r["original"], r["copy"], r["better"]) for r in result["rows"]}
    assert rows["Imágenes repetidas"] == (4.0, 0.0, True) and rows["Planos que se quedaron en texto"] == (2, 2, None)
    assert "hecho: revisión incompleta (llegó al tope de gasto)" in result["notes"][0]
    assert prueba.state(root, "hecho-prueba")["report"] == json.loads((root / "out/hecho-prueba/prueba.json").read_text())
    assert prueba.state(root, "hecho") == {"of": "", "copy": "hecho-prueba", "done": True, "report": result}
