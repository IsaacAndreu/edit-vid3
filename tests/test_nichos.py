"""Nichos (pipeline/nichos.py): mareas y qué nicho en qué idioma, con Wikipedia, el modelo y YouTube falsos."""

import json
from datetime import date, timedelta

import pytest

from pipeline import nichos
from pipeline.senales import empty, failed, good

TODAY = date(2026, 12, 21)            # a Monday: week 2026-W52
WEEK = "2026-W52"
ENTITIES = ["Mariana Trench", "Giant squid", "Anglerfish"]
BASKET = [f"Basket {i}" for i in range(25)]


class Wiki:
    """en: 1.000 visits per article in 90 days. The basket reads 0,2× in es and 0,1× in de (the normal); the niche's
    entities read 0,4× in es (twice the normal) and do not exist in de."""

    def __init__(self, rising=True, down=False):
        self.rising, self.down = rising, down

    def langlinks(self, lang, title):
        if title in BASKET:
            return good({"es": title + " es", "de": title + " de"})
        if title in ENTITIES:
            return good({"es": title + " es"})
        return empty("no existe")

    def views(self, lang, article, days=90):
        if self.down:
            return failed("HTTP 503")
        if lang == "en":
            return good(1000)
        if article.startswith("Basket"):
            return good(200 if lang == "es" else 100)
        return good(400)

    def daily(self, lang, article, days=70):
        if self.down:
            return failed("HTTP 503")
        end = TODAY - timedelta(days=1)
        return good({(end - timedelta(days=i)).isoformat(): (200 - i if self.rising else 100) for i in range(days)})

    def month_total(self, lang, month):
        return good({"en": 7_000_000_000, "es": 770_000_000, "de": 900_000_000}[lang])

    def resolve(self, lang, titles):
        return good({t: t for t in titles if t != "Inventado"})


def test_brand_and_networks():
    assert nichos.brand("Fossil Facts Deutsch") == nichos.brand("Fossil Facts | ES") == "fossil facts"
    assert nichos.brand("Desde la Historia") == "desde la historia"
    measured = {"es": {"channelNames": ["Fossil Facts en Español", "Otro Canal"]},
                "de": {"channelNames": ["Fossil Facts Deutsch", "Tiefsee Doku"]},
                "pl": {"channelNames": ["Polski Kanał"]}}
    found = nichos.networks(measured, ["Fossil Facts"])
    assert [x["name"] for x in found["es"]] == ["Fossil Facts en Español"]
    assert set(found["de"][0]["also"]) == {"en", "es"} and "pl" not in found


def test_gained_views_per_week_spread_over_missing_weeks():
    watch = {"channels": {"A": {"history": {"2026-W48": {"views": 1000}, "2026-W49": {"views": 1600},
                                            "2026-W51": {"views": 2600}}},
                          "B": {"history": {"2026-W49": {"views": 50}, "2026-W51": {"views": 250}, "2026-W50": {"views": 100}}}}}
    got = nichos.gained(watch, ["A", "B"])
    assert got == [{"week": "2026-W49", "views": 600, "channels": 1}, {"week": "2026-W50", "views": 50, "channels": 1},
                   {"week": "2026-W51", "views": 650, "channels": 2}]


def test_tide_rises_with_wikipedia_and_says_what_is_missing():
    t = nichos.tide({"channels": {}}, {"channels": ["A"]}, {"titles": ENTITIES}, Wiki(rising=True))
    assert t["label"] == "sube" and t["signals"]["wikipedia"]["status"] == "medido"
    assert set(t["missing"]) == {"visitas", "trends"}
    assert "3 semanas" in t["signals"]["visitas"]["why"]
    flat = nichos.tide({"channels": {}}, {"channels": ["A"]}, {"titles": ENTITIES}, Wiki(rising=False))
    assert flat["label"] == "estable"
    pure = nichos.tide({"channels": {}}, {"channels": ["A"]}, {"titles": []}, Wiki())
    assert pure["label"] == "sin medir" and "puro formato" in pure["signals"]["wikipedia"]["why"]


