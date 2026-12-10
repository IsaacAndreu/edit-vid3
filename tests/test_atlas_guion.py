"""pipeline/atlas_guion.py: tiempos estimados, órdenes de datos y el bucle de corrección del storyboard."""

import json
import shutil

from pipeline import atlas_guion


def test_estimated_timing_follows_the_script():
    t = atlas_guion.estimated_transcript("Una frase corta. Y otra frase que sigue después.")
    starts = [w["start"] for w in t["words"]]
    assert starts == sorted(starts) and t["words"][0]["word"] == "Una"
    # la pausa de fin de frase: «Y» empieza más tarde que el ritmo normal
    gap = t["words"][3]["start"] - t["words"][2]["start"]
    assert gap > 1 / atlas_guion.WORDS_PER_SECOND + 0.3
    assert t["duration_seconds"] > t["words"][-1]["end"] and t["estimated"]


def test_every_data_kind_becomes_an_atlas_data_command(tmp_path):
    cmds = {
        "contour": atlas_guion.data_commands({"kind": "contour", "region": "andes", "meters": 3500}, "x"),
        "profile": atlas_guion.data_commands({"kind": "profile", "id": "p", "from": [-77, -12], "to": [-68.1, -16.5]}, "x"),
        "cells": atlas_guion.data_commands({"kind": "cells", "id": "c", "bbox": [-72, -20, -65, -14]}, "x"),
        "terrain": atlas_guion.data_commands({"kind": "terrain", "id": "t", "bbox": [-72, -20, -65, -14], "smooth": 2}, "x"),
        "country": atlas_guion.data_commands({"kind": "country", "name": "Bolivia", "id": "bolivia"}, "x"),
    }
    assert cmds["contour"] == [["atlas:data", "--", "contour", "andes", "3500"]]
    assert cmds["profile"][0][-2:] == ["-77,-12", "-68.1,-16.5"]
    assert cmds["cells"][0][3:6] == ["c", "-72,-20,-65,-14", "9"]
    assert cmds["terrain"][0][-1] == "2" and cmds["country"][0][3:] == ["Bolivia", "bolivia"]
    region = {"kind": "region", "id": "zz-test-region", "bbox": [[-80, -25], [-60, -5]],
              "projection": {"type": "conicConformal", "rotate": [70, 0], "parallels": [-20, -10]}}
    try:
        assert atlas_guion.data_commands(region, "x") == [["atlas:data", "--", "region", "zz-test-region"]]
        written = json.loads((atlas_guion.PROJECT_ROOT / "scripts/atlas-data/regions/zz-test-region.json").read_text())
        assert written["width"] == 5600 and written["projection"]["parallels"] == [-20, -10]
    finally:
        (atlas_guion.PROJECT_ROOT / "scripts/atlas-data/regions/zz-test-region.json").unlink(missing_ok=True)


def test_the_pipeline_owns_audio_and_duration():
    board = {"meta": {"slug": "lo que diga la IA", "duration": 99}, "audio": {"voice": "inventada.mp3"}, "scenes": []}
    silent = atlas_guion.with_audio(board, "Mi Video 2", "atlas-work/mi-video-2/transcript.json", None, 42.0)
    assert silent["meta"]["slug"] == "mi-video-2" and silent["meta"]["duration"] == 42.0
    assert silent["audio"] == {"transcript": "atlas-work/mi-video-2/transcript.json"}
    voiced = atlas_guion.with_audio(board, "v", "t.json", "atlas-work/v/voz.mp3", None)
    assert "duration" not in voiced["meta"] and voiced["audio"]["voice"] == "atlas-work/v/voz.mp3"


