"""pipeline/youtube_upload.py with YouTube doubled: nothing here reaches the network."""

import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from pipeline import youtube_upload as yt

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)          # 10:00 in Madrid


class Response:
    def __init__(self, status=200, data=None, headers=None):
        self.status_code, self._data, self.headers = status, data or {}, headers or {}
        self.ok = status < 400
        self.text = json.dumps(self._data)

    def json(self):
        return self._data


class FakeYouTube:
    """Keeps the videos «on YouTube» by id with their status, as the API would."""

    def __init__(self):
        self.calls, self.videos, self.thumbnails, self.thumbnail_status = [], {}, [], 200
        self._pending = None

    def post(self, url, **kw):
        self.calls.append(("POST", url))
        if "oauth2" in url or url.endswith("/token"):
            return Response(data={"access_token": "tok", "refresh_token": "ref", "scope": "x"})
        if url.endswith("/videos"):
            self._pending = kw["json"]
            return Response(headers={"Location": "https://upload.example/session"})
        if url.endswith("/thumbnails/set"):
            self.thumbnails.append(kw["params"]["videoId"])
            return Response(self.thumbnail_status)
        raise AssertionError(url)

    def put(self, url, **kw):
        self.calls.append(("PUT", url))
        if url == "https://upload.example/session":
            video_id = f"VID{len(self.videos) + 1}"
            self.videos[video_id] = dict(self._pending["status"], uploadStatus="processed")
            self.videos[video_id]["_snippet"] = self._pending["snippet"]
            return Response(data={"id": video_id})
        if url.endswith("/videos"):
            body = kw["json"]
            self.videos[body["id"]].update(body["status"])
            return Response()
        raise AssertionError(url)

    def get(self, url, **kw):
        self.calls.append(("GET", url))
        if url.endswith("/channels"):
            return Response(data={"items": [{"id": "UC1", "snippet": {"title": "Canal A"}}]})
        if url.endswith("/videos"):
            ids = kw["params"]["id"].split(",")
            return Response(data={"items": [{"id": i, "status": {k: v for k, v in self.videos[i].items() if not k.startswith("_")}}
                                            for i in ids if i in self.videos]})
        raise AssertionError(url)


def _root(tmp_path, extra="", review="review: {enabled: false}"):
    (tmp_path / "config.yaml").write_text(
        f"canal: a\nalign: {{language: es}}\nyoutube_upload:\n  notify: false\n  {review}\n{extra}", "utf-8")
    (tmp_path / "canales").mkdir()
    (tmp_path / "canales" / "a.yaml").write_text(
        "youtube_upload: {category_id: '26'}\ncalendario: {days: [0, 1, 2, 3, 4, 5, 6], time: '18:00'}\n", "utf-8")
    (tmp_path / "canales" / "b.yaml").write_text("x: 1\n", "utf-8")
    auth = tmp_path / yt.FOLDER
    auth.mkdir(parents=True)
    (auth / yt.CLIENT_FILE).write_text(json.dumps({"installed": {"client_id": "id", "client_secret": "s"}}), "utf-8")
    (auth / "a.json").write_text(json.dumps({"refreshToken": "ref", "youtubeChannelId": "UC1",
                                             "authorizedAt": "2026-01-01T00:00:00+00:00"}), "utf-8")
    return tmp_path


def _video(root, slug, *, channel="a", trend=False, titles=("Primer título", "Segundo", "Tercero"), shorts=0):
    folder = root / "materiales" / slug
    folder.mkdir(parents=True)
    (folder / "config.yaml").write_text(f"canal: {channel}\n" + ("tendencia: true\n" if trend else ""), "utf-8")
    (folder / "guion.txt").write_text("Texto del guion.", "utf-8")
    out = root / "out" / slug
    out.mkdir(parents=True)
    (out / "video-final.mp4").write_bytes(b"0" * 64)
    block = "\n".join(f"{n}. {t}" for n, t in enumerate(titles, 1))
    (out / "youtube.txt").write_text(
        f"TÍTULO (elige uno)\n{block}\n\nDESCRIPCIÓN\nUna descripción <con> ángulos.\n\n0:00 Intro\n1:00 Uno\n\n"
        "ETIQUETAS\nhábitos, glow up, sueño\n\nCOMENTARIO FIJADO (publícalo tú y fíjalo)\n¿Cuál haces tú?\n", "utf-8")
    if shorts:
        (out / "shorts").mkdir()
        lines = []
        for n in range(1, shorts + 1):
            (out / "shorts" / f"short-{n}.mp4").write_bytes(b"1" * 16)
            lines += [f"short-{n}.mp4 (30 s)", f"TÍTULO: Corto {n}", "DESCRIPCIÓN: Lo que hace", ""]
        (out / "shorts" / "shorts.txt").write_text("\n".join(lines), "utf-8")
    return out


