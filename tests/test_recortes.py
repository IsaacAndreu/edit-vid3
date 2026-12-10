"""Tema «recortes» entre los clips (8-12): con graphics.map_style: recortes, el mapa que la IA elige cuando el guion
nombra un sitio sale como el mapa grabado del Atlas. Apagado por defecto. Datos imperfectos: un sitio sin
coordenadas, una fecha demasiado larga, un índice de zoom que no existe, un mapa sólo con países."""

from __future__ import annotations

import json

from pipeline import atlas_guion, recortes


class Ctx:
    def __init__(self, graphics):
        self.graphics = graphics

    def section(self, name):
        return self.graphics if name == "graphics" else {}


def _valid(scene, seconds, tmp_name):
    board = {"meta": {"slug": tmp_name, "title": "x", "brand": {"name": "", "icon": ""}, "chapters": [], "duration": seconds},
             "audio": {}, "scenes": [scene]}
    path = atlas_guion.PROJECT_ROOT / "storyboards" / f"{tmp_name}.json"
    path.write_text(json.dumps(board, ensure_ascii=False))
    try:
        return atlas_guion.validate(path)
    finally:
        path.unlink(missing_ok=True)


def test_it_is_off_unless_the_channel_asks_for_it():
    assert not recortes.active(Ctx({}))
    assert not recortes.active(Ctx({"map_style": "satellite"}))
    assert recortes.active(Ctx({"map_style": "Recortes"}))


def test_a_route_between_places_becomes_the_engraved_map_with_its_card_and_date():
    graphic = {"type": "map", "title": None, "countries": ["Spain"], "route": True, "zoom": 7, "date": "3 de mayo de 2019, de madrugada",
               "points": [{"name": "Madrid", "lon": -3.70, "lat": 40.42, "note": None},
                          {"name": "Sin coordenadas", "lon": None, "lat": None},
                          {"name": "Valencia", "lon": -0.38, "lat": 39.47, "note": "350 km"}]}
    out = recortes.map_graphic(Ctx({"map_style": "recortes"}), graphic, 8.0)
    scene = out["scene"]
    assert out["type"] == "recortes" and scene["type"] == "atlas-engraved-map" and scene["theme"] == "recortes"
    assert [p["name"] for p in scene["points"]] == ["MADRID", "VALENCIA"]          # the one without coordinates is left out
    assert len(scene["camera"]) == 1                                               # zoom 7: no such place
    assert scene["routes"][0]["path"] == [[-3.70, 40.42], [-0.38, 39.47]]
    assert scene["regions"][0]["country"] == "Spain" and scene["regions"][0]["style"] == "fill"
    kinds = [o["kind"] for o in scene["overlays"]]
    assert kinds == ["fig-card"]                                                   # the date is too long for cut-out letters
    assert [line["text"] for line in scene["overlays"][0]["lines"]] == ["Madrid,", "350 km"]
    assert all(k["at"]["t"] <= 8.0 for k in scene["camera"]) and all(p["at"]["t"] < 8.0 for p in scene["points"])
    assert _valid(scene, 8.0, "zz-test-recortes-ruta") is None


def test_a_country_alone_is_centred_by_its_geocode_and_a_short_date_is_cut_out(monkeypatch):
    from pipeline import graphics

    monkeypatch.setattr(graphics, "geocode", lambda ctx, q: (-102.5, 23.6) if q == "Mexico" else None)
    graphic = {"type": "map", "title": "Huyó a México", "countries": ["Mexico", "Atlantis"], "points": [], "date": "1994",
               "regionLabel": "MÉXICO"}
    scene = recortes.map_scene(Ctx({}), graphic, 6.0)
    assert scene["camera"][0]["center"] == [-102.5, 23.6] and scene["camera"][0]["zoom"] <= 4.5
    assert scene["regions"][0]["label"] == "MÉXICO" and "routes" not in scene
    ransom = [o for o in scene["overlays"] if o["kind"] == "ransom"]
    assert ransom and ransom[0]["text"] == "1994"
    assert recortes.map_scene(Ctx({}), {"type": "map", "countries": ["Atlantis"], "points": []}, 6.0) is None


def test_the_camera_fits_far_places_and_crosses_the_date_line():
    (lon, lat), zoom = recortes._camera([(170.0, -40.0), (-170.0, -40.0)])
    assert abs(abs(lon) - 180) < 1 and zoom > 4                                  # 20° apart, not 340°
    _, wide = recortes._camera([(-74.0, 40.7), (139.7, 35.7)])
    _, near = recortes._camera([(-3.70, 40.42), (-3.60, 40.50)])
    assert 1.6 <= wide < near <= 60


SCRIPT = ("Aquella noche, a las cuatro de la madrugada, la vecina oyó un golpe. Días después apareció el testamento "
          "firmado el 12 de marzo de 2001. El País tituló: detenido el sospechoso del crimen de la calle Mayor.")


