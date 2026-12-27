"""YouTube Analytics of the channels you connected («Para subir» → «Canales de YouTube», pipeline/youtube_upload.py):
what the public API does not give. Read once a day per channel, only reading:

- **RPM**: revenue per 1,000 views of the last 28 days, long videos only (Shorts pay another rate and would hide it).
  Needs the permission `yt-analytics-monetary.readonly`: a channel connected before 27-12 has to be connected again.
- **Each video**: its views, revenue and thumbnail CTR in those 28 days.
- **Retention**: the curve of each video made here, at `analitica.retencion_dias` (4 and 28) days, into the analysis that
  took YouTube Studio's CSV (pipeline/retencion.py): the second where people leave, what was said and what was seen.

Everything stays in out/_analitica.json. YouTube closes its figures about two days late: the window ends then.
"""

from __future__ import annotations

import json
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .context import RunContext

FILE = Path("out") / "_analitica.json"
REPORTS = "https://youtubeanalytics.googleapis.com/v2/reports"
INCOME_SCOPE = "https://www.googleapis.com/auth/yt-analytics-monetary.readonly"
DAYS, DELAY = 28, 2
SHORT = 180                       # seconds: up to here YouTube may treat it as a Short
MIN_VIEWS = 1000                  # below this an RPM says nothing
CURRENCY = {"€": "EUR", "$": "USD"}


class AnalyticsError(RuntimeError):
    pass


def load(root: Path) -> dict[str, Any]:
    from .youtube_upload import _read

    data = _read(root / FILE)
    return {**data, "channels": dict(data.get("channels") or {}), "retention": dict(data.get("retention") or {}),
            "notes": dict(data.get("notes") or {})}


def _save(root: Path, data: dict[str, Any]) -> None:
    from .youtube_upload import _write

    _write(root / FILE, data)


def query(http: Any, token: str, **params: Any) -> list[dict[str, Any]]:
    """One report, as rows by column name."""

    answer = http.get(REPORTS, params={"ids": "channel==MINE", **params}, headers={"Authorization": f"Bearer {token}"}, timeout=30)
    if not answer.ok:
        try:
            told = str((answer.json().get("error") or {}).get("message") or "")
        except ValueError:
            told = ""
        if "has not been used" in told or "disabled" in told:
            raise AnalyticsError("Activa «YouTube Analytics API» en tu proyecto de Google Cloud")
        raise AnalyticsError(f"YouTube Analytics no respondió: HTTP {answer.status_code} {told[:160]}".strip())
    data = answer.json()
    names = [c["name"] for c in data.get("columnHeaders") or []]
    return [dict(zip(names, row)) for row in data.get("rows") or []]


def _durations(http: Any, token: str, ids: list[str]) -> dict[str, float]:
    from .ytapi import parse_duration
    from .youtube_upload import API

    out: dict[str, float] = {}
    for start in range(0, len(ids), 50):
        answer = http.get(f"{API}/videos", params={"part": "contentDetails", "id": ",".join(ids[start:start + 50])},
                          headers={"Authorization": f"Bearer {token}"}, timeout=30)
        if not answer.ok:
            raise AnalyticsError(f"YouTube no dio la duración de los vídeos: HTTP {answer.status_code}")
        for item in answer.json().get("items") or []:
            out[item["id"]] = float(parse_duration((item.get("contentDetails") or {}).get("duration")) or 0)
    return out


def can_income(root: Path, channel: str) -> bool:
    from .youtube_upload import _read, token_path

    return INCOME_SCOPE in str(_read(token_path(root, channel)).get("scope") or "").split()


# --- the channel's figures -------------------------------------------------------------------------------------------