def test_the_package_file_gives_title_description_and_tags(tmp_path):
    root = _root(tmp_path)
    _video(root, "v1")
    package = yt.read_package(root / "out" / "v1" / "youtube.txt")
    assert package["titles"] == ["Primer título", "Segundo", "Tercero"]
    assert package["description"].startswith("Una descripción") and "1:00 Uno" in package["description"]
    assert "¿Cuál haces tú?" not in package["description"] and package["tags"] == ["hábitos", "glow up", "sueño"]
    body, channel = yt.metadata(root, "v1", yt.settings(root))
    assert channel == "a" and body["status"]["privacyStatus"] == "private"
    assert "<" not in body["snippet"]["description"] and body["snippet"]["defaultLanguage"] == "es"


def test_an_upload_is_private_and_scheduled_at_the_channels_time(tmp_path):
    root = _root(tmp_path)
    out = _video(root, "v1")
    (out / "miniaturas").mkdir()
    (out / "miniaturas" / "miniatura-1.jpg").write_bytes(b"jpg")
    web = FakeYouTube()
    value = yt.upload(root, "v1", http=web, now=NOW)
    assert web.videos["VID1"]["privacyStatus"] == "private"
    assert value["publishAt"] == "2026-12-21T17:00:00Z" == web.videos["VID1"]["publishAt"]      # 18:00 in Madrid, today
    assert web.videos["VID1"]["_snippet"]["categoryId"] == "26" and web.thumbnails == ["VID1"] and value["thumbnailSet"]
    assert json.loads((out / "publicado.json").read_text())["url"].endswith("VID1")
    assert yt.uploads_today(root, NOW) == 1 and not (out / ".subiendo").exists()
    assert yt.upload(root, "v1", http=web, now=NOW) == value and len(web.videos) == 1           # never twice


def test_nothing_public_is_ever_sent(tmp_path):
    root = _root(tmp_path)
    _video(root, "v1")
    with pytest.raises(yt.UploadError, match="privado"):
        yt.send_file(FakeYouTube(), "tok", root / "out" / "v1" / "video-final.mp4",
                     {"snippet": {}, "status": {"privacyStatus": "public"}})


def test_one_normal_video_a_day_and_trends_as_soon_as_possible(tmp_path):
    root = _root(tmp_path)
    for slug in ("v1", "v2"):
        _video(root, slug)
    _video(root, "t1", trend=True)
    _video(root, "t2", trend=True)
    web = FakeYouTube()
    first = yt.upload(root, "v1", http=web, now=NOW)["publishAt"]
    second = yt.upload(root, "v2", http=web, now=NOW)["publishAt"]
    assert (first, second) == ("2026-12-21T17:00:00Z", "2026-12-22T17:00:00Z")
    trend = yt.upload(root, "t1", http=web, now=NOW)
    assert trend["trend"] and trend["publishAt"] == "2026-12-21T11:00:00Z"          # now + min_lead_hours
    # trend_extra 1: today is full; tomorrow it goes gap_hours after that day's normal video
    assert yt.upload(root, "t2", http=web, now=NOW)["publishAt"] == "2026-12-22T20:00:00Z"


def test_trend_videos_keep_their_distance_from_the_days_video(tmp_path):
    root = _root(tmp_path)
    _video(root, "v1")
    _video(root, "t1", trend=True)
    web = FakeYouTube()
    late = datetime(2026, 12, 21, 13, 30, tzinfo=timezone.utc)                       # 14:30 in Madrid
    yt.upload(root, "v1", http=web, now=late)                                        # 17:00Z
    when = yt._when(yt.upload(root, "t1", http=web, now=late)["publishAt"])
    assert abs(when - datetime(2026, 12, 21, 17, 0, tzinfo=timezone.utc)) >= timedelta(hours=3)


