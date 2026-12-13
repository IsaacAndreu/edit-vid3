"""Foto de archivo con la frase (10-12, Vox 2): con graphics.photo_phrase el grafista puede elegir «frase»; la frase
tiene que ser del guion, la cifra resaltada tiene que estar escrita en ella y sin foto no sale nada. En el Atlas
(visual.archive_photos) sólo se ofrecen las fotos que traen su crédito. Datos imperfectos: una frase parafraseada,
una cifra que no está en la frase, un resaltado que no es una cifra, una foto sin crédito, un yaml roto."""

from __future__ import annotations

import json

from pipeline import atlas_guion, frase_foto, graphics

SCRIPT = ("En 1950 la ciudad tenía 1,6 millones de habitantes y el puerto movía más carbón que ningún otro del "
          "Mediterráneo. Hoy casi nadie recuerda aquellas grúas.")


def test_only_a_literal_phrase_with_its_figure_written_in_it_becomes_a_graphic():
    ok = graphics.clean("frase", {"text": "En 1950 la ciudad tenía 1,6 millones de habitantes", "highlight": "1,6 millones",
                                  "query": "Puerto de Barcelona"}, SCRIPT, None, set())
    assert ok == {"type": "frase", "text": "En 1950 la ciudad tenía 1,6 millones de habitantes",
                  "highlight": "1,6 millones", "query": "Puerto de Barcelona"}
    # paraphrased: not said
    assert frase_foto.clean({"text": "En los cincuenta vivían casi dos millones de personas allí", "query": "x"}, SCRIPT) is None
    # the figure is not written in the phrase, or is not a figure: the phrase stays, unmarked
    assert frase_foto.clean({"text": "Hoy casi nadie recuerda aquellas grúas", "highlight": "1,6 millones",
                             "query": "grúas del puerto"}, SCRIPT)["highlight"] is None
    assert frase_foto.clean({"text": "Hoy casi nadie recuerda aquellas grúas", "highlight": "grúas",
                             "query": "grúas"}, SCRIPT)["highlight"] is None
    # no subject for the photo, or a sentence too short
    assert frase_foto.clean({"text": "Hoy casi nadie recuerda aquellas grúas", "query": ""}, SCRIPT) is None
    assert frase_foto.clean({"text": "Hoy casi", "query": "grúas"}, SCRIPT) is None


class Ctx:
    def __init__(self, graphics_cfg):
        self.graphics = graphics_cfg

    def section(self, name):
        return self.graphics if name == "graphics" else {}


def test_without_a_photo_there_is_no_graphic_and_with_one_the_scene_validates(monkeypatch):
    from pipeline import places, render

    graphic = frase_foto.clean({"text": "En 1950 la ciudad tenía 1,6 millones de habitantes", "highlight": "1,6 millones",
                                "query": "Puerto"}, SCRIPT)
    monkeypatch.setattr(places, "photo", lambda ctx, q, session=None: None)
    assert frase_foto.make(Ctx({"photo_phrase": True}), graphic, 6.0) is None
    monkeypatch.setattr(places, "photo", lambda ctx, q, session=None: {"src": "graphics/places/ab.jpg", "kind": "image",
                                                                       "source": "wikimedia", "credit": "Foto: Wikipedia"})
    made = frase_foto.make(Ctx({"photo_phrase": True}), graphic, 6.0)
    scene = made["scene"]
    assert scene["type"] == "atlas-archive-photo" and scene["theme"] == "paper"
    assert scene["photo"] == {"src": "graphics/places/ab.jpg", "credit": "Foto: Wikipedia"}
    assert scene["phrase"]["highlight"] == "1,6 millones" and 0.08 <= scene["phrase"]["wordSeconds"] <= 0.22
    assert [m["src"] for m in render.graphic_media(made)] == ["graphics/places/ab.jpg"]
    assert frase_foto.make(Ctx({"photo_phrase": True, "style": "recortes"}), graphic, 6.0)["scene"]["theme"] == "recortes"
    # 18 words in 4 s: the words still arrive in time
    long = {**graphic, "text": " ".join(["palabra"] * 18), "highlight": None}
    assert frase_foto.scene(long, {"src": "a.jpg"}, 4.0, "paper")["phrase"]["wordSeconds"] * 18 <= 4.0 * 0.6
    _valid(scene)


