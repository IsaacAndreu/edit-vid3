"""YouTube Analytics (pipeline/analitica.py), the 48 h rescue (rescate.py) and the copied formats, with YouTube and the
model faked."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from pipeline import analitica, porque, radar_formatos as rf, rescate, retencion
from pipeline import youtube_upload as yt
from pipeline.context import RunContext

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
VID = "AAAAAAAAAAA"


class Response:
    def __init__(self, data, status=200):
        self.status_code, self._data, self.ok, self.text = status, data, status < 400, json.dumps(data)

    def json(self):
        return self._data


def table(names, rows):
    return Response({"columnHeaders": [{"name": n} for n in names], "rows": rows})


class YouTube:
    def __init__(self, monetized=True, curve=True, enabled=True):
        self.monetized, self.has_curve, self.enabled, self.asked = monetized, curve, enabled, []

    def post(self, url, **kw):
        return Response({"access_token": "tok"})

    def get(self, url, params=None, **kw):
        if url.endswith("/youtube/v3/videos"):
            lengths = {"short000000": "PT50S"}
            return Response({"items": [{"id": i, "contentDetails": {"duration": lengths.get(i, "PT5M")}} for i in params["id"].split(",")]})
        assert url == analitica.REPORTS and params["ids"] == "channel==MINE"
        self.asked.append(params)
        if not self.enabled:
            return Response({"error": {"message": "YouTube Analytics API has not been used in project 1 before or it is disabled."}}, 403)
        if "estimatedRevenue" in params["metrics"]:
            if not self.monetized:
                return Response({"error": {"message": "Forbidden"}}, 403)
            return table(["video", "views", "estimatedRevenue"], [[VID, 40_000, 60.0], ["BBBBBBBBBBB", 10_000, 40.0], ["short000000", 900_000, 9.0]])
        if "Impressions" in params["metrics"]:
            return table(["video", "videoThumbnailImpressions", "videoThumbnailImpressionsClickRate"], [[VID, 50_000, 0.041]])
        if params["metrics"] == "audienceWatchRatio":
            assert params["filters"] == f"video=={VID}"
            rows = [[k / 100, 1.05 - k * 0.003 - (0.2 if k >= 55 else 0)] for k in range(1, 101)] if self.has_curve else []
            return table(["elapsedVideoTimeRatio", "audienceWatchRatio"], rows)
        return table(["video", "views"], [[VID, 40_000]])


@pytest.fixture
def root(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text("canal: ''\n", "utf-8")
    (tmp_path / "canales").mkdir()
    (tmp_path / "canales" / "c.yaml").write_text("ideas:\n  about: mar\n", "utf-8")
    yt._write(tmp_path / yt.FOLDER / yt.CLIENT_FILE, {"installed": {"client_id": "i", "client_secret": "s"}})
    connect(tmp_path)
    monkeypatch.setattr(retencion, "advice", lambda ctx, r: ["Corta la lista"])
    return tmp_path


def connect(root, scope=analitica.INCOME_SCOPE, at="2026-12-01T00:00:00+00:00"):
    yt._write(yt.token_path(root, "c"), {"channel": "c", "refreshToken": "r", "scope": f"a {scope}", "authorizedAt": at})


def published(root, slug="v1", vid=VID, days=5, points=((48, 1000),), duration=300, title="Título"):
    folder = root / "materiales" / "c" / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.yaml").write_text("canal: c\n", "utf-8")
    (folder / "guion.txt").write_text("Hola. Qué tal. Vamos.", "utf-8")
    ctx = RunContext.create(slug, root=root)
    ctx.write_json("timeline.json", {"fps": 30, "durationInFrames": 9000, "groups": [], "shots": [
        {"id": f"s{i}", "from": i * 150, "durationInFrames": 150, "text": f"frase {i}", "media": {"kind": "vídeo", "source": "youtube"}} for i in range(60)]})
    curves = porque._read(root / porque.CURVES) or {}
    curves[slug] = {"channel": "c", "id": vid, "title": title, "duration": duration, "points": [list(p) for p in points], "done": [48],
                    "published": (NOW - timedelta(days=days)).isoformat().replace("+00:00", "Z")}
    porque._write(root / porque.CURVES, curves)


def test_the_rpm_is_of_the_long_videos_and_the_page_uses_it(root):
    web = YouTube()
    row = analitica.run(root, http=web, now=NOW)["channels"]["c"]
    assert row["rpm"] == 2.0 and row["longViews"] == 50_000 and row["to"] == "2026-12-19"      # the Short left out
    assert web.asked[0]["currency"] == "EUR" and row["videos"][VID]["ctr"] == 4.1
    table_ = rf.rpm_table(root)
    niche = {"figures": {"median": 100_000}, "closest": "c"}
    assert rf.income(niche, table_)["perVideo"] == 200.0 and "YouTube" in rf.income(niche, table_)["source"]
    assert rf.income({**niche, "closest": ""}, table_)["perVideo"] == 200.0
    rf.save_rpm(root, {"currency": "€", "channels": {"c": 5}})
    assert rf.income(niche, rf.rpm_table(root))["perVideo"] == 500.0                            # what you typed wins
    rf.save_rpm(root, {"currency": "$"})
    assert rf.income(niche, rf.rpm_table(root)) is None                                         # euros are not dollars
    asked = len(web.asked)
    analitica.run(root, http=web, now=NOW + timedelta(hours=5))
    assert len(web.asked) == asked                                                              # once a day
    connect(root, at=(NOW + timedelta(hours=5)).isoformat())
    analitica.run(root, http=web, now=NOW + timedelta(hours=6))
    assert len(web.asked) > asked                                                               # connected again: at once


def test_without_the_permission_or_the_programme_it_says_why(root):
    connect(root, scope="")
    row = analitica.run(root, http=YouTube(), now=NOW)["channels"]["c"]
    assert row["rpm"] is None and "vuelve a conectar" in row["why"] and row["videos"][VID]["views"] == 40_000
    assert "revenue" not in row["videos"][VID]
    connect(root)
    assert "Forbidden" in analitica.run(root, http=YouTube(monetized=False), now=NOW, force=True)["channels"]["c"]["why"]
    assert "Activa" in analitica.run(root, http=YouTube(enabled=False), now=NOW, force=True)["channels"]["c"]["error"]
    assert analitica.summary(root)[0]["income"] is True


def test_a_partner_is_never_asked_for_the_income(root):
    owner = yt.studio_action(root, {"action": "connect", "channel": "c"})["link"]
    partner = yt.studio_action(root, {"action": "connect", "channel": "c"}, ["c"])["link"]
    assert "monetary" in owner and "monetary" not in partner


def test_the_retention_finds_the_second_and_is_read_once(root):
    published(root)
    sent, web = [], YouTube()
    data = analitica.run(root, http=web, now=NOW, send=lambda ctx, subject, body: sent.append(subject + body))
    assert data["retention"]["v1"]["done"] == [4]
    result = json.loads((root / "work" / "v1" / "retencion.json").read_text())
    worst = max(result["drops"], key=lambda d: d["loss"])
    assert 162 <= worst["second"] <= 165 and worst["line"] == "frase 32" and "youtube" in worst["shot"]   # the cliff at 55 %
    assert len(sent) == 1 and "frase 32" in sent[0] and "2:4" in sent[0]
    from pipeline import experimentos

    assert experimentos.notes(root)["v1"]["ctr"] == 4.1 and experimentos.notes(root)["v1"]["retention30"] > 90
    analitica.run(root, http=web, now=NOW + timedelta(days=1), send=lambda *a: sent.append("x"))
    assert len(sent) == 1


def test_a_video_that_does_not_match_its_montage_is_not_analysed(root):
    published(root, duration=360)
    data = analitica.run(root, http=YouTube(), now=NOW)
    assert "no coinciden" in data["retention"]["v1"]["why"] and not (root / "work" / "v1" / "retencion.json").exists()
    published(root)
    data = analitica._save(root, {}) or analitica.run(root, http=YouTube(curve=False), now=NOW)
    assert "pocas visitas" in data["retention"]["v1"]["why"] and data["retention"]["v1"]["done"] == []    # tomorrow again


SAID = {"cause": "miniatura", "diagnosis": "No se lee.", "titles": ["Uno", "Dos", "Tres"], "thumbnails": ["Miniatura entera"]}


def test_a_video_below_normal_gets_new_titles_once(root):
    for i in range(3):
        published(root, f"viejo{i}", f"BBBBBBBBBB{i}", days=20, points=((48, 1000 + i), (96, 1100)), title=f"Viejo {i}")
    published(root, days=2, points=((49, 300),))
    seen, sent = [], []
    kw = {"see": lambda **k: seen.append(k) or SAID, "fetch": lambda url: b"img", "send": lambda c, s, b: sent.append(s + b)}
    found = rescate.check(root, "v1", **kw)
    assert found["ratio"] == 0.3 and found["usual"] == 1003 and found["titles"] == ["Uno", "Dos", "Tres"] and rescate.saved(root, "v1")["cause"] == "miniatura"
    assert "Dos" in sent[0] and b"img" in seen[0]["parts"] and "300 a las 49 h" in seen[0]["parts"][0]
    assert rescate.check(root, "v1", **kw) is None and len(sent) == 1
    cfg = {"rescate_minimo": 4}
    published(root, "otro", "CCCCCCCCCCC", days=2, points=((49, 300),))
    assert rescate.needs(root, "otro", {}) and not rescate.needs(root, "otro", {**cfg, "rescate_minimo": 9})
    assert not rescate.needs(root, "otro", {"rescate": False})
    published(root, "bien", "DDDDDDDDDDD", days=2, points=((49, 900),))
    published(root, "corto", "EEEEEEEEEEE", days=2, points=((49, 10),), duration=60)
    assert not rescate.needs(root, "bien", {}) and not rescate.needs(root, "corto", {})


def test_a_copied_format_is_followed_from_the_draft_to_its_views(root, monkeypatch):
    from pipeline import agenda, web

    origin = {"key": "k", "name": "Mar", "channels": ["UCa"], "median": 700_000}
    rf._write(root / rf.COPIES / "k-1.json", {"drafts": [{"id": "abc", "title": "T", "from": origin}]})
    made = web.create_video(root, {"name": "pozo", "channel": "c", "script": "Una frase larga del guion. " * 20, "idea": {"id": "abc", "title": "T"}})
    assert json.loads((root / made["folder"] / rf.ORIGIN).read_text())["name"] == "Mar"
    other = web.create_video(root, {"name": "libre", "channel": "c", "script": "Una frase larga del guion. " * 20, "idea": {"id": "zzz", "title": "T"}})
    assert not (root / other["folder"] / rf.ORIGIN).exists()
    [row] = rf.followed(root)
    assert row["verdict"] == "" and row["formatMedian"] == 700_000                     # not published yet
    real = agenda.videos
    monkeypatch.setattr(agenda, "videos", lambda r: [{**v, "status": "subido"} for v in real(r)])
    for i in range(2):
        published(root, f"viejo{i}", f"BBBBBBBBBB{i}", days=20, points=((24, 500), (170, 1000)))
    published(root, "pozo", VID, points=((24, 900),))
    assert rf.followed(root)[0]["verdict"] == "aún pronto"
    published(root, "pozo", VID, points=((24, 900), (168, 1900)))
    [row] = rf.followed(root)
    assert row["verdict"] == "te funciona" and 1.8 < row["ratio"] < 2 and "Mar: 1.9x" in rf.taste(root)
    week = rf.dress(root, {"niches": [{"name": "Otro nombre", "channels": ["UCa"], "figures": {}}, {"name": "X", "channels": ["UCz"], "figures": {}}]})
    assert [n["mine"] for n in week["niches"]] == [{"videos": 1, "ratio": row["ratio"]}, None]
