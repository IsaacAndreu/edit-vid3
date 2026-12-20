"""Señales (pipeline/senales.py): Wikipedia y el autocompletado de YouTube, con una red falsa."""

import json
import os
from datetime import date, timedelta

import pytest

from pipeline import senales

TODAY = date(2026, 12, 20)


class Response:
    def __init__(self, code, data=None, raw=None):
        self.status_code, self.data = code, data
        self.content = raw if raw is not None else json.dumps(data).encode()
        self.encoding = "utf-8"

    def json(self):
        if self.data is None:
            raise ValueError("no JSON")
        return self.data


class Session:
    """Answers by the first rule whose text is in the URL; records every call."""

    def __init__(self, rules):
        self.rules, self.calls = rules, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        for needle, answer in self.rules:
            if needle in url:
                return answer(url, params) if callable(answer) else answer
        return Response(404, {})


def _wiki(tmp_path, rules, **kw):
    return senales.Wikipedia(tmp_path, contact_text="https://example.org/contacto", session=Session(rules),
                             pace=lambda url: None, today=TODAY, sleep=lambda s: None, **kw)


def _items(days):
    return {"items": [{"timestamp": d.strftime("%Y%m%d00"), "views": v} for d, v in days]}


def test_daily_fills_holes_with_zero_and_caches_for_ever(tmp_path):
    end = TODAY - timedelta(days=1)
    rows = [(end - timedelta(days=i), 100 + i) for i in range(10) if i != 3]       # day 3 has no row: no views
    wiki = _wiki(tmp_path, [("per-article", Response(200, _items(rows)))])
    got = wiki.daily("es", "Simone Biles", days=10)
    assert got.ok and len(got.data) == 10
    assert got.data[(end - timedelta(days=3)).isoformat()] == 0
    assert got.data[end.isoformat()] == 100
    assert "Simone_Biles" in wiki.session.calls[0]["url"]
    assert "example.org/contacto" in wiki.session.calls[0]["headers"]["User-Agent"]
    again = _wiki(tmp_path, [])                                                    # no network: all from the cache
    assert again.daily("es", "Simone Biles", days=10).data == got.data
    assert again.session.calls == []


def test_daily_days_not_yet_published_are_missing_not_zero(tmp_path):
    end = TODAY - timedelta(days=1)
    rows = [(end - timedelta(days=i), 50) for i in range(1, 5)]                    # yesterday not published yet
    got = _wiki(tmp_path, [("per-article", Response(200, _items(rows)))]).daily("es", "X", days=5)
    assert end.isoformat() not in got.data and len(got.data) == 4


def test_daily_404_is_empty_and_errors_are_failures(tmp_path):
    assert _wiki(tmp_path, [("per-article", Response(404, {}))]).daily("es", "Nada", days=5).status == "sin datos"
    wiki = _wiki(tmp_path, [("per-article", Response(503, {}))])
    got = wiki.daily("es", "Caído", days=5)
    assert got.status == "fallo" and "503" in got.why
    assert len(wiki.session.calls) == 3                                            # 503 is retried twice


def test_top_drops_nothing_and_caches(tmp_path):
    data = {"items": [{"articles": [{"article": "Main_Page", "views": 9, "rank": 1}, {"article": "Kilauea", "views": 5, "rank": 2}]}]}
    wiki = _wiki(tmp_path, [("/top/", Response(200, data))])
    day = TODAY - timedelta(days=1)
    assert [a["article"] for a in wiki.top("en", day).data] == ["Main_Page", "Kilauea"]
    assert _wiki(tmp_path, []).top("en", day).ok
    assert _wiki(tmp_path, [("/top/", Response(404, {}))]).top("en", day - timedelta(days=1)).status == "sin datos"


def test_resolve_follows_normalized_and_redirects_and_drops_missing(tmp_path):
    answer = {"query": {"normalized": [{"from": "simone biles", "to": "Simone biles"}],
                        "redirects": [{"from": "Simone biles", "to": "Simone Biles"}],
                        "pages": [{"title": "Simone Biles"}, {"title": "Inventado", "missing": True}]}}
    got = _wiki(tmp_path, [("api.php", Response(200, answer))]).resolve("es", ["simone biles", "Inventado"])
    assert got.data == {"simone biles": "Simone Biles"}
    assert _wiki(tmp_path, [("api.php", Response(200, {"query": {"pages": [{"title": "X", "missing": True}]}}))]) \
        .resolve("es", ["X"]).status == "sin datos"


def test_summary_and_langlinks(tmp_path):
    wiki = _wiki(tmp_path, [("page/summary", Response(200, {"title": "Kilauea", "description": "volcán", "extract": "Es un volcán."})),
                            ("api.php", Response(200, {"query": {"pages": [{"title": "Kilauea", "langlinks": [{"lang": "en", "title": "Kīlauea"}]}]}}))])
    assert wiki.summary("es", "Kilauea").data["description"] == "volcán"
    assert wiki.langlinks("es", "Kilauea").data == {"en": "Kīlauea"}


def test_suggest(tmp_path):
    raw = json.dumps(["gimnasia", ["gimnasia artistica", "gimnasia ritmica", " "]]).encode()
    session = Session([("suggestqueries", Response(200, raw=raw))])
    got = senales.suggest("gimnasia", "es", "mx", session=session)
    assert got.data == ["gimnasia artistica", "gimnasia ritmica"]
    assert session.calls[0]["params"]["gl"] == "MX" and session.calls[0]["params"]["ds"] == "yt"
    assert senales.suggest("x", session=Session([("suggestqueries", Response(200, raw=b'["x", []]'))])).status == "sin datos"
    assert senales.suggest("x", session=Session([("suggestqueries", Response(429, raw=b""))])).status == "fallo"


def test_contact_defaults_to_the_repository_page():
    assert senales.contact({}) == senales.DEFAULT_CONTACT
    assert "@" not in senales.DEFAULT_CONTACT
    assert senales.contact({"senales": {"contacto": " otro "}}) == "otro"


@pytest.mark.skipif(not os.environ.get("SENALES_REAL"), reason="red de verdad: SENALES_REAL=1 (no corre en CI)")
def test_real_wikipedia_and_suggest(tmp_path):
    wiki = senales.Wikipedia(tmp_path)
    assert wiki.daily("en", "Moon", days=10).ok
    assert wiki.top("en", date.today() - timedelta(days=2)).ok
    assert senales.suggest("how to", "en").ok
