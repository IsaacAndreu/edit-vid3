"""The studio's «Estadísticas»: how each video does on YouTube and what it took to make it.

- YouTube (the videos marked as uploaded with their link, or found on your channel): views, views per day, likes and
  comments per 1,000 views, views at 48 h and 7 days (pipeline/agenda.py records them) and how it compares with the
  median of the same channel. Fresh from the YouTube Data API (1 quota unit per 50 videos), cached for an hour.
- Production (every finished video): API cost, machine time, length, shots and cuts per minute, what is on screen
  (YouTube clips, photos, stock, generated images, graphics) and your «Errores» labels.
- Per channel: videos out, total and median views, the best one, average cost and cost per 1,000 views.

Retention, CTR and impressions are not in the public API: they need YouTube Analytics with your channel's login.
So the watch hours here are an ESTIMATE: views × video length × `stats.retention` (0.35: a third of the video watched
on average, typical for 8-15 min documentaries; set yours from YouTube Studio's «average percentage viewed»). The
partner programme counts public watch hours of the last 12 months on long videos (not Shorts): 4,000.
"""

from __future__ import annotations

import json
import statistics
import time
from datetime import datetime
from pathlib import Path
from typing import Any

CACHE = "out/_estadisticas.json"
CACHE_SECONDS = 3600


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _youtube(root: Path, ids: list[str], refresh: bool) -> dict[str, dict[str, Any]]:
    cache = _read(root / CACHE) or {}
    if not refresh and time.time() - float(cache.get("at") or 0) < CACHE_SECONDS and set(ids) <= set(cache.get("videos", {})):
        return cache["videos"]
    try:
        from .context import RunContext
        from .ytapi import YouTubeAPI

        api = YouTubeAPI(RunContext.create("_estadisticas", root=root))
        if not api.keys or not ids:
            return cache.get("videos", {})
        found = {v["id"]: {k: v.get(k) for k in ("views", "likes", "comments", "thumbnail", "title", "published", "duration")}
                 for v in api.videos(ids)}
    except Exception as error:
        print(f"(Estadísticas de YouTube no consultadas: {str(error)[:120]})")
        return cache.get("videos", {})
    path = root / CACHE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"at": time.time(), "videos": found}, ensure_ascii=False), encoding="utf-8")
    return found


CATEGORY = {"youtube": "youtube", "wikimedia": "fotos", "openverse": "fotos", "pixabay": "stock", "pexels": "stock",
            "web": "fotos", "generated": "generadas"}


# What a finished video took is read from a dozen files, for every finished video, on every visit to «Estadísticas» and
# «Canales» (1.2 of their 1.7 s with 450 videos, and the «Errores» labels were read again for each video): kept by each
# file's size and time, so only a video whose files changed is read again
_PRODUCTION: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
_LABELS: dict[str, tuple[Any, dict[str, dict[str, int]]]] = {}


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def _label_counts(root: Path) -> dict[str, dict[str, int]]:
    """slug → how many of its shots you labelled correcta / incorrecta / dudosa in «Errores»."""

    from .feedback import LABELS, labels as all_labels

    stamp = _stamp(root / LABELS)
    hit = _LABELS.get(str(root))
    if hit and hit[0] == stamp:
        return hit[1]
    counts: dict[str, dict[str, int]] = {}
    try:
        entries = all_labels(root)
    except Exception:
        entries = {}
    for key, entry in (entries.items() if isinstance(entries, dict) else []):
        verdict = entry.get("verdict") if isinstance(entry, dict) else None
        if "/" in str(key) and verdict in ("correcta", "incorrecta", "dudosa"):
            slot = counts.setdefault(str(key).split("/", 1)[0], {"correcta": 0, "incorrecta": 0, "dudosa": 0})
            slot[verdict] += 1
    _LABELS[str(root)] = (stamp, counts)
    return counts


def _made(work: Path, out: Path) -> dict[str, Any]:
    costs = _read(work / "costs.json") or {}
    stages = sorted((work / ".stages").glob("*.json")) if (work / ".stages").is_dir() else []
    seconds = sum(float((_read(p) or {}).get("seconds") or 0) for p in stages)
    timeline = _read(work / "timeline.json") or {}
    fps = float(timeline.get("fps") or 30)
    duration = float(timeline.get("durationInFrames") or 0) / fps
    manifest = (_read(out / "manifest.json") or {}).get("shots", [])
    mix: dict[str, int] = {}
    for shot in manifest:
        kind = CATEGORY.get(str(shot.get("source") or ""), "gráficos" if not shot.get("media") else "otros")
        mix[kind] = mix.get(kind, 0) + 1
    shots = len(manifest) or len((timeline.get("shots") or []))
    return {"usd": round(float(costs.get("totalUsd") or 0), 2), "minutes": round(seconds / 60),
            "duration": round(duration), "shots": shots, "cutsPerMin": round(shots / (duration / 60), 1) if duration else 0,
            "mix": mix}