def test_normal_ratio_and_relative_interest():
    assert nichos.normal_ratio(Wiki(), "es", BASKET)["ratio"] == 0.2
    assert nichos.normal_ratio(Wiki(), "es", BASKET[:5])["ratio"] is None          # under 20 articles: not said
    d = nichos.demand(Wiki(), ENTITIES, "es", 0.2)
    assert d["exist"] == 3 and d["ratio"] == 0.4 and d["index"] == 2.0
    none = nichos.demand(Wiki(), ENTITIES, "de", 0.1)
    assert none["exist"] == 0 and none["index"] is None


def test_the_note_shows_its_parts_and_missing_lowers_confidence_not_the_note():
    row = {"demand": {"index": 1.2}, "competition": None}
    got = nichos.parts(row, None, "imagen")
    assert got["parts"] == {"demanda": 6.0, "hueco": None, "paga": None, "facilidad": 9.0}
    assert got["note"] == 7.5 and got["confidence"] == 0.5 and row["verdict"] == "competencia sin medir"
    few = {"demand": {"index": 1.0}, "competition": {"natives": 2}}
    assert nichos.parts(few, 4.0, "")["parts"]["hueco"] is None and "pocos resultados" in few["verdict"]


class API:
    keys = ["k"]

    def __init__(self, left=10_000):
        self.left = left

    def quota(self):
        return {"left": self.left}

    def popular(self, country):
        self.left -= 1
        return [{"views": 100_000}, {"views": 300_000}]


def measure(api, query, lang, first=False):
    api.left -= 205
    return {"lang": lang, "query": query, "demand": 40_000, "recent": 6, "recentChannels": 3, "bigShare": 0.1,
            "smallWins": 2, "staleYears": 0, "natives": 20, "dubbed": 0, "dubbedTop": 4,
            "channelNames": ["Abyss Facts en Español"] if lang == "es" else ["Tiefsee Doku"]}


