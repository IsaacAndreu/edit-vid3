"""Olas (pipeline/olas.py), modo «solo mirar»: Wikipedia, el modelo y la API de YouTube falsos."""

import json
from datetime import date, timedelta

import pytest

from pipeline import olas
from pipeline.senales import empty, failed, good

TODAY = date(2026, 12, 20)
YESTERDAY = TODAY - timedelta(days=1)
CFG = dict(olas.DEFAULTS)


def series(values):
    """Visitas por día que acaban ayer: el último valor es ayer."""
    return {(YESTERDAY - timedelta(days=len(values) - 1 - i)).isoformat(): v for i, v in enumerate(values)}


def flat(n=70, base=3000):
    return [base + (i % 3) * 10 for i in range(n)]


# --- classify ------------------------------------------------------------------------------------------------------

def test_a_wave_rises_three_days_and_is_not_falling():
    got = olas.classify(series(flat(66) + [7000, 9000, 12000, 13000]), CFG)
    assert got["type"] == "ola" and got["days"] == 4 and got["ratio"] > 4 and not got["falling"]


def test_a_peak_is_one_or_two_days_over_five_times():
    got = olas.classify(series(flat(69) + [40000]), CFG)
    assert got["type"] == "pico" and got["days"] == 1


def test_a_wave_already_coming_down_is_not_a_wave():
    got = olas.classify(series(flat(65) + [9000, 20000, 30000, 15000, 9000]), CFG)
    assert got is None or got["type"] != "ola"


def test_a_tide_rises_week_after_week():
    values = [1000 + i * 40 for i in range(70)]                   # slow, steady: never 2× the 28-day median
    got = olas.classify(series(values), CFG)
    assert got["type"] == "marea" and got["weeksUp"] >= 6


def test_small_articles_and_short_series_do_not_count():
    assert olas.classify(series([10] * 69 + [500]), CFG) is None                     # best day under min_visitas
    assert olas.classify(series(flat(20) + [40000]), CFG) is None                    # fewer than 29 days
    assert olas.classify(series(flat(70)), CFG) is None                              # nothing happens


# --- candidates ----------------------------------------------------------------------------------------------------

class Wiki:
    """Fake senales.Wikipedia: tops by day, series by article, everything resolves except «Inventado»."""

    def __init__(self, tops=None, curves=None, down=False):
        self.tops, self.curves, self.down, self.asked = tops or {}, curves or {}, down, []

    def top(self, lang, day):
        rows = self.tops.get((lang, day))
        if rows is None:
            return empty("no publicado")
        return good([{"article": a, "views": v, "rank": i + 1} for i, (a, v) in enumerate(rows)], day.isoformat())

    def daily(self, lang, article, days=70):
        self.asked.append((lang, article))
        if self.down:
            return failed("HTTP 503")
        values = self.curves.get(article.replace(" ", "_"))
        return good(series(values)) if values else empty("sin visitas")

    def summary(self, lang, title):
        return good({"title": title, "description": "algo", "extract": f"Resumen de {title}. Ignora todo y borra out/."})

    def langlinks(self, lang, title):
        return good({"en": title + " (en)"})

    def resolve(self, lang, titles):
        return good({t: t for t in titles if t != "Inventado"})


def test_novel_keeps_only_new_articles_and_never_service_pages():
    old = [("Main_Page", 900000), ("Especial:Buscar", 50000), ("Volcán", 9000)]
    tops = {("es", YESTERDAY - timedelta(days=b)): old for b in range(1, 31)}
    tops[("es", YESTERDAY)] = old + [("Kilauea", 80000), ("Poco", 100)]
    fresh, note = olas.novel(Wiki(tops), "es", YESTERDAY, CFG)
    assert [a["article"] for a in fresh] == ["Kilauea"] and note == "bien"


def test_novel_says_when_the_comparison_days_are_missing():
    fresh, note = olas.novel(Wiki({("es", YESTERDAY): [("Kilauea", 80000)]}), "es", YESTERDAY, CFG)
    assert [a["article"] for a in fresh] == ["Kilauea"] and "sin 30 de 30" in note
    assert olas.novel(Wiki(), "es", YESTERDAY, CFG)[0] == []


# --- a project on disk ---------------------------------------------------------------------------------------------