def test_the_pieces_are_off_with_only_the_map_style_and_on_with_the_whole_theme():
    assert not recortes.pieces_active(Ctx({"map_style": "recortes"}))
    assert recortes.pieces_active(Ctx({"style": "RECORTES"})) and recortes.active(Ctx({"style": "recortes"}))


def test_the_clock_only_shows_an_hour_the_script_says():
    ok = recortes.piece("hora", {"time": "04:00", "said": "a las cuatro de la madrugada", "title": "oyó un golpe"}, SCRIPT)
    assert ok == {"type": "hora", "time": "4:00", "said": "a las cuatro de la madrugada", "title": "oyó un golpe"}
    # an hour nobody said, a time that is not a time, minutes not said, a phrase not in the script, an invented title
    assert recortes.piece("hora", {"time": "5:00", "said": "a las cuatro de la madrugada"}, SCRIPT) is None
    assert recortes.piece("hora", {"time": "de madrugada", "said": "a las cuatro de la madrugada"}, SCRIPT) is None
    assert recortes.piece("hora", {"time": "4:20", "said": "a las cuatro de la madrugada"}, SCRIPT) is None
    assert recortes.piece("hora", {"time": "4:00", "said": "a las cuatro de la tarde"}, SCRIPT) is None
    assert recortes.piece("hora", {"time": "4:00", "said": "a las cuatro de la madrugada", "title": "el asesino entró"},
                          SCRIPT)["title"] is None
    assert recortes.piece("hora", {"time": "16:00", "said": "a las cuatro de la madrugada"}, SCRIPT)["time"] == "16:00"


def test_the_document_keeps_its_said_title_and_drops_an_invented_date():
    doc = recortes.piece("documento", {"title": "el testamento firmado", "date": "3 de abril de 1999"}, SCRIPT)
    assert doc == {"type": "documento", "title": "el testamento firmado", "date": None}
    assert recortes.piece("documento", {"title": "la carta de despedida"}, SCRIPT) is None
    assert recortes.piece("documento", {"title": ""}, SCRIPT) is None
    assert recortes.piece("documento", {"title": "testamento", "date": "12 de marzo de 2001"}, SCRIPT)["date"] == "12 de marzo de 2001"


def test_news_press_and_pieces_become_valid_paper_scenes():
    news = {"type": "news", "headline": "Detenido el sospechoso del crimen de la calle Mayor", "body": None, "date": "1994",
            "outlet": "El País", "person": "Juan Pérez"}
    scene = recortes.paper_scene(news, 6.0, {"src": "people/juan.png"})
    kinds = [o["kind"] for o in scene["overlays"]]
    assert scene["type"] == "atlas-blank" and kinds == ["clipping", "sticker", "ransom"]
    assert scene["overlays"][1]["src"] == "people/juan.png" and scene["overlays"][1]["tag"] == "JUAN PÉREZ"
    assert _valid(scene, 6.0, "zz-test-recortes-news") is None
    # no photo (the person has no cutout) and a short graphic: the clipping alone, centred
    short = recortes.paper_scene({**news, "person": None}, 3.0, None)
    assert [o["kind"] for o in short["overlays"]] == ["clipping"] and short["overlays"][0]["x"] == 0.5
    press = {"type": "press", "items": [{"headline": "Uno", "outlet": None, "date": None}, {"headline": ""},
                                        {"headline": "Dos", "outlet": "ABC", "date": "1995"}]}
    scene = recortes.paper_scene(press, 5.0)
    assert [o["headline"] for o in scene["overlays"]] == ["Uno", "Dos"] and scene["overlays"][1]["sub"] == "ABC · 1995"
    assert _valid(scene, 5.0, "zz-test-recortes-press") is None
    assert recortes.paper_scene({"type": "press", "items": [{"headline": None}]}, 5.0) is None
    for piece in (recortes.piece("hora", {"time": "4:00", "said": "a las cuatro de la madrugada"}, SCRIPT),
                  recortes.piece("documento", {"title": "testamento", "date": "12 de marzo de 2001"}, SCRIPT)):
        assert _valid(recortes.paper_scene(piece, 6.0), 6.0, f"zz-test-recortes-{piece['type']}") is None
    assert recortes.paper_scene({"type": "chart"}, 6.0) is None


