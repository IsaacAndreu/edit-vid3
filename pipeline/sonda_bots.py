"""Bench: how often YouTube asks «are you a bot» to the metadata request (one yt-dlp extraction), per player client,
from a NEW sticky session (an exit IP that has asked nothing yet) against one ALREADY USED for other videos, and
whether a used session can skip the ~1 MB watch page by handing yt-dlp the session's own visitor data.

    python -m pipeline.sonda_bots [bloques] [vídeos_por_sesión] [--clientes default,mweb,...]

Only metadata (nothing is downloaded), through the residential proxy the pipeline's metadata uses, with sessions of
its own (never a video's session of the pipeline, never a refusal written: the queue is not affected). For each
block, each client gets a new session and extracts `vídeos_por_sesión` recent source videos of the cache in it:
the 1st is «nueva», the rest «usada», alternating «con página» and «sin página (visitor_data de la sesión)».
Defaults: 6 blocks × 5 videos × 5 clients = 150 extractions, ~0.15 GB through the proxy, ~20 minutes.
The answer goes to out/_sonda_bots.md (and every request to out/_sonda_bots.jsonl).
"""

from __future__ import annotations

import argparse
import io
import json
import math
import re
import time
from pathlib import Path
from typing import Any, Callable

from .context import PROJECT_ROOT, RunContext

CLIENTS = ["default,web_safari", "default", "web_safari", "mweb", "android_vr"]
VISITOR_RE = re.compile(rb'"(?:VISITOR_DATA|visitorData)"\s*:\s*"([A-Za-z0-9_%=-]{10,})"')
OUT_MD = "out/_sonda_bots.md"
OUT_ROWS = "out/_sonda_bots.jsonl"