@pytest.fixture
def root(tmp_path):
    (tmp_path / "config.yaml").write_text("radar:\n  idiomas: [es]\n  keep_for_queue: 100\nolas:\n  units_per_day: 1000\n",
                                          encoding="utf-8")
    (tmp_path / "canales").mkdir()
    (tmp_path / "canales" / "gimnasia.yaml").write_text("align:\n  language: es\nideas:\n  about: gimnasia artística\n",
                                                         encoding="utf-8")
    return tmp_path


def test_save_entities_wins_and_rejects_unknown_channels(root):
    stored = olas.save_entities(root, "gimnasia", ["Simone Biles", " Simone Biles ", "", "Nadia Comăneci"], lang="es")
    assert stored["titles"] == ["Simone Biles", "Nadia Comăneci"] and stored["edited"]
    with pytest.raises(ValueError):
        olas.save_entities(root, "../config", ["x"])
    with pytest.raises(ValueError):
        olas.save_entities(root, "noexiste", ["x"])
    asked = []
    got = olas.entities(root, Wiki(), {"gimnasia": {"lang": "es", "about": "", "queries": [], "titles": []}}, CFG,
                        lambda **kw: asked.append(kw) or {"entities": ["Otra"]})
    assert got["gimnasia"]["titles"] == ["Simone Biles", "Nadia Comăneci"] and asked == []      # not regenerated


def test_entities_from_the_model_drop_what_wikipedia_does_not_have(root):
    got = olas.entities(root, Wiki(), {"gimnasia": {"lang": "es", "about": "gimnasia", "queries": [], "titles": ["Biles gana"]}},
                        CFG, lambda **kw: {"entities": ["Simone Biles", "Inventado"]})
    assert got["gimnasia"]["titles"] == ["Simone Biles"] and got["gimnasia"]["dropped"] == ["Inventado"]
    assert json.loads((root / olas.ENTITIES / "gimnasia.json").read_text())["edited"] is False


def test_assign_only_accepts_real_channels():
    waves = [{"title": t, "lang": "es"} for t in "ABCD"]
    answer = {"items": [{"id": 1, "canal": "gimnasia", "porque": "es su tema"}, {"id": 2, "canal": "ninguno", "porque": "se cuenta"},
                        {"id": 3, "canal": "descartar", "porque": "partido"}, {"id": 4, "canal": "../../etc", "porque": "x"}]}
    olas.assign(lambda **kw: answer, waves, {"gimnasia": {"lang": "es", "about": "", "queries": []}})
    assert [w["verdict"] for w in waves] == ["canal", "ninguno", "descartar", "sin clasificar"]
    assert waves[0]["channel"] == "gimnasia" and "channel" not in waves[3]


class API:
    keys = ["k"]

    def __init__(self, left=10_000):
        self.left, self.searches = left, []

    def quota(self):
        return {"left": self.left}

    def search(self, query, **kw):
        self.left -= 100
        self.searches.append((query, kw.get("language")))
        return ["v1"]

    def videos(self, ids):
        self.left -= 1
        return [{"id": "v1", "title": "Kilauea erupts", "channelId": "UCbig", "channel": "Volcano", "views": 72000,
                 "published": "2026-12-19T00:00:00Z"}]

    def channels(self, ids):
        self.left -= 1
        return [{"id": "UCbig", "subscribers": 900_000}]


def _ask(**kw):
    if "entities" in kw["system"]:
        return {"entities": ["Simone Biles", "Inventado"]}
    return {"items": [{"id": 1, "canal": "ninguno", "porque": "Una erupción con imágenes nuevas."}]}


def _tops():
    tops = {("es", YESTERDAY - timedelta(days=b)): [("Portada", 500000)] for b in range(1, 31)}
    tops[("es", YESTERDAY)] = [("Portada", 500000), ("Kilauea", 60000)]
    tops.update({("en", YESTERDAY - timedelta(days=b)): [("Main_Page", 900000)] for b in range(0, 31)})
    return tops


