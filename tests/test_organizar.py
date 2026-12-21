"""«Para subir» and «Guiones» (pipeline/organizar.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pipeline import organizar
from test_agenda import _site, _video

YOUTUBE = """TÍTULO (elige uno)
1. La multa más grande
2. Booking contra la CNMC
3. 413 millones

DESCRIPCIÓN
Una historia de hoteles.

0:00 Intro
3:11 La cláusula

ETIQUETAS
booking, cnmc

COMENTARIO FIJADO (publícalo tú y fíjalo)
¿Reservas directo?

POST DE COMUNIDAD (el día de la publicación)
¡Nuevo vídeo!

SUBTÍTULOS: sube subtitulos.es.srt en YouTube Studio → Subtítulos
"""


def test_youtube_txt_in_sections():
    s = organizar.youtube_sections(YOUTUBE)
    assert s["DESCRIPCIÓN"].startswith("Una historia") and "3:11 La cláusula" in s["DESCRIPCIÓN"]
    assert s["ETIQUETAS"] == "booking, cnmc" and s["COMENTARIO FIJADO"] == "¿Reservas directo?"
    assert s["SUBTÍTULOS"].startswith("sube subtitulos")


def test_done_videos_come_with_titles_texts_and_files(tmp_path: Path):
    root = _site(tmp_path)
    _video(root, "negocios", "n1", done=True)
    _video(root, "negocios", "n2", published="2026-10-01")
    out = root / "out" / "n1"
    (out / "youtube.txt").write_text(YOUTUBE, encoding="utf-8")
    (out / "miniaturas").mkdir()
    (out / "miniaturas" / "miniatura-1.jpg").write_bytes(b"jpg")
    (out / "subtitulos.es.srt").write_text("1\n", encoding="utf-8")
    videos = organizar.to_upload(root)
    assert [v["slug"] for v in videos] == ["n1"]                         # the uploaded one is not there
    v = videos[0]
    assert v["titles"] == ["La multa más grande", "Booking contra la CNMC", "413 millones"]
    assert {f["path"] for f in v["files"]} == {"video-final.mp4", "miniaturas/miniatura-1.jpg", "subtitulos.es.srt"}
    assert v["date"]                                                      # its day in the calendar


def test_the_scripts_each_channel_still_needs(tmp_path: Path, monkeypatch):
    from datetime import date, datetime, time

    from pipeline import agenda

    real_plan = agenda.plan                                  # in the morning: today's slot is still to come
    monkeypatch.setattr(agenda, "plan", lambda root, start=None, days=14, now=None, listed=None: real_plan(
        root, start, days, now or datetime.combine(date.today(), time(6, 0)), listed))
    root = _site(tmp_path)
    _video(root, "gimnasia", "g1", done=True)
    from pipeline import agenda

    agenda.add_idea(root, "La caída de Biles", channel="gimnasia")
    needed = {c["channel"]: c for c in organizar.scripts_needed(root, 14)}
    gim, neg = needed["gimnasia"], needed["negocios"]
    assert neg["missing"] == neg["slots"] and gim["missing"] == gim["slots"] - 1
    assert gim["ideas"][0]["title"] == "La caída de Biles" and gim["ready"] == 1
    assert "Te faltan" in organizar.scripts_text(root)


def test_a_draft_uses_the_channels_style_and_length(tmp_path: Path, monkeypatch):
    root = _site(tmp_path)
    _video(root, "negocios", "n1")
    (root / "materiales" / "negocios" / "n1" / "guion.txt").write_text("Estilo del canal. " * 300, encoding="utf-8")
    seen = {}

    def fake(ctx, **kwargs):
        seen.update(kwargs)
        return {"title": "Booking", "script": "## UNO\n" + "Frase del guion. " * 250 + "Dato [COMPROBAR]."}

    monkeypatch.setattr("pipeline.llm.complete_json", fake)
    d = organizar.draft_script(root, "negocios", {"title": "Booking y la CNMC", "note": "la multa"})
    assert "Estilo del canal" in seen["user"] and "unas 900 palabras" in seen["user"] and "NOTA: la multa" in seen["user"]
    assert d["check"] == 1 and d["script"].startswith("## UNO")
    with pytest.raises(ValueError):
        organizar.draft_script(root, "negocios", {"title": ""})


def test_finished_videos_get_stills_for_your_thumbnail(tmp_path: Path):
    import subprocess

    root = _site(tmp_path)
    _video(root, "negocios", "n1", done=True)
    final = root / "out" / "n1" / "video-final.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:duration=4",
                    str(final)], check=True)
    import time

    organizar.to_upload(root)                      # the page never waits for ffmpeg: the stills come in the background
    deadline = time.time() + 30
    while organizar._STILLS_RUNNING and time.time() < deadline:
        time.sleep(0.1)
    v = organizar.to_upload(root)[0]
    stills = [f for f in v["files"] if f.get("still")]
    assert len(stills) == 8 and stills[0]["path"] == "fotogramas/fotograma-1.jpg"


def test_a_real_case_draft_follows_its_structure(tmp_path: Path, monkeypatch):
    import shutil

    root = _site(tmp_path)
    (root / "formatos").mkdir()
    for name in ("caso-real", "historia"):
        shutil.copy(Path(__file__).parents[1] / "formatos" / f"{name}.yaml", root / "formatos" / f"{name}.yaml")
    seen = {}

    def fake(ctx, **kwargs):
        seen.update(kwargs)
        return {"title": "Christa Pike", "script": "Miércoles 30 de septiembre. " * 100}

    monkeypatch.setattr("pipeline.llm.complete_json", fake)
    d = organizar.draft_script(root, "negocios", {"title": "Christa Pike", "format": "caso-real"})
    assert "ESTRUCTURA OBLIGATORIA DEL FORMATO «caso-real»" in seen["user"] and "EL CLÍMAX" in seen["user"]
    assert d["format"] == "caso-real"


def test_winners_are_the_videos_that_beat_their_channel(tmp_path: Path, monkeypatch):
    def row(slug, channel, views, vs):
        return {"slug": slug, "channel": channel, "title": slug, "youtube": {"views": views, "vsChannel": vs}}

    report = {"videos": [row("a", "negocios", 1000, 1.0), row("b", "negocios", 9000, 3.2), row("c", "negocios", 500, 0.5),
                         row("solo", "gimnasia", 800, 1.0), row("x", "fails", 300, 1.0), row("y", "fails", 200, 0.7)]}
    monkeypatch.setattr("pipeline.estadisticas.report", lambda root, refresh=False, listed=None: report)
    wins = organizar.winners(tmp_path)
    assert [w["slug"] for w in wins["negocios"]] == ["b"]           # only the one well above the channel's usual
    assert [w["slug"] for w in wins["fails"]] == ["x"]              # none stands out: the best one
    assert "gimnasia" not in wins                                   # one video says nothing yet


def test_more_like_the_winner_avoids_what_was_done(tmp_path: Path, monkeypatch):
    root = _site(tmp_path)
    _video(root, "negocios", "n1", done=True)
    folder = root / "materiales" / "negocios" / "n1"
    (folder / "guion.txt").write_text("Booking pagó 413 millones.", encoding="utf-8")
    seen = {"calls": 0}

    def fake(ctx, **kwargs):
        seen["calls"] += 1
        seen.update(kwargs)
        return {"ideas": [{"title": "La multa de Ryanair", "note": "otra multa récord"}, {"title": ""}]}

    monkeypatch.setattr("pipeline.llm.complete_json", fake)
    d = organizar.similar_ideas(root, "n1", count=3)
    assert "Booking pagó" in seen["user"] and "TEMAS YA HECHOS" in seen["user"] and "3 temas" in seen["system"]
    assert [i["title"] for i in d["ideas"]] == ["La multa de Ryanair"] and d["channel"] == "negocios"
    organizar.similar_ideas(root, "n1")                              # cached: no second call
    assert seen["calls"] == 1
    organizar.similar_ideas(root, "n1", refresh=True)
    assert seen["calls"] == 2


def test_a_german_channel_drafts_in_german(tmp_path: Path, monkeypatch):
    root = _site(tmp_path)
    (root / "canales" / "leonida.yaml").write_text(
        "align: {language: de}\nideas: {words: 1500}\n",
        encoding="utf-8")
    seen = {}

    def fake(ctx, **kwargs):
        seen.update(kwargs)
        return {"title": "GTA 6: Vice City", "script": "Das ist Miami. " * 100}

    monkeypatch.setattr("pipeline.llm.complete_json", fake)
    organizar.draft_script(root, "leonida", {"title": "GTA 6: Vice City vs. Miami"})
    assert "IDIOMA: escribe el guion y el título en alemán" in seen["user"]
    assert "unas 1500 palabras" in seen["user"]
    organizar.draft_script(root, "negocios", {"title": "Booking"})
    assert "IDIOMA" not in seen["user"]


def test_a_draft_leans_on_the_material_that_already_exists(tmp_path: Path, monkeypatch):
    import json as _json

    from pipeline import library, material

    root = _site(tmp_path)
    _video(root, "negocios", "n1")
    base = library._base(root) / "booking"
    base.mkdir(parents=True)
    (base / "library.json").write_text(_json.dumps({"name": "Booking.com", "videos": {
        "yt:a": {"title": "Booking fined by the CNMC", "channel": "RTVE"}}, "photos": {},
        "stats": {"yt:a": {"used": 2}}}))
    (library._base(root) / "otro").mkdir()
    (library._base(root) / "otro" / "library.json").write_text(_json.dumps({"name": "Airbnb", "videos": {
        "yt:b": {"title": "Airbnb story", "channel": "X"}}, "photos": {}, "stats": {}}))
    material.save(root / "materiales" / "negocios" / "n1", clips={"oficina.mp4": "oficinas de Booking en Ámsterdam"})
    text = organizar.existing_material(root, "negocios", "Booking.com y la multa de la CNMC")
    assert "Booking fined by the CNMC (RTVE)" in text and "Airbnb" not in text
    assert "oficinas de Booking en Ámsterdam" in text
    assert organizar.existing_material(root, "otro-canal", "nada que ver") == ""
    seen = {}

    def fake(ctx, **kwargs):
        seen.update(kwargs)
        return {"title": "Booking", "script": "Frase del guion. " * 250}

    monkeypatch.setattr("pipeline.llm.complete_json", fake)
    organizar.draft_script(root, "negocios", {"title": "Booking.com y la CNMC"})
    assert "MATERIAL QUE YA EXISTE" in seen["user"]


def test_each_channel_writes_its_scripts_with_its_own_structure():
    assert "La fuente" in organizar.script_structure({"guion": {"estructura": "juego_errores"}})
    assert organizar.script_structure({"guion": {"estructura": "Primero A, luego B"}}) == "Primero A, luego B"
    game = {"ideas": {"about": "un canal sobre GTA 6"}}
    assert organizar.script_structure(game) == organizar.STRUCTURES["juego"]
    assert organizar.script_structure(game, has_format=True) == ""            # its format already says how
    assert organizar.script_structure({"ideas": {"about": "megaproyectos"}}) == ""


def test_retention_rules_only_when_switched_on_and_with_the_voices_pace(tmp_path: Path, monkeypatch):
    """guion.retencion: the re-engagement points at minutes 3 and 6 in words, the ending in one dry line."""

    from types import SimpleNamespace

    off = SimpleNamespace(section=lambda name: {})
    assert organizar.draft_system(off) == organizar.DRAFT_SYSTEM and organizar.retention_rules(off) == ""
    on = SimpleNamespace(section=lambda name: {"retencion": True} if name == "guion" else
                         {"words_per_second": 2.5} if name == "gancho" else {})
    system = organizar.draft_system(on)
    assert "palabra 450 (minuto 3)" in system and "palabra 900 (minuto 6)" in system
    assert "Cierra en seco" in system and "Cierra con una pregunta" not in system

    from pipeline import imagen_guion

    seen = {}
    monkeypatch.setattr("pipeline.llm.complete_json", lambda ctx, **kw: seen.update(kw) or {"cambios": []})
    look = lambda ctx, text, title: {"shares": {"sin_imagen": 30}, "verdict": "", "sinImagen": [  # noqa: E731
        {"n": 1, "text": "Imagina que sí.", "idea": ""}]}
    imagen_guion.fix(on, "Imagina que sí.", review_fn=look)
    assert "Reglas de retención" in seen["system"]
