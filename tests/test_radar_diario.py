"""Daily radar (pipeline/radar_diario.py): newborn channels by views per hour and topics that travel. API, model, Telegram faked."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from pipeline import idiomas
from pipeline import radar_diario as rd
from pipeline import radar_formatos as rf
from pipeline import radar_semanal as rs

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
EN, NEW, BIG = "UCenglish000000000000000", "UCnewborn000000000000000", "UCbig0000000000000000000"
TOPIC = {"topics": [{"ids": ["orig", "inventado"], "same_as": "", "name": "Velocidad bajo el agua", "about": "El límite", "travels": True,
                     "why": "universal", "queries": {"es": "velocidad bajo el agua", "it": "velocità sott'acqua", "de": ""},
                     "channels": {"es": "mar", "it": "mar"}}]}


def iso(days, now=NOW):
    return (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def video(vid, channel, views, days, title, lang="en", minutes=12):
    return {"id": vid, "title": title, "channelId": channel, "channel": channel[2:9], "published": iso(days), "duration": minutes * 60,
            "views": views, "live": "none", "audioLanguage": lang}


class API:
    keys = ["k"]

    def __init__(self, left=10_000, searches=90):
        self.used, self.left, self.searches, self.asked = 0, left, searches, []
        self.results = {"it": [video("it1", "UCa", 5000, 3, "Perché niente va più veloce", "it"),
                               video("pt1", "UCb", 4_990_000, 3, "Perché (titolo tradotto)", "pt")],
                        "es": [video("es1", "UCc", 804_000, 5, "Por qué nada pasa de 130", "es"), video("es2", "UCc", 9, 5, "Otra cosa", "es")]}
        self.rows = [video("orig", EN, 490_000, 27, "Why nothing can pass 130 km/h underwater"), video("nb", NEW, 240_000, 5, "What lives below"),
                     video("huge", BIG, 9_000_000, 5, "The big one"), video("short", NEW, 9_000_000, 1, "The short", minutes=1)]
        self.infos = {EN: (400, 680, 300), NEW: (20, 900, 1), BIG: (30, 5_000_000, 9)}

    def spend(self, n):
        self.used, self.left = self.used + n, self.left - n

    def quota(self):
        return {"used": self.used, "left": self.left, "searchesLeft": self.searches}

    def search(self, query, *, order, language, days, **kw):
        self.spend(100)
        self.searches -= 1
        self.asked.append((query, language, order, days))
        return [language if order == "relevance" else "day"]

    def videos(self, ids):
        self.spend(1)
        if ids == ["day"]:
            return [dict(r) for r in self.rows]
        if len(ids) == 1 and ids[0] in self.results:
            return [dict(r) for r in self.results[ids[0]]]
        return [dict(r) for r in self.rows if r["id"] in ids]

    def channels(self, ids):
        self.spend(1)
        return [{"id": c, "title": c[2:9], "created": iso(self.infos[c][0]), "subscribers": self.infos[c][1], "videoCount": self.infos[c][2],
                 "uploads": "UU" + c[2:], "thumbnail": ""} for c in ids if c in self.infos]

    def uploads(self, playlist, count=30):
        self.spend(2)
        return [dict(r) for r in self.rows if r["channelId"] == "UC" + playlist[2:]][:count]


class Model:
    def __init__(self, same=None, topics=TOPIC):
        self.same, self.topics, self.users = same if same is not None else {"b1": ["it1"], "b2": ["es1"]}, topics, []

    def __call__(self, *, system, user):
        self.users.append(user)
        if system == rd.TOPICS_SYSTEM:
            return self.topics
        blocks = [b for b in user.split("\n\n") if b.strip()] if "\n\n" in user else [user]
        by_lang = {"en italiano": self.same.get("b1"), "en español": self.same.get("b2")}
        out = {}
        for b in blocks:
            name = b.strip().split(" ")[0]
            for tag, ids in by_lang.items():
                if tag in b and ids is not None:
                    out[name] = ids
        return {"same": out}


@pytest.fixture
def root(tmp_path):
    (tmp_path / "config.yaml").write_text("radar:\n  diario: true\n  keep_for_queue: 100\n", "utf-8")
    (tmp_path / "canales").mkdir()
    (tmp_path / "canales" / "mar.yaml").write_text("ideas:\n  about: el mar\n", "utf-8")
    (tmp_path / "canales" / "mare.yaml").write_text("base: mar\nalign:\n  language: it\n", "utf-8")
    return tmp_path


def test_a_topic_that_travels_is_measured_only_with_videos_really_in_that_language(root):
    api, model, sent = API(), Model(), []
    rd.run(root, api=api, ask=model, now=NOW, send=lambda ctx, s, body: sent.append(body))
    [topic] = rd.report(root, NOW)["topics"]
    assert topic["first"]["id"] == "orig" and topic["days"] == 27 and set(topic["queries"]) == {"es", "it"}
    it, es = topic["langs"]["it"], topic["langs"]["es"]
    assert it["copies"] == 1 and it["best"]["id"] == "it1" and it["verdict"] == "a tiempo"          # not the Portuguese one
    assert es["copies"] == 1 and es["best"]["views"] == 804_000 and es["verdict"] == "llenándose"
    assert topic["channels"] == {"es": "mar"}                                                        # «mar» is not Italian
    assert "🧭 Velocidad bajo el agua" in sent[0] and "italiano: a tiempo (1)" in sent[0] and "español" not in sent[0]
    asked = [a for a in api.asked if a[2] == "relevance"]
    assert {a[1] for a in asked} == {"es", "it"}
    rd.run(root, api=api, ask=model, now=NOW + timedelta(hours=1), send=lambda ctx, s, body: sent.append(body))
    assert len(sent) == 1 and len([a for a in api.asked if a[2] == "relevance"]) == 2                # told once, not paid again
    rd.run(root, api=API(), ask=model, now=NOW + timedelta(days=4), send=lambda *a: None)
    assert rd.load(root)["topics"][topic["key"]]["langs"]["it"]["at"].startswith("2026-12-18")       # still open: looked at again


def test_what_the_model_does_not_answer_is_not_free(root):
    rd.run(root, api=API(), ask=Model(same={"b1": []}), now=NOW, send=lambda *a: None)
    state = rd.load(root)
    [topic] = state["topics"].values()
    assert topic["langs"]["it"]["verdict"] == "libre" and "es" not in topic["langs"] and state["left"] == 1

    def broken(**kw):
        raise RuntimeError("sin crédito")

    state = rd.run(root, api=API(), ask=broken, now=NOW + timedelta(days=1), send=lambda *a: None)
    assert "sin crédito" in state["error"] and state["done"] and state["young"]


def test_a_topic_that_does_not_travel_is_not_followed_nor_asked_again(root):
    model = Model(topics={"topics": [{**TOPIC["topics"][0], "travels": False}, {"ids": ["nb"], "travels": "sí", "name": "x", "queries": {"es": "x"}}]})
    rd.run(root, api=API(), ask=model, now=NOW, send=lambda *a: None)
    assert rd.load(root)["topics"] == {} and set(rd.load(root)["judged"]) == {"orig", "nb"}
    rd.run(root, api=API(), ask=model, now=NOW + timedelta(days=1), send=lambda *a: None)
    assert len(model.users) == 1


def test_newborn_channels_by_views_per_hour(root):
    api, sent = API(), []
    state = rd.run(root, api=api, ask=Model(topics={}), now=NOW, send=lambda ctx, s, body: sent.append(body))
    [ch] = state["young"]
    assert ch["id"] == NEW and ch["perHour"] == 2000 and not ch["measured"] and ch["long"] == 1        # 240 000 in 120 h; the Short is out
    assert rs.load_watch(root)["channels"][NEW]["status"] == "nuevo" and "⚡" in sent[0]
    later = API()
    later.rows[1]["views"] = 252_000
    state = rd.run(root, api=later, ask=Model(topics={}), now=NOW + timedelta(hours=24), send=lambda ctx, s, body: sent.append(body))
    assert state["young"][0]["perHour"] == 500 and state["young"][0]["measured"] and len(sent) == 1    # 12 000 in 24 h
    assert NEW in rs._read(root / rf.ALERTED)["channels"]                                               # the weekly radar will not repeat it


def test_never_more_than_its_units_nor_the_queues(root):
    api = API()
    state = rd.run(root, api=api, ask=Model(), now=NOW, send=lambda *a: None)
    assert state["units"] == api.used <= 3000
    poor = API(left=150)
    assert rd.run(root, api=poor, ask=Model(), now=NOW + timedelta(days=1), send=lambda *a: None)["searches"] == 0 and poor.left >= 100
    (root / "config.yaml").write_text("radar:\n  keep_for_queue: 100\n  diario_units: 250\n  semanal_origen: [en, pt, ru]\n", "utf-8")
    small = API()
    rd.run(root, api=small, ask=Model(), now=NOW + timedelta(days=2), send=lambda *a: None)
    assert small.used <= 250 and [a[1] for a in small.asked] == ["en", "pt"]
    few = API(searches=1)                                                                # the queue keeps its searches too
    rd.run(root, api=few, ask=Model(), now=NOW + timedelta(days=3), send=lambda *a: None)
    assert few.asked == []


def test_verdicts():
    v = lambda *views: rd.verdict([{"views": n} for n in views], 100_000)
    assert [v(), v(10, 99_999), v(100_000), v(1, 1, 1, 1), v(*[1] * 8)] == ["libre", "a tiempo", "llenándose", "llenándose", "tarde"]


def test_marks_and_draft(root):
    rd.run(root, api=API(), ask=Model(), now=NOW, send=lambda *a: None)
    [topic] = rd.report(root, NOW)["topics"]
    assert rd.set_mark(root, topic["key"], "descartado")["ok"] and rd.report(root, NOW)["topics"][0]["mark"] == "descartado"
    assert rd.pairs(rd.load(root), {}, rd.marks(root), NOW + timedelta(days=9)) == []
    rd.set_mark(root, topic["key"], "")
    for bad in (("nada", "favorito"), (topic["key"], "x")):
        with pytest.raises(ValueError):
            rd.set_mark(root, *bad)
    asked = []

    def ask(**kw):
        asked.append(kw)
        return {"title": "Il limite", "hook": "h", "outline": ["1"], "thumbnail": "t"}

    got = rd.draft(root, topic["key"], "mare", ask=ask)
    assert got["drafts"][0]["title"] == "Il limite" and "italiano" in asked[0]["system"] and "HAZ" in asked[0]["user"].upper()
    assert rf.origin_of(root, got["drafts"][0]["id"])["kind"] == "tema viajero"
    with pytest.raises(ValueError):
        rd.draft(root, topic["key"], "ajeno", ask=ask)
    with pytest.raises(ValueError):
        rd.draft(root, "nada", "mar", ask=ask)


def test_when(root):
    on = {"radar": {"diario": True}}
    at = lambda h: datetime.now(timezone.utc).replace(hour=h)
    assert rd.is_due(root, on, at(10)) and not rd.is_due(root, on, at(9)) and not rd.is_due(root, {"radar": {}}, at(12))
    (root / rd.STATE).parent.mkdir(parents=True, exist_ok=True)
    (root / rd.STATE).write_text(json.dumps({"day": datetime.now(timezone.utc).date().isoformat(), "done": True}), "utf-8")
    assert not rd.is_due(root, on, at(12))


# --- the weekly radar beyond English ---------------------------------------------------------------------------------------

def test_russian_and_other_languages_are_told_apart():
    ru = lambda title, **k: idiomas.in_language({"title": title, **k}, "ru")
    assert ru("Почему никто не может опуститься ниже") and not ru("Чому ніхто не може її знайти") and not ru("Why nobody can")
    assert idiomas.in_language({"title": "Почему никто"}, "en") is False and ru("What", audioLanguage="ru") is True
    assert "ru" not in idiomas.LANGUAGES                                     # read, never a language to publish in


def test_channels_in_the_source_languages_count_and_those_left_out_are_looked_at_again():
    rows = [video(f"v{i}", EN, 90_000, 5 + i, f"Por qué nadie {i}", "es") for i in range(6)]
    info = {"created": iso(60), "subscribers": 10, "videoCount": 6}
    only, more = rs.evaluate(info, rows, {}, NOW), rs.evaluate(info, rows, {"semanal_origen": ["en", "es"]}, NOW)
    assert only["status"] == "otro_idioma" and more["status"] == "cuenta" and more["language"] == "es"
    left = {**only, "checked": NOW.isoformat(), "week": "2026-W50"}
    assert not rs.due(left, "2026-W51", NOW, ["en"]) and rs.due(left, "2026-W51", NOW, ["en", "es"])
    assert not rs.due({**left, "asked": ["en", "es"]}, "2026-W51", NOW, ["en", "es"])
    assert rs.sources({}) == ["en"] and rs.sources({"semanal_origen": ["ES", "xx", "es"]}) == ["es"]
    assert set(rs.SEEDS_BY) == set(idiomas.NAMES) - {"en"} == set(rs.COUNTRIES) - {"en"}


def test_the_list_grows_in_every_source_language_and_a_country_without_chart_does_not_stop_it(tmp_path):
    api, charted = API(), []

    def popular(region):
        charted.append(region)
        if region == "RU":
            raise RuntimeError("400")
        return []

    api.popular = popular
    watch, cfg = {"channels": {}, "pending": []}, {"semanal_origen": ["en", "ru", "pt"], "semanal_busquedas": 2, "keep_for_queue": 100}
    rs.grow(tmp_path, api, cfg, watch, rs.Purse(api, {}, cfg), NOW)
    assert [a[1] for a in api.asked] == ["en"] * 2 + ["ru"] * 3 + ["pt"] * 3 and charted == ["US", "GB", "RU", "BR"]
    niche = {"queries": ["fundo do mar"], "lang": "pt"}
    assert rs.language_of("Fundo do mar", [niche]) == "pt" and rs.language_of("abandoned", [niche]) == "en"