def test_validation_errors_go_back_to_the_model_until_it_fixes_them():
    slug = "zz-test-guion"
    work = atlas_guion.PUBLIC / "atlas-work" / slug
    work.mkdir(parents=True, exist_ok=True)
    script = "Por qué los aviones evitan el Tíbet. El suelo es alto."
    (work / "transcript.json").write_text(json.dumps(atlas_guion.estimated_transcript(script)))
    path = atlas_guion.PROJECT_ROOT / "storyboards" / f"{slug}.json"

    def scene(theme, anchor):
        return {"id": "a", "type": "atlas-statement", "start": {"t": 0}, "theme": theme, "enter": "fade",
                "title": "El suelo *es alto*", "titleAt": {"say": anchor}}

    def board(theme, anchor):
        return {"storyboard": {"meta": {"slug": slug, "title": "x", "brand": {"name": "ATLAS", "icon": "✦"}, "chapters": []},
                               "audio": {}, "scenes": [scene(theme, anchor)]}, "data": []}

    answers = [board("sepia", "el suelo es alto"), board("paper", "frase que no existe"), board("paper", "el suelo es alto")]
    prompts = []

    def ask(system, user):
        prompts.append(user)
        return answers[len(prompts) - 1]

    try:
        result = atlas_guion.draft(ask, slug, script, "Una frase en pantalla.", 6.0, path, f"atlas-work/{slug}/transcript.json", None)
        assert len(prompts) == 3
        assert "theme" in prompts[1] and "no aparece en la transcripción" in prompts[2]
        assert result["storyboard"]["scenes"][0]["theme"] == "paper"
        assert "atlas-relief-map" in atlas_guion.catalog() and "![" not in atlas_guion.catalog()
    finally:
        path.unlink(missing_ok=True)
        shutil.rmtree(work, ignore_errors=True)


def test_chapter_lines_are_not_spoken():
    text = "Primera frase.\n\n## LA MANCHA SOBRE EL MAPA\n\nSegunda frase."
    assert atlas_guion.spoken_script(text) == "Primera frase.\n\n\nSegunda frase."
    words = [w["word"] for w in atlas_guion.estimated_transcript(atlas_guion.spoken_script(text))["words"]]
    assert "##" not in words and "MANCHA" not in words


def test_a_storyboard_channel_needs_only_the_script(tmp_path):
    (tmp_path / "guion.txt").write_text("Hola.")
    engine = {"visual": {"style": "atlas", "engine": "storyboard"}}
    assert atlas_guion.is_atlas_folder(tmp_path, engine)
    assert not atlas_guion.is_atlas_folder(tmp_path, {"visual": {"style": "atlas"}})   # el Atlas de globo de siempre
    assert not atlas_guion.is_atlas_folder(tmp_path, {**engine, "dub": {"of": "x", "lang": "pt"}})   # como su original
    (tmp_path / "escenas.md").write_text("1. …")
    assert atlas_guion.is_atlas_folder(tmp_path)


def test_the_model_plans_the_scenes_from_the_script_and_reuses_the_data():
    seen = []

    def ask(system, user):
        seen.append((system, user))
        return {"escenas": "1. «El suelo es alto»: atlas-statement"}

    assert atlas_guion.plan(ask, "El suelo es alto.") == "1. «El suelo es alto»: atlas-statement"
    system, user = seen[0]
    assert "LITERAL" in system and "atlas-relief-map" in system
    assert "GEOGRAFÍA YA GENERADA" in user and "región andes" in user


def test_repeated_anchor_phrases_take_the_occurrence_after_their_scene():
    script = "Em Varsóvia chove. Depois, o Reino Unido. Em Varsóvia, de novo, a mesma hora."
    words = atlas_guion.estimated_transcript(script)["words"]
    board = {"scenes": [
        {"id": "a", "start": {"t": 0}, "points": [{"at": {"say": "Em Varsóvia"}}]},
        {"id": "b", "start": {"say": "o Reino Unido"}},
        {"id": "c", "start": {"say": "Em Varsóvia"}, "title": "x", "lines": [{"at": {"say": "Varsóvia"}}]},
    ]}
    out = atlas_guion.fix_repeats(board, words)
    assert out["scenes"][0]["points"][0]["at"]["nth"] == 1
    assert "nth" not in out["scenes"][1]["start"]
    assert out["scenes"][2]["start"]["nth"] == 2 and out["scenes"][2]["lines"][0]["at"]["nth"] == 2


