"""What the weekly radar does with each format (pipeline/radar_formatos.py): API, model, images and Telegram faked."""

import json

import cv2
import numpy as np
import pytest

from pipeline import radar_formatos as rf
from pipeline import radar_semanal as rs
from test_radar_semanal import GROUPS, NOW, FakeAPI, _iso, _videos

FOSSIL, BLACK, DEPTH = "UCfossil0000000000000000", "UCblackwater000000000000", "UCdepththeory00000000000"


def picture(seed, size=(180, 320)):
    small = np.random.default_rng(seed).integers(0, 255, (6, 8, 3), np.uint8)
    return cv2.imencode(".jpg", cv2.resize(small, size[::-1], interpolation=cv2.INTER_CUBIC))[1].tobytes()


LOOK = {"style": "archivo", "made": "vídeo real", "faceless": "sí", "thumb_text": "poco", "thumb_faces": "no", "thumb_marks": "flecha",
        "thumb_layout": "centro", "thumb_formula": "animal enorme"}


def run(root, api, now=NOW, sent=None, seen=None, ask=None, **kw):
    def see(**k):
        (seen if seen is not None else []).append(k)
        return LOOK

    return rs.run(root, api=api, ask=ask or (lambda **k: GROUPS), now=now, measure=lambda *a: {}, extra={
        "fetch": lambda url: picture(len(url)), "see": see, "translate": lambda q, langs: {"origin": "en", "queries": {l: q for l in langs}},
        "send": lambda ctx, subject, body: (sent if sent is not None else []).append(body)}, **kw)


def config(root, more=""):
    (root / "config.yaml").write_text("radar:\n  semanal: true\n  semanal_busquedas: 0\n  keep_for_queue: 100\n" + more, encoding="utf-8")


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr("pipeline.huecos.suggestions", lambda *a: None)       # YouTube's autocomplete: no network
    config(tmp_path)
    return tmp_path


def fill(root, *channels):
    rs.import_text(root, " ".join(channels), now=NOW)


def test_channels_that_just_exploded(root):
    fill(root, "UConehit0000000000000000", FOSSIL)
    state = run(root, FakeAPI(chart=False))
    [one] = state["exploded"]
    assert one["id"] == "UConehit0000000000000000" and one["max"] == 7_900_000 and one["ageDays"] <= 40
    old = {"a": {"id": "a", "week": "w", "status": "exito_suelto", "firstVideo": _iso(91), "long": 1, "max": 9_000_000},
           "b": {"id": "b", "week": "w", "status": "pequeño", "firstVideo": _iso(9), "long": 2, "max": 99_999},
           "c": {"id": "c", "week": "w", "status": "pequeño", "created": _iso(2000), "firstVideo": _iso(9), "long": 2, "max": 100_000}}
    assert [c["id"] for c in rf.exploded(old, "w", {}, NOW)] == ["c"]      # an old account that starts again is new


def test_the_search_for_newborn_channels_runs_once_a_week_and_keeps_to_the_quota(root):
    api = FakeAPI(chart=False)
    run(root, api)
    searched = len(api.searched)
    assert searched >= 10 and rs._read(root / rs.FOLDER / "2026-W49.json")["young"]["searches"] == 10
    watch = {"channels": {}, "pending": {}}
    poor = FakeAPI(left=150)
    assert rf.newborn(poor, {}, watch, rs.Purse(poor, {}, {"keep_for_queue": 100}), ["a", "b"], NOW) == {"searches": 0, "channels": 0}
    config(root, "  semanal_recientes: 0\n")
    assert rf.newborn(api, {"semanal_recientes": 0}, watch, rs.Purse(api, {}, {}), ["a"], NOW)["searches"] == 0


