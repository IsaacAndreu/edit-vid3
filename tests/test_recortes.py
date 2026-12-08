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