def test_a_scene_that_stays_still_too_long_is_reported():
    script = "Uma frase curta. " + "Muitas palavras seguidas sem nada novo na tela. " * 6 + "Fim do vídeo."
    words = atlas_guion.estimated_transcript(script)["words"]
    board = {"scenes": [{"id": "a", "type": "atlas-statement", "start": {"t": 0}},
                        {"id": "b", "type": "atlas-statement", "start": {"say": "Fim do vídeo"}}]}
    gaps = atlas_guion.still_gaps(board, words, words[-1]["end"])
    assert len(gaps) == 1 and "scenes[0] (a, atlas-statement)" in gaps[0]
    board["scenes"].insert(1, {"id": "m", "type": "atlas-card-row", "start": {"say": "Uma frase curta"},
                               "cards": [{"at": {"say": "nada novo", "nth": n}} for n in (2, 4, 6)]})
    assert atlas_guion.still_gaps(board, words, words[-1]["end"]) == []


def test_the_queue_passes_a_transcriber_when_the_key_exists(tmp_path, monkeypatch):
    """17-11: two Atlas videos died with «Hay voz pero no hay transcriptor» although the key was in .env: the queue's
    path (make_in_queue) never handed run() a transcriber."""

    from pipeline import atlas_guion, tts
    from pipeline.context import RunContext

    (tmp_path / "materiales" / "a1").mkdir(parents=True)
    (tmp_path / "config.yaml").write_text("{}\n")
    seen = {}
    monkeypatch.setattr(tts, "ensure", lambda ctx: None)
    monkeypatch.setattr(atlas_guion, "run", lambda slug, **kw: seen.update(kw) or (_ for _ in ()).throw(SystemExit("x")))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    import pytest

    with pytest.raises(RuntimeError):
        atlas_guion.make_in_queue(tmp_path, "a1", ask=None)
    assert callable(seen["transcribe"])
    monkeypatch.delenv("OPENAI_API_KEY")
    assert atlas_guion.queue_transcriber(RunContext.create("a1", root=tmp_path)) is None


def test_a_recortes_channel_gets_its_pieces_and_every_scene_in_its_theme():
    """Tema «recortes» (8-12): el canal lo pide con visual.theme; la IA recibe sus reglas, y una escena que vuelva en
    «paper» (o sin tema conocido) sale en «recortes» igual. El storyboard con el mapa grabado y sus piezas valida."""
    slug = "zz-test-recortes"
    work = atlas_guion.PUBLIC / "atlas-work" / slug
    work.mkdir(parents=True, exist_ok=True)
    script = "Lo encontraron en Madrid a las cuatro de la mañana."
    (work / "transcript.json").write_text(json.dumps(atlas_guion.estimated_transcript(script)))
    path = atlas_guion.PROJECT_ROOT / "storyboards" / f"{slug}.json"
    scenes = [
        {"id": "a", "type": "atlas-engraved-map", "start": {"t": 0}, "theme": "paper", "enter": "fade",
         "camera": [{"at": {"t": 0}, "center": [-3.7, 40.4], "zoom": 30}],
         "regions": [{"id": "es", "country": "Spain", "at": {"t": 0}, "style": "outline"}],
         "points": [{"name": "MADRID", "pos": [-3.7, 40.42], "at": {"say": "en madrid"}}],
         "overlays": [{"kind": "fig-card", "at": {"t": 0}, "lines": [{"text": "Madrid,"}]},
                      {"kind": "sticker", "icon": "clock", "time": "4:00", "tag": "4:00", "at": {"say": "las cuatro"}, "x": 0.7, "y": 0.4},
                      {"kind": "ransom", "text": "4:00", "at": {"t": 1}, "x": 0.5, "y": 0.8},
                      {"kind": "scribble", "shape": "text", "text": "AQUÍ.", "at": {"t": 2}, "x": 0.4, "y": 0.6}]},
        {"id": "b", "type": "atlas-engraved-map", "start": {"t": 2.5}, "theme": "sepia", "enter": "continuous",
         "camera": [{"at": {"t": 2.5}, "center": [-3.7, 40.4], "zoom": 30}]},
    ]
    answer = {"storyboard": {"meta": {"slug": slug, "title": "x", "brand": {"name": "", "icon": ""}, "chapters": []},
                             "audio": {}, "scenes": scenes}, "data": [{"kind": "state", "country": "Spain", "name": "Comunidad de Madrid"}]}
    systems = []

    def ask(system, user):
        systems.append(system)
        return json.loads(json.dumps(answer))

    try:
        result = atlas_guion.draft(ask, slug, script, "Mapa de Madrid.", 4.0, path, f"atlas-work/{slug}/transcript.json", None,
                                   theme="recortes")
        assert len(systems) == 1 and "«recortes»" in systems[0] and "atlas-engraved-map" in systems[0]
        assert {s["theme"] for s in result["storyboard"]["scenes"]} == {"recortes"}
        assert atlas_guion.data_commands(result["data"][0], slug) == [
            ["atlas:data", "--", "state", "Spain", "Comunidad de Madrid", "comunidad-de-madrid"]]
        assert atlas_guion.data_output(result["data"][0]).name == "comunidad-de-madrid.geojson"
        assert atlas_guion.apply_theme({"scenes": [{"theme": "night"}]}, "paper") == {"scenes": [{"theme": "night"}]}
        assert "«recortes»" not in atlas_guion.theme_rules("paper")
    finally:
        path.unlink(missing_ok=True)
        shutil.rmtree(work, ignore_errors=True)