@pytest.fixture
def root(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text(
        "radar:\n  idiomas: [es, en, de]\n  idiomas_v2: true\n  keep_for_queue: 100\n  rpm: {es: 3.0}\n"
        "nichos:\n  units_per_week: 400\n", encoding="utf-8")
    (tmp_path / "formatos").mkdir()
    (tmp_path / "formatos" / "que-pasaria-si.yaml").write_text('nombre: "Qué pasaría si…"\ndescripcion: "Un escenario."\n', encoding="utf-8")
    (tmp_path / "referencias" / "nichos").mkdir(parents=True)
    (tmp_path / "referencias" / "nichos" / "cesta.txt").write_text("# cesta\n" + "\n".join(BASKET), encoding="utf-8")
    week = {"week": "2026-W51", "done": True, "channels": {
        "UCa": {"id": "UCa", "title": "Abyss Facts", "median": 300_000, "top": [{"title": "Why You'd Never Want To Meet a Giant Squid"}]},
        "UCb": {"id": "UCb", "title": "Deep Theory", "median": 200_000, "top": [{"title": "The Mariana Trench Is Scarier Than You Think"}]}},
        "niches": [{"name": "Criaturas del abismo", "topic": "fondo del mar", "pattern": "Why You'd Never Want To Meet a X",
                    "channels": ["UCa", "UCb"], "figures": {"median": 250_000, "channelCount": 2}, "trend": {"label": "nuevo"}}]}
    folder = tmp_path / "out" / "_radar" / "semanal"
    folder.mkdir(parents=True)
    (folder / "2026-W51.json").write_text(json.dumps(week), encoding="utf-8")
    monkeypatch.setattr("pipeline.idiomas.measure_language", measure)
    return tmp_path


def _ask(**kw):
    return {"entities": [*ENTITIES, "Inventado"], "busqueda": "deep sea creatures", "formato": "que-pasaria-si",
            "material": "imagen"}


def _translate(query, languages):
    return {"queries": {"es": "criaturas del abismo", "de": "Tiefsee Kreaturen"}}


def _suggest(query, lang):
    return good([f"{query} documental"]) if lang == "es" else empty("ninguna")


def test_a_whole_week(root):
    api = API()
    r = nichos.run(root, wiki=Wiki(), api=api, ask=_ask, translate_fn=_translate, suggest_fn=_suggest, today=TODAY)
    assert r["week"] == WEEK and r["languages"] == ["es", "de"]
    n = r["niches"][0]
    assert n["entities"] == ENTITIES and n["dropped"] == ["Inventado"] and n["format"]["key"] == "que-pasaria-si"
    assert n["tide"]["label"] == "sube"
    es, de = n["langs"]["es"], n["langs"]["de"]
    assert es["demand"]["index"] == 2.0 and es["suggestions"] == ["criaturas del abismo documental"] and de["suggestions"] == []
    # 400 units a week: the «más populares» (3 units) and one pair at 205; the second (413) does not fit
    assert r["pairs"]["measuredNow"] == 1 and r["pairs"]["leftOut"] == 1
    assert es["competition"]["natives"] == 20 and "competition" not in de
    assert es["networks"][0]["also"] == ["en"] and "pista doblada" in es["warning"]
    assert es["parts"]["paga"] == 3.0 and es["parts"]["facilidad"] == 9.0 and es["note"] is not None
    assert de["verdict"] == "competencia sin medir" and "hueco" in de["unknown"]
    assert r["cards"]["es"]["normal"]["ratio"] == 0.2 and r["cards"]["es"]["sizeVsEn"] == 0.11
    assert r["cards"]["es"]["popular"]["ES"]["median"] == 200_000
    assert r["best"][0]["lang"] == "es"
    assert (root / "out" / "_nichos" / f"{WEEK}.json").is_file()

    again = nichos.run(root, wiki=Wiki(), api=api, ask=lambda **kw: pytest.fail("entities are kept"),
                       translate_fn=_translate, suggest_fn=_suggest, today=TODAY)
    assert again["pairs"]["reused"] == 1 and again["pairs"]["measuredNow"] == 0      # the week's quota is spent

    entries = nichos.start_entries(root)
    assert entries[0]["topic"] == "Criaturas del abismo" and entries[0]["lang"] == "es" and entries[0]["source"] == "nichos"
    shown = nichos.report(root)
    assert shown["latest"]["week"] == WEEK and shown["settings"]["on"] is True and shown["formats"][0]["key"] == "que-pasaria-si"


def test_without_niches_nothing_is_written(root):
    (root / "out" / "_radar" / "semanal" / "2026-W51.json").unlink()
    r = nichos.run(root, wiki=Wiki(), api=API(), ask=_ask, translate_fn=_translate, suggest_fn=_suggest, today=TODAY)
    assert "aún no tiene nichos" in r["note"] and not (root / "out" / "_nichos" / f"{WEEK}.json").exists()


def test_without_the_api_demand_still_comes(root):
    r = nichos.run(root, wiki=Wiki(), api=None, ask=_ask, translate_fn=_translate, suggest_fn=_suggest, today=TODAY)
    es = r["niches"][0]["langs"]["es"]
    assert es["demand"]["index"] == 2.0 and "competition" not in es and r["pairs"]["noApi"] is True


def test_off_by_default_and_owner_only(root):
    from pipeline import web

    assert nichos.due(root, {}) is False and nichos.enabled({}) is False
    for method, path in (("GET", "/api/nichos"), ("POST", "/api/nichos/ahora")):
        assert web.partner_may(root, ["gimnasia"], method, path) is False


def test_que_hacer_ahora_reads_its_start_list_from_here(root):
    from pipeline import recomendar

    nichos.run(root, wiki=Wiki(), api=API(), ask=_ask, translate_fn=_translate, suggest_fn=_suggest, today=TODAY)
    start = recomendar.build(root)["start"]
    assert any(e.get("source") == "nichos" and e["lang"] == "es" for e in start)