def production(root: Path, slug: str) -> dict[str, Any]:
    work, out = root / "work" / slug, root / "out" / slug
    stages = sorted((work / ".stages").glob("*.json")) if (work / ".stages").is_dir() else []
    key = (_stamp(work / "costs.json"), _stamp(work / "timeline.json"), _stamp(out / "manifest.json"),
           tuple((p.name, _stamp(p)) for p in stages))
    hit = _PRODUCTION.get(str(work))
    if not hit or hit[0] != key:
        hit = (key, _made(work, out))
        _PRODUCTION[str(work)] = hit
    labels = dict(_label_counts(root).get(slug) or {"correcta": 0, "incorrecta": 0, "dudosa": 0})
    return {**hit[1], "mix": dict(hit[1]["mix"]), "labels": labels}


def _age_days(published: str) -> float:
    try:
        return max(0.1, (time.time() - datetime.fromisoformat(published.replace("Z", "+00:00")).timestamp()) / 86400)
    except (ValueError, AttributeError):
        return 0.0


def report(root: Path, refresh: bool = False, listed: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    from . import agenda

    listed = listed if listed is not None else agenda.videos(root)
    history = (agenda.load(root).get("views") or {})
    ids = {v["slug"]: agenda._video_id(v["url"]) for v in listed if v["status"] == "subido" and v["url"]}
    stats = _youtube(root, sorted({i for i in ids.values() if i}), refresh)
    from .context import RunContext

    try:
        retention = float(RunContext.create("_estadisticas", root=root).section("stats").get("retention", 0.35))
    except Exception:
        retention = 0.35
    from .gasto import youtube_quota

    quota = youtube_quota(root)
    rows = []
    for video in listed:
        if video["status"] not in ("hecho", "subido"):
            continue
        row = {"slug": video["slug"], "channel": video["channel"], "title": video["title"] or video["slug"],
               "status": video["status"], "publishedDay": video["published"], "url": video["url"],
               "production": {**production(root, video["slug"]), "ytUnits": (quota.get(video["slug"]) or {}).get("units"),
                              "ytEstimated": bool((quota.get(video["slug"]) or {}).get("estimated"))}}
        yt = stats.get(ids.get(video["slug"]) or "")
        if yt:
            seconds = float(yt.get("duration") or row["production"]["duration"] or 0)
            age = _age_days(yt.get("published") or "")
            views = int(yt.get("views") or 0)
            row["youtube"] = {
                "views": views, "likes": int(yt.get("likes") or 0), "comments": int(yt.get("comments") or 0),
                "ageDays": round(age, 1), "perDay": round(views / age) if age else 0,
                "likesPer1k": round(1000 * int(yt.get("likes") or 0) / views, 1) if views else 0,
                "commentsPer1k": round(1000 * int(yt.get("comments") or 0) / views, 1) if views else 0,
                "at48h": (history.get(video["slug"]) or {}).get("48h"), "at7d": (history.get(video["slug"]) or {}).get("7d"),
                "thumbnail": yt.get("thumbnail") or "", "title": yt.get("title") or "",
                "minutes": round(seconds / 60, 1), "short": seconds <= 180,
                "watchHours": round(views * seconds * retention / 3600, 1)}
        rows.append(row)
    channels: dict[str, dict[str, Any]] = {}
    for row in rows:
        c = channels.setdefault(row["channel"], {"channel": row["channel"], "made": 0, "published": 0, "views": 0,
                                                 "usd": 0.0, "_views": [], "watchHours": 0.0, "watchHours12m": 0.0})
        c["made"] += 1
        c["usd"] += row["production"]["usd"]
        if row.get("youtube"):
            c["published"] += 1
            c["views"] += row["youtube"]["views"]
            c["_views"].append(row["youtube"]["views"])
            c["watchHours"] += row["youtube"]["watchHours"]
            if not row["youtube"]["short"] and row["youtube"]["ageDays"] <= 365:   # what the partner programme counts
                c["watchHours12m"] += row["youtube"]["watchHours"]
    for c in channels.values():
        median = statistics.median(c["_views"]) if c["_views"] else 0
        c["median"] = int(median)
        c["usdPerVideo"] = round(c["usd"] / c["made"], 2) if c["made"] else 0
        c["usdPer1kViews"] = round(1000 * c["usd"] / c["views"], 3) if c["views"] else None
        best = max((r for r in rows if r["channel"] == c["channel"] and r.get("youtube")),
                   key=lambda r: r["youtube"]["views"], default=None)
        c["best"] = {"title": best["title"], "views": best["youtube"]["views"]} if best else None
        c["usd"] = round(c["usd"], 2)
        c["watchHours"], c["watchHours12m"] = round(c["watchHours"]), round(c["watchHours12m"])
        del c["_views"]
        for row in rows:
            if row["channel"] == c["channel"] and row.get("youtube") and median:
                row["youtube"]["vsChannel"] = round(row["youtube"]["views"] / median, 2)
    return {"videos": rows, "channels": sorted(channels.values(), key=lambda c: -c["views"]),
            "fetched": (_read(root / CACHE) or {}).get("at"), "retention": retention,
            "totals": {"views": sum(c["views"] for c in channels.values()),
                       "watchHours": sum(c["watchHours"] for c in channels.values()),
                       "published": sum(c["published"] for c in channels.values()),
                       "made": sum(c["made"] for c in channels.values()),
                       "usd": round(sum(c["usd"] for c in channels.values()), 2)}}