def test_the_channel_chooses_the_theme_and_an_unknown_one_is_paper(tmp_path, monkeypatch):
    from pipeline import context

    class Ctx:
        def __init__(self, visual):
            self.visual = visual

        def section(self, name):
            return self.visual if name == "visual" else {}

    for visual, want in (({"engine": "storyboard", "theme": "Recortes"}, "recortes"), ({"theme": "neón"}, "paper"), ({}, "paper")):
        monkeypatch.setattr(context.RunContext, "create", classmethod(lambda cls, slug, root=None, v=visual: Ctx(v)))
        assert atlas_guion.channel_theme("caso") == want


def test_the_relief_rule_reaches_the_ai_only_when_the_channel_asks_and_its_data_is_built(monkeypatch):
    """Vox 1 (10-12): visual.hillshade (apagado) añade la regla del relieve sombreado; el dato «hillshade» se pide con
    un recuadro de 4 números (uno mal escrito falla) y el mapa grabado lo acepta por fichero o en línea, no los dos."""
    from pipeline import context

    class Ctx:
        def __init__(self, visual):
            self.visual = visual

        def section(self, name):
            return self.visual if name == "visual" else {}

    for visual, want in (({}, False), ({"hillshade": False}, False), ({"hillshade": True}, True)):
        monkeypatch.setattr(context.RunContext, "create", classmethod(lambda cls, slug, root=None, v=visual: Ctx(v)))
        assert ('"kind": "hillshade"' in atlas_guion.option_rules("caso")) is want
    monkeypatch.setattr(context.RunContext, "create", classmethod(lambda cls, slug, root=None: 1 / 0))
    assert atlas_guion.option_rules("caso") == ""                  # a channel that cannot be read: no extra rules

    spec = {"kind": "hillshade", "id": "pirineo", "bbox": ["-2.5", 42, 3.5, 43.5]}
    assert atlas_guion.data_commands(spec, "x") == [["atlas:data", "--", "hillshade", "pirineo", "-2.5,42,3.5,43.5"]]
    assert atlas_guion.data_commands({**spec, "zoom": 8.0}, "x")[0][-1] == "8"
    assert atlas_guion.data_output(spec).as_posix().endswith("atlas-data/hillshade/pirineo.json")
    try:
        atlas_guion.data_commands({**spec, "bbox": [-2.5, 42, 3.5]}, "x")
        raise AssertionError("a box of 3 numbers must fail")
    except ValueError as error:
        assert "4 números" in str(error)

    def scene(shade):
        return {"id": "a", "type": "atlas-engraved-map", "start": {"t": 0}, "theme": "recortes", "enter": "fade",
                "camera": [{"at": {"t": 0}, "center": [0.5, 42.7], "zoom": 30}], "hillshade": shade}

    slug = "zz-test-hillshade"
    path = atlas_guion.PROJECT_ROOT / "storyboards" / f"{slug}.json"
    try:
        for shade, ok in (({"source": "atlas-data/hillshade/pirineo.json", "opacity": 0.5}, True),
                          ({"src": "graphics/hillshade/a.png", "bounds": [-2.5, 42, 3.5, 43.5]}, True),
                          ({"src": "graphics/hillshade/a.png"}, False),
                          ({"source": "atlas-data/hillshade/p.json", "src": "a.png", "bounds": [0, 0, 1, 1]}, False),
                          ({"source": "atlas-data/hillshade/p.json", "opacity": 2}, False)):
            board = {"meta": {"slug": slug, "title": "x", "brand": {"name": "", "icon": ""}, "chapters": [], "duration": 4},
                     "audio": {}, "scenes": [scene(shade)]}
            path.write_text(json.dumps(board))
            assert (atlas_guion.validate(path) is None) is ok, shade
    finally:
        path.unlink(missing_ok=True)


