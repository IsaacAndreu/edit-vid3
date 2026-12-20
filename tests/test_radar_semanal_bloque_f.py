"""Bloque F, puntos 5 a 7 (revisión del 27-11): rotación y errores del radar semanal, la lista importada, evaluate."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from pipeline import radar_semanal as rs

NOW = datetime(2026, 11, 30, 3, 0, tzinfo=timezone.utc)
CFG = {"semanal_min_largos": 5, "semanal_min_minutos": 7, "semanal_min_mediana": 50_000, "semanal_max_subs": 300_000,
       "semanal_meses": 18}


def _iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _videos(n=8, views=100_000, first_days=10, **extra):
    return [{"id": f"v{i}", "title": f"Why You'd Never Want To Meet a {i}", "published": _iso(first_days + 3 * i),
             "duration": 900, "views": views, "live": "none", "audioLanguage": "en", **extra} for i in range(n)]


def _channel(created_days=100, subs=50_000, count=8):
    return {"id": "UCx", "title": "x", "created": _iso(created_days), "subscribers": subs, "videoCount": count,
            "uploads": "UUx"}


# --- F7: evaluate ----------------------------------------------------------------------------------------------------

def test_the_median_leaves_out_videos_of_today():
    videos = _videos(6, views=100_000) + [{**_videos(1)[0], "id": "today", "published": _iso(0.2), "views": 5}]
    figures = rs.evaluate(_channel(), videos, CFG, NOW)
    assert figures["median"] == 100_000 and figures["medianOf"] == 6 and figures["long"] == 7
    assert figures["status"] == "cuenta"


def test_a_finished_live_is_not_a_long_video():
    lives = [{**v, "wasLive": True} for v in _videos(8)]
    figures = rs.evaluate(_channel(), lives + _videos(2, views=900_000), CFG, NOW)
    assert figures["long"] == 2 and figures["status"] != "cuenta"


def test_an_old_channel_with_recent_visible_videos_is_not_new():
    figures = rs.evaluate(_channel(created_days=11 * 365, count=8), _videos(8), CFG, NOW)
    assert figures["new"] is False and figures["restarted"] is True and figures["status"] == "viejo"


def test_hidden_subscribers_do_not_pass():
    figures = rs.evaluate(_channel(subs=None), _videos(8), CFG, NOW)
    assert figures["status"] == "subs_ocultos"


# --- F5: rotation, errors, saving ------------------------------------------------------------------------------------

class API:
    """channels() answers every id; uploads() fails for the ids in `broken`."""

    def __init__(self, broken=()):
        self.broken, self.used, self.measured = set(broken), 0, []

    def quota(self):
        return {"used": self.used, "left": 100_000}

    def channels(self, ids):
        self.used += 1
        return [{**_channel(), "id": i, "uploads": f"UU{i}"} for i in ids]

    def uploads(self, playlist, count=50):
        self.used += 2
        cid = playlist[2:]
        if cid in self.broken:
            raise RuntimeError("YouTube API playlistItems: 404 playlistNotFound")
        self.measured.append(cid)
        return _videos(8)


def _watch(ids, checked=None):
    return {"channels": {i: {"id": i, "status": "nuevo", **({"checked": checked[i]} if checked and i in checked else {})}
                         for i in ids}, "pending": []}


def test_a_channel_that_fails_no_longer_stops_the_pass_and_each_batch_is_saved():
    ids = [f"UC{n:022d}" for n in range(3)]
    watch, saves = _watch(ids), []
    api = API(broken={ids[1]})
    purse = rs.Purse(api, {"units": 0}, {"semanal_units": 10_000, "keep_for_queue": 0})
    left = rs.refresh(api, CFG, watch, "2026-W49", purse, NOW, save=lambda: saves.append(1))
    assert left == 0 and api.measured == [ids[0], ids[2]] and saves
    assert "playlistNotFound" in watch["channels"][ids[1]]["error"]
    assert watch["channels"][ids[0]]["status"] == "cuenta"


def test_the_list_rotates_by_longest_without_a_look():
    ids = [f"UC{n:022d}" for n in range(3)]
    watch = _watch(ids, checked={ids[0]: "2026-11-20T00:00:00+00:00", ids[1]: "2026-11-01T00:00:00+00:00"})
    watch["channels"][ids[2]]["status"] = "nuevo"                      # never looked at: first of all
    api = API()
    purse = rs.Purse(api, {"units": 0}, {"semanal_units": 10_000, "keep_for_queue": 0})
    left = rs.refresh(api, {**CFG, "semanal_max_vigilados": 2}, watch, "2026-W49", purse, NOW)
    assert api.measured == [ids[2], ids[1]] and left == 0
    api2 = API()
    rs.refresh(api2, {**CFG, "semanal_max_vigilados": 2}, watch, "2026-W50", rs.Purse(api2, {"units": 0},
               {"semanal_units": 10_000, "keep_for_queue": 0}), NOW + timedelta(days=7))
    assert api2.measured[0] == ids[0]                                   # next week, the one left out goes first


# --- F6: the imported list -------------------------------------------------------------------------------------------

CSV = """channel_id,url,title,username,created,first_video,last_video,subscribers,total_videos,median_views,avg_views,avg_minutes,uploads_per_week,rpm_estimate,monthly_views,monthly_revenue_estimate,outlier_score,category,tags,ai_channel,quality
UCaaaaaaaaaaaaaaaaaaaaaa,u,Deep A,a,2026-03-01,2026-03-10,2026-11-01,90000,12,400000,1,15,2,3.1,1,1,1,wildlife,ocean|animals,False,high
UCbbbbbbbbbbbbbbbbbbbbbb,u,Deep B,b,2026-05-01,2026-05-10,2026-11-01,40000,9,200000,1,14,2,3.1,1,1,1,wildlife,ocean|prehistoric,False,mid
UCcccccccccccccccccccccc,u,Old C,c,2012-01-01,2012-02-01,2026-11-01,40000,300,900000,1,14,2,3.1,1,1,1,history,history,False,mid
UCdddddddddddddddddddddd,u,Shorts D,d,2026-05-01,2026-05-10,2026-11-01,40000,30,900000,1,0.5,2,3.1,1,1,1,humor & comedy,comedy,False,low
"""


def test_a_csv_keeps_its_columns_is_filtered_and_grouped_without_quota(tmp_path: Path):
    got = rs.import_text(tmp_path, CSV, now=NOW)
    assert got == {"found": 4, "added": 4, "passing": 2, "watched": 4}
    watch = rs.load_watch(tmp_path)
    a = watch["channels"]["UCaaaaaaaaaaaaaaaaaaaaaa"]
    assert a["lista"]["category"] == "wildlife" and a["lista"]["tags"] == ["ocean", "animals"] and a["lista"]["pasa"]
    c = watch["channels"]["UCcccccccccccccccccccccc"]
    assert c["status"] == "no_pasa_lista" and c["lista"]["porQue"] == "viejo"
    assert not rs.due(c, "2026-W49", NOW)                               # never measured: no quota on it
    report = rs.list_report(watch)
    assert report["passing"] == 2 and report["why"] == {"viejo": 1, "vídeos cortos": 1}
    assert report["byCategory"][0] == {**report["byCategory"][0], "name": "wildlife", "channels": 2, "median": 300_000}
    assert [g["name"] for g in report["byTag"]] == []                  # a tag needs 3 channels


def test_the_real_list_by_its_own_numbers():
    """The review counted 674 taking «created or first video» as new; with F7 (the creation date decides when it is
    known) 91 of them are old channels with recent videos: 583."""

    text = (Path(__file__).parents[1] / "referencias/radar/nexlev-ingles-sin-cara-2026-11.csv").read_text("utf-8")
    rows = rs.table_rows(text)
    when = datetime(2026, 11, 27, tzinfo=timezone.utc)
    verdicts = [rs.list_passes(r, CFG, when) for r in rows]
    assert len(rows) == 2596 and sum(ok for ok, _ in verdicts) == 583
    restarted = [r for r, (ok, why) in zip(rows, verdicts) if why == "viejo" and
                 rs.list_passes({**r, "created": ""}, CFG, when)[0]]
    assert len(restarted) == 91


def test_the_lists_folder_is_read_once(tmp_path: Path):
    folder = tmp_path / "referencias" / "radar"
    folder.mkdir(parents=True)
    (folder / "lista.csv").write_text(CSV)
    watch = rs.load_watch(tmp_path)
    assert rs.read_lists(tmp_path, watch, CFG, NOW) == 4
    assert rs.read_lists(tmp_path, watch, CFG, NOW) == 0
