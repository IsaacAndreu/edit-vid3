"""«Material primero», stage 1: research and the case file. API, subtitles and model simulated."""

import json

from pipeline import expediente
from pipeline.context import RunContext

VIDEOS = {
    "orig1": {"title": "Dallas police chase dashcam footage", "channel": "Dallas PD", "views": 900_000},
    "news1": {"title": "Long police chase ends in crash", "channel": "WFAA News", "views": 300_000},
    "top1": {"title": "Top 10 craziest police chases", "channel": "Clips", "views": 9_000_000},
    "doc1": {"title": "The longest chase: documentary", "channel": "Docs", "views": 50_000},
}


class API:
    def __init__(self):
        self.searches = []

    def quota(self):
        return {"left": 100_000}

    def search(self, q, order="", language="", max_results=15, days=0):
        self.searches.append((q, language))
        return list(VIDEOS)

    def videos(self, ids):
        return [{"id": i, "duration": 600, "live": "none", "description": "Officer Mike Ramos talks about the chase.",
                 **VIDEOS[i]} for i in ids if i in VIDEOS]


class YouTube:
    def __init__(self, folder):
        self.folder = folder

    def subtitle_file(self, video_id, lang):
        if video_id == "doc1" or lang != "en":
            return None
        path = self.folder / f"{video_id}.vtt"
        path.write_text("WEBVTT\n\n00:00:10.000 --> 00:00:14.000\nget out of the car now\n\n"
                        "00:00:14.000 --> 00:00:18.000\nit felt like a formula one track\n")
        return path


def ask(system, user):
    if "«material primero»" in system:
        return {"items": [{"n": 1, "name": "Persecución de Dallas", "language": "en", "queries": ["dallas chase dashcam"]}]}
    return {"event_match": 0.9, "segments": [
        {"start": 10, "end": 14, "type": "declaracion", "seen": "agente junto al coche",
         "speaker": {"name": "Mike Ramos", "role": "policía", "evidence": "descripción", "confidence": 0.8}},
        {"start": 14, "end": 18, "type": "declaracion", "seen": "conductor",
         "speaker": {"name": "John Smith", "role": "protagonista", "evidence": "deducido", "confidence": 0.9}},
        {"start": 0, "end": 40, "type": "secuencia", "seen": "persecución desde el helicóptero"},
        {"start": 50, "end": 50.5, "type": "secuencia"}]}


def test_whoever_filmed_it_comes_before_whoever_summarizes_it():
    videos = [{"id": k, "duration": 600, "description": "", **v} for k, v in VIDEOS.items()]
    picked = expediente.pick_sources(videos, 3, set())
    assert [v["id"] for v in picked] == ["orig1", "news1", "doc1"] and "top1" not in [v["id"] for v in picked]


def test_a_name_stays_only_if_the_source_has_it_and_the_sentence_is_read_from_the_subtitles():
    words = [("get", 10, 11), ("out", 11, 12), ("of", 12, 13), ("the", 13, 13.5), ("car", 13.5, 14)]
    segs = expediente.clean_segments(ask("x", ""), words, {"title": "chase", "description": "Officer Mike Ramos"}, 600)
    statement = segs[0]
    assert statement["speaker"]["name"] == "Mike Ramos" and statement["said"] == "get out of the car"
    assert len(segs) == 2                     # the second statement has no subtitles there; the 0.5 s sequence is out
    nameless = expediente.clean_segments(ask("x", ""), words + [("it", 14.5, 15), ("felt", 15, 16)],
                                         {"title": "chase", "description": ""}, 600)
    invented = next(s for s in nameless if s["start"] == 14)
    assert invented["speaker"]["name"] is None and invented["speaker"]["role"] == "protagonista"
    assert invented["speaker"]["droppedName"] == "John Smith"           # «John Smith» is said nowhere in the source


def test_the_case_file_of_a_top_with_its_sources_segments_and_summary(tmp_path):
    (tmp_path / "config.yaml").write_text("material_first: {sources_per_item: 3, keep_for_queue: 0}\n")
    ctx = RunContext.create("top3", root=tmp_path)
    api = API()
    result = expediente.build(ctx, "Top persecuciones más largas", count=1, api=api, youtube=YouTube(tmp_path), ask=ask)
    item = result["items"][0]
    assert [s["id"] for s in item["sources"]] == ["orig1", "news1", "doc1"] and api.searches == [("dallas chase dashcam", "en")]
    orig = item["sources"][0]
    assert orig["subtitles"] == "en" and orig["eventMatch"] == 0.9
    assert orig["segments"][0]["said"] == "get out of the car now" and orig["segments"][0]["speaker"]["name"] == "Mike Ramos"
    assert orig["segments"][1]["speaker"]["name"] is None                     # «John Smith» is in no source text
    assert "sin subtítulos" in item["sources"][2]["note"]                   # the documentary: no captions
    assert result["summary"]["items"][0]["statements"] == 4 and result["apiUnits"] == 102
    assert json.loads((ctx.work_dir / expediente.OUTPUT).read_text())["kind"] == "top"


