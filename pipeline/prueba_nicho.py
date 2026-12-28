"""«Prueba de 3 vídeos»: three videos of a niche before opening a channel for it, and a decision by a rule fixed at the start.

The goal (views of a normal video of the niche at 14 days) is written when the test is created and cannot be changed
later: otherwise one moves the goal after seeing the result. When the three videos are 14 days old:

- `seguir`: the middle one reaches the goal, or one of them reaches three times the goal;
- `dejarlo`: none reaches a quarter of the goal;
- `cambiar`: anything between: the niche is not dead, but this way of making it does not work yet.

The views are porque.py's curves (YouTube's public count), read between checkpoints; nothing is spent here.
State: out/_pruebas_nicho.json. A finished test is told once by Telegram.
"""

from __future__ import annotations

import hashlib
import statistics
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable

FILE = Path("out") / "_pruebas_nicho.json"
VIDEOS, DAYS = 3, 14
WHAT = {"seguir": "Haz el canal: el vídeo del medio llega a tu meta, o uno la triplica.",
        "cambiar": "Cambia el enfoque, el título o la miniatura y prueba otros 3: hay algo de público, pero aún no llega.",
        "dejarlo": "Déjalo: ninguno llega ni a la cuarta parte de la meta."}


def verdict(views: list[float], goal: int) -> str:
    if statistics.median(views) >= goal or max(views) >= 3 * goal:
        return "seguir"
    return "dejarlo" if max(views) < goal / 4 else "cambiar"


def _read(root: Path) -> dict[str, Any]:
    from .fileio import read_json

    data = read_json(root / FILE, {})
    return data if isinstance(data, dict) else {}


def _change(root: Path, make: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
    from .fileio import update_json

    (root / FILE).parent.mkdir(parents=True, exist_ok=True)
    update_json(root / FILE, lambda old: make(dict(old) if isinstance(old, dict) else {}), {})


def create(root: Path, name: str, channel: str, goal: Any, key: str = "") -> dict[str, Any]:
    from .radar_formatos import own_channels

    name = " ".join(str(name).split())[:80]
    try:
        goal = int(float(str(goal).replace(".", "").replace(",", ".")))
    except ValueError:
        goal = 0
    if not name:
        raise ValueError("Escribe el nicho")
    if channel not in own_channels(root):
        raise ValueError("Elige en qué canal los subes")
    if not 100 <= goal <= 100_000_000:
        raise ValueError("La meta tiene que ser de 100 visitas o más")
    tid = hashlib.sha256(f"{name}:{channel}:{time.time()}".encode()).hexdigest()[:12]
    _change(root, lambda old: {**old, tid: {"name": name, "channel": channel, "goal": goal, "key": str(key)[:40], "videos": [],
                                            "created": date.today().isoformat()}})
    return {"ok": True, "id": tid}


def set_videos(root: Path, tid: str, slugs: list[Any]) -> dict[str, Any]:
    from . import agenda

    test = _read(root).get(tid)
    if test is None:
        raise ValueError("Esa prueba ya no existe")
    mine = {v["slug"] for v in agenda.videos(root) if v["channel"] == test["channel"]}
    chosen = list(dict.fromkeys(str(s) for s in slugs if s))
    if len(chosen) > VIDEOS or any(s not in mine for s in chosen):
        raise ValueError(f"Elige como mucho {VIDEOS} vídeos de {test['channel']}")
    if next(r for r in report(root)["tests"] if r["id"] == tid)["verdict"]:
        raise ValueError("Esta prueba ya está decidida")
    _change(root, lambda old: {**old, tid: {**old[tid], "videos": chosen}} if tid in old else old)
    return {"ok": True}


def remove(root: Path, tid: str) -> dict[str, Any]:
    _change(root, lambda old: {k: v for k, v in old.items() if k != tid})
    return {"ok": True}


def usual(curves: dict[str, Any], channel: str) -> int | None:
    """The channel's normal views at 14 days (5 videos or more), to help writing the goal."""

    from .porque import views_at

    views = [v for e in curves.values() if e.get("channel") == channel and (v := views_at(e.get("points") or [], DAYS * 24)) is not None]
    return round(statistics.median(views)) if len(views) >= 5 else None


def report(root: Path) -> dict[str, Any]:
    from . import agenda, porque
    from .radar_formatos import ORIGIN, own_channels

    tests = _read(root)
    curves = porque._read(root / porque.CURVES) or {}
    channels = list(own_channels(root))
    videos = agenda.videos(root) if tests else []
    known = {v["slug"]: v for v in videos}
    # a video made with «Hacerlo» or «Copiar formato» from the same idea is in the test by itself
    origins = {p.parent.name: (porque._read(p) or {}).get("key") for p in (root / "materiales").rglob(ORIGIN)} \
        if tests and (root / "materiales").is_dir() else {}
    out = []
    for tid, t in tests.items():
        slugs = list(t["videos"]) or [s for s, key in origins.items() if t.get("key") and key == t["key"]
                                      and known.get(s, {}).get("channel") == t["channel"]][:VIDEOS]
        rows = []
        for slug in slugs:
            points = (curves.get(slug) or {}).get("points") or []
            at = porque.views_at(points, DAYS * 24)
            last = max(points) if points else None
            rows.append({"slug": slug, "title": (known.get(slug) or {}).get("title") or slug, "status": (known.get(slug) or {}).get("status", "borrado"),
                         "days": round(last[0] / 24, 1) if last else None, "views": last[1] if last else None,
                         "at14": round(at) if at is not None else None})
        done = [r["at14"] for r in rows if r["at14"] is not None]
        said = verdict(done, t["goal"]) if len(done) == VIDEOS else ""
        out.append({**t, "id": tid, "rows": rows, "verdict": said, "what": WHAT.get(said, ""),
                    "choices": [{"slug": v["slug"], "title": v["title"] or v["slug"], "status": v["status"]}
                                for v in sorted((v for v in videos if v["channel"] == t["channel"]), key=lambda v: -(v["created"] or 0))[:40]]})
    return {"tests": sorted(out, key=lambda t: t["created"], reverse=True), "channels": channels,
            "usual": {c: u for c in channels if (u := usual(curves, c))}}


def alert(ctx: Any, root: Path, send: Callable[..., None] | None = None) -> int:
    new = [t for t in report(root)["tests"] if t["verdict"] and not t.get("told")]
    if not new:
        return 0
    from . import notify

    (send or notify.send)(ctx, "🧪 Prueba de 3 vídeos terminada", "\n\n".join(
        f"{t['name']} ({t['channel']}): {t['verdict'].upper()}\n   a los {DAYS} días: {' · '.join(str(r['at14']) for r in t['rows'])} visitas; la meta era {t['goal']}\n"
        f"   {t['what']}" for t in new) + "\n\n" + notify.studio_link(ctx, "pistas"))
    ids = {t["id"] for t in new}
    _change(root, lambda old: {k: {**v, "told": True} if k in ids else v for k, v in old.items()})
    return len(new)