def recent_videos(root: Path, count: int) -> list[str]:
    """Source videos the pipeline extracted lately (cache/videos/<id>/ytdlp-info.json), newest first, without the
    ones refused as gone, private or not served to a proxy."""

    refused = {}
    try:
        refused = json.loads((root / "cache" / "videos" / ".rechazados.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    skip = {v for v, e in (refused or {}).items() if isinstance(e, dict) and e.get("why") in ("no-disponible", "vpn", "geo")}
    paths = sorted((root / "cache" / "videos").glob("*/ytdlp-info.json"), key=lambda p: -p.stat().st_mtime)
    return [p.parent.name for p in paths if p.parent.name not in skip][:count]


def plan(videos: list[str], clients: list[str], per_session: int) -> list[dict[str, Any]]:
    """Every request in order: block by block, client by client (so time of day hits every client alike)."""

    steps = []
    blocks = [videos[i:i + per_session] for i in range(0, len(videos) - per_session + 1, per_session)]
    for b, block in enumerate(blocks):
        for client in clients:
            for position, video in enumerate(block, 1):
                # positions 2+ alternate with and without the page; which goes first flips every block
                light = position > 1 and (position + b) % 2 == 1
                steps.append({"block": b, "client": client, "position": position, "video": video,
                              "arm": "nueva" if position == 1 else ("usada sin página" if light else "usada")})
    return steps


def _source(root: Path):
    from .sourcing.youtube import YouTubeSource

    ctx = RunContext.create("_sonda_bots", root=root)
    ctx.env("YOUTUBE_PROXY", required=False)        # loads .env, where the proxy lives (21-12: «sin proxy» without it)
    ctx.env("YOUTUBE_METADATA_PROXY", required=False)
    cfg = {**ctx.section("sourcing").get("youtube", {}), "cookies": "never"}
    return YouTubeSource(root=root, cache_dir=ctx.cache_dir, config=cfg)


def residential_way(source: Any) -> str:
    from .sourcing.proxy_sessions import is_residential

    for way in [source.metadata_proxy, *(source.proxies or [])]:
        if way and is_residential(way):
            return way
    raise SystemExit("Sin proxy residencial (YOUTUBE_PROXY / metadata_proxy): esta prueba mide esa vía.")


def extract_once(source: Any, way: str, session: str, client: str, video: str,
                 visitor: str | None) -> dict[str, Any]:
    """One extraction, one attempt (no rotation, no refusal, no retry): ok / bot / another cause, MB by destination,
    and the visitor data seen in the answers (for the next request of the same session)."""

    import yt_dlp
    from yt_dlp.networking.common import Response

    from .sourcing.proxy_sessions import SESSION_SUFFIX, with_sticky_session
    from .sourcing.youtube import BOT_TEXT, error_cause, traffic_key

    suffix = str(source.cfg.get("proxy_session_suffix") or "").strip() or SESSION_SUFFIX
    args = dict((source.base_options.get("extractor_args") or {}))
    youtube = {**(args.get("youtube") or {}), "player_client": client.split(",")}
    if visitor:
        youtube["visitor_data"] = [visitor]
        youtube["player_skip"] = list(dict.fromkeys([*youtube.get("player_skip", []), "webpage", "configs"]))
    args["youtube"] = youtube
    options = {**source.base_options, "extractor_args": args, "skip_download": True, "retries": 0,
               "proxy": with_sticky_session(way, session, suffix=suffix)}
    options.pop("cookiefile", None)
    source._local.proxy_bytes, source._local.proxy_hosts = 0, {}
    ydl = source._metered(yt_dlp.YoutubeDL(options), True)
    seen: list[str] = []
    metered = ydl.urlopen

    def watching(request: Any) -> Any:
        response = metered(request)
        url = str(getattr(request, "url", None) or getattr(request, "full_url", "") or "")
        if traffic_key(url) not in ("youtube.com/watch", "youtube.com/youtubei", "youtube.com/"):
            return response
        data = response.read()
        found = VISITOR_RE.search(data)
        if found:
            seen.append(found.group(1).decode())
        headers = {k: v for k, v in dict(response.headers).items()
                   if k.lower() not in ("content-length", "content-encoding", "transfer-encoding")}
        return Response(io.BytesIO(data), getattr(response, "url", url), headers, getattr(response, "status", 200))

    ydl.urlopen = watching
    began = time.monotonic()
    row: dict[str, Any] = {}
    try:
        with ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={video}", download=False)
        formats = info.get("formats") or []
        row.update(ok=True, outcome="ok", formats=len(formats),
                   hls=sum(1 for f in formats if str(f.get("protocol") or "").startswith("m3u8")))
    except Exception as error:                      # one failing request is the answer being measured
        text = str(error)
        row.update(ok=False, outcome="bot" if BOT_TEXT.search(text) else error_cause(text), error=text[:200])
    row.update(seconds=round(time.monotonic() - began, 1), bytes=int(source._local.proxy_bytes or 0),
               hosts=dict(source._local.proxy_hosts or {}), visitor=(seen[-1] if seen else None))
    return row


def wilson(k: int, n: int) -> tuple[float, float]:
    """95 % interval of a proportion k/n (Wilson): how sure a percentage on few requests is."""

    if n == 0:
        return (0.0, 0.0)
    z, p = 1.96, k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per client and arm (and «todos» per arm): requests, % bot with its interval, MB per request."""

    out = []
    clients = list(dict.fromkeys(r["client"] for r in rows)) + ["todos"]
    for client in clients:
        for arm in ("nueva", "usada", "usada sin página", "usada tras un bot", "usada tras un ok"):
            group = [r for r in rows if (client == "todos" or r["client"] == client) and (
                r["arm"] == arm or (arm == "usada tras un bot" and r["position"] > 1 and r.get("after") == "bot")
                or (arm == "usada tras un ok" and r["position"] > 1 and r.get("after") == "ok"))]
            if not group:
                continue
            bots = sum(1 for r in group if r["outcome"] == "bot")
            low, high = wilson(bots, len(group))
            sizes = sorted(r.get("bytes", 0) for r in group)
            out.append({"client": client, "arm": arm, "n": len(group), "bot": bots,
                        "ok": sum(1 for r in group if r.get("ok")), "botPct": round(100 * bots / len(group)),
                        "interval": (round(100 * low), round(100 * high)),
                        "mbMedian": round(sizes[len(sizes) // 2] / 1e6, 2),
                        "mbTotal": round(sum(sizes) / 1e6, 1)})
    return out


def markdown(rows: list[dict[str, Any]], at: str) -> str:
    lines = [f"# Sonda: «no eres un bot» en metadata por cliente y sesión ({at})", "",
             f"{len(rows)} extracciones, {sum(r.get('bytes', 0) for r in rows) / 1e9:.2f} GB por el proxy.", "",
             "| Cliente | Sesión | Peticiones | Bot | % bot (95 %) | Bien | MB/pet. (mediana) | MB total |",
             "|---|---|---|---|---|---|---|---|"]
    for s in summary(rows):
        lines.append(f"| {s['client']} | {s['arm']} | {s['n']} | {s['bot']} | {s['botPct']} % "
                     f"({s['interval'][0]}-{s['interval'][1]}) | {s['ok']} | {s['mbMedian']} | {s['mbTotal']} |")
    others = {}
    for r in rows:
        if not r.get("ok") and r["outcome"] != "bot":
            others[r["outcome"]] = others.get(r["outcome"], 0) + 1
    lines += ["", "Otras causas: " + (", ".join(f"{k}: {v}" for k, v in sorted(others.items(), key=lambda kv: -kv[1]))
                                      or "ninguna"),
              "", "Intervalos que se solapan = sin diferencia demostrada con estas peticiones.", ""]
    return "\n".join(lines)


def run(root: Path, blocks: int, per_session: int, clients: list[str],
        extract: Callable[..., dict[str, Any]] | None = None, pause: float = 2.0) -> list[dict[str, Any]]:
    from .sourcing.proxy_sessions import new_session_id

    source = _source(root)
    try:
        way = residential_way(source)
        videos = recent_videos(root, blocks * per_session)
        if len(videos) < per_session:
            raise SystemExit(f"Hacen falta al menos {per_session} vídeos fuente en cache/videos; hay {len(videos)}.")
        steps = plan(videos, clients, per_session)
        from .sourcing.proxy_sessions import proxy_host

        which = "proxy de metadatos" if way == source.metadata_proxy else "proxy residencial"
        print(f"{len(steps)} extracciones ({len(videos)} vídeos × {len(clients)} clientes), sesiones propias, "
              f"por el {which} ({proxy_host(way)})")
        extract = extract or extract_once
        rows: list[dict[str, Any]] = []
        target = root / OUT_ROWS
        target.parent.mkdir(parents=True, exist_ok=True)
        session = visitor = previous = None
        for step in steps:
            if step["position"] == 1:
                session, visitor, previous = new_session_id(), None, None
            light = step["arm"] == "usada sin página"
            if light and not visitor:
                step = {**step, "arm": "usada"}         # the session's first answer brought no visitor data
            row = {**step, "session": session, "after": previous,
                   **extract(source, way, session, step["client"], step["video"], visitor if light else None)}
            visitor = row.pop("visitor", None) or visitor
            previous = row["outcome"] if row["outcome"] == "bot" else ("ok" if row.get("ok") else previous)
            rows.append(row)
            with target.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({**row, "ts": round(time.time(), 1)}) + "\n")
            print(f"{step['client']:>18} · {row['arm']:<16} · {step['video']}: {row['outcome']} "
                  f"({row.get('bytes', 0) / 1e6:.2f} MB, {row.get('seconds')} s)", flush=True)
            time.sleep(pause)                            # gentle: never a burst against YouTube
        return rows
    finally:
        source.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("bloques", nargs="?", type=int, default=6)
    parser.add_argument("por_sesion", nargs="?", type=int, default=5)
    parser.add_argument("--clientes", default=",".join(c.replace(",", "+") for c in CLIENTS),
                        help="separados por comas; «default+web_safari» = los dos juntos, como en config.yaml")
    args = parser.parse_args(argv)
    clients = [c.replace("+", ",") for c in args.clientes.split(",") if c]
    at = time.strftime("%Y-%m-%d %H:%M")
    rows = run(PROJECT_ROOT, args.bloques, args.por_sesion, clients)
    text = markdown(rows, at)
    (PROJECT_ROOT / OUT_MD).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