def test_a_material_first_video_is_created_listed_and_never_taken_by_the_normal_queue(tmp_path):
    import pytest

    from main import pending_slugs

    (tmp_path / "config.yaml").write_text("{}\n")
    (tmp_path / "canales").mkdir()
    (tmp_path / "canales" / "sucesos.yaml").write_text("{}\n")
    (tmp_path / "materiales" / "sucesos").mkdir(parents=True)
    (tmp_path / "materiales" / "sucesos" / "config.yaml").write_text("canal: sucesos\n")
    slug = expediente.create(tmp_path, "Top 3 persecuciones más largas", "sucesos", "top", 3, 6,
                             links=["https://youtu.be/orig1aaaaaa"])
    assert slug == "top-3-persecuciones-mas-largas"
    listed = expediente.videos(tmp_path)
    assert listed[0]["slug"] == slug and listed[0]["count"] == 3 and listed[0]["expediente"] is False
    assert slug not in pending_slugs(tmp_path)                       # no script, no voice: not the normal mode's
    with pytest.raises(ValueError, match="tipo"):
        expediente.create(tmp_path, "Otro título largo", kind="poema")


def test_each_video_remembers_its_way_in_and_experiments_compare_the_ways(tmp_path):
    import yaml

    from pipeline import experimentos, web

    (tmp_path / "config.yaml").write_text("{}\n")
    (tmp_path / "canales").mkdir()
    (tmp_path / "canales" / "gimnasia.yaml").write_text("{}\n")
    web.create_video(tmp_path, {"name": "conguion", "channel": "gimnasia", "script": "Hola. " * 60, "modo": "guion"})
    web.create_video(tmp_path, {"name": "contitulo", "channel": "gimnasia", "script": "Hola. " * 60, "modo": "titulo"})
    web.create_video(tmp_path, {"name": "sinmodo", "channel": "gimnasia", "script": "Hola. " * 60, "modo": "raro"})
    slug = expediente.create(tmp_path, "Top 3 persecuciones largas", kind="top", count=3)
    ways = {s: experimentos.tried(tmp_path, s, {}).get("Camino") for s in ("conguion", "contitulo", "sinmodo", slug)}
    assert ways == {"conguion": "con mi guion", "contitulo": "desde un título", "sinmodo": None, slug: "material primero"}
    assert yaml.safe_load((tmp_path / "materiales" / slug / "config.yaml").read_text())["modo"] == "material"


def test_a_material_first_video_is_not_shown_as_missing_its_script_or_voice(tmp_path):
    from pipeline import web

    (tmp_path / "config.yaml").write_text("{}\n")
    slug = expediente.create(tmp_path, "Top 5 momentos más épicos de la gimnasia", kind="top", count=5)
    status = web.video_summary(tmp_path, tmp_path / "materiales" / slug, {})["status"]
    assert status == "material primero"                       # not «incompleto: falta guion o voz»


def test_without_api_searches_left_the_case_file_searches_with_yt_dlp(tmp_path):
    from pipeline.ytapi import NoKeysLeft

    (tmp_path / "config.yaml").write_text("material_first: {keep_for_queue: 0}\n")
    ctx = RunContext.create("top1", root=tmp_path)

    class NoSearches(API):
        def search(self, q, **kw):
            raise NoKeysLeft("Cuota diaria de la API agotada")

    class YtDlp(YouTube):
        def search(self, q):
            return [{"id": "orig1"}, {"id": "news1"}]

    result = expediente.build(ctx, "Top persecuciones", count=1, api=NoSearches(), youtube=YtDlp(tmp_path), ask=ask)
    assert [s["id"] for s in result["items"][0]["sources"]] == ["orig1", "news1"]
    assert any("yt-dlp" in n for n in result["notes"])


def test_the_analysis_captions_come_first_and_without_any_the_audio_is_transcribed(tmp_path):
    (tmp_path / "config.yaml").write_text("material_first: {sources_per_item: 3, keep_for_queue: 0, audio_mb: 15}\n")
    ctx = RunContext.create("top1", root=tmp_path)

    class Captions(YouTube):
        def captions(self, video_id):
            return [(10.0, 14.0, "get out of the car now")] if video_id == "orig1" else []

        def subtitle_file(self, video_id, lang):
            return None

    heard = []

    def transcribe(vid, seconds, lang):
        heard.append(vid)
        return [("we", 1.0, 1.5), ("chased", 1.5, 2.0), ("him", 2.0, 2.4)]

    result = expediente.build(ctx, "Top persecuciones", count=1, api=API(), youtube=Captions(tmp_path), ask=ask,
                              transcribe_fn=transcribe)
    sources = {s["id"]: s for s in result["items"][0]["sources"]}
    assert sources["orig1"]["subtitles"] == "subtítulos" and sources["orig1"]["segments"][0]["said"] == "get out of the car now"
    assert heard == ["news1"]                                   # 10 MB of audio fit in 15; the third (10 more) does not
    assert sources["news1"]["subtitles"].startswith("transcrito") and result["audioMB"] == 10
    assert "sin subtítulos" in sources["doc1"]["note"]


