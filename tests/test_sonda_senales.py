"""La sonda de señales con fuentes de mentira: recuento, motivos, decisiones, y que no se escapen ni el contacto ni
las credenciales del proxy."""

from __future__ import annotations

import json
from datetime import date

from pipeline import sonda_senales as sonda


class FakeResponse:
    def __init__(self, status: int = 200, body: object = None, text: str | None = None) -> None:
        self.status_code = status
        self.text = text if text is not None else json.dumps(body)
        self.content = self.text.encode()
        self.encoding = "utf-8"

    def json(self):
        return json.loads(self.text)


RSS = "<rss><channel><item><title>Partido</title></item><item><title>Otro</title></item></channel></rss>"
EXPLORE = ")]}'\n" + json.dumps({"widgets": [{"id": "TIMESERIES", "token": "t", "request": {"x": 1}}]})
SERIES = ")]}',\n" + json.dumps({"default": {"timelineData": [{"value": [10]}, {"value": [100]}]}})


class FakeSession:
    """Contesta por URL. `trends_down` hace que la API de Trends dé 429; `seen` guarda lo que se pidió."""

    seen: list[dict] = []
    trends_down = False

    def get(self, url, params=None, headers=None, proxies=None, timeout=None):
        FakeSession.seen.append({"url": url, "params": params, "headers": headers, "proxies": proxies})
        if "per-article" in url:
            return FakeResponse(body={"items": [{"views": 1234}] * 30})
        if "/top/" in url:
            return FakeResponse(body={"items": [{"articles": [{"article": "Main_Page"}]}]})
        if "w/api.php" in url:
            return FakeResponse(body={"query": {"pages": [{"langlinks": [{"lang": "de"}, {"lang": "es"}]}]}})
        if "trending/rss" in url:
            return FakeResponse(text=RSS)
        if "api/explore" in url:
            return FakeResponse(429, text="") if FakeSession.trends_down else FakeResponse(text=EXPLORE)
        if "multiline" in url:
            return FakeResponse(text=SERIES)
        if "trends.google.com/" in url:
            return FakeResponse(text="<html></html>")
        if "suggestqueries" in url:
            return FakeResponse(text=json.dumps(["q", ["a", "b"]]))
        raise AssertionError(url)


class FakeAPI:
    def __init__(self, empty: bool = False) -> None:
        self.empty, self.regions = empty, []

    def popular(self, region, count=50):
        self.regions.append(region)
        return [] if self.empty else [{"views": 5000}]


PROXY = "http://USUARIO:SECRETO@gw.ejemplo.net:1111"
CONTACT = "dueno@ejemplo.test"


def _run(tmp_path, *, config=None, api=None, attempts=3, trends_down=False):
    FakeSession.seen, FakeSession.trends_down = [], trends_down
    clock = iter(range(1, 100000))
    cfg = config if config is not None else {"senales": {"contacto": CONTACT},
                                            "sourcing": {"youtube": {"proxy": PROXY}}}
    path = sonda.run(tmp_path, attempts=attempts, config=cfg, session_factory=FakeSession, api=api or FakeAPI(),
                     sleep=lambda s: None, clock=lambda: next(clock) / 10, today=date(2026, 12, 20),
                     env_proxy="", progress=lambda m: None)
    return path, path.read_text("utf-8")


def test_every_source_counted_per_way_and_written(tmp_path):
    path, text = _run(tmp_path)
    assert path == tmp_path / "out/_senales/sonda.txt"
    assert text.count("directo: 3/3 responden (100 %) ·") == 6
    assert text.count("proxy residencial (gw.ejemplo.net:1111): 3/3 responden") == 6
    assert "11 de 11 países devuelven lista" in text
    assert "Punto 5: el interés en el tiempo responde el 100 %" in text
    assert "Punto 7: 11 de 11" in text


def test_no_secret_leaves(tmp_path):
    _, text = _run(tmp_path)
    assert "SECRETO" not in text and "USUARIO" not in text and CONTACT not in text
    wiki = [s for s in FakeSession.seen if "wiki" in s["url"]]
    google = [s for s in FakeSession.seen if "google" in s["url"]]
    assert wiki and all(CONTACT in s["headers"]["User-Agent"] for s in wiki)       # el contacto, a Wikimedia…
    assert google and all(CONTACT not in s["headers"]["User-Agent"] for s in google)  # …y a nadie más
    through = [s["proxies"]["https"] for s in FakeSession.seen if s["proxies"]]
    assert through and all("-session-" in p for p in through)                    # una sesión (IP) por intento
    assert len({p for p in through}) > 1