def test_the_final_figure_is_offered_only_with_its_option_and_stays_short(monkeypatch):
    """Vox 3 (10-12): visual.climax (apagado) añade la regla de la cifra final; la escena atlas-climax valida con una
    cifra corta y sin el círculo, y no con una cifra larga como una frase ni con el círculo fuera de la pantalla."""
    for visual, want in (({}, False), ({"climax": True}, True)):
        monkeypatch.setattr(atlas_guion, "channel_visual", lambda slug, v=visual: v)
        assert ("atlas-climax" in atlas_guion.option_rules("caso")) is want

    def board(**extra):
        scene = {"id": "c", "type": "atlas-climax", "start": {"t": 0}, "theme": "paper", "enter": "fade", "value": "3,4 M",
                 "at": {"t": 0.5}, **extra}
        return {"meta": {"slug": "zz-test-climax", "title": "x", "brand": {"name": "", "icon": ""}, "chapters": [],
                         "duration": 4}, "audio": {}, "scenes": [scene]}

    path = atlas_guion.PROJECT_ROOT / "storyboards" / "zz-test-climax.json"
    try:
        for extra, ok in (({}, True), ({"sub": "habitantes", "ring": {"pos": [0.3, 0.6]}, "backdrop": "previous"}, True),
                          ({"value": "tres millones cuatrocientos mil"}, False), ({"ring": {"pos": [1.4, 0.5]}}, False)):
            path.write_text(json.dumps(board(**extra)))
            assert (atlas_guion.validate(path) is None) is ok, extra
    finally:
        path.unlink(missing_ok=True)


def test_the_model_look_is_offered_only_with_its_option_and_its_band_stays_on_screen(monkeypatch):
    """Vox 4 (10-12): visual.tilt_shift (apagado) da la regla del efecto maqueta; tiltShift valida vacío o con valores
    dentro de pantalla, y no con un desenfoque exagerado ni una franja fuera."""
    for visual, want in (({}, False), ({"tilt_shift": True}, True)):
        monkeypatch.setattr(atlas_guion, "channel_visual", lambda slug, v=visual: v)
        assert ('"tiltShift"' in atlas_guion.option_rules("caso")) is want

    base = json.loads((atlas_guion.PROJECT_ROOT / "storyboards" / "test-phase5.json").read_text("utf-8"))
    scene = next(s for s in base["scenes"] if s["type"] == "atlas-terrain-3d")
    path = atlas_guion.PROJECT_ROOT / "storyboards" / "zz-test-tilt.json"
    try:
        for shift, ok in (({}, True), ({"blur": 9, "band": 0.3, "center": 0.55}, True), ({"blur": 40}, False),
                          ({"center": 0.95}, False), ({"strength": 1}, False)):
            board = {**base, "meta": {**base["meta"], "slug": "zz-test-tilt"}, "scenes": [{**scene, "tiltShift": shift}]}
            path.write_text(json.dumps(board))
            assert (atlas_guion.validate(path) is None) is ok, shift
    finally:
        path.unlink(missing_ok=True)