def test_the_channels_first_upload_waits_for_a_person(tmp_path):
    root = _root(tmp_path, review="review: {enabled: true, first: true, every: 2}")
    for slug in ("v1", "v2", "v3"):
        _video(root, slug)
    web = FakeYouTube()
    held = yt.upload(root, "v1", http=web, now=NOW)
    assert held["held"] and "publishAt" not in held and "publishAt" not in web.videos["VID1"]
    assert not (root / "out" / "v1" / "publicado.json").exists()
    assert "publishAt" in yt.upload(root, "v2", http=web, now=NOW)
    assert yt.upload(root, "v3", http=web, now=NOW)["heldReason"] == "revisión de 1 de cada 2"
    assert yt.fix_private(root, http=web, now=NOW) == []                             # held: not the safety net's
    approved = yt.approve(root, "v1", http=web, now=NOW)
    assert approved["publishAt"] == web.videos["VID1"]["publishAt"] == "2026-12-22T17:00:00Z"
    assert "held" not in yt.marker(root, "v1") and (root / "out" / "v1" / "publicado.json").is_file()
    yt.reject(root, "v3", "el gancho no vale")
    assert yt.marker(root, "v3")["rejected"] and yt.audit(root, http=web, now=NOW)[2]["state"] == "rechazado"


def test_a_dry_run_touches_nothing(tmp_path):
    root = _root(tmp_path, extra="  dry_run: true\n  auto: true\n")
    out = _video(root, "v1")
    os.utime(out / "video-final.mp4")
    web = FakeYouTube()
    value = yt.upload(root, "v1", http=web, now=NOW)
    assert value["dryRun"] and value["publishAt"] == "2026-12-21T17:00:00Z"
    assert web.calls == [] and not (out / "published.json").exists() and yt.uploads_today(root) == 0
    assert yt.round_now(root, now=NOW, http=web)["uploads"][0]["status"] == "dry_run" and web.calls == []


def test_the_round_uploads_what_finished_after_the_authorization_up_to_the_days_cap(tmp_path):
    root = _root(tmp_path, extra="  auto: true\n  uploads_per_day: 2\n")
    old = _video(root, "viejo")
    os.utime(old / "video-final.mp4", (0, datetime(2025, 6, 1).timestamp()))          # before authorizedAt
    for slug in ("v1", "v2", "v3"):
        _video(root, slug)
    _video(root, "otro", channel="b")                                                # not authorized
    by_hand = _video(root, "amano")
    (by_hand / "publicado.json").write_text('{"at": "2026-12-20T10:00:00", "url": ""}', "utf-8")
    assert sorted(yt.backlog(root, "a")) == ["v1", "v2", "v3"]
    web = FakeYouTube()
    result = yt.round_now(root, now=NOW, http=web)
    assert [r["status"] for r in result["uploads"]] == ["uploaded", "uploaded", "quota"] and len(web.videos) == 2
    assert yt.run_if_due(root, now=NOW + timedelta(minutes=10)) is None               # once an hour
    assert yt.status(root, now=NOW)[0]["waiting"] == 1 and yt.status(root, now=NOW)[0]["scheduled"] == 2


def test_the_safety_net_schedules_what_lost_its_date(tmp_path):
    root = _root(tmp_path)
    _video(root, "v1")
    web = FakeYouTube()
    yt.upload(root, "v1", http=web, now=NOW)
    del web.videos["VID1"]["publishAt"]                                               # someone removed the date
    assert yt.audit(root, http=web, now=NOW)[0]["problem"] == "private_no_date"
    assert yt.fix_private(root, http=web, now=NOW, apply=False)[0]["fix"].startswith("se programaría")
    assert "publishAt" not in web.videos["VID1"]
    told = []
    yt.fix_private(root, http=web, now=NOW, notify=told.append)
    assert web.videos["VID1"]["privacyStatus"] == "private" and web.videos["VID1"]["publishAt"] and told
    web.videos["VID1"]["privacyStatus"] = "public"
    assert yt.audit(root, http=web, now=NOW)[0]["state"] == "público" and yt.fix_private(root, http=web, now=NOW) == []