def test_telegram_tells_each_thing_once_and_not_the_first_week_of_formats(root):
    sent = []
    fill(root, "UConehit0000000000000000", FOSSIL)
    run(root, FakeAPI(chart=False), sent=sent)
    assert len(sent) == 1 and "💥" in sent[0] and "🆕" not in sent[0]        # with no week before, everything would be new
    run(root, FakeAPI(chart=False), sent=sent, deep=True)
    assert len(sent) == 1
    config(root, "  semanal_avisos: 0\n")
    assert rf.alert(None, root, {"niches": [], "exploded": [{"id": "z"}]}, {"semanal_avisos": 0}) == 0


def test_a_new_format_the_second_week_is_told(root):
    sent = []
    other = {"id": "UCx", "channels": ["UCx"], "name": "Otro", "topic": "t"}
    path = root / rs.FOLDER / "2026-W48.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"week": "2026-W48", "done": True, "niches": [{**other, "figures": {"median": 1}}]}), "utf-8")
    fill(root, FOSSIL, BLACK, DEPTH)
    run(root, FakeAPI(chart=False), sent=sent)
    assert "🆕 Océano profundo" in sent[0]


def test_how_it_is_made_is_paid_once_a_week_and_the_tool_decides_if_it_can(root):
    seen = []
    fill(root, FOSSIL, BLACK, DEPTH)
    state = run(root, FakeAPI(chart=False), seen=seen)
    look = state["niches"][0]["look"]
    assert look["can"] == "sí" and look["videos"] == 4 and len(look["palette"]) == 4 and look["palette"][0].startswith("#")
    assert sum(isinstance(p, bytes) for p in seen[0]["parts"]) == 16         # 4 thumbnails and 3 stills of each
    run(root, FakeAPI(chart=False), seen=seen, deep=True)
    assert len(seen) == 1
    niche = {**state["niches"][0]}
    assert rf.look(None, niche, state["channels"], lambda url: None) is None
    assert rf.look(None, niche, state["channels"], lambda url: picture(1) if "mqdefault" in url else None) is None


def test_one_part_failing_never_stops_the_week(root):
    fill(root, FOSSIL)

    def broken(*a, **k):
        raise RuntimeError("no")

    state = rs.run(root, api=FakeAPI(chart=False), ask=lambda **k: GROUPS, now=NOW, measure=lambda *a: {},
                   extra={"fetch": broken, "see": broken, "translate": broken, "send": broken})
    assert state["done"] and state["niches"]


def test_titles_and_thumbnails_that_change(root):
    pictures = {"abcdefghij1": picture(1)}
    fetch = lambda url: next((p for v, p in pictures.items() if v in url), None)
    video = {"id": "abcdefghij1", "title": "Antes", "views": 10, "channel": "C"}
    assert rf.track_changes(root, [video, {"id": "../mal"}], NOW, fetch) == []
    assert rf.track_changes(root, [video], NOW, fetch) == []
    pictures["abcdefghij1"] = picture(2)
    found = rf.track_changes(root, [{**video, "title": "Después", "views": 90}], NOW, fetch)
    assert [(c["kind"]) for c in found] == ["título", "miniatura"] and found[0]["viewsBefore"] == 10
    files = {p.name for p in (root / rf.THUMBS).glob("*.jpg")}
    assert files == {found[1]["before"], found[1]["after"]}
    pictures.clear()                                      # the picture could not be fetched: nothing has changed
    assert rf.track_changes(root, [{**video, "title": "Después"}], NOW, fetch) == []