def read_channel(root: Path, channel: str, http: Any, token: str, now: datetime) -> dict[str, Any]:
    from .radar_formatos import rpm_table

    sign = rpm_table(root)["currency"]
    end = now.date() - timedelta(days=DELAY)
    span = {"startDate": (end - timedelta(days=DAYS - 1)).isoformat(), "endDate": end.isoformat()}
    top = {**span, "dimensions": "video", "sort": "-views", "maxResults": 200}
    out: dict[str, Any] = {"at": now.isoformat(timespec="seconds"), "from": span["startDate"], "to": span["endDate"],
                           "currency": sign, "rpm": None}
    income = can_income(root, channel)
    rows = None
    if income:
        try:
            rows = query(http, token, metrics="views,estimatedRevenue", currency=CURRENCY[sign], **top)
        except AnalyticsError as error:                     # not in the partner programme, most often
            out["why"], income = str(error), False
    else:
        out["why"] = "falta el permiso de ingresos: vuelve a conectar el canal"
    if rows is None:
        rows = query(http, token, metrics="views", **top)
    videos = {str(r["video"]): {"views": int(r.get("views") or 0),
                                **({"revenue": round(float(r.get("estimatedRevenue") or 0), 2)} if income else {})} for r in rows}
    seconds = _durations(http, token, list(videos))
    for vid, row in videos.items():
        row["short"] = seconds.get(vid, 0) <= SHORT
    try:
        for r in query(http, token, metrics="videoThumbnailImpressions,videoThumbnailImpressionsClickRate", **span,
                       dimensions="video", sort="-videoThumbnailImpressions", maxResults=200):
            row = videos.get(str(r["video"]))
            if row is not None and r.get("videoThumbnailImpressions"):
                rate = float(r.get("videoThumbnailImpressionsClickRate") or 0)
                row.update(impressions=int(r["videoThumbnailImpressions"]), ctr=round(rate * 100 if rate <= 1 else rate, 2))
    except AnalyticsError as error:                          # nice to have: the rest is kept
        out["ctrWhy"] = str(error)
    long = [v for v in videos.values() if not v["short"]]
    views = sum(v["views"] for v in long)
    out.update(videos=videos, longViews=views)
    if income:
        revenue = sum(v["revenue"] for v in long)
        if views < MIN_VIEWS:
            out["why"] = f"menos de {MIN_VIEWS} visitas en vídeos largos en {DAYS} días"
        elif revenue <= 0:
            out["why"] = "sin ingresos en 28 días"
        else:
            out.update(rpm=round(1000 * revenue / views, 2), revenue=round(revenue, 2))
    return out


def rpms(root: Path) -> dict[str, dict[str, Any]]:
    """{channel: {rpm, currency, longViews, to}} of the channels whose RPM YouTube gave."""

    return {name: {k: c.get(k) for k in ("rpm", "currency", "longViews", "to")}
            for name, c in load(root)["channels"].items() if c.get("rpm")}


def video(root: Path, channel: str, vid: str) -> dict[str, Any]:
    """A video's own figures of the last 28 days, and the usual CTR of its channel's long videos."""

    known = load(root)["channels"].get(channel) or {}
    rows = known.get("videos") or {}
    rates = [v["ctr"] for i, v in rows.items() if i != vid and v.get("ctr") and not v.get("short") and v.get("impressions", 0) >= 1000]
    return {**(rows.get(vid) or {}), "currency": known.get("currency"),
            "usualCtr": round(statistics.median(rates), 2) if len(rates) >= 3 else None}


# --- retention -------------------------------------------------------------------------------------------------------

def curve(http: Any, token: str, vid: str, published: str, now: datetime, duration: float) -> list[tuple[float, float]]:
    """[(second, % of the views still there)]: YouTube gives a hundred points per video (over 100 % = seen again)."""

    rows = query(http, token, metrics="audienceWatchRatio", dimensions="elapsedVideoTimeRatio", filters=f"video=={vid}",
                 startDate=published[:10], endDate=now.date().isoformat())
    return sorted((float(r["elapsedVideoTimeRatio"]) * duration, 100 * float(r["audienceWatchRatio"])) for r in rows)


def _due(root: Path, channel: str, state: dict[str, Any], days: list[int], now: datetime) -> list[tuple[str, dict[str, Any], int]]:
    """(slug, its views' curve entry, which reading) of this channel's videos with a reading to do, newest first."""

    from . import porque

    out = []
    for slug, entry in (porque._read(root / porque.CURVES) or {}).items():
        if entry.get("channel") != channel or not entry.get("published") or float(entry.get("duration") or 0) <= SHORT:
            continue
        age = (now.timestamp() - porque._ts(entry["published"])) / 86400
        passed = [d for d in days if d <= age]
        if passed and passed[-1] not in ((state.get(slug) or {}).get("done") or []):
            out.append((slug, entry, passed[-1]))
    return sorted(out, key=lambda x: x[1]["published"], reverse=True)


def read_retention(root: Path, slug: str, entry: dict[str, Any], http: Any, token: str, now: datetime) -> dict[str, Any] | None:
    """None: YouTube has no curve yet (few views). Raises ValueError when it cannot be matched with the montage."""

    from . import retencion

    ctx = RunContext.create(slug, root=root)
    if not (ctx.work_dir / "timeline.json").is_file():
        raise ValueError("el montaje ya no está en el servidor")
    timeline = ctx.read_json("timeline.json")
    mine, theirs = timeline["durationInFrames"] / timeline["fps"], float(entry["duration"])
    if abs(mine - theirs) > max(3.0, 0.02 * mine):          # cut or edited by hand: its seconds are not the montage's
        raise ValueError(f"el vídeo publicado dura {theirs:.0f} s y el montaje {mine:.0f} s: no coinciden")
    points = curve(http, token, entry["id"], entry["published"], now, mine)
    return retencion.analyse(ctx, curve=points) if len(points) >= 20 else None