def test_shorts_go_after_their_long_video_with_its_link_and_the_spare_quota(tmp_path):
    root = _root(tmp_path, extra="  shorts: true\n  uploads_per_day: 3\n")
    _video(root, "v1", shorts=2)
    web = FakeYouTube()
    long = yt.upload(root, "v1", http=web, now=NOW)
    assert yt.shorts_round(root, http=web, now=NOW) == []                             # 01:00 in California: not yet
    night = datetime(2026, 12, 22, 5, 0, tzinfo=timezone.utc)                         # 21:00 in California
    first = yt.shorts_round(root, http=web, now=night)
    assert first[0]["status"] == "uploaded" and first[0]["publishAt"] > long["publishAt"]
    short = web.videos["VID2"]
    assert short["privacyStatus"] == "private" and short["_snippet"]["title"] == "Corto 1 #shorts"
    assert short["_snippet"]["description"].startswith("Vídeo completo: https://www.youtube.com/watch?v=VID1")
    second = yt.shorts_round(root, http=web, now=night)
    assert second[0]["status"] == "quota"                                             # 2 of 3 used, 1 kept free
    assert list(json.loads((root / "out" / "v1" / yt.SHORTS_MARKER).read_text())) == ["short-1.mp4"]


def test_authorizing_keeps_the_refresh_token_out_of_sight(tmp_path):
    root = _root(tmp_path)
    link, verifier = yt.authorization_link(root)
    assert "youtube.upload" in link and "code_challenge=" in link and "access_type=offline" in link
    saved = yt.authorize(root, "b", "http://localhost:8765/?code=abc&scope=x", verifier, http=FakeYouTube())
    assert saved["youtubeChannelTitle"] == "Canal A" and yt.authorized_channels(root) == ["a", "b"]
    assert oct((root / yt.FOLDER / "b.json").stat().st_mode & 0o777) == "0o600"
    with pytest.raises(yt.UploadError, match="code"):
        yt.code_from("http://localhost:8765/?state=1")
    with pytest.raises(ValueError):
        yt.token_path(root, "../fuera")


def test_the_studio_connects_uploads_and_approves_only_on_your_own_channels(tmp_path):
    root = _root(tmp_path, review="review: {enabled: true, first: true, every: 0}")
    _video(root, "v1")
    _video(root, "otro", channel="b")
    web = FakeYouTube()
    page = yt.studio(root, now=NOW)
    assert page["client"] and [(c["channel"], c["authorized"]) for c in page["channels"]] == [("a", True), ("b", False)]
    assert page["channels"][0]["waiting"] == 1 and yt.studio(root, ["b"], now=NOW)["channels"][0]["channel"] == "b"
    with pytest.raises(ValueError, match="no es tuyo"):
        yt.studio_action(root, {"action": "connect", "channel": "a"}, ["b"])
    with pytest.raises(ValueError, match="no es tuyo"):
        yt.studio_action(root, {"action": "upload", "slug": "v1"}, ["b"])
    with pytest.raises(ValueError, match="Pulsa primero"):
        yt.studio_action(root, {"action": "code", "channel": "b", "pasted": "x"}, ["b"])
    assert "accounts.google.com" in yt.studio_action(root, {"action": "connect", "channel": "b"}, ["b"])["link"]
    done = yt.studio_action(root, {"action": "code", "channel": "b", "pasted": "http://localhost:8765/?code=abc"}, ["b"], http=web)
    assert done["youtube"] == "Canal A" and "b" in yt.authorized_channels(root)
    with pytest.raises(ValueError, match="desconocida"):
        yt.studio_action(root, {"action": "publicar", "slug": "v1"})
    with pytest.raises(ValueError):
        yt.studio_action(root, {"action": "upload", "slug": "../x"})
    yt.upload(root, "v1", http=web, now=NOW)                                          # the first one: held
    held = yt.studio(root, now=NOW)["videos"]["v1"]
    assert held["held"] and held["studio"].endswith("/VID1/edit") and yt.studio(root, ["b"], now=NOW)["videos"] == {}
    with pytest.raises(ValueError, match="ya está en YouTube"):
        yt.studio_action(root, {"action": "upload", "slug": "v1"})
    assert yt.studio_action(root, {"action": "approve", "slug": "v1"}, ["a"], http=web)["publishAt"]
    assert yt.studio(root, now=NOW)["videos"] == {} and web.videos["VID1"]["privacyStatus"] == "private"


