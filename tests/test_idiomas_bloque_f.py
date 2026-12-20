"""Bloque F, puntos 1 a 4 (revisión del 27-11): idiomas nuevos, idioma desconocido, original doblado, mínimos."""

from __future__ import annotations

import pytest

from pipeline import doblar, huecos, idiomas


@pytest.mark.parametrize("lang,title", [
    ("cs", "Proč by ses nikdy nechtěl potkat s megalodonem"),
    ("id", "Mengapa kamu tidak ingin bertemu hiu purba"),
    ("pl", "Dlaczego nie chciałbyś spotkać prehistorycznego rekina"),
    ("nl", "Waarom je nooit een prehistorische haai wilt ontmoeten"),
    ("tr", "Neden tarih öncesi bir köpekbalığıyla asla karşılaşmak istemezsin"),
    ("de", "Tiefsee Doku 2026"),
    ("es", "Por qué nadie vive en la isla de las serpientes"),
    ("pt", "Por que ninguém vive na ilha das cobras"),
    ("fr", "Pourquoi personne ne vit sur l'île aux serpents"),
    ("it", "Perché nessuno vive sull'isola dei serpenti"),
    ("en", "Why nobody lives on snake island"),
])
def test_every_language_reads_its_titles(lang, title):
    assert idiomas.title_language(title) == lang
    assert idiomas.in_language({"title": title}, lang) is True


def test_a_czech_title_is_no_longer_portuguese_nor_an_indonesian_one_italian():
    assert idiomas.in_language({"title": "Proč by ses nikdy nechtěl potkat s megalodonem"}, "pt") is False
    assert idiomas.in_language({"title": "Mengapa kamu tidak ingin bertemu hiu purba"}, "it") is False


def test_unknown_stays_unknown_and_another_script_is_another_language():
    assert idiomas.title_language("Simone Biles 2016") is None
    assert idiomas.in_language({"title": "Simone Biles 2016"}, "de") is None
    assert idiomas.title_language("Почему никто не живёт на острове") == "otro"
    assert idiomas.in_language({"title": "Почему никто не живёт на острове"}, "cs") is False


def test_an_unsupported_code_fails_with_the_list():
    assert idiomas.configured({"idiomas": ["es", "CS", "tr", "cs"]}) == ["es", "cs", "tr"]
    with pytest.raises(ValueError, match="ro, xx.*Los que sabe: es, en"):
        idiomas.configured({"idiomas": ["es", "ro", "xx"]})


def test_audio_and_title_are_kept_apart_and_a_dubbed_original_is_not_native():
    video = {"title": "Warum du niemals einem Megalodon begegnen willst", "audioLanguage": "en"}
    assert idiomas.signals(video) == {"audio": "en", "meta": None, "title": "de"}
    assert idiomas.classify(video, "de") == "doblado" and idiomas.in_language(video, "de") is False
    assert idiomas.classify({"title": "Why you'd never meet one", "audioLanguage": "de-DE"}, "de") == "nativo"
    assert idiomas.classify({"title": "x", "audioLanguage": "zxx"}, "de") == "desconocido"


class API:
    """Per language: natives, dubbed originals and unknown titles, so measure_language sorts them."""

    def __init__(self, rows):
        self.rows = rows

    def search(self, query, days=0, order="", language="", max_results=50):
        return [f"{language}|{days}|{i}" for i in range(len(self.rows.get((language, days), [])))]

    def videos(self, ids):
        out = []
        for vid in ids:
            lang, days, i = vid.split("|")
            title, audio, views = self.rows[(lang, int(days))][int(i)]
            out.append({"id": vid, "title": title, "audioLanguage": audio, "views": views, "duration": 900,
                        "live": "none", "channelId": f"c{i}", "channel": "c", "published": "2026-06-01T00:00:00Z",
                        "description": ""})
        return out

    def channels(self, ids):
        return [{"id": i, "subscribers": 20_000} for i in ids]


def test_measure_counts_natives_dubbed_and_unknown_apart(monkeypatch):
    monkeypatch.setattr(huecos, "suggestions", lambda q, language="es": 3)
    native = ("Tiefsee: warum niemand dort lebt", "de", 50_000)
    dubbed = ("Warum du niemals einem Megalodon begegnen willst", "en", 900_000)
    unknown = ("Megalodon Tiefsee 4K", "", 3_000)          # nothing says it is German: unknown
    rows = {("de", 365): [native] * 6 + [dubbed] * 3 + [("Megalodon 4K", "", 1)],
            ("de", 30): [unknown] * 4 + [native]}
    m = idiomas.measure_language(API(rows), "Tiefsee Megalodon", "de")
    assert m["natives"] == 6 and m["dubbed"] == 3 and m["unknown"] == 1 and m["demand"] == 50_000
    assert m["recent"] == 5 and m["recentUnknown"] == 4                       # 45 German videos are not 0 competition
    assert m["dubbedExamples"][0]["audioLanguage"] == "en" and m["dubbedExamples"][0]["titleLanguage"] == "de"
    assert m["examples"][0]["audioLanguage"] == "de"


def _m(natives, demand, recent=2):
    return {"demand": demand, "perDay": 10, "recent": recent, "recentChannels": recent, "bigShare": 0.0,
            "smallWins": 2, "staleYears": 0, "natives": natives, "inLanguage": 1.0, "suggestions": 3}


def test_a_language_with_nothing_recognised_is_shown_never_ranked():
    measured = {"en": _m(20, 900_000), "cs": _m(0, 0), "pl": _m(2, 1_000), "de": _m(12, 60_000)}
    reading = idiomas.readings(measured, "en")
    rows = {r["lang"]: r for r in reading["rows"]}
    assert rows["cs"]["verdict"] == "sin resultados reconocidos" and rows["cs"]["unranked"] and rows["cs"]["gap"] == 0
    assert rows["pl"]["verdict"] == "pocos resultados en el idioma (2)"
    assert [r["lang"] for r in reading["dub"]] == ["de"]
    assert all(r["lang"] not in ("cs", "pl") for r in reading["start"])


def test_doblar_leaves_out_unrankable_verdicts():
    rows = [{"channel": "a", "lang": "cs", "gapScore": 9, "verdict": "sin resultados reconocidos"},
            {"channel": "a", "lang": "de", "gapScore": 5, "verdict": "hueco"}]
    assert [r["lang"] for r in doblar.rank(rows)] == ["de"]


def test_huecos_needs_a_minimum_of_results_in_spanish():
    value, verdict = huecos.score({"demand": 900_000, "recent": 0, "smallWins": 2, "bigShare": 0, "englishGap": 9,
                                   "natives": 2})
    assert value == 0.0 and verdict == "pocos resultados en el idioma (2)"


def test_relevant_reads_any_alphabet():
    assert huecos.relevant({"title": "Głębiny oceanu: dokument", "description": ""}, "głębiny oceanu")
    assert huecos._words("köpekbalığı derin") == {"köpekbalığı", "derin"}