def test_sizes_are_compared_beside_the_other_region_and_only_with_the_option(monkeypatch):
    """Vox 5 (10-12): visual.true_size (apagado) da la regla; «beside» tiene que nombrar otra región de la escena y no
    va junto a moveTo; moveTo con coordenadas sigue valiendo."""
    for visual, want in (({}, False), ({"true_size": True}, True)):
        monkeypatch.setattr(atlas_guion, "channel_visual", lambda slug, v=visual: v)
        assert ('"beside"' in atlas_guion.option_rules("caso")) is want

    def board(greenland):
        regions = [{"id": "dz", "country": "Algeria", "at": {"t": 0}, "style": "outline"},
                   {"id": "gl", "country": "Greenland", "at": {"t": 0.2}, **greenland}]
        scene = {"id": "m", "type": "atlas-engraved-map", "start": {"t": 0}, "theme": "recortes", "enter": "fade",
                 "camera": [{"at": {"t": 0}, "center": [-15, 40], "zoom": 2.4}], "regions": regions}
        return {"meta": {"slug": "zz-test-size", "title": "x", "brand": {"name": "", "icon": ""}, "chapters": [],
                         "duration": 4}, "audio": {}, "scenes": [scene]}

    path = atlas_guion.PROJECT_ROOT / "storyboards" / "zz-test-size.json"
    try:
        for greenland, ok in (({"beside": {"id": "dz"}}, True), ({"beside": {"id": "dz", "side": "east"}, "moveSeconds": 2}, True),
                              ({"moveTo": [-22, 28]}, True), ({"beside": {"id": "argelia"}}, False),
                              ({"beside": {"id": "gl"}}, False), ({"beside": {"id": "dz"}, "moveTo": [-22, 28]}, False),
                              ({"beside": {"id": "dz", "side": "north"}}, False), ({"moveTo": [-22, 28], "moveSeconds": 30}, False)):
            path.write_text(json.dumps(board(greenland)))
            assert (atlas_guion.validate(path) is None) is ok, greenland
    finally:
        path.unlink(missing_ok=True)


def test_event_sounds_are_off_by_default_and_a_bad_value_leaves_the_video_silent(monkeypatch, tmp_path):
    """Vox 6 (10-12): visual.sfx (apagado) copia tic, papel y golpe a public/atlas-work/<vídeo>/sfx y los pone en
    audio.sfx; un valor raro («sí») o un fallo al hacerlos dejan el vídeo sin ellos, no lo tumban."""
    monkeypatch.setattr(atlas_guion, "PUBLIC", tmp_path)
    assert atlas_guion.event_sounds("v", None) is None and atlas_guion.event_sounds("v", False) is None
    assert atlas_guion.event_sounds("v", "sí") is None
    made = atlas_guion.event_sounds("v", True)
    assert made == {"dir": "atlas-work/v/sfx", "volume": 0.5}
    assert sorted(p.name for p in (tmp_path / "atlas-work" / "v" / "sfx").iterdir()) == ["boom.wav", "paper.wav", "tick.wav"]
    assert atlas_guion.event_sounds("v", 3)["volume"] == 1.0                 # clamped

    from pipeline import sfx_synth

    monkeypatch.setattr(sfx_synth, "path", lambda root, name: 1 / 0)
    assert atlas_guion.event_sounds("v", True) is None

    for visual, want in (({}, False), ({"sfx": True}, True)):
        monkeypatch.setattr(atlas_guion, "channel_visual", lambda slug, v=visual: v)
        monkeypatch.setattr(atlas_guion, "event_sounds", lambda clean, option: {"dir": f"atlas-work/{clean}/sfx"} if option else None)
        board = atlas_guion.with_audio({"meta": {}, "scenes": []}, "Mi Vídeo", "t.json", "voz.mp3", None)
        assert ("sfx" in board["audio"]) is want
        if want:
            assert board["audio"]["sfx"] == {"dir": "atlas-work/mi-v-deo/sfx"}