def test_marks_order_the_page_and_what_is_searched(root):
    fill(root, FOSSIL, BLACK)
    groups = {"niches": [{"name": "A", "topic": "a", "pattern": "p", "channels": [FOSSIL], "interest": "alto", "closest": "x"},
                         {"name": "B", "topic": "b", "pattern": "p", "channels": [BLACK]}]}
    run(root, FakeAPI(chart=False), ask=lambda **k: groups)
    page = {n["name"]: n for n in rs.report(root)["week"]["niches"]}
    rf.set_mark(root, "formato", page["B"]["key"], "favorito")
    rf.set_mark(root, "formato", page["A"]["key"], "descartado")
    week = rs.report(root)["week"]["niches"]
    assert [(n["name"], n["mark"]) for n in week] == [("B", "favorito"), ("A", "descartado")]
    assert [n["name"] for n in rf.preferred(root, week)] == ["B"]
    assert "LE INTERESA: B (b)" in rf.taste(root) and "NO LE INTERESA: A (a)" in rf.taste(root)
    assert rf.mark_of({"name": "B, dicho de otra manera", "channels": [BLACK, DEPTH]}, rf.marks(root)) == "favorito"
    rf.set_mark(root, "formato", page["A"]["key"], "")
    assert len(rf.preferred(root, week)) == 2
    for bad in (("formato", "nada", "favorito"), ("canal", "nada", "favorito"), ("formato", page["A"]["key"], "x")):
        with pytest.raises(ValueError):
            rf.set_mark(root, *bad)


def test_income_only_with_your_rpm(root):
    niche = {"figures": {"median": 200_000}, "closest": "gim"}
    (root / "canales").mkdir()
    (root / "canales" / "gim.yaml").write_text("ideas:\n  about: gimnasia\n", "utf-8")
    assert rf.income(niche, rf.rpm_table(root)) is None
    rf.save_rpm(root, {"currency": "€", "general": "1,5", "channels": {"otro": 3}})
    assert rf.income(niche, rf.rpm_table(root)) == {"perVideo": 300.0, "rpm": 1.5, "source": "tu RPM general", "currency": "€"}
    rf.save_rpm(root, {"currency": "$", "channels": {"gim": "2"}})
    assert rf.income(niche, rf.rpm_table(root))["perVideo"] == 400.0
    with pytest.raises(ValueError):
        rf.save_rpm(root, {"general": "mucho"})


def test_saturation_and_languages(root):
    assert [rf.saturation_verdict(*x) for x in ((3, 0.0), (12, 0.5), (30, 0.05), (30, 0.5))] == ["a tiempo", "llenándose", "tarde", "llenándose"]

    class API(FakeAPI):
        def search(self, query, **kw):
            self._spend(100)
            self.asked = getattr(self, "asked", []) + [kw["language"]]
            return ["v"]

        def videos(self, ids):
            return [{**v, "title": "prehistoric ocean monsters", "url": ""} for v in _videos("UCa", [50_000, 100])]

    api, niche = API(), {"queries": ["prehistoric ocean"], "pattern": "", "name": "n", "channels": ["a"]}
    assert rf.saturation(api, niche)["channels"] == 1 and rf.saturation(api, niche)["worked"] == 0.5
    langs = rf.languages(None, root, api, niche, {}, lambda q, l: {"origin": "en", "queries": {x: q for x in l}})
    assert {r["lang"] for r in langs["rows"]} == {"en", "es", "pt", "de", "fr"}


def test_copy_a_format_into_a_draft(root):
    fill(root, FOSSIL, BLACK, DEPTH)
    run(root, FakeAPI(chart=False))
    (root / "canales").mkdir()
    (root / "canales" / "mar.yaml").write_text("ideas:\n  about: el mar\n", "utf-8")
    key = rs.report(root)["week"]["niches"][0]["key"]
    asked = []

    def ask(**kw):
        asked.append(kw["user"])
        return {"title": f"Tema {len(asked)}", "hook": "h", "outline": ["1"], "thumbnail": "todo en una imagen", "format": "no-existe"}

    first = rf.copy_format(root, key, "mar", ask=ask)
    assert first["drafts"][0]["thumbnail"] and first["drafts"][0]["format"] == "" and "el mar" in asked[0]
    assert rf.copy_format(root, key, "mar", ask=ask) == first and len(asked) == 1        # kept, not paid again
    more = rf.copy_format(root, key, "mar", more=True, ask=ask)
    assert [d["title"] for d in more["drafts"]] == ["Tema 2", "Tema 1"] and "- Tema 1" in asked[1]
    with pytest.raises(ValueError):
        rf.copy_format(root, key, "ajeno", ask=ask)