def test_trends_down_makes_it_optional(tmp_path):
    _, text = _run(tmp_path, trends_down=True)
    assert "0/3 responden (0 %)" in text and "3× explore: HTTP 429" in text
    assert "queda como señal opcional" in text


def test_empty_popular_chart(tmp_path):
    _, text = _run(tmp_path, api=FakeAPI(empty=True))
    assert "0 de 11 países" in text and "sale solo de Wikipedia" in text


def test_without_proxy_only_direct(tmp_path):
    _, text = _run(tmp_path, config={"senales": {"contacto": CONTACT}})
    assert "Proxy: ninguno configurado" in text and "proxy residencial" not in text


def test_contact_defaults_to_the_repository():
    assert sonda.contact_from({})[0] == "https://github.com/IsaacAndreu/edit-vid3"
    assert sonda.contact_from({"senales": {"contacto": " a@b.c "}})[0] == "a@b.c"


def test_outside_text_is_one_short_line():
    assert sonda.clean("a\nb\x00c" + "x" * 100, 20) == "a b c" + "x" * 14 + "…"


def test_pace_per_host():
    waits, now = [], [0.0]
    pace = sonda.Pace(lambda s: waits.append(round(s, 2)), lambda: now[0])
    pace.wait("https://wikimedia.org/a")
    pace.wait("https://wikimedia.org/b")
    pace.wait("https://trends.google.com/x")
    assert waits == [0.2]


def test_empty_series_is_an_answer_not_a_block(tmp_path, monkeypatch):
    """Trends respondió sin datos (un término con poco volumen): cuenta como respuesta y dice cuál."""

    empty = ")]}',\n" + json.dumps({"default": {"timelineData": []}})
    real_get = FakeSession.get

    def get(self, url, params=None, **kw):
        if "multiline" in url and "CZ" in str((params or {}).get("req")):
            return FakeResponse(text=empty)
        return real_get(self, url, params=params, **kw)

    monkeypatch.setattr(FakeSession, "get", get)
    monkeypatch.setattr(sonda, "_json_after_guard", _guard_with_geo)
    _, text = _run(tmp_path, attempts=11, config={"senales": {"contacto": CONTACT}})
    assert "11/11 responden (100 %), 10 con datos y 1 vacías" in text
    assert "vacías: «hlubiny oceánu» CZ" in text
    assert "1 respuestas vacías: términos con poco volumen" in text


_real_guard = sonda._json_after_guard


def _guard_with_geo(text):
    """El explore de mentira devuelve en su request el país pedido, como el de verdad."""

    data = _real_guard(text)
    if isinstance(data, dict) and data.get("widgets"):
        geo = json.loads(FakeSession.seen[-1]["params"]["req"])["comparisonItem"][0]["geo"]
        data["widgets"][0]["request"] = {"geo": geo}
    return data


def test_times_leave_out_the_pause():
    clock = [0.0]

    def sleep(s):
        clock[0] += s

    class Session:
        def get(self, url, **kw):
            clock[0] += 0.05                       # lo que tarda la fuente de verdad
            return FakeResponse(body={"items": [{"views": 1}]})

    pace = sonda.Pace(sleep, lambda: clock[0])
    probe = sonda.Probe(contact=CONTACT, session_factory=Session, pace=pace, clock=lambda: clock[0],
                        today=date(2026, 12, 20))
    tally = probe.run("wiki_articulo", 5)
    assert tally.ok == 5 and all(abs(t - 0.05) < 1e-9 for t in tally.times)


def test_proxy_from_dotenv(tmp_path, monkeypatch):
    monkeypatch.delenv("YOUTUBE_PROXY", raising=False)
    (tmp_path / ".env").write_text(f"YOUTUBE_PROXY={PROXY}\n")
    FakeSession.seen, FakeSession.trends_down = [], False
    clock = iter(range(1, 100000))
    try:
        path = sonda.run(tmp_path, attempts=1, config={}, session_factory=FakeSession, api=FakeAPI(),
                         sleep=lambda s: None, clock=lambda: next(clock) / 10, today=date(2026, 12, 20),
                         progress=lambda m: None)
    finally:
        import os
        os.environ.pop("YOUTUBE_PROXY", None)
    assert "Proxy: proxy residencial (gw.ejemplo.net:1111)" in path.read_text("utf-8")