def test_the_pacing_rule_lowers_the_still_limit_and_the_rhythm_is_measured(monkeypatch):
    """Vox 7 (10-12): visual.pacing (apagado) da la regla de 2,5-5,5 s y baja de 12 a 8 s lo que se devuelve a la IA;
    el ritmo se mide con los anclajes que sí están en la voz (uno que no se dice no cuenta) y dos cambios a menos de
    0,8 s cuentan como uno."""
    for visual, want in (({}, False), ({"pacing": True}, True)):
        monkeypatch.setattr(atlas_guion, "channel_visual", lambda slug, v=visual: v)
        assert ("2,5-5,5 s" in atlas_guion.option_rules("caso")) is want

    words = [{"word": w, "start": float(i), "end": i + 0.5} for i, w in enumerate("uno dos tres cuatro cinco seis siete ocho nueve diez".split())]
    board = {"scenes": [
        {"id": "a", "start": {"t": 0}, "points": [{"at": {"say": "cuatro"}}, {"at": {"say": "cuatro", "offset": 0.3}},
                                                   {"at": {"say": "palabra que no está"}}]},
        {"id": "b", "start": {"say": "nueve"}}]}
    # beats: 0, 3 (and 3.3, merged), 8, end 20 → gaps 3, 5, 12
    assert atlas_guion.pacing(board, words, 20.0) == {"median": 5.0, "in_range": 67, "longest": 12.0}
    assert atlas_guion.pacing({"scenes": []}, words, 20.0) == {"median": 20.0, "in_range": 0, "longest": 20.0}
    assert len(atlas_guion.still_gaps(board, words, 20.0, atlas_guion.PACING_STILL)) == 1
    assert atlas_guion.still_gaps(board, words, 15.0, atlas_guion.PACING_STILL) == []      # 8 → 15: 7 s, fine
    assert atlas_guion.still_gaps(board, words, 15.0) == []


def test_with_pacing_a_ten_second_still_map_goes_back_to_the_ai():
    slug = "zz-test-pacing"
    work = atlas_guion.PUBLIC / "atlas-work" / slug
    work.mkdir(parents=True, exist_ok=True)
    script = " ".join(f"palabra{i}" for i in range(24))
    transcript = {"words": [{"word": f"palabra{i}", "start": i * 0.5, "end": i * 0.5 + 0.4} for i in range(24)],
                  "duration_seconds": 12.0}
    (work / "transcript.json").write_text(json.dumps(transcript))
    path = atlas_guion.PROJECT_ROOT / "storyboards" / f"{slug}.json"
    scene = {"id": "a", "type": "atlas-engraved-map", "start": {"t": 0}, "theme": "recortes", "enter": "fade",
             "camera": [{"at": {"t": 0}, "center": [-3.7, 40.4], "zoom": 12}]}
    answer = {"storyboard": {"meta": {"slug": slug, "title": "x", "brand": {"name": "", "icon": ""}, "chapters": []},
                             "audio": {}, "scenes": [scene]}, "data": []}
    for still, calls in ((atlas_guion.MAX_STILL, 1), (atlas_guion.PACING_STILL, 3)):
        users = []

        def ask(system, user):
            users.append(user)
            return json.loads(json.dumps(answer))

        try:
            atlas_guion.draft(ask, slug, script, "Mapa.", 12.0, path, f"atlas-work/{slug}/transcript.json", None,
                              theme="recortes", still=still)
        finally:
            path.unlink(missing_ok=True)
        assert len(users) == calls, still                  # 12 s still: fine by default, sent back twice with pacing
        if calls > 1:
            assert "máximo ~8 s" in users[1]
    shutil.rmtree(work, ignore_errors=True)