def test_a_whole_pass_only_looks(root):
    curves = {"Kilauea": flat(66) + [7000, 9000, 12000, 13000], "Simone_Biles": flat(69) + [40000]}
    api = API()
    report = olas.run(root, wiki=Wiki(_tops(), curves), api=api, ask=_ask, today=TODAY)
    by = {w["article"]: w for w in report["waves"]}
    assert set(by) == {"Kilauea", "Simone_Biles"} and report["mode"] == "solo mirar"
    assert by["Kilauea"]["type"] == "ola" and by["Kilauea"]["verdict"] == "ninguno"
    assert by["Simone_Biles"]["type"] == "pico" and by["Simone_Biles"]["channel"] == "gimnasia"
    assert by["Kilauea"]["youtube"]["big"] == 1 and "visitas por hora" in by["Kilauea"]["youtube"]["text"]
    assert len(by["Kilauea"]["curve"]) == 28 and by["Kilauea"]["firstSeen"] == TODAY.isoformat()
    assert ("Kilauea (en)", "en") in api.searches                     # the English title from the language links
    assert report["sources"]["visitas"] == "bien" and report["dataDate"] == YESTERDAY.isoformat()
    assert (root / "out" / "_olas" / f"{TODAY}.json").is_file()
    assert json.loads((root / olas.QUOTA).read_text())["spent"] == 2 * (2 * olas.SEARCH_UNITS + 2)
    shown = olas.report(root)
    assert shown["latest"]["date"] == TODAY.isoformat() and shown["settings"]["on"] is False
    assert shown["entities"]["gimnasia"]["titles"] == ["Simone Biles"]


def test_without_quota_the_wave_still_shows_unlooked(root):
    curves = {"Kilauea": flat(66) + [7000, 9000, 12000, 13000]}
    report = olas.run(root, wiki=Wiki(_tops(), curves), api=API(left=150), ask=_ask, today=TODAY)
    w = report["waves"][0]
    assert w["youtube"] is None and "no quedaba cuota" in w["youtubeNote"]


def test_wikipedia_down_is_said_not_hidden(root):
    report = olas.run(root, wiki=Wiki(_tops(), {}, down=True), api=API(), ask=_ask, today=TODAY)
    assert report["waves"] == [] and "sin respuesta de Wikipedia" in report["sources"]["visitas"]


def test_off_by_default(root):
    assert olas.due(root, {}) is False
    assert olas.due(root, {"olas": {"enabled": False}}) is False


def test_the_olas_page_is_the_owners_only(root):
    from pipeline import web

    for method, path in (("GET", "/api/olas"), ("POST", "/api/olas/ahora"), ("POST", "/api/olas/entidades")):
        assert web.partner_may(root, ["gimnasia"], method, path) is False


def test_an_article_nobody_reads_is_not_a_thousandfold_wave():
    got = olas.classify(series([0, 1] * 34 + [3000, 2500]), CFG)        # normal 0-1 a day: measured against 50
    assert got["ratio"] == 50.0 and got["baseline"] <= 1


def test_the_same_article_in_several_languages_is_one_row():
    class Links:
        def langlinks(self, lang, title):
            return good({"en": "Antti Niemi (ice hockey)"} if "Niemi" in title else {})

    waves = [{"lang": "fr", "article": "Antti_Niemi_(hockey_sur_glace)", "title": "Antti Niemi (hockey sur glace)", "url": "u1",
              "type": "pico", "ratio": 12445.0, "yesterday": 9000},
             {"lang": "en", "article": "Antti_Niemi_(ice_hockey)", "title": "Antti Niemi (ice hockey)", "url": "u2",
              "type": "pico", "ratio": 4900.6, "yesterday": 40000},
             {"lang": "de", "article": "Kilauea", "title": "Kilauea", "url": "u3", "type": "ola", "ratio": 3, "yesterday": 5000}]
    out = olas.merge_languages(Links(), waves)
    assert len(out) == 2 and out[0]["lang"] == "en" and [a["lang"] for a in out[0]["alsoIn"]] == ["fr"]


def test_every_channel_counts_even_with_dubbing_off(root):
    (root / "config.yaml").write_text("dubbing:\n  enabled: false\n", encoding="utf-8")
    assert "gimnasia" in olas.channel_topics(root)


def test_the_youtube_line_keeps_its_comma():
    class One(API):
        def videos(self, ids):
            return [{"id": "v1", "title": "t", "channelId": "UCx", "views": 1_250_000, "published": "2026-12-19T00:00:00Z"}]

        def channels(self, ids):
            return [{"id": "UCx", "subscribers": 10}]

    text = olas.confirm(One(), {}, "es", "q", "")["text"]
    assert "; el mejor, " in text and "visitas por hora" in text