def _note(root: Path, data: dict[str, Any], slug: str, values: dict[str, Any]) -> None:
    """«Experimentos» gets the figures by itself; one you typed there is never touched."""

    from . import experimentos

    values = {k: min(100.0, float(v)) for k, v in values.items() if v is not None}      # seen again: YouTube goes over 100 %
    typed, mine = experimentos.notes(root).get(slug) or {}, data["notes"].get(slug) or {}
    new = {k: v for k, v in values.items() if v != typed.get(k) and typed.get(k) in (None, mine.get(k))}
    if new:
        experimentos.set_notes(root, slug, new)
        data["notes"][slug] = {**mine, **new}


def _tell(root: Path, slug: str, title: str, result: dict[str, Any], send: Any) -> None:
    from . import notify
    from .retencion import _clock

    if not result["drops"]:
        return
    worst = max(result["drops"], key=lambda d: d["loss"])
    ctx = RunContext.create(slug, root=root)
    lines = [f"A los 30 s sigue el {result['hook30']} %. Donde más gente se va: {_clock(worst['second'])} (−{worst['loss']} % en 10 s).",
             f"Se dice: «{worst['line'][:200]}»", f"Se ve: {worst['shot']}"]
    if result.get("advice"):
        lines += ["", f"Para el próximo guion: {result['advice'][0]}"]
    (send or notify.send)(ctx, f"📉 Dónde se va la gente · {title}", "\n".join(lines) + "\n\n" + notify.studio_link(ctx, f"video/{slug}"))


# --- the round -------------------------------------------------------------------------------------------------------

def _is_due(root: Path, channel: str, known: dict[str, Any], now: datetime) -> bool:
    from .youtube_upload import _read, _when, token_path

    last = _when(known.get("at"))
    joined = _when(_read(token_path(root, channel)).get("authorizedAt"))
    return last is None or now - last >= timedelta(hours=23) or (joined is not None and joined > last)


def run(root: Path, *, http: Any = None, now: datetime | None = None, force: bool = False, send: Any = None) -> dict[str, Any]:
    """Every connected channel whose day it is. One failing says why in its row and never stops the others."""

    from . import youtube_upload as yt

    cfg = RunContext.create("_analitica", root=root).section("analitica")
    now = now or datetime.now(timezone.utc)
    data = load(root)
    if not cfg.get("enabled", True):
        return data
    http = yt._session(http)
    days = sorted(int(d) for d in cfg.get("retencion_dias") or [4, 28])
    for channel in yt.authorized_channels(root):
        if not force and not _is_due(root, channel, data["channels"].get(channel) or {}, now):
            continue
        try:
            token = yt.access_token(root, channel, http=http)
            data["channels"][channel] = read_channel(root, channel, http, token, now)
        except Exception as error:
            print(f"   Analítica de {channel}: {str(error)[:200]}")
            data["channels"][channel] = {**(data["channels"].get(channel) or {}), "at": now.isoformat(timespec="seconds"),
                                         "error": str(error)[:200]}
            _save(root, data)
            continue
        for slug, entry, day in _due(root, channel, data["retention"], days, now)[:int(cfg.get("retencion_por_dia", 5))]:
            mark = data["retention"].setdefault(slug, {"done": []})
            mark["at"] = now.isoformat(timespec="seconds")
            first = not mark["done"]
            try:
                result = read_retention(root, slug, entry, http, token, now)
            except AnalyticsError as error:                  # YouTube's answer: tomorrow again
                mark["why"] = str(error)
                continue
            except Exception as error:                       # it will not be better tomorrow
                mark["why"] = str(error)[:200]
                mark["done"] = sorted({*mark["done"], day})
                continue
            if result is None:
                mark["why"] = "YouTube aún no da la curva (pocas visitas)"
                if (now.timestamp() - datetime.fromisoformat(entry["published"].replace("Z", "+00:00")).timestamp()) / 86400 > day + 10:
                    mark["done"] = sorted({*mark["done"], day})
                continue
            mark.pop("why", None)
            mark["done"] = sorted({*mark["done"], day})
            own = (data["channels"][channel].get("videos") or {}).get(entry["id"]) or {}
            _note(root, data, slug, {"retention30": result["hook30"], "retentionAvg": result["mean"], "ctr": own.get("ctr")})
            _save(root, data)
            fresh = (now - datetime.fromisoformat(entry["published"].replace("Z", "+00:00"))).days <= days[0] + 7
            if first and fresh and cfg.get("avisar", True):          # the old ones are read in silence
                try:
                    _tell(root, slug, str(entry.get("title") or slug), result, send)
                except Exception as error:
                    print(f"   Aviso de retención de {slug}: {str(error)[:120]}")
        _save(root, data)
    return data


def summary(root: Path) -> list[dict[str, Any]]:
    """Each connected channel, for the page: its RPM or why there is none."""

    from .youtube_upload import authorized_channels

    known = load(root)["channels"]
    return [{"channel": c, "income": can_income(root, c),
             **{k: (known.get(c) or {}).get(k) for k in ("rpm", "currency", "longViews", "revenue", "at", "to", "why", "error")}}
            for c in authorized_channels(root)]