def test_the_planner_offers_the_clock_and_the_document_only_with_the_theme(tmp_path, monkeypatch):
    from pipeline import graphics
    from pipeline.context import RunContext

    asked = {}

    def fake(ctx, **kwargs):
        asked["system"] = kwargs["system"]
        return {"graphics": []}

    monkeypatch.setattr(graphics, "complete_json", fake)
    sents = [{"n": i, "start": i * 5.0, "end": i * 5.0 + 4.5, "text": "Frase."} for i in range(40)]
    for config, offered in (("graphics:\n  map_style: recortes\n", False), ("", False),
                            ("graphics:\n  style: recortes\n  types: [map, news]\n", True)):
        (tmp_path / "config.yaml").write_text(config)
        graphics.plan(RunContext.create("v", root=tmp_path), sents, 200.0)
        allowed = asked["system"].split("Tipos permitidos en este canal:")[1].split("\n")[0]
        assert ("hora" in allowed and "documento" in allowed and '"hora"' in asked["system"]) is offered, config
    assert graphics.clean("hora", {"time": "4:00", "said": "a las cuatro de la madrugada"}, SCRIPT, None, set())["type"] == "hora"


def test_the_photo_of_a_news_sticker_is_copied_to_the_render():
    """The sticker only had `src`: render.graphic_media copies only {src, kind} media, so the photo was left out of
    the render's folder."""
    from pipeline import render

    news = {"type": "news", "headline": "Detenido el sospechoso", "body": None, "date": None, "outlet": None,
            "person": "Juan Pérez", "media": {"src": "people/juan.png", "kind": "image", "layout": "person"}}
    made = recortes.paper_graphic(Ctx({"style": "recortes"}), news, 6.0, [])
    assert [m["src"] for m in render.graphic_media(made)] == ["people/juan.png"]
    # too short for the sticker: nothing to copy
    short = recortes.paper_graphic(Ctx({"style": "recortes"}), news, 3.0, [])
    assert render.graphic_media(short) == [] and "files" not in short


def test_the_view_of_the_camera_becomes_the_box_of_the_relief_and_none_where_it_would_not_show():
    # Madrid → Valencia, two camera keys: the box covers both views, with margin
    box = recortes.view_bbox([{"center": [-3.7, 40.4], "zoom": 18}, {"center": [-0.4, 39.5], "zoom": 24.5}])
    west, south, east, north = box
    assert west < -3.7 - 10 and east > -0.4 + 7 and south < 39.5 < 40.4 < north
    assert recortes.view_bbox([{"center": [178.0, -17.0], "zoom": 20}]) is None     # crosses the antimeridian
    assert recortes.view_bbox([{"center": [0.0, 20.0], "zoom": 2}]) is None          # almost the whole world
    assert recortes.view_bbox([{"center": [10.0, 89.0], "zoom": 30}])[3] <= 84        # polar latitude clamped


class RunCtx(Ctx):
    def __init__(self, graphics, root, work_dir):
        super().__init__(graphics)
        self.root, self.work_dir = root, work_dir


def test_the_relief_is_off_by_default_and_a_failure_leaves_the_map_without_it(tmp_path, monkeypatch, capsys):
    import subprocess

    scene = {"camera": [{"center": [-3.7, 40.4], "zoom": 18}]}
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append(a) or subprocess.CompletedProcess(a, 1, "", "sin red"))
    assert recortes.hillshade(RunCtx({}, tmp_path, tmp_path / "w"), scene) is None and calls == []
    assert recortes.hillshade(RunCtx({"map_hillshade": True}, tmp_path, tmp_path / "w"), scene) is None
    assert len(calls) == 1 and "Mapa sin relieve" in capsys.readouterr().out
    # a world map: no relief and no download
    assert recortes.hillshade(RunCtx({"map_hillshade": True}, tmp_path, tmp_path / "w"), {"camera": [{"center": [0, 0], "zoom": 1}]}) is None
    assert len(calls) == 1


def test_the_relief_is_generated_once_copied_next_to_the_timeline_and_declared_for_the_render(tmp_path, monkeypatch):
    import subprocess

    from pipeline import render

    calls = []

    def fake_run(cmd, **_):
        calls.append(cmd)
        name = cmd[cmd.index("hillshade") + 1]
        folder = tmp_path / "public" / "atlas-data" / "hillshade"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.png").write_bytes(b"png")
        (folder / f"{name}.json").write_text(json.dumps({"bounds": [-20, 30, 10, 50], "src": f"atlas-data/hillshade/{name}.png"}))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(recortes, "map_scene", lambda ctx, graphic, seconds: {"type": "atlas-engraved-map",
                                                                             "camera": [{"center": [-3.7, 40.4], "zoom": 18}]})
    ctx = RunCtx({"map_hillshade": True}, tmp_path, tmp_path / "w")
    made = recortes.map_graphic(ctx, {"type": "map"}, 6.0)
    shade = made["scene"]["hillshade"]
    assert shade["bounds"] == [-20, 30, 10, 50] and (tmp_path / "w" / shade["src"]).read_bytes() == b"png"
    assert [m["src"] for m in render.graphic_media(made)] == [shade["src"]]
    recortes.map_graphic(ctx, {"type": "map"}, 6.0)
    assert len(calls) == 1                                   # cached in public/atlas-data/hillshade
