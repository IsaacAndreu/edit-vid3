"""«Pistas» (pipeline/radar_pistas.py) and the test of three videos (pipeline/prueba_nicho.py). API, model, Wikimedia, Telegram faked."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from pipeline import porque, prueba_nicho, web
from pipeline import radar_diario as rd
from pipeline import radar_formatos as rf
from pipeline import radar_pistas as rp
from pipeline import radar_semanal as rs

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
OLD, SAME, GONE = "UCold0000000000000000000", "UCsame000000000000000000", "UCgone000000000000000000"


def iso(days, now=NOW):
    return (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def video(vid, channel, views, days, title, lang="en", seconds=900):
    return {"id": vid, "title": title, "channelId": channel, "channel": channel[2:8], "published": iso(days), "duration": seconds, "views": views,
            "live": "none", "audioLanguage": lang}


class API:
    keys = ["k"]

    def __init__(self, left=20_000):
        self.used, self.left, self.asked, self.read, self.counter = 0, left, [], [], 1_000_000
        self.uploads_ = {
            OLD: [video(f"o{i}", OLD, 2000, 400 - 20 * i, f"Garage day {i}") for i in range(12)] + [video(f"n{i}", OLD, 90_000, 40 - 10 * i, f"Why this car failed {i}") for i in range(4)],
            SAME: [video(f"s{i}", SAME, 2000, 400 - 30 * i, f"Garage day {i}") for i in range(13)],
            GONE: [video(f"g{i}", GONE, 80_000, 300 - 10 * i, f"The wreck {i}") for i in range(10)]}
        self.shorts = [video("sh1", "UCs", 3_000_000, 4, "How trapped miners breathe", seconds=40), video("sh2", "UCs", 9_000_000, 4, "A long one")]
        self.found = [video("es1", "UCx", 5000, 30, "Cómo respiran los mineros", "es"), video("es2", "UCx", 5000, 30, "Otra cosa", "es")]
        self.said = [{"text": "What happens if it breaks?", "likes": 5}, {"text": "Please make one about it breaking", "likes": 3}, {"text": "Nice", "likes": 900}]

    def spend(self, n):
        self.used, self.left = self.used + n, self.left - n

    def quota(self):
        return {"used": self.used, "left": self.left, "searchesLeft": 90}

    def search(self, query, *, days, order, language, duration="any"):
        self.spend(100)
        self.asked.append((query, language, duration, days))
        return ["short"] if duration == "short" else ["found"]

    def videos(self, ids):
        self.spend(1)
        return [dict(v) for v in (self.shorts if ids == ["short"] else self.found)]

    def channels(self, ids):
        self.spend(1)
        return [{"id": c, "title": c[2:6], "created": iso(3000), "subscribers": 9000, "videoCount": len(self.uploads_[c]), "viewCount": self.counter,
                 "uploads": "UU" + c[2:], "thumbnail": ""} for c in ids if c in self.uploads_]

    def uploads(self, playlist, count=30):
        self.spend(2)
        return sorted((dict(v) for v in self.uploads_["UC" + playlist[2:]]), key=lambda v: v["published"], reverse=True)[:count]

    def comments(self, vid, count=100):
        self.spend(1)
        self.read.append(vid)
        return [dict(c) for c in self.said]


def model(ideas=None, same=("es1",)):
    asked = []

    def ask(*, system, user):
        asked.append((system, user))
        if system == rp.TURN_SYSTEM:
            return {"channels": {OLD: {"changed": True, "from": "taller", "to": "fracasos", "why": "w"}}}
        if system == rp.LEFT_SYSTEM:
            return {"channels": {GONE: {"topic": "naufragios", "faceless": "sí"}}}
        if system == rp.PLAIN_SYSTEM:
            return {"keep": [int(line.split(" ")[0]) for line in user.splitlines() if "Famoso" not in line]}
        if system == rp.NEW_SYSTEM:
            return {"new": {"n3": "algo nuevo"}}
        if system == rd.SAME_SYSTEM:
            return {"same": {line.split(" ")[0]: list(same) for line in user.splitlines() if " · TEMA: " in line}}
        kind = next(k for k, t in rp.TASKS.items() if t in system)
        return {"ideas": (ideas or {}).get(kind, [])}

    ask.asked = asked
    return ask


@pytest.fixture
def root(tmp_path):
    (tmp_path / "config.yaml").write_text("radar:\n  pistas: true\n  keep_for_queue: 100\n  wikipedia: false\n  shorts_busquedas: 0\n", "utf-8")
    (tmp_path / "canales").mkdir()
    (tmp_path / "canales" / "mar.yaml").write_text("ideas:\n  about: el mar\n", "utf-8")
    return tmp_path


def watch(root, **status):
    data = {"channels": {c: {"id": c, "status": s, "source": "x", "added": "2026-01-01"} for c, s in status.items()}, "pending": []}
    rs._write(root / rs.WATCH, data)


def run(root, api, ask=None, now=NOW, sent=None, fetch=lambda url: None):
    return rp.run(root, api=api, ask=ask or model(), now=now, fetch=fetch, send=lambda ctx, s, body: (sent if sent is not None else []).append(body))


def test_an_old_channel_that_changes_subject_and_one_left_alone(root):
    watch(root, **{OLD: "viejo", SAME: "viejo", GONE: "viejo"})
    api, sent = API(), []
    run(root, api, sent=sent)
    got = rp.report(root)
    [turn] = got["turns"]
    assert turn["id"] == OLD and turn["before"] == 2000 and turn["after"] == 90_000 and turn["times"] == 45 and turn["videos"] == 4
    assert turn["to"] == "fracasos" and "🔀" in sent[0]
    assert got["left"] == [] and got["leftWaiting"] == 1                       # one reading says nothing about the views a day
    used = api.used
    run(root, api, sent=sent)
    assert api.used == used and len(sent) == 1                                 # «Buscar ahora» again the same day: nothing paid twice
    api.counter += 60_000
    run(root, api, now=NOW + timedelta(days=6), sent=sent)
    [left] = rp.report(root)["left"]
    assert left["id"] == GONE and left["perDay"] == 10_000 and left["topic"] == "naufragios" and "🏚️" in sent[1]
    api.uploads_[GONE].append(video("g99", GONE, 5, 0, "Back"))                # it uploads again: no longer left alone
    run(root, api, now=NOW + timedelta(days=12), sent=sent)
    assert rp.report(root)["left"] == [] and len(sent) == 2


def test_the_jump_needs_enough_videos_on_both_sides_and_to_be_recent():
    rows = lambda before, after, gap=10: [video(f"a{i}", OLD, 1000, 200 + i, "a") for i in range(before)] + [video(f"b{i}", OLD, 50_000, gap + i, "b") for i in range(after)]
    assert rp.turn_of(rows(5, 3), {}, NOW)["videos"] == 3
    for bad in (rows(4, 3), rows(5, 2), rows(8, 5, gap=150)):
        assert rp.turn_of(bad, {}, NOW) is None
    assert rp.turn_of(rows(5, 3), {"giros_veces": 60}, NOW) is None


def test_a_jump_the_model_has_not_judged_is_not_shown(root):
    watch(root, **{OLD: "viejo"})

    def broken(**kw):
        raise RuntimeError("sin crédito")

    state = run(root, API(), ask=broken)
    assert rp.report(root)["turns"] == [] and "sin crédito" in state["errors"]["cambios de rumbo y abandonados"]
    run(root, API(), now=NOW + timedelta(days=1))
    assert len(rp.report(root)["turns"]) == 1                                  # asked again, without looking at the channel again


def test_pioneers(root):
    folder = root / rs.FOLDER
    folder.mkdir(parents=True)
    ch = lambda day, title="t": {"title": title, "top": [{"id": "x", "published": day}]}
    week = lambda name, ids, days: {"niches": [{"name": name, "channels": ids}], "channels": {c: ch(d, c) for c, d in zip(ids, days)}}
    (folder / "2026-W40.json").write_text(json.dumps(week("A", [OLD, "b", "c"], ["2026-05-01", "2026-06-01", "2026-07-01"])), "utf-8")
    (folder / "2026-W41.json").write_text(json.dumps(week("A otra vez", [OLD, "b", "c", "d"], ["2026-05-01", "2026-06-01", "2026-07-01", "2026-07-02"])), "utf-8")
    (folder / "2026-W42.json").write_text(json.dumps(week("Juntos", ["p", "q", "r"], ["2026-05-01", "2026-05-02", "2026-05-03"])), "utf-8")
    run(root, API())
    got = rp.report(root)
    assert got["pioneers"] == [] and got["hits"] == 1                          # the same format another week is one hit; together, none
    first = {"id": "z", "title": "Z", "lang": "en", "views": 9, "published": "2026-11-01T00:00:00Z", "channelId": OLD, "channel": "old"}
    rd._write(root / rd.STATE, {"topics": {"k": {"name": "Tema", "about": "", "sources": [first], "added": "2026-12-01", "langs": {"es": {"copies": 4}}}}})
    sent = []
    run(root, API(), now=NOW + timedelta(days=1), sent=sent)
    [p] = rp.report(root)["pioneers"]
    assert p["id"] == OLD and [h["what"] for h in p["hits"]] == ["Tema", "A"] and p["news"][0]["tries"] == "algo nuevo" and "🔮" in sent[0]


IDEA = {"name": "Mineros atrapados", "about": "a", "title": "T", "why": "w", "queries": {"es": "mineros atrapados", "xx": "no"}, "channels": {"es": "mar"}}


def test_shorts_become_ideas_only_when_tied_to_a_short_and_a_short_is_not_a_copy(root):
    (root / "config.yaml").write_text("radar:\n  keep_for_queue: 100\n  wikipedia: false\n  shorts_busquedas: 1\n  comentarios_videos: 0\n", "utf-8")
    api = API()
    api.shorts[0]["audioLanguage"] = "en"
    run(root, api, ask=model({"shorts": [{**IDEA, "from": ["sh1"]}, {**IDEA, "name": "Inventada", "from": ["nada"]}, {**IDEA, "name": "Largo", "from": ["sh2"]}]}))
    [t] = rp.report(root)["topics"]
    assert t["name"] == "Mineros atrapados" and t["queries"] == {"es": "mineros atrapados"} and t["channels"] == {"es": "mar"}
    assert t["langs"]["es"]["copies"] == 1 and t["langs"]["es"]["verdict"] == "a tiempo"
    assert [a[2:] for a in api.asked] == [("short", 14), ("any", 365)]


def test_what_people_ask_for(root):
    rd._write(root / rd.STATE, {"young": [], "topics": {"k": {"name": "x", "about": "", "added": "2026-12-01", "langs": {}, "sources": [
        {"id": "viral", "title": "The dam", "lang": "en", "published": iso(3), "channelId": "c", "views": 1}]}}})
    api = API()
    ideas = {"comentarios": [{**IDEA, "from": ["c1", "c2"]}, {**IDEA, "name": "Uno solo", "from": ["c1"]}]}
    ask = model(ideas)
    run(root, api, ask=ask)
    [t] = rp.report(root)["topics"]
    assert len(t["sources"]) == 2 and t["sources"][0]["video"] == "viral" and "author" not in json.dumps(t)
    assert "Nice" not in next(u for s, u in ask.asked if rp.TASKS["comentarios"] in s)      # it asks for nothing
    run(root, api, ask=ask, now=NOW + timedelta(days=1))
    assert api.read == ["viral"]                                               # each video read once


def test_wikipedia_only_what_rises_and_in_its_language(root):
    def fetch(url):
        if "/top/" in url:
            if "2026/12/13" in url:
                return None                                                    # yesterday's list is not out yet
            old = "2026/11/28" in url
            rows = [("Portada", 9_000_000), ("Especial:Buscar", 90_000), ("Siempre", 50_000), ("Famoso", 100 if old else 80_000), ("Isla", 100 if old else 30_000), ("Pico", 100 if old else 20_000)]
            return {"items": [{"articles": [{"article": a, "views": v} for a, v in rows]}]}
        assert "/es.wikipedia/" in url and url.endswith("/20261112/20261212")
        return {"items": [{"views": v} for v in ([1000] * 28 + [30_000] * 3 if "Isla" in url or "Famoso" in url else [19_000] * 31)]}

    assert [a["title"] for a in rp.rising_articles("es", {}, fetch, NOW)] == ["Famoso", "Isla"]
    [a] = rp.rising_articles("es", {}, fetch, NOW, pick=lambda names: [n for n in names if n != "Famoso"])
    assert a["title"] == "Isla" and a["views"] == 30_000 and a["usual"] == 1000 and a["times"] == 30.0
    (root / "config.yaml").write_text("radar:\n  keep_for_queue: 100\n  shorts_busquedas: 0\n  viajeros_idiomas: [es, it]\n", "utf-8")
    ask = model({"wikipedia": [{**IDEA, "from": ["es:Isla"], "queries": {"es": "isla", "it": "isola"}}]})
    run(root, API(), ask=ask, fetch=lambda url: fetch(url) if "/es." in url else None)
    assert rp.report(root)["topics"][0]["queries"] == {"es": "isla"}
    assert "Famoso" not in next(u for s, u in ask.asked if rp.TASKS["wikipedia"] in s)

    def down(url):
        raise RuntimeError("Wikimedia: 503")

    assert "503" in run(root, API(), now=NOW + timedelta(days=1), fetch=down)["errors"]["Wikipedia"]


def test_wikimedia_cutting_us_off_does_not_lose_the_language(monkeypatch):
    import requests

    waits, codes = [], [429, 429, 200]
    monkeypatch.setattr(rp.time, "sleep", waits.append)

    class Answer:
        def __init__(self, code):
            self.status_code, self.headers = code, {"Retry-After": "7"}

        def json(self):
            return {"ok": 1}

    monkeypatch.setattr(requests, "get", lambda url, **kw: Answer(codes.pop(0)))
    assert rp.fetch_json("u") == {"ok": 1} and waits == [1, 7, 1, 10, 1]
    codes[:] = [429] * 4
    with pytest.raises(RuntimeError, match="429"):
        rp.fetch_json("u")

    def fetch(url):
        if "/top/" in url:
            return {"items": [{"articles": [] if "2026/11/29" in url else [{"article": a, "views": 9000 - n} for n, a in enumerate("ABCDEF")]}]}
        if "/user/A/" in url:
            raise RuntimeError("Wikimedia: 429")
        return {"items": [{"views": v} for v in [10] * 28 + [9000] * 3]}

    assert [a["title"] for a in rp.rising_articles("es", {}, fetch, NOW)] == list("BCDEF")
    assert rp.rising_articles("es", {}, fetch, NOW, until=0) == []                # out of time


def test_crosses_once_a_week(root):
    folder = root / rs.FOLDER
    folder.mkdir(parents=True)
    niche = {"name": "Océano", "pattern": "Why You'd Never Meet a X", "topic": "mar", "channels": ["a"], "figures": {"median": 700_000}, "lang": "en"}
    (folder / "2026-W50.json").write_text(json.dumps({"week": "2026-W50", "done": True, "niches": [niche], "channels": {}}), "utf-8")
    ask = model({"cruces": [{**IDEA, "from": ["f1"]}]}, same=())
    times = lambda: sum(rp.TASKS["cruces"] in s for s, _ in ask.asked)
    sent = []
    run(root, API(), ask=ask, sent=sent)
    [t] = rp.report(root)["topics"]
    assert t["sources"][0]["name"] == "Océano" and t["langs"]["es"]["verdict"] == "libre" and "💡" in sent[0]
    run(root, API(), ask=ask, now=NOW + timedelta(days=3))
    assert times() == 1
    run(root, API(), ask=ask, now=NOW + timedelta(days=8))
    assert times() == 2 and len(rp.report(root)["topics"]) == 1
    asked = []
    got = rp.draft(root, t["key"], "mar", ask=lambda **kw: asked.append(kw) or {"title": "Hecho"})
    assert "Why You'd Never Meet a X" in asked[0]["user"] and "ha explotado" not in asked[0]["system"]
    assert rf.origin_of(root, got["drafts"][0]["id"])["key"] == t["key"]
    rp.set_mark(root, t["key"], "descartado")
    assert rp.report(root)["topics"][0]["mark"] == "descartado" and rp.pairs(rp.load(root), {}, rd.marks(root), NOW) == []
    for bad in (("nada", "favorito"), (t["key"], "x")):
        with pytest.raises(ValueError):
            rp.set_mark(root, *bad)


def test_never_more_than_its_units_nor_the_queues(root):
    watch(root, **{OLD: "viejo", SAME: "viejo", GONE: "viejo"})
    poor = API(left=103)
    run(root, poor)
    assert poor.left >= 100
    (root / "config.yaml").write_text("radar:\n  keep_for_queue: 100\n  pistas_units: 4\n", "utf-8")
    small = API()
    run(root, small, now=NOW + timedelta(days=1))
    assert small.used <= 4


def test_when_and_only_the_owner(root):
    at = lambda h: datetime.now(timezone.utc).replace(hour=h)
    on = {"radar": {"pistas": True}}
    assert rp.is_due(root, on, at(11)) and not rp.is_due(root, on, at(10)) and not rp.is_due(root, {"radar": {}}, at(12))
    for method, path in (("GET", "/api/pistas"), ("POST", "/api/pistas/ahora"), ("POST", "/api/pistas/prueba"), ("POST", "/api/radar-diario/hacer")):
        assert web.partner_may(root, ["mar"], method, path) is False
    page = web.clues(root)
    assert page["topics"] == [] and page["trials"]["tests"] == [] and page["job"]["running"] is False


# --- the test of three videos --------------------------------------------------------------------------------------------

def test_the_rule():
    v = prueba_nicho.verdict
    assert [v([5000, 5000, 1], 5000), v([1, 1, 15_000], 5000), v([1, 1, 14_999], 5000), v([1, 4999, 4999], 5000), v([1249, 1, 1], 5000), v([1250, 1, 1], 5000)] \
        == ["seguir", "seguir", "cambiar", "cambiar", "dejarlo", "cambiar"]


def test_three_videos_and_a_decision(root, monkeypatch):
    videos = [{"slug": s, "channel": "mar", "status": "subido", "title": s.upper(), "created": n} for n, s in enumerate("abcd")] \
        + [{"slug": "ajeno", "channel": "otro", "status": "subido", "title": "", "created": 9}]
    monkeypatch.setattr("pipeline.agenda.videos", lambda root: videos)
    for bad in (("", "mar", 5000), ("x", "otro", 5000), ("x", "mar", 0), ("x", "mar", "muchas")):
        with pytest.raises(ValueError):
            prueba_nicho.create(root, *bad)
    tid = prueba_nicho.create(root, "Naufragios", "mar", "5.000", "idea1")["id"]
    for bad in (["ajeno"], ["a", "b", "c", "d"]):
        with pytest.raises(ValueError):
            prueba_nicho.set_videos(root, tid, bad)
    prueba_nicho.set_videos(root, tid, ["a", "b", "c", ""])
    curve = lambda *points: {"channel": "mar", "points": [list(p) for p in points]}
    curves = {"a": curve((336, 6000)), "b": curve((336.5, 5010)), "c": curve((168, 90_000))}
    porque._write(root / porque.CURVES, curves)
    [t] = prueba_nicho.report(root)["tests"]
    assert t["goal"] == 5000 and t["verdict"] == "" and t["rows"][2]["at14"] is None       # the third is 7 days old
    sent = []
    send = lambda ctx, s, body: sent.append(body)
    from pipeline.context import RunContext

    ctx = RunContext.create("_radar", root=root)
    assert prueba_nicho.alert(ctx, root, send) == 0
    porque._write(root / porque.CURVES, {**curves, "c": curve((168, 90), (337, 100))})
    [t] = prueba_nicho.report(root)["tests"]
    assert t["verdict"] == "seguir" and t["rows"][2]["at14"] == 100
    assert prueba_nicho.alert(ctx, root, send) == 1 and prueba_nicho.alert(ctx, root, send) == 0 and "SEGUIR" in sent[0]
    with pytest.raises(ValueError):
        prueba_nicho.set_videos(root, tid, ["a"])                              # decided: the videos are not changed any more
    prueba_nicho.remove(root, tid)
    assert prueba_nicho.report(root)["tests"] == []


def test_a_video_made_from_the_idea_enters_the_test_by_itself(root, monkeypatch):
    monkeypatch.setattr("pipeline.agenda.videos", lambda root: [{"slug": "v1", "channel": "mar", "status": "en cola", "title": "", "created": 1}])
    folder = root / "materiales" / "mar" / "v1"
    folder.mkdir(parents=True)
    (folder / rf.ORIGIN).write_text(json.dumps({"key": "idea1"}), "utf-8")
    prueba_nicho.create(root, "N", "mar", 500, "idea1")
    assert [r["slug"] for r in prueba_nicho.report(root)["tests"][0]["rows"]] == ["v1"]


def test_comments_keep_no_author():
    from pipeline.ytapi import COST, YouTubeAPI

    api = YouTubeAPI.__new__(YouTubeAPI)
    api.get = lambda endpoint, params: {"items": [{"snippet": {"topLevelComment": {"snippet": {"textDisplay": "a\n b", "likeCount": 2, "authorDisplayName": "Yo"}}}}]}
    assert api.comments("x") == [{"text": "a b", "likes": 2}] and COST["commentThreads"] == 1