def test_each_owner_link_is_its_entry_and_results_about_something_else_are_dropped(tmp_path):
    (tmp_path / "config.yaml").write_text("material_first: {sources_per_item: 4, keep_for_queue: 0}\n")
    ctx = RunContext.create("top1", root=tmp_path)
    VIDEOS["anime1"] = {"title": "Chainsaw Man – The Movie: Opening", "channel": "Kenshi", "views": 9,
                        "description": "Theme song IRIS OUT"}
    VIDEOS["ownlink0001"] = {"title": "Long police chase ends in crash", "channel": "KHOU", "views": 5}
    seen = {}

    def plan(system, user):
        if "«material primero»" in system:
            seen["plan"] = user
            return {"items": [{"n": 1, "name": "Persecución de Dallas", "language": "en", "queries": ["dallas chase"]}]}
        return ask(system, user)

    class WithAnime(API):
        def search(self, q, **kw):
            return ["anime1", *super().search(q, **kw)]

    try:
        result = expediente.build(ctx, "Top persecuciones", count=1, api=WithAnime(), youtube=None, ask=plan,
                                  links=["https://www.youtube.com/watch?v=ownlink0001"])
    finally:
        VIDEOS.pop("anime1")
        VIDEOS.pop("ownlink0001")
    assert "cada enlace ES un puesto" in seen["plan"] and "Long police chase ends in crash" in seen["plan"]
    ids = [s["id"] for s in result["items"][0]["sources"]]
    assert ids[0] == "ownlink0001" and "anime1" not in ids and any("de otra cosa" in n for n in result["notes"])


def test_the_language_code_travels_apart_from_how_the_words_were_got(tmp_path):
    """Revisión 27-11, E1: «subtítulos» or «transcrito (…)» was stored as the language and reached Whisper as
    language=, which rejects it, so the montage's check threw every statement away."""
    from pipeline import bloques, montaje_mf

    (tmp_path / "config.yaml").write_text("material_first: {sources_per_item: 3, keep_for_queue: 0, audio_mb: 15}\n")
    ctx = RunContext.create("top1", root=tmp_path)
    english = ("we were chasing him for twenty minutes and he would not stop the car so we had to use the spikes "
               "and then he ran into the field and we got him there with the dog it was a long night for all of us")

    class Captions(YouTube):
        def captions(self, video_id):                  # the analysis' captions carry no language of their own
            return [(10.0, 14.0, english)] if video_id == "orig1" else []

        def subtitle_file(self, video_id, lang):
            return None

    result = expediente.build(ctx, "Top persecuciones", count=1, api=API(), youtube=Captions(tmp_path), ask=ask,
                              transcribe_fn=lambda vid, secs, lang: [("we", 1.0, 1.5), ("chased", 1.5, 2.0)])
    sources = {s["id"]: s for s in result["items"][0]["sources"]}
    assert sources["orig1"]["subtitles"] == "subtítulos" and sources["orig1"]["language"] == "en"
    assert sources["news1"]["subtitles"].startswith("transcrito") and sources["news1"]["language"] == "en"
    index = bloques.segment_index(result)
    assert {seg["lang"] for seg in index.values()} == {"en"}
    # an old case file on the server: only the description, no code → no language, never the description
    old = {"items": [{"n": 1, "sources": [{"id": "a", "subtitles": "transcrito (10 MB de audio)",
                                           "segments": [{"type": "declaracion", "start": 1, "end": 3, "said": "hi"}]},
                                          {"id": "b", "subtitles": "subtítulos",
                                           "segments": [{"type": "declaracion", "start": 1, "end": 3, "said": "yo"}]},
                                          {"id": "c", "subtitles": "fr",
                                           "segments": [{"type": "declaracion", "start": 1, "end": 3, "said": "oui"}]}]}]}
    assert [seg["lang"] for seg in bloques.segment_index(old).values()] == ["", "", "fr"]
    heard = []
    blocks = [{"type": "declaracion", "lang": "subtítulos", "said": "get out of the car now"}]
    montaje_mf.verify(blocks, {0: {"path": tmp_path / "c.mp4"}},
                      lambda path, lang: heard.append(lang) or [("get", 0, .2), ("out", .2, .4), ("of", .4, .5),
                                                               ("the", .5, .6), ("car", .6, .8), ("now", .8, 1)],
                      0.5, log=lambda *a: None)
    assert heard == [""]                               # whatever reaches Whisper is a code or nothing