def _valid(scene):
    slug = "zz-test-frase"
    board = {"meta": {"slug": slug, "title": "x", "brand": {"name": "", "icon": ""}, "chapters": [], "duration": 6},
             "audio": {}, "scenes": [scene]}
    path = atlas_guion.PROJECT_ROOT / "storyboards" / f"{slug}.json"
    path.write_text(json.dumps(board, ensure_ascii=False))
    try:
        return atlas_guion.validate(path)
    finally:
        path.unlink(missing_ok=True)


def test_a_highlight_that_is_not_in_the_phrase_does_not_validate():
    scene = frase_foto.scene({"text": "En 1950 la ciudad tenía 1,6 millones", "highlight": "1,6 millones"},
                             {"src": "a.jpg", "credit": "Foto: X"}, 5.0, "paper")
    assert _valid(scene) is None
    scene["phrase"]["highlight"] = "2 millones"
    assert "highlight" in (_valid(scene) or "")
    scene["phrase"].pop("highlight")
    scene["photo"].pop("credit")
    assert "credit" in (_valid(scene) or "")


def test_the_planner_offers_the_phrase_only_with_the_option(tmp_path, monkeypatch):
    from pipeline.context import RunContext

    asked = {}

    def fake(ctx, **kwargs):
        asked["system"] = kwargs["system"]
        return {"graphics": []}

    monkeypatch.setattr(graphics, "complete_json", fake)
    sents = [{"n": i, "start": i * 5.0, "end": i * 5.0 + 4.5, "text": "Frase."} for i in range(40)]
    for config, offered in (("", False), ("graphics:\n  photo_phrase: false\n", False),
                            ("graphics:\n  photo_phrase: true\n", True),
                            ("graphics:\n  photo_phrase: true\n  types: [map]\n", True)):
        (tmp_path / "config.yaml").write_text(config)
        graphics.plan(RunContext.create("v", root=tmp_path), sents, 200.0)
        allowed = asked["system"].split("Tipos permitidos en este canal:")[1].split("\n")[0]
        assert ("frase" in allowed.strip(" .").split(", ") and '"frase"' in asked["system"]) is offered, config


def test_the_atlas_offers_only_the_photos_that_bring_their_credit(tmp_path, monkeypatch):
    folder, work = tmp_path / "video", tmp_path / "work"
    (folder / "fotos").mkdir(parents=True)
    for name in ("puerto.jpg", "gruas.png", "sin-credito.jpg", "notas.txt"):
        (folder / "fotos" / name).write_bytes(b"x")
    assert atlas_guion.archive_photos(folder, work, "v") == []            # no credits file: nothing
    (folder / "fotos" / "creditos.yaml").write_text("puerto.jpg: Arxiu Municipal, 1950\ngruas.png: '  '\nnotas.txt: yo\n")
    photos = atlas_guion.archive_photos(folder, work, "v")
    assert photos == [{"src": "atlas-work/v/fotos/puerto.jpg", "credit": "Arxiu Municipal, 1950"}]
    assert (work / "fotos" / "puerto.jpg").is_file() and not (work / "fotos" / "sin-credito.jpg").exists()
    (folder / "fotos" / "creditos.yaml").write_text("puerto.jpg: [roto\n")
    assert atlas_guion.archive_photos(folder, work, "v") == []            # a broken yaml: nothing, no crash

    for visual, want in (({}, False), ({"archive_photos": True}, True)):
        monkeypatch.setattr(atlas_guion, "channel_visual", lambda slug, v=visual: v)
        rules = atlas_guion.option_rules("v", photos)
        assert ("atlas-work/v/fotos/puerto.jpg → Arxiu Municipal, 1950" in rules) is want
    monkeypatch.setattr(atlas_guion, "channel_visual", lambda slug: {"archive_photos": True})
    assert atlas_guion.option_rules("v", []) == ""                       # the option without photos: no rule