def test_an_upload_from_the_studio_reports_its_error(tmp_path, monkeypatch):
    root = _root(tmp_path)
    _video(root, "v1")
    monkeypatch.setattr(yt, "upload", lambda r, s: (_ for _ in ()).throw(yt.UploadError("YouTube no aceptó la subida")))
    yt.JOBS.clear()
    assert yt.studio_action(root, {"action": "upload", "slug": "v1"}, background=False)["state"] == "error"
    assert "no aceptó" in yt.studio(root, now=NOW)["jobs"]["v1"]["error"]
    yt.JOBS.clear()


def test_the_studio_routes_answer_and_refuse_a_partners_reach(tmp_path):
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    from pipeline import web as studio_web

    root = _root(tmp_path)
    _video(root, "v1")
    server = ThreadingHTTPServer(("127.0.0.1", 0), studio_web.make_handler(root, ""))   # no password: local access
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        page = json.loads(urllib.request.urlopen(f"{base}/api/youtube", timeout=10).read())
        assert page["channels"][0]["authorized"] and page["uploadsPerDay"] == 20
        request = urllib.request.Request(f"{base}/api/youtube", data=json.dumps({"action": "reject", "slug": "v1"}).encode(),
                                         headers={"Content-Type": "application/json", "X-Estudio": "1"})
        with pytest.raises(urllib.error.HTTPError) as refused:                         # not uploaded: said as it is
            urllib.request.urlopen(request, timeout=10)
        assert refused.value.code == 400 and "no consta como subido" in refused.value.read().decode()
    finally:
        server.shutdown()
        server.server_close()
    assert studio_web.partner_may(root, ["a"], "GET", "/api/youtube") and studio_web.partner_may(root, ["a"], "POST", "/api/youtube")


def test_uploads_follow_the_studios_calendar(tmp_path):
    from pipeline import agenda

    root = _root(tmp_path)
    for slug in ("v1", "v2", "v3", "fijo"):
        _video(root, slug)
    _video(root, "t1", trend=True)
    assert agenda.rule(root, "a")["days"] == [0, 1, 2, 3, 4, 5, 6] and agenda.rule(root, "b")["days"] == [0, 2, 4]
    agenda.save(root, {"schedule": {"a": {"days": [1, 3], "time": "20:30"}}, "assigned": {"fijo": "2026-12-24"}})
    web = FakeYouTube()                                                              # NOW is Monday 21 December
    assert yt.upload(root, "v1", http=web, now=NOW)["publishAt"] == "2026-12-22T19:30:00Z"     # Tuesday, 20:30 in Madrid
    # Thursday 24 is kept for the video pinned to it: the next one goes a week later
    assert yt.upload(root, "v2", http=web, now=NOW)["publishAt"] == "2026-12-29T19:30:00Z"
    assert yt.upload(root, "fijo", http=web, now=NOW)["publishAt"] == "2026-12-24T19:30:00Z"
    assert yt.upload(root, "t1", http=web, now=NOW)["publishAt"] == "2026-12-21T11:00:00Z"     # a trend: today, any weekday
    agenda.update(root, {"assign": "v3", "date": "2026-12-26"})                      # a Saturday, pinned by hand
    assert yt.upload(root, "v3", http=web, now=NOW)["publishAt"] == "2026-12-26T19:30:00Z"
    plan = {s["date"]: s["video"]["slug"] for s in agenda.plan(root, days=10, now=datetime(2026, 12, 21, 10, 0)) if s["video"]}
    assert plan == {"2026-12-21": "t1", "2026-12-22": "v1", "2026-12-24": "fijo", "2026-12-26": "v3", "2026-12-29": "v2"}
    agenda.save(root, {"schedule": {"a": {"enabled": False}}})                       # no calendar: any day at its time
    assert yt.status(root, now=NOW)[0]["nextSlot"] == "2026-12-21T17:00:00Z"                    # today only has the trend
