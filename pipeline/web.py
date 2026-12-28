"""Web studio: everything without commands (python main.py --web).

- New video: channel, name, the script (pasted or a .txt) and the voice (.mp3) → materiales/<canal>/<nombre>/.
- Home: is the server making videos (watcher alive, paused, today's spending), what it is doing right now (video,
  stage N/15, minutes), what is waiting, finished and failed.
- A video: its stages with times, RAM and CPU, the log as it runs, the final video (plays in the browser and
  downloads), titles and thumbnails, the diagnosis and the fact check; retry a failed one.
- Statistics: YouTube (requests, 403, bot checks, speed) and spending per day.
- Errores: mark each clip of a video right / wrong (+ why) / doubtful; wrong clips are never used again and
  «Rehacer con correcciones» replaces them; «Para ir mejorando» says which part of the program makes the mistakes.
- Competencia: the daily radar (best videos of your niches now, new niches measured on YouTube).
- Mi canal: analysis of your channel (numbers, evolution, winners, best days and hours, titles, topics).
- Settings: pause / resume, daily spending limit, your channel per profile.

On the server it listens on 127.0.0.1 and Caddy puts HTTPS in front (scripts/vps/install-web.sh); every request that
does not come straight from this machine needs WEB_PASSWORD (.env). Standard library only: nothing to install.
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import json
import secrets
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
import urllib.parse
from email.utils import formatdate, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .config import PROJECT_ROOT
from . import usuarios
from .context import RunContext, find_video, load_config, safe_name, video_folders

STATIC = Path(__file__).with_name("web_static")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")
MAX_UPLOAD = 400 * 1024 * 1024                # a 15-min voice in mp3 is ~15-30 MB; leave room for wav
MAX_BODY = 8 * 1024 * 1024                     # any other request (JSON): a pasted CSV of channels fits
LOGIN_BODY = 4096                              # a password
STATIC_KINDS = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".woff2": "font/woff2"}


# --- the page itself: index.html + css/js, each with an ETag; the assets carry a version in their URL ---------------

_STATIC: dict[str, tuple[tuple[int, int, str], bytes, bytes, str, float]] = {}   # name → (mtime, size, version), body, gzip, etag, mtime
_STATIC_LOCK = threading.Lock()
SLOW_API_SECONDS = 1.0                 # an answer slower than this is written to the log


def static_version() -> str:
    """Changes when any file of the page changes (a `git pull` is enough: no build step)."""

    stamp = sorted((p.relative_to(STATIC).as_posix(), p.stat().st_mtime_ns, p.stat().st_size)
                   for p in STATIC.rglob("*") if p.is_file())
    return hashlib.sha256(repr(stamp).encode()).hexdigest()[:12]


def static_file(name: str) -> tuple[bytes, bytes, str, str, float] | None:
    """(body, gzipped body, ETag, content type, modified) of a file of web_static, read once per version of the file.

    index.html gets the version of the whole page in the URLs of its css and js ({{v}}), so the browser keeps those
    for good and asks again only when they change."""

    path = (STATIC / name).resolve()
    if STATIC.resolve() not in path.parents or not path.is_file() or path.suffix not in STATIC_KINDS:
        return None
    version = static_version() if name == "index.html" else ""
    stat = path.stat()
    key = (stat.st_mtime_ns, stat.st_size, version)
    with _STATIC_LOCK:
        hit = _STATIC.get(name)
    if not hit or hit[0] != key:
        body = path.read_bytes()
        if version:
            body = body.replace(b"{{v}}", version.encode())
        modified = max(p.stat().st_mtime for p in [STATIC, *STATIC.rglob("*")]) if version else stat.st_mtime   # a removed file moves its folder's date
        hit = (key, body, gzip.compress(body, 6, mtime=0), hashlib.sha256(body).hexdigest()[:16], modified)
        with _STATIC_LOCK:
            _STATIC[name] = hit
    return hit[1], hit[2], hit[3], STATIC_KINDS[path.suffix], hit[4]


THUMB_WIDTHS = (320, 640)              # what the page may ask for (?w=): a fixed list, so nobody fills the disk
_THUMBS_LOCK = threading.BoundedSemaphore(2)       # a page of new pictures never takes every core from the queue


def small_image(root: Path, path: Path, width: int) -> Path:
    """`path` scaled down to `width` (a jpg in cache/web_miniaturas, made once per version of the picture), or `path`
    itself when it is already that small or does not read. The cards showed 1280x720 and 1920x1080 files at 200 px."""

    if width not in THUMB_WIDTHS or path.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
        return path
    try:
        stat = path.stat()
        name = hashlib.sha256(str(path.resolve().relative_to(root.resolve())).encode()).hexdigest()[:24]
        target = root / "cache" / "web_miniaturas" / f"{name}-{width}.jpg"

        def ready() -> bool:                   # it carries the date of its picture: another one (even older) is made again
            try:
                return target.stat().st_mtime_ns // 1000 == stat.st_mtime_ns // 1000
            except OSError:
                return False

        if ready():
            return target
        with _THUMBS_LOCK:
            if ready():
                return target
            import cv2
            import numpy as np

            image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            if image is None or image.dtype != np.uint8 or image.shape[1] <= width or (image.ndim == 3 and image.shape[2] == 4):
                return path                    # small already, 16 bits, or with transparency: as it is
            height = max(1, round(image.shape[0] * width / image.shape[1]))
            done, packed = cv2.imencode(".jpg", cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA),
                                        [cv2.IMWRITE_JPEG_QUALITY, 80])
            if not done:
                return path
            target.parent.mkdir(parents=True, exist_ok=True)
            draft = target.with_name(f"{target.stem}.{threading.get_ident()}.tmp")
            draft.write_bytes(packed.tobytes())
            os.utime(draft, ns=(stat.st_mtime_ns, stat.st_mtime_ns))
            draft.replace(target)
            return target
    except Exception:                          # no cv2, no room on the disk, a broken picture: the original
        return path


# --- what the pages show ----------------------------------------------------------------------------------------

def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def channels(root: Path) -> list[str]:
    return sorted(p.stem for p in (root / "canales").glob("*.yaml"))


def channel_kinds(root: Path) -> dict[str, str]:
    """Each channel's kind for the new-video form: «simulacion», «stickman» or «metraje» (third-party footage), from
    its profile's visual.style (a channel built on another, `base:`, takes that one's)."""

    out: dict[str, str] = {}
    for name in channels(root):
        if _json_yaml(root / "canales" / f"{name}.yaml").get("oculto"):
            out[name] = "oculto"                 # a channel put away (`oculto: true`): not offered for new videos
            continue
        style = ""
        seen: set[str] = set()
        current = name
        while current and current not in seen:
            seen.add(current)
            data = _json_yaml(root / "canales" / f"{current}.yaml")
            style = str((data.get("visual") or {}).get("style") or "").lower()
            if style:
                break
            current = str(data.get("base") or "")
        out[name] = ("simulacion" if style in ("simulacion", "simulación", "simulation")
                     else "stickman" if style in ("stickman", "cine") else "mapas" if style in ("mapas", "atlas") else "metraje")
    return out


def _voice_options(root: Path) -> dict[str, Any]:
    """What the «Voces» page offers: the providers with a key, their models and defaults."""

    from . import tts

    have = {p: bool(k) for p, k in tts.keys(root).items()}
    return {"models": list(tts.MODELS), "minimaxModels": list(tts.MINIMAX_MODELS), "defaults": tts.DEFAULTS,
            "minimaxDefaults": tts.MINIMAX_DEFAULTS, "hasKey": any(have.values()), "keys": have,
            "provider": tts.default_provider(root), "boosts": tts.LANGUAGE_BOOST}


def _dub_options(root: Path, channel: str) -> list[dict[str, Any]]:
    try:
        from .doblaje import options

        return options(root, channel)
    except Exception:
        return []


def set_channel(root: Path, slug: str, channel: str) -> dict[str, Any]:
    """«Cambiar de canal»: canal: in materiales/<vídeo>/config.yaml (the rest of that file stays). A finished video
    is not made again: it only changes where it is counted (statistics, spend, «Para subir»)."""

    import yaml

    if channel not in channels(root):
        raise ValueError(f"No existe el canal {channel!r} (canales/{channel}.yaml)")
    folder = find_video(root, slug)
    base = (root / "materiales").resolve()
    # only a video's own folder: never the materials folder itself nor a channel group (their config.yaml decides
    # the channel of every video under them)
    from .context import _groups_videos

    if not folder.is_dir() or base not in folder.resolve().parents or _groups_videos(root, folder):
        raise FileNotFoundError(slug)
    path = folder / "config.yaml"
    current = (yaml.safe_load(path.read_text("utf-8")) if path.is_file() else None) or {}
    current["canal"] = channel
    path.write_text(yaml.safe_dump(current, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return {"ok": True, "video": slug, "channel": channel}


def formats(root: Path) -> list[str]:
    return sorted(p.stem for p in (root / "formatos").glob("*.yaml"))


# `canal:` of each config.yaml, kept by the file's size and time: every page asks it for every video, and reading it
# through load_config copied the whole parsed config each time (a third of «Canales» with 450 videos)
_CANAL: dict[str, tuple[tuple[int, int], str]] = {}


def _canal(path: Path) -> str:
    try:
        stat = path.stat()
    except OSError:
        return ""
    key = (stat.st_mtime_ns, stat.st_size)
    hit = _CANAL.get(str(path))
    if hit and hit[0] == key:
        return hit[1]
    try:
        value = str(load_config(path).get("canal") or "") if path.is_file() else ""
    except Exception:                     # an unreadable config.yaml says nothing about the channel
        value = ""
    _CANAL[str(path)] = (key, value)
    return value


def _channel_of(root: Path, folder: Path) -> str:
    # the channel group above (materiales/<canal>/), never the materials folder itself
    above = [] if folder.parent.resolve() == (root / "materiales").resolve() else [folder.parent / "config.yaml"]
    for path in (folder / "config.yaml", *above):
        if canal := _canal(path):
            return canal
    main = root / "config.yaml"
    if not main.is_file():
        load_config(main)                 # says it is missing, as before
    return _canal(main)


_VERTICAL: dict[str, tuple[float, bool]] = {}


def is_short(root: Path, folder: Path, channel: str = "") -> bool:
    """A Short: one made from a long video (<slug>-shortN, `shorts.of`), a `serie: short`, a vertical format, or a
    video of a vertical channel (its profile 1080x1920, like the rules thrillers)."""

    if re.search(r"-short\d+$", folder.name):
        return True
    cfg = _json_yaml(folder / "config.yaml")
    if (cfg.get("shorts") or {}).get("of") or str(cfg.get("serie") or "") == "short" or str(cfg.get("format") or "") == "short":
        return True
    video = cfg.get("video") or {}
    if video.get("height") and video.get("width"):
        return int(video["height"]) > int(video["width"])
    if not channel:
        return False
    path = root / "canales" / f"{channel}.yaml"
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return False
    hit = _VERTICAL.get(channel)
    if not hit or hit[0] != stamp:
        size = (_json_yaml(path).get("video") or {})
        hit = (stamp, int(size.get("height") or 1080) > int(size.get("width") or 1920))
        _VERTICAL[channel] = hit
    return hit[1]


def _json_yaml(path: Path) -> dict[str, Any]:
    try:
        return load_config(path) if path.is_file() else {}
    except Exception:
        return {}


def running(current: dict[str, Any] | None) -> dict[str, Any] | None:
    """current.json only while its process lives (a killed run leaves the file behind)."""

    if not current or current.get("ended"):          # a stage that stopped (error, waiting for quota)
        return None
    pid = current.get("pid")
    if not pid:
        return current
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return None
    except (PermissionError, OSError, ValueError):
        return current
    return current


def _thumb(out: Path) -> str | None:
    """The video's first thumbnail (out/<slug>/miniatura*.png or miniaturas/*), for its card in the studio."""

    if not out.is_dir():
        return None
    for pattern in ("miniatura*", "miniaturas/*", "miniaturas-ia/*"):
        found = sorted(p for p in out.glob(pattern) if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
        if found:
            return found[0].relative_to(out).as_posix()
    return None


# the seconds of each finished stage, kept by the file's size and time: Inicio read every stage file of every video
# each time it was built (a third of it)
_STAGE_SECONDS: dict[str, tuple[tuple[int, int], float]] = {}


def _stage_seconds(path: Path) -> float:
    try:
        stat = path.stat()
    except OSError:
        return 0.0
    key = (stat.st_mtime_ns, stat.st_size)
    hit = _STAGE_SECONDS.get(str(path))
    if hit and hit[0] == key:
        return hit[1]
    try:
        value = float((_json(path) or {}).get("seconds") or 0)
    except (TypeError, ValueError, AttributeError):         # a stage file that is not a map, or odd seconds
        value = 0.0
    _STAGE_SECONDS[str(path)] = (key, value)
    return value


def video_summary(root: Path, folder: Path, watch_state: dict[str, Any]) -> dict[str, Any]:
    slug = folder.name
    out, work = root / "out" / slug, root / "work" / slug
    current = running(_json(work / "current.json"))
    from .housekeeping import REMOVED, is_done, published

    done = is_done(root, slug)
    uploaded = published(root, slug)
    removed = _json(out / REMOVED)
    stages = sorted((work / ".stages").glob("*.json")) if (work / ".stages").is_dir() else []
    costs = _json(work / "costs.json") or {}
    failed = watch_state.get(slug)
    diag = _json(work / "diag.json") or {}
    from . import tts

    ready = (folder / "guion.txt").is_file() and ((folder / "voz.mp3").is_file() or tts.has_auto_voice(root, folder))
    # with the watcher running a failed video is not «error»: it goes back to the queue — now if the watcher never
    # tried it (an old failure), else after watch.retry_hours (or as soon as you change its files)
    retry_at = None
    queued_again = False
    held = (folder / HOLD).is_file()
    quota_wait = None                          # main.QUOTA_WAIT: the pilot waits for the API quota reset
    try:
        first, _, why = (folder / ".espera-cuota").read_text("utf-8").strip().partition("\n")
        until = float(first)
        if until > time.time():
            local = datetime.fromtimestamp(until, timezone.utc).astimezone()
            quota_wait = f"{why or 'cuota de la API de YouTube'} · hasta las {local:%H:%M}"
    except (OSError, ValueError):
        pass
    from . import sin_youtube

    if quota_wait is None and sin_youtube.waiting(root, slug):   # made without YouTube, short: waits for it (not a failure)
        problems = (_json(work / sin_youtube.STATE) or {}).get("problems") or []
        quota_wait = "espera a YouTube: " + "; ".join(problems)[:200]
    redo = (folder / REDO).is_file() and not held      # «Rehacer»: back in the queue although it has a final video
    waiting_quota = quota_wait is not None and not current   # the API's searches ran out: it waits, it did not fail
    if (ready and not done and not current and not held and not waiting_quota and (diag.get("error") or failed)
            and watcher_alive(root)):                          # done: an old error is history
        queued_again = True
        if failed and failed.get("at"):
            from . import reintentos

            retry_at = reintentos.retry_at(_watch_cfg(root), failed)
            if retry_at <= time.time() or failed.get("final"):   # a retired model: not retried by itself
                retry_at = None
    voice = None                               # GenAIPro in the background (tts.prepare_all)
    if not (folder / "voz.mp3").is_file() and (folder / "guion.txt").is_file():
        if tts.generating(folder):
            voice = "generando"
        elif (folder / tts.FAILED).is_file():
            voice = "error: " + str((_json(folder / tts.FAILED) or {}).get("error") or "falló")[:200]
    status = ("haciendo" if current else "en cola" if redo else "hecho" if done else "en pausa" if held
              else "en cola" if queued_again or (waiting_quota and ready)
              else "error" if failed or diag.get("error") else "en cola" if ready else "incompleto")
    if status == "incompleto" and _json_yaml(folder / "config.yaml").get("material_first"):
        status = "material primero"            # no script or voice yet by design: it goes on in its own page
    channel = _channel_of(root, folder)
    return {
        "slug": slug, "channel": channel, "status": status, "quotaWait": quota_wait, "short": is_short(root, folder, channel),
        "archived": any(part.startswith("_") for part in folder.relative_to(root / "materiales").parts),
        "stage": current, "stagesDone": len(stages), "costUsd": round(float(costs.get("totalUsd") or 0), 2),
        "error": None if done or current or queued_again else diag.get("error") or ((failed or {}).get("status") and "falló"),
        "lastError": (diag.get("error") or "falló") if queued_again else None,
        "voice": voice,
        "retryAt": time.strftime("%H:%M", time.localtime(retry_at)) if retry_at else None,
        "updated": max([p.stat().st_mtime for p in [folder, *(out.glob("*") if out.is_dir() else [])]]),
        "hasVideo": (out / "video-final.mp4").is_file(), "published": uploaded or None, "removed": removed,
        "thumb": _thumb(out),
        "title": _first_line(folder / "titulo.txt"),
        "minutes": round(sum(_stage_seconds(p) for p in stages) / 60),
    }


_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_LOCK = threading.Lock()


def cached(key: str, seconds: float, make: Any) -> Any:
    """`make()` at most once every `seconds` (the studio polls every 10-30 s from every open tab)."""

    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < seconds:
            return hit[1]
    value = make()
    with _CACHE_LOCK:
        _CACHE[key] = (time.monotonic(), value)
    return value


# Pages that take seconds to build on a busy server (the overview: 9.4 s with a few hundred videos): the last answer
# goes out at once and a new one is built in the background, one at a time. After a change (any POST but the
# editor's saves) the next request waits for the new one, so a video just created is never missing.
_LIVE: dict[str, dict[str, Any]] = {}
_LIVE_LOCK = threading.Lock()
# The request being answered got an old value while a new one is built: its answer says so (OLD_HEADER) and the page
# asks again a moment later. So an old answer can go out however old it is, instead of a page waiting for the server.
_ANSWER = threading.local()
OLD_HEADER = "X-Estudio-Anterior"
OLD_SECONDS = 20                       # younger than this it is not worth asking again
ASKED_SECONDS = 90                     # after a POST only the pages somebody looked at this lately are built at once


def _said_old() -> bool:
    return bool(getattr(_ANSWER, "old", False))


def _live_build(key: str, make: Any, done: threading.Event, signature: Any = None, rebuild: float = 0) -> None:
    try:
        sig = None
        if signature is not None:
            try:
                sig = signature()
            except Exception:                   # no signature: built again, as without one
                sig = None
            with _LIVE_LOCK:
                entry = _LIVE[key]
                if (sig is not None and entry["ok"] and entry.get("sig") == sig
                        and time.monotonic() - entry.get("built", 0.0) < rebuild):
                    entry.update(at=time.monotonic(), dirty=False)        # none of its files changed: kept
                    return
        _ANSWER.old = False
        value = make()
        with _LIVE_LOCK:
            # `again`: built from a list that was itself being rebuilt (studio_videos): the next request builds it again
            _LIVE[key].update(again=_said_old())
            _LIVE[key].update(at=time.monotonic(), built=time.monotonic(), value=value, ok=True, dirty=False, sig=sig)
    except Exception as e:                      # kept for the waiting request; the old answer stays for the rest
        with _LIVE_LOCK:
            _LIVE[key]["error"] = e
    finally:
        with _LIVE_LOCK:
            _LIVE[key]["job"] = None
        done.set()


def _live_start(key: str, make: Any, signature: Any = None, rebuild: float = 0) -> threading.Event:
    """The build running for `key`, or a new one (called with _LIVE_LOCK held)."""

    entry = _LIVE.setdefault(key, {"at": 0.0, "value": None, "ok": False, "dirty": False, "job": None})
    entry.update(make=make, signature=signature, rebuild=rebuild)
    if entry["job"] is None:
        entry["error"] = None
        entry["job"] = threading.Event()
        threading.Thread(target=_live_build, args=(key, make, entry["job"], signature, rebuild), daemon=True).start()
    return entry["job"]


def live(key: str, fresh: float, stale: float, make: Any, wait_on_change: bool = True, wait: float = 120) -> Any:
    """`make()`'s value: as is when younger than `fresh` s; the old one plus a rebuild in the background when younger
    than `stale` s; else (never built, too old, or changed by a POST) waiting for the rebuild. `wait_on_change=False`:
    after a POST too the old answer goes out while the new one is built (a page that takes 9-36 s on a busy server and
    shows nothing a POST of the same person needs to see at once: «Canales»). `wait`: at most that long, then the old
    answer if there is one (Inicio: up to 30 s after every POST on the loaded server)."""

    with _LIVE_LOCK:
        entry = _LIVE.get(key)
        age = time.monotonic() - entry["at"] if entry and entry["ok"] else None
        if entry:
            entry["asked"] = time.monotonic()
        if age is not None and entry["dirty"] and not wait_on_change and age < stale:
            _live_start(key, make)
            _ANSWER.old = True
            return entry["value"]
        if age is not None and not entry["dirty"]:
            if age < fresh and not entry.get("again"):
                return entry["value"]
            if age < stale:
                _live_start(key, make)
                _ANSWER.old = _said_old() or age >= OLD_SECONDS or bool(entry.get("again"))
                return entry["value"]
        job = _live_start(key, make)
        _LIVE[key]["asked"] = time.monotonic()
        first = age is None
    if not job.wait(120 if first else wait):
        _ANSWER.old = True
    with _LIVE_LOCK:
        entry = _LIVE[key]
        if not entry["ok"] and entry.get("error"):
            raise entry["error"]
        return entry["value"]


def live_changed() -> None:
    """Something changed (a POST): every live page is out of date and the next request waits for its rebuild. The
    ones on somebody's screen (asked for in the last ASKED_SECONDS) are rebuilt now; the rest when they are opened:
    building them all at once made the one you were waiting for slower."""

    with _LIVE_LOCK:
        for key, entry in _LIVE.items():
            if not entry["ok"]:
                continue
            entry["dirty"] = True
            if time.monotonic() - entry.get("asked", 0.0) < ASKED_SECONDS:
                _live_start(key, entry["make"], entry.get("signature"), entry.get("rebuild") or 0)


def kept(key: str, make: Any, signature: Any, check: float, rebuild: float, wait: float) -> Any:
    """`make()`'s value kept until `signature()` (the size and time of the files it is built from) changes. Every
    `check` s, and right after a POST, the signature is taken again in the background and the value rebuilt there
    only if it changed (or once it is `rebuild` s old). A request never waits for it, except the first one, and
    after a POST at most `wait` s (so what you just did shows when it is quick, and the old answer goes out when not).
    """

    with _LIVE_LOCK:
        entry = _LIVE.get(key)
        job = None
        if entry:
            entry["asked"] = time.monotonic()
        if entry and entry["ok"]:
            if entry["dirty"] or time.monotonic() - entry["at"] >= check:
                job = _live_start(key, make, signature, rebuild)
            if not entry["dirty"]:
                return entry["value"]
        else:
            job = _live_start(key, make, signature, rebuild)
        _LIVE[key]["asked"] = time.monotonic()
        first = not (entry and entry["ok"])
    if not job.wait(120 if first else wait):
        _ANSWER.old = True
    with _LIVE_LOCK:
        entry = _LIVE[key]
        if not entry["ok"] and entry.get("error"):
            raise entry["error"]
        return entry["value"]


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def videos_signature(root: Path) -> tuple[Any, ...]:
    """What agenda.videos is built from: size and time of each video's files, which runs are alive, the channel
    profiles and voices, the watcher's failures. Seconds of stat() on a busy server, never of reading."""

    from .context import VIDEO_FILES, video_folders

    rows: list[Any] = [_stamp(root / n) for n in ("config.yaml", "config.local.yaml", "out/_vigilar.json", "out/_voces.json")]
    rows += [(p.name, _stamp(p)) for p in sorted((root / "canales").glob("*.yaml"))]
    for folder in video_folders(root):
        slug, out, work = folder.name, root / "out" / folder.name, root / "work" / folder.name
        current = work / "current.json"
        rows.append((str(folder), _stamp(folder), _stamp(folder.parent / "config.yaml"),
                     *(_stamp(folder / n) for n in (*VIDEO_FILES, "config.yaml", ".en-espera")),
                     *(_stamp(out / n) for n in ("video-final.mp4", "publicado.json", "borrado.json", ".haciendo")),
                     _stamp(current), bool(running(_json(current))) if current.is_file() else False))
    return tuple(rows)


# the videos and their state, shared by the calendar, «Canales» and «Para subir» (agenda.videos: up to 41 s on the
# loaded server, 21-12): kept until one of their files changes, checked every 20 s in the background
VIDEOS_CHECK, VIDEOS_REBUILD, VIDEOS_WAIT = 20, 600, 3


def studio_videos(root: Path) -> list[dict[str, Any]]:
    from . import agenda

    listed = kept(f"videos:{root}", lambda: agenda.videos(root), lambda: videos_signature(root),
                  VIDEOS_CHECK, VIDEOS_REBUILD, VIDEOS_WAIT)
    return [dict(v) for v in listed or []]


def _first_line(path: Path) -> str:
    try:
        return path.read_text("utf-8", errors="replace").strip().splitlines()[0][:200] if path.is_file() else ""
    except (OSError, IndexError):
        return ""


SEARCH_STOP = set("""de la el en y a los las del que se por un una con no es su al lo como más pero sus le ya o este
sí porque esta entre cuando muy sin sobre también me hasta hay donde quien desde todo nos durante todos uno les ni
contra otros ese eso ante ellos e esto mí antes algunos qué unos yo otro otras otra él tanto esa estos mucho quienes
nada muchos cual poco ella estar estas algunas algo nosotros mi mis tú te ti tu tus ellas nosotras vosotros fue era
han ha sido son está están ser hace hizo años año vez veces después aquí allí así solo cada este esta""".split())


def _words(text: str) -> list[str]:
    import unicodedata

    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return [w for w in re.findall(r"[a-z0-9]+", plain) if len(w) > 2 and w not in SEARCH_STOP]


def search_videos(root: Path, query: str, limit: int = 20) -> dict[str, Any]:
    """«¿Ya lo hice?»: every video (also archived and uploaded) whose title, folder name or script matches. A few
    words look for those words; a pasted script (40+ words) is compared whole and gives a «parecido» percentage."""

    wanted = _words(query)
    if not wanted:
        return {"query": query, "results": []}
    whole = len(wanted) >= 40
    wanted_set = set(wanted)
    watch_state = _json(root / "out" / "_vigilar.json") or {}
    results = []
    for folder in video_folders(root):
        script_path = folder / "guion.txt"
        script = script_path.read_text("utf-8", errors="replace") if script_path.is_file() else ""
        title = _first_line(folder / "titulo.txt") or _first_line(root / "out" / folder.name / "youtube.txt")
        head = set(_words(f"{folder.name.replace('-', ' ')} {title}"))
        body = _words(script)
        if not body and not head:
            continue
        body_set = set(body)
        if whole:
            # distinctive words of both scripts in common (names, places, figures repeat across a topic), against
            # both sizes: over the smaller one alone, a 1-hour script (patiICE) «contained» any new script
            score = len(wanted_set & body_set) / max(1.0, (len(wanted_set) * len(body_set)) ** 0.5)
            if score < 0.25:
                continue
        else:
            hits = [w for w in wanted_set if w in head or w in body_set]
            if len(hits) < max(1, round(len(wanted_set) * 0.6)):
                continue
            score = (len(hits) + sum(w in head for w in wanted_set)) / (2 * len(wanted_set))
        # the snippet: the first script line with most of the words
        lines = [ln.strip() for ln in script.splitlines() if ln.strip()]
        best = max(lines, key=lambda ln: len(wanted_set & set(_words(ln))), default="")
        summary = video_summary(root, folder, watch_state)
        results.append({"slug": folder.name, "title": title, "channel": summary["channel"], "status": summary["status"],
                        "archived": summary["archived"], "published": summary["published"],
                        "score": round(score, 3), "snippet": best[:260]})
    results.sort(key=lambda r: -r["score"])
    return {"query": query, "whole": whole, "results": results[:limit], "ideas": [] if whole else search_ideas(root, wanted_set)}


def search_ideas(root: Path, wanted: set[str], limit: int = 10) -> list[dict[str, Any]]:
    """The ideas not made yet that match too: the board's, the saved ones (radar, niches) and today's news drafts."""

    from . import agenda, niche_ideas

    try:
        ideas = [(i, "tablero") for i in agenda.settings(root).get("ideas") or []] + \
                [(i, "idea guardada") for i in niche_ideas.saved(root)]
    except Exception:
        ideas = []
    out = []
    for idea, where in ideas:
        text = " ".join(str(idea.get(k) or "") for k in ("title", "note", "angle", "protagonist", "hook", "outline"))
        found = set(_words(text))
        hits = [w for w in wanted if w in found]
        if len(hits) < max(1, round(len(wanted) * 0.6)):
            continue
        out.append({"title": str(idea.get("title") or ""), "channel": str(idea.get("channel") or ""), "where": where,
                    "note": " ".join(str(idea.get("note") or idea.get("angle") or "").split())[:200],
                    "score": round(len(hits) / max(1, len(wanted)), 3)})
    out.sort(key=lambda i: -i["score"])
    return out[:limit]


def _youtube_blocked(root: Path) -> str | None:
    """The queue paused itself because YouTube blocks the connection (pipeline/ytpause.py): since when."""

    from . import ytpause

    state = ytpause.paused(root)
    return time.strftime("%H:%M", time.localtime(float(state.get("at") or 0))) if state else None


def _lock_alive(lock: Path) -> bool:
    """The queue lock exists AND its process is alive (a restart can leave it behind)."""

    from .locks import owner_alive

    try:
        return owner_alive(lock.read_text().split()[0])
    except (OSError, IndexError):
        return False


def overview(root: Path) -> dict[str, Any]:
    from . import budget, ytstats

    watch_state = _json(root / "out" / "_vigilar.json") or {}
    beat = root / "out" / "_vigilar.latido"
    alive = beat.is_file() and time.time() - beat.stat().st_mtime < 15 * 60
    from .context import VIDEO_FILES

    # a folder with nothing but a config.yaml (an empty channel folder like materiales/atletismo/) is not a video
    folders = [f for f in video_folders(root) if any((f / n).is_file() for n in VIDEO_FILES) or (root / "out" / f.name).is_dir()]
    videos = [video_summary(root, f, watch_state) for f in folders]
    videos.sort(key=lambda v: -v["updated"])
    config = RunContext.create("_web", root=root).config
    since = time.time() - 7 * 86400
    # every download of the week, line by line: minutes of reading on a busy server, so once every 5 minutes
    def youtube_stats() -> dict[str, Any] | None:
        rows = [r for p in (root / "work").glob("*/youtube_downloads.jsonl") for r in ytstats.read(p, since)]
        if not rows:
            return None
        day = time.time() - 86400                 # per proxy: the last 24 h (which PCs are on changes by day)
        return {**ytstats.summary(rows), "byProxy": ytstats.by_proxy([r for r in rows if float(r.get("ts") or 0) >= day])}

    youtube = cached(f"yt:{root}", 300, youtube_stats)
    queue_running = _lock_alive(root / "work" / ".cola.lock")
    return {
        "service": {"watching": alive, "paused": (root / "out" / "_pausa").is_file(), "queueRunning": queue_running,
                    "youtubeBlocked": _youtube_blocked(root),
                    "lastBeat": beat.read_text().strip() if beat.is_file() else None, "code": code_version(root)},
        # yours: a partner's videos count against their own caps (usuarios.py), not these
        "budget": {"today": budget.spent_today(root, ""), "limit": budget.limit(root, config),
                   "proxyGbToday": cached(f"proxyday:{root}", 60, lambda: budget.proxy_gb_today(root, "")),
                   "proxyGbLimit": budget.proxy_limit(root, config)},
        "videos": videos, "channels": channels(root), "channelKinds": channel_kinds(root), "formats": formats(root),
        "youtube": youtube,
    }


def code_version(root: Path) -> dict[str, str] | None:
    """The code the server has: last change and when (the studio shows it, so nobody needs SSH to check)."""

    import subprocess

    try:
        out = subprocess.run(["git", "log", "-1", "--format=%h%x09%cI%x09%s"], cwd=root, capture_output=True,
                             text=True, timeout=10).stdout.strip().split("\t")
    except (OSError, subprocess.SubprocessError):
        return None
    return {"id": out[0], "at": out[1], "what": out[2][:120]} if len(out) == 3 else None


def update_code(root: Path) -> dict[str, Any]:
    """«Actualizar ahora»: git pull without waiting the 2 minutes. With new code the studio restarts with it (the
    page reloads itself) and the queue is woken to take it before its next video."""

    before = (code_version(root) or {}).get("id")
    pulled = subprocess.run(["git", "pull", "--ff-only", "-q"], cwd=root, capture_output=True, text=True, timeout=120)
    kept: list[str] = []
    if pulled.returncode != 0 and "untracked working tree files would be overwritten" in pulled.stderr:
        # a file made here (a channel created in the studio) that the new code also brings: it is kept next to
        # it as <file>.antes-de-actualizar and the pull goes on (atletismo.yaml blocked the update)
        listing = pulled.stderr.split("overwritten by merge:", 1)[-1].split("Please move", 1)[0]
        for rel in (line.strip() for line in listing.splitlines() if line.strip()):
            target = (root / rel).resolve()
            if root.resolve() in target.parents and target.is_file():
                target.rename(target.with_name(target.name + ".antes-de-actualizar"))
                kept.append(rel)
        if kept:
            pulled = subprocess.run(["git", "pull", "--ff-only", "-q"], cwd=root, capture_output=True, text=True, timeout=120)
    if pulled.returncode != 0:
        raise ValueError(f"git pull no se pudo: {(pulled.stderr or pulled.stdout).strip()[-300:]}")
    now = code_version(root) or {}
    if now.get("id") == before:
        return {"ok": True, "changed": False, "message": f"Ya estaba al día: {now.get('what', '')}"}
    if watcher_alive(root):
        (root / "out" / "_despertar").write_text(time.strftime("%H:%M:%S"), encoding="utf-8")
        ask_retry(root, "_todos")
    threading.Timer(1.0, lambda: os.execv(sys.executable, [sys.executable, *sys.argv])).start()
    return {"ok": True, "changed": True, "message": f"Código nuevo: {now.get('what', '')}. El estudio se reinicia "
            "(unos segundos) y la cola lo coge antes de su próximo vídeo."
            + (f" Tus versiones de {', '.join(kept)} se guardaron como «….antes-de-actualizar»." if kept else "")}


def youtube_retry_now(root: Path) -> dict[str, Any]:
    """«Reintentar YouTube ahora»: you checked YouTube works again (private window at home): the pause for the block,
    the quarantine of every connection, the 72 h «only by the API» window and the videos waiting for the API quota
    are cleared, and the watcher looks at the queue at once. If YouTube still says «are you a bot», the first
    request puts it all back by itself."""

    from .context import RunContext, video_folders

    cache = RunContext.create("_youtube", root=root).cache_dir / "videos"
    removed = []
    for path in [root / "out" / "_pausa_youtube", root / "out" / "_vigilar.json",
                 *sorted(cache.glob(".ritmo*.cuarentena")), cache / ".ultimo-bloqueo",
                 *[d / ".espera-cuota" for d in video_folders(root)]]:
        if path.is_file():
            path.unlink()
            removed.append(path.name)
    (root / "out").mkdir(parents=True, exist_ok=True)
    (root / "out" / "_despertar").write_text("youtube", encoding="utf-8")
    return {"ok": True, "removed": removed,
            "message": "Listo: YouTube se vuelve a intentar ya. Si sale «no eres un bot», la cola se para sola otra vez."}


def restart_queue(root: Path) -> dict[str, Any]:
    """«Reiniciar la cola» from the phone: the watcher service starts again (a video being made resumes from its
    last finished stage). Only where the queue runs as the systemd service edit-vid3."""

    import shutil

    if not shutil.which("systemctl"):
        raise ValueError("Aquí la cola no es un servicio (systemctl): reiníciala a mano")
    done = subprocess.run(["systemctl", "restart", "edit-vid3"], capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise ValueError(f"No se pudo reiniciar: {(done.stderr or done.stdout).strip()[-200:]}")
    return {"ok": True, "message": "Cola reiniciada. Si estaba haciendo un vídeo, sigue desde la última etapa terminada."}


def for_claude(root: Path, slug: str) -> str:
    """Everything Claude needs to look at a video, in one text to paste in the chat (from the phone)."""

    detail = video_detail(root, slug)
    out = root / "out" / slug
    parts = [f"VÍDEO {slug} · {detail.get('channel')} · estado: {detail.get('status')} · {detail.get('costUsd')} $ · "
             f"{detail.get('minutes')} min"]
    if detail.get("error") or detail.get("lastError"):
        parts.append(f"ERROR: {detail.get('error') or detail.get('lastError')}")
    stages = " · ".join(f"{s['name']} {round((s.get('seconds') or 0) / 60, 1)} min" for s in (detail.get("stages") or []))
    if stages:
        parts.append(f"ETAPAS: {stages}")
    diagnosis = (out / "diagnostico.md").read_text("utf-8", errors="replace") if (out / "diagnostico.md").is_file() else ""
    if diagnosis:
        parts.append("DIAGNÓSTICO:\n" + diagnosis[:5000])
    log = detail.get("log") or ""
    if log:
        parts.append("ÚLTIMAS LÍNEAS DEL REGISTRO:\n" + "\n".join(log.splitlines()[-60:]))
    return "\n\n".join(parts)[:14000]


def audit_text(root: Path, slug: str) -> str | None:
    """scripts/auditoria.py's report (minute · narration · source · who chose it), to copy from the studio."""

    if not (root / "work" / slug / "timeline.json").is_file():
        return None
    import importlib.util

    spec = importlib.util.spec_from_file_location("auditoria", PROJECT_ROOT / "scripts" / "auditoria.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)                    # type: ignore[union-attr]
    module.ROOT = root
    return module.report(slug)


def source_runs(root: Path, slug: str) -> list[dict[str, Any]]:
    """Per source on screen, its longest unbroken run in seconds (pipeline/tope.py): what a claim can be matched with,
    now that the cap of a third-party clip is set per channel (content.max_third_party_seconds)."""

    from . import tope

    timeline = _json(root / "work" / slug / "timeline.json")
    return tope.longest_runs(timeline)[:40] if isinstance(timeline, dict) else []


def video_detail(root: Path, slug: str) -> dict[str, Any]:
    folder = find_video(root, slug)
    out, work = root / "out" / slug, root / "work" / slug
    if not folder.is_dir() and not out.is_dir():
        raise FileNotFoundError(slug)
    summary = video_summary(root, folder, _json(root / "out" / "_vigilar.json") or {})
    stages = []
    for marker in sorted((work / ".stages").glob("*.json"), key=lambda p: p.stat().st_mtime) if (work / ".stages").is_dir() else []:
        info = _json(marker) or {}
        stages.append({"name": marker.stem, "seconds": info.get("seconds"), "ram": info.get("ramPeakGb"),
                       "cpu": info.get("cpuPeak"), "at": info.get("completedAt")})
    log = out / "log.txt"
    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()) if out.is_dir() else []
    read = lambda name: (out / name).read_text("utf-8", errors="replace") if (out / name).is_file() else None  # noqa: E731
    from . import intentos

    return {
        **summary,
        "stages": stages,
        "log": log.read_text("utf-8", errors="replace")[-12000:] if log.is_file() else "",
        "diagnosis": read("diagnostico.md"), "factcheck": read("verificacion.md"), "youtubeTxt": read("youtube.txt"),
        "graphics": read("graficos.md"), "hook": read("gancho.md"), "retention": read("retencion.md"), "retentionData": _json(work / "retencion.json"), "rhythm": read("qa/ritmo.md"), "audit": audit_text(root, slug), "sources": source_runs(root, slug),
        "thumbnails": [f for f in files if f.startswith("miniaturas/") or re.match(r"miniatura", f)],
        "scenesPreview": "vista-previa.jpg" if "vista-previa.jpg" in files else "",
        "shorts": [f for f in files if f.startswith("shorts/") and f.endswith(".mp4")],
        "files": files,
        "preview": ensure_preview(root, slug) if summary.get("hasVideo") else False,
        "script": (folder / "guion.txt").read_text("utf-8", errors="replace")[:20000] if (folder / "guion.txt").is_file() else "",
        "format": _format_of(root, folder),
        "dubs": _dubs(root, slug),
        "youtube": _video_youtube(work),
        "costs": _costs_by_stage(root, slug),
        "attempts": intentos.load(work),           # every attempt: stage, error, time, dollars, proxy GB
        "material": video_material(root, slug) if folder.is_dir() else None,
        "punteria": _video_score(out),
        "modo": str(_json_yaml(folder / "config.yaml").get("modo") or "") if folder.is_dir() else "",   # the way in
    }


def _video_score(out: Path) -> dict[str, Any] | None:
    """The automatic reviewer's score of this video, if it has one (out/<vídeo>/revisor/revisor.json)."""

    data = _json(out / "revisor" / "revisor.json") or {}
    if data.get("skipped") or not data.get("shots"):
        return None
    flagged = len(data.get("flagged") or [])
    return {"flagged": flagged, "shots": data["shots"], "per100": round(100 * flagged / max(1, data["shots"]), 1),
            "asText": data.get("asText")}


def proxy_report(root: Path, days: float = 7.0) -> dict[str, Any]:
    """What the proxies carried in the last `days` (work/*/youtube_downloads.jsonl): per proxy, requests, success,
    errors by kind, sessions, GB, GB and $ per finished video, the most frequent error words; plus GB per day."""

    from . import ytstats
    from .housekeeping import is_done

    since = time.time() - days * 86400
    per_video = {p.parent.name: ytstats.read(p, since) for p in sorted((root / "work").glob("*/youtube_downloads.jsonl"))}
    per_video = {slug: rows for slug, rows in per_video.items() if rows}
    finished = {slug for slug in per_video if is_done(root, slug)}
    usd = ytstats._usd_per_gb(root)
    proxies = ytstats.proxy_summary(per_video, finished, usd)
    per_day: dict[str, float] = {}
    for rows in per_video.values():
        for row in rows:
            day = time.strftime("%Y-%m-%d", time.localtime(float(row.get("ts") or 0)))
            per_day[day] = per_day.get(day, 0.0) + int(row.get("proxy_bytes") or 0) / 1e9
    total_gb = round(sum(p["gb"] for p in proxies), 3)
    return {"days": days, "proxies": proxies, "usdPerGb": usd, "totalGb": total_gb, "usd": round(total_gb * usd, 2),
            "videos": len(per_video), "finished": len(finished),
            "gbPerFinished": round(total_gb / len(finished), 3) if finished else None,
            "perDay": [{"day": d, "gb": round(g, 3)} for d, g in sorted(per_day.items())]}


def _video_youtube(work: Path) -> dict[str, Any] | None:
    """This video's requests to YouTube (work/<slug>/youtube_downloads.jsonl): how many, how many failed and why,
    the GB the proxy carried and the most frequent error words, for the video page."""

    import time

    from . import ytstats

    everything = ytstats.read(work / "youtube_downloads.jsonl")
    if not everything:
        return None
    # the last two days, not the video's whole history: a video retried over a week carries thousands of requests
    # of proxies and bugs long gone (gym6.0: 11,064 requests at 4 %, of which 9,185 to a dead proxy)
    hours = 48
    rows = [r for r in everything if float(r.get("ts") or 0) >= time.time() - hours * 3600] or everything
    summary = ytstats.summary(rows)
    summary["hours"] = hours if len(rows) < len(everything) else None
    if len(rows) < len(everything):
        whole = ytstats.summary(everything)
        summary["allTime"] = {"requests": whole["requests"], "ok": whole["ok"], "proxy_gb": whole.get("proxy_gb", 0),
                              "files_ok": whole["files_ok"], "files": whole["files"]}
    details: dict[str, int] = {}
    for row in rows:
        if not row.get("ok") and row.get("detail"):
            text = re.sub(r"^yt-dlp [^:]+: (ERROR: )?", "", str(row["detail"]))[:140]
            details[text] = details.get(text, 0) + 1
    summary["details"] = sorted(details.items(), key=lambda kv: -kv[1])[:4]
    summary["proxy"] = sorted({str(r["proxy"]) for r in rows if r.get("proxy")})
    return summary


def _costs_by_stage(root: Path, slug: str) -> dict[str, float]:
    """API dollars per stage (work/<slug>/costs.json), for the video page's timeline."""

    out: dict[str, float] = {}
    for entry in (_json(root / "work" / slug / "costs.json") or {}).get("entries") or []:
        if isinstance(entry, dict):
            stage = str(entry.get("stage") or "")
            out[stage] = round(out.get(stage, 0.0) + float(entry.get("usd") or 0), 3)
    return out


def _dubs(root: Path, slug: str) -> list[dict[str, Any]]:
    try:
        from . import doblaje

        return doblaje.status(root, slug)
    except Exception:             # a video of a deleted channel, a broken config: no dubbing box
        return []


PREVIEW = "preview.mp4"           # in out/<vídeo>/: a light copy to watch in the studio (the phone, a slow line)
_PREVIEWS: set[str] = set()
_PREVIEW_LOCK = threading.Lock()


def preview_ready(out: Path) -> bool:
    from .previa import ready

    return ready(out)


def ensure_preview(root: Path, slug: str) -> bool:
    """The final video is 1080p at high quality (1-1.5 GB for 10 min): in the browser, above all on the phone, it
    stalls or fails. A 720p copy (~2 Mbit/s, ~150 MB, starts at once) is played once it exists (pipeline/previa.py).
    With the watcher running it makes it (the queue's service: the studio's ffmpeg beat the renders, 21-12) and this
    only asks for it; without one it is made here in the background as before. True when it is ready."""

    from . import previa

    out = root / "out" / slug
    final = out / "video-final.mp4"
    if not final.is_file() or preview_ready(out):
        return preview_ready(out)
    if watcher_alive(root):
        previa.request(root, slug)
        return False
    with _PREVIEW_LOCK:
        if _PREVIEWS:                              # one at a time here too
            return False
        _PREVIEWS.add(slug)

    def make() -> None:
        try:
            previa.make(root, slug)
        finally:
            with _PREVIEW_LOCK:
                _PREVIEWS.discard(slug)

    threading.Thread(target=make, name=f"preview-{slug}", daemon=True).start()
    return False


def _format_of(root: Path, folder: Path) -> dict[str, Any] | None:
    """The video's format: its own config.yaml, else the channel's; with the reason when it was chosen from the script."""

    from .formats import AUTO

    auto = _json(folder / AUTO) or {}
    own = _json_yaml(folder / "config.yaml").get("format")
    name = own or auto.get("channel") or _json_yaml(folder.parent / "config.yaml").get("format") or ""
    if not name:
        try:
            from .context import RunContext

            name = str(RunContext.create(folder.name, root=root).config.get("format") or "")
        except Exception:
            name = ""
    return {"name": name, "auto": bool(auto) and auto.get("format") == name, "why": auto.get("why") or ""} if name else None


CHANNEL = re.compile(r"^[a-z0-9][a-z0-9-]{1,30}$")


def _list(value: Any) -> list[str]:
    items = value if isinstance(value, list) else re.split(r"[,\n]", str(value or ""))
    return [str(v).strip() for v in items if str(v).strip()]


def create_channel(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """canales/<nombre>.yaml from the studio: what it is about, competitors, searches, the default format, and the
    look (colours, music, graphics) copied from an existing channel if chosen. Never overwrites a channel."""

    import yaml

    from .context import deep_merge

    name = str(body.get("name") or "").strip().lower()
    if not CHANNEL.match(name):
        raise ValueError("El nombre del canal: minúsculas, números y guiones (2-31), p. ej. «coches» o «historia-f1»")
    path = root / "canales" / f"{name}.yaml"
    if path.exists():
        raise ValueError(f"Ya existe el canal {name}")
    about = str(body.get("about") or "").strip()
    if len(about) < 15:
        raise ValueError("Describe de qué va el canal (una frase)")
    base = str(body.get("base") or "").strip()
    profile: dict[str, Any] = {}
    if base:
        if base not in channels(root):
            raise ValueError(f"No existe el canal {base}")
        profile = load_config(root / "canales" / f"{base}.yaml")
    ideas = {"about": f"un canal de YouTube en español de {about}" if not about.lower().startswith("un canal") else about,
             "my_channel": str(body.get("my_channel") or "").strip(),
             "competitors": _list(body.get("competitors")), "niches": _list(body.get("niches")) or [name]}
    if str(body.get("pattern") or "").strip():
        ideas["pattern"] = str(body["pattern"]).strip()
    profile = deep_merge(profile, {"ideas": ideas, "lab": {"queries": _list(body.get("queries")) or [about[:60]]}})
    profile.pop("series", None)                       # the base channel's series are its own
    fmt = str(body.get("format") or "").strip()
    if fmt:
        if fmt not in formats(root):
            raise ValueError(f"No existe el formato {fmt}")
        profile["format"] = fmt
    header = (f"# Canal «{name}», creado desde el estudio ({time.strftime('%d-%m-%Y')})"
              + (f" con el aspecto de «{base}»" if base else "") + ".\n"
              "# Se mezcla encima de config.yaml: aquí solo lo propio de este canal (format, brand, music, ideas…).\n\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header + yaml.safe_dump(profile, allow_unicode=True, sort_keys=False, width=110), encoding="utf-8")
    group = root / "materiales" / name
    group.mkdir(parents=True, exist_ok=True)
    if not (group / "config.yaml").exists():
        (group / "config.yaml").write_text(f"canal: {name}\n", encoding="utf-8")
    return {"channel": name}


def _plain(value: Any, what: str) -> str:
    """A short form value with no control characters (it ends up in a config file)."""

    text = str(value or "").strip()
    if any(ord(c) < 32 or ord(c) == 127 for c in text) or len(text) > 80:
        raise ValueError(f"{what} no válido")
    return text


def create_video(root: Path, body: dict[str, Any], who: str = "") -> dict[str, Any]:
    """A new video from the studio. Its config.yaml is written as data (never pasted text): only a known format,
    a series of its channel, the way in, the language and the languages not to dub. `who`: the partner who made it
    (kept as `creado_por`; the protected settings never apply from such a video's config, context.PROTECTED)."""

    import yaml

    from .context import channel_profile

    name = str(body.get("name") or "").strip()
    channel = str(body.get("channel") or "").strip()
    if not NAME.match(name):
        raise ValueError("El nombre solo puede llevar letras, números, puntos, guiones y _ (sin espacios)")
    if channel and channel not in channels(root):
        raise ValueError(f"No existe el canal {channel}")
    settings: dict[str, Any] = {}
    fmt = _plain(body.get("format"), "Formato")
    if fmt:
        if fmt not in formats(root):
            raise ValueError(f"No existe el formato {fmt}")
        settings["format"] = fmt
    serie = _plain(body.get("serie"), "Serie")
    if serie:
        owner = channel or str(load_config(root / "config.yaml").get("canal") or "")
        catalog = (channel_profile(root, owner).get("series") if owner else None) \
            or load_config(root / "config.yaml").get("series") or {}
        if serie not in catalog:
            raise ValueError(f"El canal {owner or '(ninguno)'} no tiene la serie {serie}")
        settings["serie"] = serie
    if any(f.name == name for f in video_folders(root)):
        raise ValueError(f"Ya hay un vídeo llamado {name}")
    lang = str(body.get("language") or "es").strip()
    if lang not in ("es", "en", "pt", "fr", "it", "de"):
        raise ValueError(f"Idioma desconocido: {lang}")
    from .tts import clean_script

    script = clean_script(str(body.get("script") or "")).strip()     # «[CAPÍTULO 1 — …]» → «## …», notes out
    if len(script) < 200:
        raise ValueError("El guion es demasiado corto")
    opening = None
    if isinstance(body.get("opening"), dict) and body["opening"].get("candidate"):   # the opening clip you chose
        from . import apertura

        chosen = body["opening"]
        opening = apertura.choice(chosen["candidate"], apertura._seconds(chosen.get("start")), apertura._seconds(chosen.get("end")),
                                  subtitles=chosen.get("subtitles") is not False, credit=str(chosen.get("credit") or ""))
        upload = root / "out" / "_tareas" / f"apertura-{opening['file']}.mp4" if opening.get("file") else None
        if upload is not None and not upload.is_file():
            raise ValueError("El vídeo subido para la apertura ya no está: vuelve a subirlo y buscar")
    folder = root / "materiales" / channel / name if channel else root / "materiales" / name
    if channel:
        group = root / "materiales" / channel
        group.mkdir(parents=True, exist_ok=True)
        if not (group / "config.yaml").is_file():
            (group / "config.yaml").write_text(f"canal: {channel}\n", encoding="utf-8")
    folder.mkdir(parents=True, exist_ok=False)
    if body.get("hold"):                   # your clips are still on their way: the queue waits for them (unhold after)
        (folder / HOLD).write_text("subiendo el material de partida\n", encoding="utf-8")
    (folder / "guion.txt").write_text(script + "\n", encoding="utf-8")
    if str(body.get("title") or "").strip():
        (folder / "titulo.txt").write_text(str(body["title"]).strip() + "\n", encoding="utf-8")
    if str(body.get("references") or "").strip():         # «Enlaces de referencia»: what the script was written from
        (folder / "referencias.txt").write_text(str(body["references"]).strip() + "\n", encoding="utf-8")
    if str(body.get("scenes") or "").strip():             # the scene list for a simulation video (simulacion.DIRECTOR)
        (folder / "escenas.txt").write_text(str(body["scenes"]).strip() + "\n", encoding="utf-8")
    if opening:
        if opening.get("file"):                            # your uploaded video goes with the video's materials
            shutil.move(str(root / "out" / "_tareas" / f"apertura-{opening['file']}.mp4"), str(folder / "apertura.mp4"))
            opening["file"] = "apertura.mp4"
        (folder / "apertura.json").write_text(json.dumps(opening, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if isinstance(body.get("idea"), dict):                 # made from a radar idea: the brief next to the script
        from .niche_ideas import brief

        (folder / "idea.md").write_text(brief(body["idea"]), encoding="utf-8")
        from .radar_formatos import ORIGIN, origin_of

        if (origin := origin_of(root, str(body["idea"].get("id") or ""))):      # «Copiar formato»: to compare them later
            (folder / ORIGIN).write_text(json.dumps(origin, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if str(body.get("modo") or "") in ("guion", "titulo"):  # the way in, kept: «Experimentos» compares the ways
        settings["modo"] = str(body["modo"])
    if lang != "es":                       # a video made directly in another language: its voice, texts and titles
        settings["align"] = {"language": lang}
    if isinstance(body.get("dub"), list):                  # a simulation channel: the languages you UNticked
        from . import doblaje

        ticked = [str(l) for l in body["dub"]]
        offered = [o["lang"] for o in doblaje.options(root, str(body.get("channel") or "")) if o.get("voice")]
        skip = [l for l in offered if l not in ticked]         # one without a voice yet is dubbed once it has one
        if skip:
            settings["dub_skip"] = skip
    if who:
        settings["creado_por"] = who
    if settings:
        (folder / "config.yaml").write_text(yaml.safe_dump(settings, allow_unicode=True, sort_keys=False),
                                            encoding="utf-8")
    if isinstance(body.get("material"), dict):             # material de partida (pipeline/material.py)
        from . import material

        given = body["material"]
        videos, refs = material.video_ids(given.get("videos") or ""), material.channel_refs(given.get("channels") or "")
        if videos or refs:
            material.save(folder, videos=videos, channels=refs)
        if refs and given.get("saveChannels") and channel:           # «for every video of the channel»
            shared = material.read(root / "materiales" / channel)
            material.save(root / "materiales" / channel, channels=[*shared["channels"], *refs])
    wake_watcher(root)                     # a video with its voice (or an automatic one) starts now, not in 5 min
    return {"slug": name, "folder": str(folder.relative_to(root))}


MAX_CLIP_UPLOAD = 4 * 1024 ** 3            # an own clip (material de partida): a recorded game session can be big


def save_clip(root: Path, slug: str, name: str, tags: str, stream: Any, length: int) -> dict[str, Any]:
    """One of your own clips for a video's material de partida, streamed to materiales/<vídeo>/material/<name>
    (never whole in memory), with its tags in material.json."""

    from . import material

    folder = find_video(root, slug)
    if not folder.is_dir():
        raise FileNotFoundError(slug)
    if length <= 0:
        raise ValueError("El archivo está vacío")
    if length > MAX_CLIP_UPLOAD:
        raise ValueError(f"El clip pesa más de {MAX_CLIP_UPLOAD // 1024 ** 3} GB: recórtalo o súbelo en partes")
    if shutil.disk_usage(folder).free < length + 2 * 1024 ** 3:
        raise ValueError("No queda espacio en el disco del servidor para ese clip")
    clean = material.clip_name(name)
    target = folder / material.CLIPS_DIR / clean
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".subiendo")
    left = length
    with partial.open("wb") as f:
        while left > 0:
            chunk = stream.read(min(left, 1 << 20))
            if not chunk:
                break
            f.write(chunk)
            left -= len(chunk)
    if left > 0:
        partial.unlink(missing_ok=True)
        raise ValueError("La subida se cortó: vuelve a intentarlo")
    partial.replace(target)
    material.save(folder, clips={clean: tags})
    return {"ok": True, "file": clean, "bytes": target.stat().st_size}


def video_material(root: Path, slug: str) -> dict[str, Any]:
    """A video's material de partida for its page: its links, channels and clips, and what its channel saved."""

    from . import material

    folder = find_video(root, slug)
    own = material.read(folder)
    clips_dir = folder / material.CLIPS_DIR
    files = sorted(p for p in clips_dir.iterdir() if p.suffix.lower() in material.VIDEO_EXTENSIONS) if clips_dir.is_dir() else []
    group = folder.parent
    shared = material.read(group) if group.name != "materiales" else {"videos": [], "channels": [], "clips": {}}
    return {"videos": own["videos"], "channels": own["channels"],
            "clips": [{"name": p.name, "tags": own["clips"].get(p.name, ""), "mb": round(p.stat().st_size / 1e6, 1)}
                      for p in files],
            "channelSaved": {"videos": shared["videos"], "channels": shared["channels"]}}


def set_material(root: Path, slug: str, body: dict[str, Any]) -> dict[str, Any]:
    """Change a video's material: links and channels as given, the tags of its clips, clips removed. The search uses it
    the next time the video is made from «Buscar material» (the material is part of that stage's fingerprint)."""

    from . import material

    folder = find_video(root, slug)
    if not folder.is_dir():
        raise FileNotFoundError(slug)
    for name in body.get("remove") or []:
        clean = Path(str(name)).name
        (folder / material.CLIPS_DIR / clean).unlink(missing_ok=True)
        data = material.read(folder)
        data["clips"].pop(clean, None)
        (folder / material.FILE).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    material.save(folder, videos=body.get("videos") if "videos" in body else None,
                  channels=body.get("channels") if "channels" in body else None,
                  clips={str(k): str(v) for k, v in (body.get("tags") or {}).items()} or None)
    channel = video_channel(root, slug)
    refs = material.channel_refs(body.get("channels") or "")
    if refs and body.get("saveChannels") and channel:
        shared = material.read(root / "materiales" / channel)
        material.save(root / "materiales" / channel, channels=[*shared["channels"], *refs])
    return video_material(root, slug)


def punteria(root: Path, mine: list[str] | None = None) -> dict[str, Any]:
    """«Puntería»: the automatic reviewer's score of every video that has one (out/<vídeo>/revisor/revisor.json: the
    queue's `revisor.nota` or `revisor.enabled`, or `python -m pipeline.revisor`), per channel, oldest first, with the
    average of the last five. Shots flagged per 100 with a picture, and the shots that ended as text."""

    from .revisor import PROBLEMS, screen_measures

    rows: list[dict[str, Any]] = []

    def measured(slug: str) -> dict[str, Any]:
        """The screen measures from the video's own edit (every video, not only the reviewed ones: 27-11)."""

        timeline = _json(root / "work" / slug / "timeline.json")
        return screen_measures(timeline) if isinstance(timeline, dict) else {}

    for path in (root / "out").glob("*/revisor/revisor.json") if (root / "out").is_dir() else []:
        data = _json(path) or {}
        if data.get("skipped") or not data.get("shots"):
            continue
        slug = path.parent.parent.name
        channel = video_channel(root, slug) or "—"
        if mine is not None and channel not in mine:
            continue
        counts: dict[str, int] = {}
        for row in data.get("flagged") or []:
            counts[row.get("problem", "?")] = counts.get(row.get("problem", "?"), 0) + 1
        rows.append({"slug": slug, "channel": channel, "at": time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime)),
                     "shots": data["shots"], "flagged": len(data.get("flagged") or []),
                     "per100": round(100 * len(data.get("flagged") or []) / max(1, data["shots"]), 1),
                     "asText": data.get("asText"), "before": data.get("before"), "sentBack": data.get("sentBack"),
                     "textShare": data.get("textShare"), "firstImage": data.get("firstImage"),
                     "sourcesPerMinute": data.get("sourcesPerMinute"), "functions": data.get("functions"),
                     "mode": data.get("mode") or "informe", "counts": counts, "usd": data.get("usd", 0),
                     **measured(slug)})
    reviewed = {r["slug"] for r in rows}
    for path in (root / "work").glob("*/timeline.json") if (root / "work").is_dir() else []:
        slug = path.parent.name
        if slug in reviewed or slug.startswith("_"):
            continue
        channel = video_channel(root, slug)
        if channel is None or (mine is not None and channel not in mine):
            continue
        timeline = _json(path)
        if not isinstance(timeline, dict):
            continue
        rows.append({"slug": slug, "channel": channel or "—",
                     "at": time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime)),
                     "shots": len(timeline.get("shots") or []), "flagged": None, "per100": None, "asText": None,
                     "counts": {}, "usd": 0, **screen_measures(timeline)})
    rows.sort(key=lambda r: r["at"])
    channels_out: dict[str, dict[str, Any]] = {}
    for r in rows:
        entry = channels_out.setdefault(r["channel"], {"channel": r["channel"], "videos": []})
        entry["videos"].append(r)
    from .medir_video import channel_reference, measure

    for entry in channels_out.values():
        scored = [v for v in entry["videos"] if v.get("per100") is not None]
        last = entry["videos"][-5:]
        entry["recent"] = round(sum(v["per100"] for v in scored[-5:]) / len(scored[-5:]), 1) if scored else None
        entry["first"] = scored[0]["per100"] if scored else None
        # objetivo-videos-referencia.md: the channel's reference (referencias/canales/<canal>/, measured beforehand
        # with python -m pipeline.medir_video --referencias) beside our last video, measured from its edit
        entry["reference"] = channel_reference(root, entry["channel"])
        if entry["reference"]:
            try:
                entry["ours"] = {"slug": last[-1]["slug"], **measure(root, last[-1]["slug"])}
            except (OSError, ValueError):
                entry["ours"] = None
    return {"channels": sorted(channels_out.values(), key=lambda e: e["channel"]), "problems": PROBLEMS,
            "videos": len(rows), "scored": len(reviewed)}


def channel_material(root: Path, channel: str) -> dict[str, Any]:
    """What a channel has saved for every video (materiales/<canal>/material.json)."""

    from . import material

    if channel not in channels(root):
        raise FileNotFoundError(channel)
    return material.read(root / "materiales" / channel)


def wake_watcher(root: Path) -> None:
    """The watcher looks at the queue now instead of at its next 5-minute round (main.WAKE)."""

    try:
        (root / "out").mkdir(parents=True, exist_ok=True)
        (root / "out" / "_despertar").write_text(time.strftime("%H:%M:%S"), encoding="utf-8")
    except OSError:
        pass


VOICE_DERIVED = ("voz.sin-pausas.mp3", "voz.palabras.json", "voz.error.json")   # made from the voice before
OLD_VOICES = "voces-anteriores"
KEEP_OLD_VOICES = 3


def _put_old_voice_away(folder: Path) -> None:
    """The voice being replaced (as you gave it: voz.original.mp3 if the pause cut made one) goes to
    voces-anteriores/ (the last KEEP_OLD_VOICES), with its GenAIPro record; what was made from it goes."""

    given = folder / "voz.original.mp3" if (folder / "voz.original.mp3").is_file() else folder / "voz.mp3"
    if given.is_file():
        store = folder / OLD_VOICES
        store.mkdir(exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(given, store / f"voz-{stamp}.mp3")
        if (folder / "voz.genaipro.json").is_file():
            (folder / "voz.genaipro.json").replace(store / f"voz-{stamp}.genaipro.json")
        for old in sorted(store.glob("voz-*.mp3"))[:-KEEP_OLD_VOICES]:
            old.unlink(missing_ok=True)
            old.with_suffix(".genaipro.json").unlink(missing_ok=True)
    (folder / "voz.genaipro.json").unlink(missing_ok=True)      # this voice is not the program's synthetic one
    for name in VOICE_DERIVED:
        (folder / name).unlink(missing_ok=True)


def save_voice(root: Path, slug: str, data: bytes) -> dict[str, Any]:
    """Your voice, uploaded from the studio: voz.mp3 and its untouched copy voz.original.mp3 (the pause cut works
    from it); the voice it replaces is kept in voces-anteriores/."""

    folder = find_video(root, slug)
    if not folder.is_dir():
        raise FileNotFoundError(slug)
    if len(data) < 10_000:
        raise ValueError("El audio está vacío o incompleto")
    tmp = folder / "voz.subiendo"
    tmp.write_bytes(data)
    _put_old_voice_away(folder)
    if data[:3] != b"ID3" and data[:2] not in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        # not an mp3 (wav, m4a…): convert, the pipeline reads voz.mp3
        done = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(tmp), "-c:a", "libmp3lame", "-q:a", "2",
                               str(folder / "voz.mp3")], capture_output=True, text=True)
        tmp.unlink(missing_ok=True)
        if done.returncode != 0:
            raise ValueError(f"No entiendo ese audio: {done.stderr.strip()[-200:]}")
    else:
        tmp.replace(folder / "voz.mp3")
    shutil.copy2(folder / "voz.mp3", folder / "voz.original.mp3")   # the copy of THIS voice, before any cut
    wake_watcher(root)                     # the voice was all it was waiting for
    return {"ok": True, "bytes": (folder / "voz.mp3").stat().st_size}


_RETRY: dict[str, tuple[float, Any]] = {}


def _watch_cfg(root: Path) -> dict[str, Any]:
    """watch: (retry_now, retry_minutes, retry_hours), read at most once a minute."""

    cached = _RETRY.get(f"cfg:{root}")
    if cached and time.time() - cached[0] < 60:
        return cached[1]
    try:
        cfg = dict(RunContext.create("_web", root=root).section("watch") or {})
    except Exception:
        cfg = {}
    _RETRY[f"cfg:{root}"] = (time.time(), cfg)
    return cfg


def _retry_hours(root: Path) -> float:
    """watch.retry_hours (6), read at most once a minute."""

    cached = _RETRY.get(str(root))
    if cached and time.time() - cached[0] < 60:
        return cached[1]
    try:
        hours = float(RunContext.create("_web", root=root).section("watch").get("retry_hours", 6))
    except Exception:
        hours = 6.0
    _RETRY[str(root)] = (time.time(), hours)
    return hours


def watcher_alive(root: Path) -> bool:
    beat = root / "out" / "_vigilar.latido"
    return beat.is_file() and time.time() - beat.stat().st_mtime < 15 * 60 and not (root / "out" / "_pausa").is_file()


RETRY_DIR = "out/_reintentar"          # «Reintentar» while a round goes on: main.run_parallel takes it again then


def ask_retry(root: Path, slug: str) -> None:
    folder = root / RETRY_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / slug).write_text(time.strftime("%H:%M:%S"), encoding="utf-8")


def retry(root: Path, slug: str) -> dict[str, Any]:
    """«Reintentar» / «Hacer ahora»: with the watcher running, it takes the video on its next round; without it,
    the studio starts the video itself in the background (it survives closing the SSH window)."""

    find_video(root, slug)
    if running(_json(root / "work" / slug / "current.json")):
        raise ValueError("Este vídeo ya se está haciendo")
    from .fileio import update_json

    # the same lock the queue writes each result with (main.watch → on_result): neither loses the other's change
    update_json(root / "out" / "_vigilar.json",
                lambda state: {k: v for k, v in (state if isinstance(state, dict) else {}).items() if k != slug}, {})
    if watcher_alive(root):
        ask_retry(root, slug)
        return {"ok": True, "message": "El vigilante lo vuelve a intentar en su próxima vuelta (unos minutos)."}
    background(root, f"video-{slug}", [f"--slug={slug}"])
    return {"ok": True, "started": True, "message": "En marcha desde el estudio: sigue avanzando aunque cierres todo."}


def retry_all(root: Path) -> dict[str, Any]:
    """«Reintentar todos ahora»: every failed video back in the queue at once, without waiting for its retry time."""

    path = root / "out" / "_vigilar.json"
    state = _json(path) or {}
    count = len(state)
    from . import tts
    from .context import video_folders

    for folder in video_folders(root):                 # a voice GenAIPro failed: try it now too, not in 30 min
        (folder / tts.FAILED).unlink(missing_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")
    if watcher_alive(root):
        (root / "out" / "_despertar").write_text(time.strftime("%H:%M:%S"), encoding="utf-8")
        ask_retry(root, "_todos")
        return {"ok": True, "count": count, "message": f"{count} vídeo(s) de vuelta a la cola: el vigilante empieza ya."}
    if _lock_alive(root / "work" / ".cola.lock"):
        return {"ok": True, "count": count, "message": "Hay una cola en marcha: los hará al acabar la actual."}
    start_queue(root)
    return {"ok": True, "count": count, "started": True, "message": "Cola en marcha desde el estudio."}


def download_name(root: Path, path: Path) -> str:
    """«pati12 - El caso Valieva.mp4» instead of «video-final.mp4»: many downloaded at once, each says which it is
    (the folder name first, then its title; shorts and other files keep their name after the folder's)."""

    parts = path.parts
    top = next((i for i in range(len(parts) - 2, -1, -1) if parts[i] in ("out", "materiales")), None)
    if top is None or top + 1 >= len(parts) - 1:
        return path.name
    slug = parts[top + 1]                      # out/<slug>/…, materiales/<slug>/… (also materiales/<canal>/<slug>)
    if parts[top] == "materiales" and top + 2 < len(parts) - 1:
        slug = parts[top + 2]
    title = ""
    try:
        title = (find_video(root, slug) / "titulo.txt").read_text("utf-8").strip().splitlines()[0]
    except (OSError, IndexError):
        pass
    clean = lambda text: " ".join(re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", text).split()).strip(" .")[:120]   # noqa: E731
    if path.name == "video-final.mp4":
        return f"{slug} - {clean(title)}.mp4" if title else f"{slug}.mp4"
    return f"{slug} - {path.name}"


HOLD = ".en-espera"        # = main.HOLD: the queue skips the video while this file is in its folder
REDO = ".rehacer"          # = main.REDO: a finished video made again from these stages


def redo(root: Path, slug: str, stages: list[str]) -> dict[str, Any]:
    """«Rehacer»: a finished video goes back to the queue and is made again from `stages` (planner by default); the
    final video it had stays until the new one replaces it."""

    from .runner import STAGE_NAMES

    chosen = [s for s in stages if s in STAGE_NAMES] or ["planner"]
    if running(_json(root / "work" / slug / "current.json")):
        raise ValueError("Este vídeo se está haciendo ahora: espera a que termine o páralo")
    (find_video(root, slug) / REDO).write_text("\n".join(chosen) + "\n", encoding="utf-8")
    state_path = root / "out" / "_vigilar.json"                 # a failed one goes now, not in 6 hours
    if (state := _json(state_path)) and slug in state:
        state.pop(slug)
        state_path.write_text(json.dumps(state, indent=1), encoding="utf-8")
    if watcher_alive(root):
        (root / "out" / "_despertar").write_text(time.strftime("%H:%M:%S"), encoding="utf-8")
        ask_retry(root, "_todos")
    return {"ok": True, "message": f"En la cola para rehacerse desde «{chosen[0]}». El vídeo actual sigue hasta que salga el nuevo."}


def hold(root: Path, slug: str, on: bool = True) -> dict[str, Any]:
    """«Quitar de la cola» / «Volver a la cola»: nothing is deleted, the video just waits."""

    marker = find_video(root, slug) / HOLD
    if on:
        marker.write_text(time.strftime("%Y-%m-%dT%H:%M:%S"), encoding="utf-8")
        return {"ok": True, "message": "Fuera de la cola: no se hará hasta que pulses «Volver a la cola»."}
    marker.unlink(missing_ok=True)
    if watcher_alive(root):
        (root / "out" / "_despertar").write_text(time.strftime("%H:%M:%S"), encoding="utf-8")
        ask_retry(root, "_todos")
    return {"ok": True, "message": "De vuelta en la cola."}


def stop(root: Path, slug: str) -> dict[str, Any]:
    """«Parar»: the video being made stops now and leaves the queue. What it finished stays (it resumes from there
    with «Volver a la cola»). With the watcher as a service, the watcher restarts itself in about a minute."""

    import signal

    current = running(_json(root / "work" / slug / "current.json"))
    hold(root, slug, True)
    if not current or not current.get("pid"):
        return {"ok": True, "message": "No se estaba haciendo: queda fuera de la cola."}
    try:
        os.kill(int(current["pid"]), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, ValueError) as error:
        return {"ok": False, "message": f"No se pudo parar ({type(error).__name__}); queda fuera de la cola igualmente."}
    return {"ok": True, "message": "Parado y fuera de la cola. La cola sigue con el siguiente en un minuto."}


def partner_channels(root: Path) -> set[str]:
    """The channels a partner has: you never see their videos in your own lists (they see them in theirs)."""

    from . import usuarios

    return set(usuarios.owners(root))


def without_partners(root: Path, data: dict[str, Any]) -> dict[str, Any]:
    """Your Inicio, Vídeos and channel picker: the overview without the partners' channels and videos."""

    theirs = partner_channels(root)
    if not theirs:
        return data
    return {**data, "videos": [v for v in data["videos"] if v.get("channel") not in theirs],
            "channels": [c for c in data["channels"] if c not in theirs],
            "channelKinds": {k: v for k, v in data["channelKinds"].items() if k not in theirs}}


DISCARDED = "_descartados"


def discard(root: Path, slugs: list[str]) -> dict[str, Any]:
    """«Descartar» from «Para subir»: videos you will never upload. The folder goes to materiales/_descartados/ (the
    script stays, nothing is made again) and its heavy files go: the final video, the shorts, the work folder."""

    done, skipped, freed = [], [], 0
    for slug in dict.fromkeys(str(s) for s in slugs):
        if not re.fullmatch(r"[A-Za-z0-9._-]+", slug) or slug.startswith(("_", ".")):
            skipped.append(slug)
            continue
        if running(_json(root / "work" / slug / "current.json")):
            skipped.append(slug)                   # being made right now: «Parar» first
            continue
        folder = find_video(root, slug)
        if not folder.is_dir():
            skipped.append(slug)
            continue
        target = root / "materiales" / DISCARDED / slug
        if target.exists():
            target = target.with_name(f"{slug}-{int(time.time())}")
        target.parent.mkdir(parents=True, exist_ok=True)
        folder.rename(target)
        for heavy in (root / "out" / slug, root / "work" / slug):
            if heavy.is_dir():
                freed += sum(f.stat().st_size for f in heavy.rglob("*") if f.is_file())
                shutil.rmtree(heavy, ignore_errors=True)
        done.append(slug)
    return {"ok": True, "discarded": done, "skipped": skipped, "gb": round(freed / 1e9, 2)}


def archive(root: Path, slug: str) -> dict[str, Any]:
    """Out of the queue for good: materiales/_hechos/<slug>."""

    if running(_json(root / "work" / slug / "current.json")):
        return {"ok": False, "message": "Se está haciendo ahora: pulsa «Parar» primero y luego quítalo de la lista."}
    folder = find_video(root, slug)
    target = root / "materiales" / "_hechos" / slug
    target.parent.mkdir(parents=True, exist_ok=True)
    folder.rename(target)
    return {"ok": True}


def settings(root: Path, body: dict[str, Any] | None = None) -> dict[str, Any]:
    from . import budget

    path = root / "out" / "_ajustes.json"
    current = budget.settings(root)
    if body is not None:
        if "daily_usd" in body:
            current["daily_usd"] = max(0.0, float(body["daily_usd"] or 0))
        if "per_video_usd" in body:
            current["per_video_usd"] = max(0.0, float(body["per_video_usd"] or 0))
        if "proxy_gb_per_day" in body:
            current["proxy_gb_per_day"] = max(0.0, float(body["proxy_gb_per_day"] or 0))
        if "server_usd_month" in body:                     # what the server costs a month: split by hours of work
            current["server_usd_month"] = max(0.0, float(body["server_usd_month"] or 0))
        if isinstance(body.get("my_channels"), dict):        # merged: an empty value removes that channel's entry
            mine = dict(current.get("my_channels") or {})
            for k, v in body["my_channels"].items():
                if k in channels(root):
                    if str(v).strip():
                        mine[str(k)] = str(v).strip()
                    else:
                        mine.pop(str(k), None)
            current["my_channels"] = mine
        if isinstance(body.get("channel_priority"), list):   # the queue makes these channels' videos first, in order
            known = channels(root)
            current["channel_priority"] = [str(c) for c in dict.fromkeys(body["channel_priority"]) if str(c) in known]
        if "proxy_gb" in body:                               # a proxy top-up: GB bought and the day (Estado del servidor)
            current["proxy_gb"] = max(0.0, float(body["proxy_gb"] or 0))
            current["proxy_since"] = str(body.get("proxy_since") or datetime.now().date().isoformat())[:10]
            datetime.fromisoformat(current["proxy_since"])
            with _CACHE_LOCK:
                _CACHE.pop(f"servidor:{root}", None)             # «Estado del servidor» shows the top-up at once
        if "paused" in body:
            flag = root / "out" / "_pausa"
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text("pausa") if body["paused"] else flag.unlink(missing_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, indent=1), encoding="utf-8")
    from .mychannel import handle_for

    mine = {c: handle_for(root, c) for c in channels(root)}
    return {**current, "paused": (root / "out" / "_pausa").is_file(), "channels": channels(root), "myChannels": mine}


_JOBS: dict[str, subprocess.Popen] = {}
_OWNERS: dict[str, str] = {}            # job name → the partner who started it ("" you)
_PERSON = threading.local()             # who sent the request this thread is answering (set in do_POST)


def background(root: Path, name: str, args: list[str]) -> dict[str, Any]:
    """`python main.py <args>` in the background, one per name; its output in out/_tareas/<name>.log. Every value goes
    glued to its option (`--opción=valor`). A partner: one job of each kind at a time and `socios.trabajos_dia`."""

    from . import limites

    limites.check_args(args)
    job = _JOBS.get(name)
    if job is not None and job.poll() is None:
        return {"ok": True, "running": True, "already": True}
    who = str(getattr(_PERSON, "who", "") or "")
    if who:
        theirs = [limites.kind(n) for n, j in list(_JOBS.items()) if _OWNERS.get(n) == who and j.poll() is None]
        limites.charge(root, who, theirs, limites.kind(name))
    folder = root / "out" / "_tareas"
    folder.mkdir(parents=True, exist_ok=True)
    log = (folder / f"{name}.log").open("w", encoding="utf-8")
    _JOBS[name] = subprocess.Popen([sys.executable, str(root / "main.py"), *args], cwd=root, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
    _OWNERS[name] = who
    return {"ok": True, "running": True}


def material_step(root: Path, slug: str, step: str) -> dict[str, Any]:
    """A «material primero» step asked from the studio: written on disk for the queue (pipeline/material_cola.py);
    without the watcher running, that queue runs in the background now. A partner's step counts as one of their jobs."""

    from . import limites, material_cola

    who = str(getattr(_PERSON, "who", "") or "")
    if who:
        limites.charge(root, who, [], limites.kind(f"{step}-{slug}"))
    state = material_cola.request(root, slug, step, by=who)
    if not watcher_alive(root):
        background(root, "material-cola", ["--material-cola"])
    return {"ok": True, "running": True, "state": state}


def job_state(root: Path, name: str) -> dict[str, Any]:
    job = _JOBS.get(name)
    log = root / "out" / "_tareas" / f"{name}.log"
    tail = log.read_text("utf-8", errors="replace")[-3000:] if log.is_file() else ""
    return {"running": job is not None and job.poll() is None,
            "failed": job is not None and job.poll() not in (None, 0), "log": tail}


def ai_thumbnail(root: Path, slug: str, body: dict[str, Any]) -> dict[str, Any]:
    """«Miniatura con IA» in a video's page: `main.py --miniatura-ia` in the background (pipeline/miniatura_ia.py), with
    the reference links or ids pasted (one per line), the text and how many. Its log: job_state(«miniatura-ia-<slug>»)."""

    find_video(root, slug)
    if not (root / "out" / slug / "video-final.mp4").is_file() and not (root / "out" / slug / "fotogramas").is_dir():
        raise ValueError("El vídeo aún no está hecho: las miniaturas salen de sus fotogramas")
    from .miniatura_ia import video_id

    # only YouTube links or ids, as their id: never a file of the server nor an option
    refs = [v for r in re.split(r"[\s,]+", str(body.get("refs") or "")) if (v := video_id(r))][:3]
    args = [f"--miniatura-ia={slug}", *[f"--ref={r}" for r in refs],
            f"--cuantas={max(1, min(4, int(body.get('count') or 1)))}"]
    if str(body.get("text") or "").strip():
        args.append(f"--texto={str(body['text']).strip()[:80]}")
    return background(root, f"miniatura-ia-{slug}", args)


def clues(root: Path) -> dict[str, Any]:
    """«Pistas»: what radar_pistas.py has found and the tests of three videos."""

    from . import prueba_nicho, radar_pistas

    return {**radar_pistas.report(root), "job": job_state(root, "pistas"), "trials": prueba_nicho.report(root)}


def weekly_radar(root: Path) -> dict[str, Any]:
    """«Radar semanal»: the week's niche-formulas, the watch list, the quota and how far this week's pass got."""

    from . import radar_diario, radar_semanal

    out = {**radar_semanal.report(root), "job": job_state(root, "radar-semanal"),
           "analyticsJob": job_state(root, "analitica"), "daily": radar_diario.report(root),
           "dailyJob": job_state(root, "radar-diario")}
    try:
        cfg = RunContext.create("_radar", root=root).config.get("radar") or {}
    except Exception:
        cfg = {}
    out["settings"] = {"on": bool(cfg.get("semanal", False)), "day": cfg.get("semanal_dia", 0),
                       "hour": cfg.get("semanal_hora", 2), "units": int(cfg.get("semanal_units", 20_000)),
                       "minMedian": int(cfg.get("semanal_min_mediana", 50_000)), "months": cfg.get("semanal_meses", 18),
                       "deep": bool(cfg.get("semanal_a_fondo", False)),
                       "newDays": int(cfg.get("semanal_nuevo_dias", 90)), "newHit": int(cfg.get("semanal_exito", 100_000)),
                       "deepSearches": len(radar_semanal.deep_queries((out["week"] or {}).get("niches") or [], cfg,
                                                                      datetime.now().isocalendar()[1])),
                       "gaps": int(cfg.get("semanal_huecos", 0) or 0),
                       "origins": radar_semanal.sources(cfg), "daily": bool(cfg.get("diario", False)),
                       "dailyHour": cfg.get("diario_hora", 10), "dailyUnits": int(cfg.get("diario_units", 3000)),
                       "travelHit": int(cfg.get("viajeros_visitas", 100_000)), "travelDays": int(cfg.get("viajeros_dias", 45)),
                       "minLong": cfg.get("semanal_min_largos", 5), "minMinutes": cfg.get("semanal_min_minutos", 7),
                       "maxSubs": int(cfg.get("semanal_max_subs", 300_000))}
    return out


def start_queue(root: Path) -> dict[str, Any]:
    """Runs the queue now in the background (when there is no watcher, e.g. on the home PC)."""

    return background(root, "cola", ["--all"])


def fix_video(root: Path, slug: str) -> dict[str, Any]:
    """«Rehacer con correcciones»: the shots marked wrong get a replacement and the video is made again."""

    from . import feedback

    find_video(root, slug)
    if not feedback.wrong_shots(root / "work" / slug):
        raise ValueError("No hay clips marcados como incorrectos en este vídeo")
    if running(_json(root / "work" / slug / "current.json")):
        raise ValueError("Este vídeo ya se está haciendo")
    return background(root, f"corregir-{slug}", [f"--slug={slug}", "--force=fallback"])


def radar_state(root: Path) -> dict[str, Any]:
    from . import radar

    from . import niche_ideas

    niches = radar.niches(root)[:40]
    counts = niche_ideas.cached_ideas(root)
    for niche in niches:
        niche["ideas"] = counts.get(niche_ideas.seed_key({"kind": "niche", "query": niche["query"]}), 0)
        niche.pop("titles", None)
    from . import noticias

    news = noticias.latest(root)
    for name, stories in (news or {}).get("channels", {}).items():
        for story in stories:
            story["idea"] = noticias.idea_for(story, name)
    for name, stories in (news or {}).get("comebacks", {}).items():
        for story in stories:
            story["idea"] = {**noticias.idea_for(story, name), "format": "caida-y-regreso"}
    from . import huecos

    return {"latest": radar.latest(root), "niches": niches, "job": job_state(root, "radar"), "gaps": huecos.ranked(root),
            "saved": niche_ideas.saved(root), "channels": channels(root), "news": news,
            "newsJob": job_state(root, "noticias")}


def mychannel_state(root: Path, channel: str) -> dict[str, Any]:
    from . import mychannel

    if channel not in channels(root):
        raise FileNotFoundError(channel)
    return {"report": mychannel.saved(root, channel), "handle": mychannel.handle_for(root, channel),
            "job": job_state(root, f"canal-{channel}")}


def spending(root: Path, days: int = 14, owner: str | None = None) -> list[dict[str, Any]]:
    from .budget import owner_of_work

    per_day: dict[str, float] = {}
    for path in (root / "work").glob("*/costs.json"):
        if owner is not None and owner_of_work(root, path.parent.name) != owner:
            continue
        for entry in (_json(path) or {}).get("entries", []):
            day = str(entry.get("at", ""))[:10]
            per_day[day] = per_day.get(day, 0.0) + float(entry.get("usd") or 0)
    return [{"day": d, "usd": round(v, 2)} for d, v in sorted(per_day.items())[-days:]]


# --- partners: a closed list of what they may open, and only their channels ------------------------------------

# Everything not listed here answers 403 to a partner (usuarios.py). The video routes also need the video to be in
# one of their channels; the ones with a channel in the body (a new video, moving one), that channel too.
PARTNER_GET = ("/api/overview", "/api/gasto", "/api/search", "/api/upload", "/api/upload/dates", "/api/factura.csv",
               "/api/voices", "/api/voices/search", "/api/cuenta", "/api/agenda", "/api/scripts", "/api/board", "/api/radar",
               "/api/stats", "/api/spending", "/api/canales", "/api/punteria", "/api/youtube")
PARTNER_POST = ("/api/videos", "/api/search", "/api/apertura", "/api/apertura/subir", "/api/hook", "/api/scenes", "/api/imagen",
                "/api/scripts/fix", "/api/voices", "/api/voices/test", "/api/channels", "/api/telegram/link", "/api/telegram/unlink",
                "/api/agenda", "/api/scripts/draft", "/api/scripts/similar", "/api/board/idea", "/api/board/temas",
                "/api/ideas", "/api/ideas/save", "/api/youtube")
PARTNER_WITH_CHANNEL = ("/api/videos", "/api/apertura", "/api/hook", "/api/scenes", "/api/imagen", "/api/scripts/fix", "/api/voices",
                        "/api/voices/test",
                        "/api/scripts/draft", "/api/board/temas")
PARTNER_VIDEO_GET = (r"/api/video/([^/]+)", r"/api/video/([^/]+)/(?:repeticion|porque|capcut|exportar|voz\.mp3|miniatura-ia)",
                     r"/api/review/([^/]+)", r"/api/review/([^/]+)/frame/[A-Za-z0-9_-]+\.jpg",
                     r"/api/decisions/([^/]+)", r"/api/decisions/([^/]+)/frame", r"/files/([^/]+)/.+")
PARTNER_VIDEO_POST = (r"/api/video/([^/]+)/(?:voz|retencion|doblaje|retry|archive|hold|unhold|stop|redo|for-claude|porque|rescate"
                      r"|capcut|exportar|published|fix|channel|material|material/clip|miniatura-ia)",
                      r"/api/review/([^/]+)/[A-Za-z0-9_-]+", r"/api/decisions/([^/]+)/[A-Za-z0-9_-]+")


def video_channel(root: Path, slug: str) -> str | None:
    """The channel a video belongs to, or None when there is no such video."""

    try:
        return _channel_of(root, find_video(root, slug))
    except Exception:
        return None


def partner_may(root: Path, mine: list[str], method: str, path: str) -> bool:
    """May this partner (their channels: `mine`) open this path? The body's channel is checked apart."""

    if path in (PARTNER_GET if method == "GET" else PARTNER_POST):
        return True
    if match := re.fullmatch(r"/api/mychannel/([^/]+)(?:/handle)?", path):     # «Mi canal» of one of their channels
        return urllib.parse.unquote(match.group(1)) in mine
    if method == "GET" and (match := re.fullmatch(r"/api/material/([^/]+)", path)):   # their channel's material
        return urllib.parse.unquote(match.group(1)) in mine
    if method == "GET" and re.fullmatch(r"/api/apertura/[0-9a-f]{12}", path):
        return True
    for pattern in (PARTNER_VIDEO_GET if method == "GET" else PARTNER_VIDEO_POST):
        if match := re.fullmatch(pattern, path):
            return video_channel(root, urllib.parse.unquote(match.group(1))) in mine
    return False


def _bot_name(token: str) -> str:
    """The bot's @username (getMe), for the t.me link a partner opens to connect their Telegram."""

    import requests

    try:
        return str((requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=15).json().get("result") or {})
                   .get("username") or "")
    except Exception:
        return ""


# «Canales» took 9-36 s with the queue running (21-12: a partner saw the page empty and gave up) and was kept 30 s:
# now its last answer goes out at once for half an hour while a new one is built behind, also after a POST, and the
# owner's is built when the studio starts
LIVE_STALE = 6 * 3600                  # how old an answer may go out while the new one is built (OLD_HEADER)
CHANNELS_FRESH, CHANNELS_STALE = 60, LIVE_STALE


def upload_live(root: Path) -> dict[str, Any]:
    """«Para subir»: the finished videos and what could be compiled, of every channel (shared: read only)."""

    from . import compilacion, organizar

    def build() -> dict[str, Any]:
        listed = studio_videos(root)
        return {"videos": organizar.to_upload(root, listed), "compilations": compilacion.status(root, listed)}

    return live(f"upload:{root}", 10, LIVE_STALE, build, wait=OVERVIEW_WAIT)


def stats_live(root: Path) -> dict[str, Any]:
    from . import estadisticas

    return live(f"stats:{root}", 30, LIVE_STALE, lambda: estadisticas.report(root, False, listed=studio_videos(root)),
                wait=OVERVIEW_WAIT)


def scripts_live(root: Path, days: int) -> list[dict[str, Any]]:
    from . import organizar

    return live(f"scripts:{root}:{days}", 20, LIVE_STALE,
                lambda: organizar.scripts_needed(root, days, studio_videos(root)), wait=OVERVIEW_WAIT)


def gasto_live(root: Path, mine: list[str] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """«Gasto»: (report, invoices), of a partner's channels or of all."""

    from . import gasto

    key = f"gasto:{root}" + (f":{','.join(mine)}" if mine is not None else "")
    return live(key, 60, LIVE_STALE, lambda: (gasto.report(root) if mine is None else gasto.report(root, channels=set(mine)),
                                              gasto.invoices(root)), wait=OVERVIEW_WAIT)


def channels_live(root: Path, mine: list[str] | None = None) -> dict[str, Any]:
    key = f"canales:{root}" + (f":{','.join(mine)}" if mine is not None else "")
    return live(key, CHANNELS_FRESH, CHANNELS_STALE, lambda: channels_health(root, mine), wait_on_change=False)


# Inicio (/api/overview): up to 30 s on the loaded server after every POST, since it waited for its rebuild (21-12).
# Now it waits at most OVERVIEW_WAIT s (what you just did shows when the rebuild is quick; else the last answer goes
# out and the page's next refresh brings it), and it is built as the studio starts
OVERVIEW_FRESH, OVERVIEW_STALE, OVERVIEW_WAIT = 5, LIVE_STALE, 8


def overview_live(root: Path) -> dict[str, Any]:
    return live(f"overview:{root}", OVERVIEW_FRESH, OVERVIEW_STALE, lambda: overview(root), wait=OVERVIEW_WAIT)


def warm_channels(root: Path) -> None:
    """Inicio and the owner's «Canales» (and with it the list of videos) built in the background as the studio
    starts: their first visit does not wait for them."""

    def build() -> None:
        for name, make in (("Inicio", overview_live), ("Canales", channels_live), ("Para subir", upload_live)):
            try:
                make(root)
            except Exception as error:              # a page that fails to build never stops the studio
                print(f"({name} sin precalentar: {type(error).__name__}: {str(error)[:120]})")

    threading.Thread(target=build, name="canales", daemon=True).start()


def channels_health(root: Path, mine: list[str] | None = None) -> dict[str, Any]:
    """«Canales»: each channel at a glance — its cushion of finished videos, the next two weeks of its calendar, what
    is in the works or failed, and how its uploads did (YouTube views of the videos it published each of the last 8
    weeks: the views of those videos so far, not the channel's views that week)."""

    from datetime import date, timedelta

    from . import agenda, estadisticas

    listed = studio_videos(root)
    cfg = agenda.settings(root)
    plan = agenda.plan(root, days=14, listed=listed)
    reserve = agenda.reserve(root, listed)
    try:
        stats = estadisticas.report(root, listed=listed)
    except Exception:                                   # no YouTube data yet: the rest still says a lot
        stats = {"videos": [], "channels": []}
    kinds = channel_kinds(root)
    today = date.today()
    weeks = [today - timedelta(days=7 * (8 - i)) for i in range(1, 9)]      # the start of each of the last 8 weeks
    names = [c for c in channels(root) if mine is None or c in mine]
    out = []
    for name in names:
        rule = cfg["schedule"].get(name) or {"enabled": False, "days": [], "time": ""}
        mine_videos = [v for v in listed if v["channel"] == name]
        slots = {s["date"]: s for s in plan if s["channel"] == name}
        next14 = []
        for n in range(14):
            day = (today + timedelta(days=n)).isoformat()
            s = slots.get(day)
            kind = None if not s else "late" if s["late"] else "ok" if s["ok"] else "gap" if s["gap"] else "work"
            next14.append({"date": day, "kind": kind, "video": s["video"]["slug"] if s and s.get("video") else None})
        views = [0] * 8
        for row in stats["videos"]:
            if row.get("channel") != name or not row.get("youtube") or not row.get("publishedDay"):
                continue
            try:
                published = date.fromisoformat(str(row["publishedDay"])[:10])
            except ValueError:
                continue
            for i, start in enumerate(weeks):
                if start <= published < start + timedelta(days=7):
                    views[i] += int(row["youtube"].get("views") or 0)
        before, after = sum(views[:4]), sum(views[4:])
        c = next((x for x in stats["channels"] if x.get("channel") == name), {})
        out.append({
            "channel": name, "kind": kinds.get(name, "metraje"), "publishes": bool(rule.get("enabled")),
            "days": rule.get("days") or [], "time": rule.get("time") or "",
            "reserve": reserve.get(name), "buffer": cfg["buffer"],
            "making": sum(1 for v in mine_videos if v["status"] == "haciendo"),
            "queued": sum(1 for v in mine_videos if v["status"] == "en cola"),
            "missing": sum(1 for v in mine_videos if v["status"] in ("falta guion", "falta voz")),
            "errors": sum(1 for v in mine_videos if v["status"] == "error"),
            "next": next14, "gaps": sum(1 for d in next14 if d["kind"] in ("gap", "late")),
            "late": sum(1 for d in next14 if d["kind"] == "late"),
            "views": c.get("views") or 0, "median": c.get("median"), "published": c.get("published") or 0,
            "weeks": views, "trend": round((after - before) / before, 2) if before else None,
        })
    return {"channels": out, "weekdays": agenda.WEEKDAYS, "buffer": cfg["buffer"], "today": today.isoformat()}


_EDITORS: dict[str, float] = {}          # videos whose editor was prepared, with their timeline's time


def editor_context(root: Path, slug: str) -> Any:
    """The editor of a video (pipeline/editor.py) as the studio serves it at /editor/<slug>/."""

    from . import editor

    if not NAME.match(slug) or not find_video(root, slug):
        raise FileNotFoundError(slug)
    ctx = RunContext.create(slug, root=root)
    timeline = ctx.work_dir / "timeline.json"
    if not timeline.is_file():
        raise FileNotFoundError(f"{slug} aún no tiene montaje")
    if _EDITORS.get(slug) != timeline.stat().st_mtime:      # the pipeline made a new edit since: on top of it again
        editor.prepare(ctx)
        _EDITORS[slug] = timeline.stat().st_mtime
    return ctx


def partner_agenda(root: Path, mine: list[str]) -> dict[str, Any]:
    """The publishing calendar of their channels only (days, slots, their videos, their ideas)."""

    from . import agenda

    listed = [v for v in studio_videos(root) if v.get("channel") in mine]
    cfg = agenda.settings(root)
    cfg = {**cfg, "schedule": {c: r for c, r in cfg["schedule"].items() if c in mine},
           "assigned": {k: v for k, v in cfg["assigned"].items() if video_channel(root, k) in mine},
           "ideas": [i for i in cfg["ideas"] if i.get("channel") in mine]}
    return {"settings": cfg, "weekdays": agenda.WEEKDAYS,
            "plan": [s for s in agenda.plan(root, days=28, listed=listed) if s.get("channel") in mine],
            "reserve": {c: n for c, n in agenda.reserve(root, listed).items() if c in mine}, "videos": listed}


def partner_board(root: Path, mine: list[str]) -> dict[str, Any]:
    from . import agenda

    columns = {k: [x for x in items if x.get("channel") in mine] for k, items in agenda.board(root, studio_videos(root)).items()}
    return {"columns": columns, "channels": [c for c in agenda.channels(root) if c in mine],
            "kinds": {k: v for k, v in channel_kinds(root).items() if k in mine}}


def partner_radar(root: Path, mine: list[str]) -> dict[str, Any]:
    """The radar of their channels: their competitors' videos that work, the day's news of their channels, their saved
    ideas. Not the server-wide discoveries (new niches, small rising channels, measured gaps): those are yours."""

    state = radar_state(root)
    latest = state.get("latest") or None
    if latest:
        latest = {**latest, "channels": {k: v for k, v in (latest.get("channels") or {}).items() if k in mine},
                  "rising": [], "gaps": [], "niches": []}
    news = state.get("news") or None
    if news:
        news = {**news, "channels": {k: v for k, v in (news.get("channels") or {}).items() if k in mine},
                "comebacks": {k: v for k, v in (news.get("comebacks") or {}).items() if k in mine}, "errors": []}
    return {**state, "latest": latest, "niches": [], "gaps": [], "news": news, "channels": mine,
            "saved": [i for i in state.get("saved") or [] if i.get("channel") in mine], "partner": True}


def partner_idea_is_theirs(root: Path, mine: list[str], idea_id: str) -> bool:
    from . import agenda, niche_ideas

    found = [i for i in [*agenda.settings(root)["ideas"], *niche_ideas.saved(root)] if i.get("id") == idea_id]
    return bool(found) and all((i.get("channel") or "") in mine for i in found)     # every idea a delete would take


def partner_overview(root: Path, name: str, mine: list[str]) -> dict[str, Any]:
    """Inicio and the video lists for a partner: their channels' videos only, nothing of the server's or the others'."""

    from . import budget

    data = overview_live(root)                                            # shared with the owner: read only
    videos = [v for v in data["videos"] if v.get("channel") in mine]
    today = datetime.now(timezone.utc).date().isoformat()
    spent = 0.0
    for v in videos:
        try:
            entries = json.loads((root / "work" / v["slug"] / "costs.json").read_text("utf-8")).get("entries") or []
        except (OSError, ValueError):
            continue
        spent += sum(float(e.get("usd") or 0) for e in entries if str(e.get("at", "")).startswith(today))
    service = data["service"]
    return {"service": {"watching": service["watching"], "paused": service["paused"], "queueRunning": service["queueRunning"],
                        "youtubeBlocked": service["youtubeBlocked"], "lastBeat": None, "code": None},
            "budget": {"today": round(spent, 3), "limit": 0, "proxyGbToday": None, "proxyGbLimit": 0},
            "videos": videos, "channels": [c for c in data["channels"] if c in mine],
            "channelKinds": {k: v for k, v in data["channelKinds"].items() if k in mine},
            "formats": data["formats"], "youtube": None, "partner": name}


# --- HTTP ---------------------------------------------------------------------------------------------------------

def _secret(password: str) -> bytes:
    return hashlib.sha256(("edit-vid3 web " + password).encode()).digest()


def unsafe_path(path: str) -> bool:
    """A request path with a part that, once decoded, would leave its folder: a slash or backslash inside one part,
    a hidden or parent part, a control character. Checked before any route reads a name from the URL."""

    for part in path.split("/"):
        if not part:
            continue
        name = urllib.parse.unquote(part)
        if (name.startswith(".") or "/" in name or "\\" in name
                or any(ord(c) < 32 or ord(c) == 127 for c in name)):
            return True
    return False


def make_handler(root: Path, password: str) -> type[BaseHTTPRequestHandler]:
    secret = _secret(password)
    failures: dict[str, list[float]] = {}            # wrong passwords lately, per client address: 10 in 10 min → wait

    def token() -> str:
        stamp = str(int(time.time()))
        return stamp + "." + hmac.new(secret, stamp.encode(), hashlib.sha256).hexdigest()

    def valid(value: str) -> bool:
        stamp, _, sig = value.partition(".")
        if not stamp.isdigit() or time.time() - int(stamp) > 30 * 86400:
            return False
        return hmac.compare_digest(sig, hmac.new(secret, stamp.encode(), hashlib.sha256).hexdigest())

    class Handler(BaseHTTPRequestHandler):
        server_version = "edit-vid3"
        timeout = 120                                  # a client that sends nothing never holds a thread for ever

        def log_message(self, *args: Any) -> None:  # quiet
            return

        # who may come in: this machine directly, or anyone with the session cookie
        def _client(self) -> str:
            """Who is asking: behind Caddy (a local connection with X-Forwarded-For), the address Caddy added (the
            last one); otherwise the connection's own."""

            forwarded = self.headers.get("X-Forwarded-For")
            if forwarded and self.client_address[0] in ("127.0.0.1", "::1"):
                return forwarded.split(",")[-1].strip()[:64]
            return str(self.client_address[0])

        def _local(self) -> bool:
            return self.client_address[0] in ("127.0.0.1", "::1") and not self.headers.get("X-Forwarded-For")

        def _who(self) -> str | None:
            """None: nobody logged in; "" (usuarios.ADMIN): you; a name: that partner."""

            if self._local() and not password:
                return usuarios.ADMIN
            cookie = self.headers.get("Cookie") or ""
            match = re.search(r"(?:^|;\s*)studio=([^;]+)", cookie)
            if not password or not match:
                return None
            if valid(match.group(1)):
                return usuarios.ADMIN
            return usuarios.check(root, secret, match.group(1))

        def _authorised(self) -> bool:
            return self._who() is not None

        def handle_one_request(self) -> None:
            try:
                super().handle_one_request()
            except (BrokenPipeError, ConnectionResetError):   # the browser closed the page mid-answer: nothing to do
                self.close_connection = True

        def _send(self, code: int, body: bytes, kind: str = "application/json", headers: dict[str, str] | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            headers = {"Cache-Control": "no-store", **({OLD_HEADER: "1"} if self.command == "GET" and _said_old() else {}),
                       **(headers or {})}
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _ok(self, data: Any, code: int = 200) -> None:
            self._send(code, json.dumps(data, ensure_ascii=False, default=str).encode())
            if self.command == "POST" and not self.path.startswith("/editor/") and code < 400:
                live_changed()           # a video created, a setting saved…: the next overview has it
            started = getattr(self, "_started", None)
            if started is not None:      # a slow page of the studio shows up in the log (journalctl): which one, how long
                took = time.monotonic() - started
                if took >= SLOW_API_SECONDS:
                    print(f"[estudio] {self.command} {urllib.parse.urlparse(self.path).path} tardó {took:.1f} s",
                          file=sys.stderr, flush=True)

        def _fail(self, code: int, message: str) -> None:
            self._ok({"error": message}, code)

        def _static(self, name: str, forever: bool = False) -> None:
            """A file of the page: 304 when the browser already has it, gzip when it takes it."""

            found = static_file(name)
            if not found:
                return self._fail(404, "No existe")
            body, packed, tag, kind, modified = found
            zipped = "gzip" in (self.headers.get("Accept-Encoding") or "")
            etag = f'"{tag}{"-gz" if zipped else ""}"'
            headers = {"ETag": etag, "Last-Modified": formatdate(modified, usegmt=True), "Vary": "Accept-Encoding",
                       "Cache-Control": "public, max-age=31536000, immutable" if forever else "no-cache"}
            # ETag first; Last-Modified too, because Chromium revalidates an HTTP/1.0 answer (this server's) only by date
            asked_tag, asked_date = self.headers.get("If-None-Match"), self.headers.get("If-Modified-Since")
            try:
                same_date = not asked_tag and bool(asked_date) and int(modified) <= parsedate_to_datetime(asked_date).timestamp()
            except (TypeError, ValueError):
                same_date = False
            if (asked_tag and etag in asked_tag) or same_date:
                self.send_response(304)
                for k, v in headers.items():
                    self.send_header(k, v)
                return self.end_headers()
            if zipped:
                headers["Content-Encoding"] = "gzip"
            self._send(200, packed if zipped else body, kind, headers)

        def _file(self, path: Path) -> None:
            """A file, with Range support so the video plays and seeks in the browser."""

            kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            if kind.startswith("text/") or path.suffix in (".md", ".txt", ".log"):
                kind = "text/plain; charset=utf-8"
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
            if kind.startswith("image/") and "download" not in query and (query.get("w") or [""])[0].isdigit():
                path = small_image(root, path, int(query["w"][0]))
                kind = mimetypes.guess_type(path.name)[0] or kind
            stat = path.stat()
            size = stat.st_size
            # the browser keeps it and asks if it changed (304): every visit downloaded every picture again. Pictures
            # show at once from its copy while it asks (stale-while-revalidate)
            etag = f'"{stat.st_mtime_ns:x}-{size:x}"'
            kept = {"ETag": etag, "Cache-Control": "private, max-age=30, stale-while-revalidate=604800"
                    if kind.startswith("image/") else "private, no-cache"}
            if etag in (self.headers.get("If-None-Match") or "") and not self.headers.get("Range"):
                self.send_response(304)
                for k, v in kept.items():
                    self.send_header(k, v)
                return self.end_headers()
            start, end = 0, size - 1
            wanted = self.headers.get("Range") or ""
            if self.headers.get("If-Range") not in (None, etag):         # the file changed since: whole again
                wanted = ""
            ranged = re.match(r"bytes=(\d*)-(\d*)", wanted)
            if ranged and (ranged.group(1) or ranged.group(2)):
                if ranged.group(1):
                    start = int(ranged.group(1))
                    end = min(int(ranged.group(2)) if ranged.group(2) else size - 1, size - 1)
                else:
                    start = max(0, size - int(ranged.group(2)))
            self.send_response(206 if ranged else 200)
            self.send_header("Content-Type", kind)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in kept.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(end - start + 1))
            if ranged:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            if "download" in (self.path.split("?", 1)[1] if "?" in self.path else ""):
                name = download_name(root, path)
                ascii_name = name.encode("ascii", "ignore").decode() or path.name
                self.send_header("Content-Disposition", f'attachment; filename="{ascii_name}"; '
                                                        f"filename*=UTF-8''{urllib.parse.quote(name)}")
            self.end_headers()
            if self.command == "HEAD":
                return
            with path.open("rb") as handle:
                handle.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = handle.read(min(1 << 20, left))
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    left -= len(chunk)

        def do_HEAD(self) -> None:
            self.do_GET()

        def _editor(self, method: str, path: str, query: str, who: str, body: Any = None, raw: bytes | None = None) -> None:
            """/editor/<slug>/…: the CapCut-style editor of a video, with the studio's session (a partner: their videos)."""

            from . import editor

            parts = path.split("/")
            slug, rest = urllib.parse.unquote(parts[2]) if len(parts) > 2 else "", "/" + "/".join(parts[3:])
            if who and video_channel(root, slug) not in usuarios.channels_of(root, who):
                return self._fail(403, "Ese vídeo no es tuyo")
            if len(parts) == 3:                                # /editor/<slug> → /editor/<slug>/ (relative links)
                return self._send(301, b"", "text/plain", {"Location": path + "/"})
            try:
                ctx = editor_context(root, slug)
                if rest in ("/", "/index.html"):
                    editor.build_app(root)                      # bundled again when its sources changed (esbuild)
            except FileNotFoundError as error:
                return self._fail(404, f"No hay montaje que editar: {error}")
            except Exception as error:                          # no node_modules / esbuild on this machine
                return self._fail(500, f"No se pudo preparar el editor: {error}")
            editor.send(self, editor.respond(ctx, method, rest, query, body, raw))

        def do_GET(self) -> None:
            self._started = time.monotonic()
            _ANSWER.old = False
            url = urllib.parse.urlparse(self.path)
            path = url.path
            if path.startswith(("/api/", "/files/", "/editor/")) and unsafe_path(path):
                return self._fail(400, "Ruta no válida")
            if path.startswith("/editor/"):
                who = self._who()
                if who is None:
                    return self._fail(401, "Inicia sesión")
                return self._editor("GET", path, url.query, who)
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/static/"):              # css and js: kept for good when asked with the current ?v=
                asked = urllib.parse.parse_qs(url.query).get("v", [""])[0]
                return self._static(urllib.parse.unquote(path[8:]), forever=asked == static_version())
            if path == "/api/session":
                who = self._who()
                return self._ok({"authorised": who is not None, "needsPassword": bool(password) or not self._local(),
                                 "partner": who or None, "channels": usuarios.channels_of(root, who) if who else None})
            who = self._who()
            if who is None:
                return self._fail(401, "Inicia sesión")
            if who:                                        # a partner: their channels, a closed list of pages
                mine = usuarios.channels_of(root, who)
                if not partner_may(root, mine, "GET", path):
                    return self._fail(403, "No disponible")
                try:
                    if path == "/api/overview":
                        return self._ok(partner_overview(root, who, mine))
                    if path == "/api/gasto":
                        report, invoices = gasto_live(root, mine)
                        months = [{**m, "hours": None, "people": [p for p in m["people"] if p["who"] == who]}
                                  for m in invoices]
                        return self._ok({**report, "allChannels": mine, "partner": who,
                                         "invoices": months})
                    if path == "/api/search":
                        found = search_videos(root, (urllib.parse.parse_qs(url.query).get("q") or [""])[0][:20000])
                        return self._ok({**found, "results": [r for r in found["results"] if r.get("channel") in mine], "ideas": []})
                    if path == "/api/agenda":
                        return self._ok(partner_agenda(root, mine))
                    if path == "/api/canales":
                        return self._ok(channels_live(root, mine))
                    if path == "/api/punteria":
                        return self._ok(punteria(root, mine))
                    if path == "/api/youtube":             # their channels' YouTube uploads (pipeline/youtube_upload.py)
                        from . import youtube_upload

                        return self._ok(youtube_upload.studio(root, mine))
                    if path == "/api/radar":
                        return self._ok(partner_radar(root, mine))
                    if path == "/api/spending":
                        return self._ok(spending(root, owner=who))
                    if path == "/api/stats":               # «Estadísticas» of their videos only
                        from . import estadisticas

                        full = (estadisticas.report(root, True) if urllib.parse.parse_qs(url.query).get("refresh")
                                else stats_live(root))
                        rows = [r for r in full["videos"] if r.get("channel") in mine]
                        chans = [c for c in full["channels"] if c.get("channel") in mine]
                        totals = {k: (round(sum(c.get(k) or 0 for c in chans), 2) if k == "usd" else sum(c.get(k) or 0 for c in chans))
                                  for k in ("views", "watchHours", "published", "made", "usd")}
                        return self._ok({**full, "videos": rows, "channels": chans, "totals": totals})
                    if path == "/api/board":
                        return self._ok(partner_board(root, mine))
                    if path == "/api/scripts":
                        days = int((urllib.parse.parse_qs(url.query).get("days") or ["14"])[0])
                        rows = [{**e, "ideas": [i for i in e.get("ideas") or [] if i.get("channel") in mine]}
                                for e in scripts_live(root, days) if e.get("channel") in mine]
                        return self._ok({"channels": rows, "days": days})
                    if path == "/api/cuenta":              # «Mi cuenta»: their caps, today, Telegram
                        from . import budget

                        return self._ok({"name": who, "channels": mine, "telegram": bool(usuarios.telegram_of(root, who)),
                                         "limits": usuarios.limits_of(root, who), "spentToday": budget.spent_today(root, who),
                                         "proxyGbToday": budget.proxy_gb_today(root, who)})
                    if path == "/api/voices":
                        from . import tts

                        return self._ok({"voices": {c: v for c, v in tts.voices(root).items() if c in mine}, "channels": mine,
                                         **_voice_options(root),
                                         "dubbing": {c: tts.dubbing_for(root, c) for c in mine},
                                         "dubLanguages": list(tts.DUB_LANGUAGES),
                                         "speaks": {c: tts.voice_for(root, c) is not None for c in mine},
                                         "dubOptions": {c: _dub_options(root, c) for c, k in channel_kinds(root).items()
                                                        if k == "simulacion" and c in mine}, "partner": who})
                    if path == "/api/upload/dates":
                        from . import organizar

                        dates = organizar.upload_dates(root, listed=studio_videos(root))
                        return self._ok({k: v for k, v in dates.items() if video_channel(root, k) in mine})
                    if path == "/api/upload":
                        return self._ok({"videos": [v for v in upload_live(root)["videos"] if v.get("channel") in mine],
                                         "compilations": [], "compilationJob": None})
                except Exception as error:
                    return self._fail(500, f"{type(error).__name__}: {error}")
            try:
                if path == "/api/overview":
                    return self._ok(without_partners(root, overview_live(root)))
                if path == "/api/users":                   # Ajustes → «Personas»: names and channels, no hashes
                    return self._ok({"users": usuarios.listing(root)})
                if path == "/api/stats":                   # «Estadísticas» (pipeline/estadisticas.py)
                    from . import estadisticas

                    if urllib.parse.parse_qs(url.query).get("refresh"):
                        return self._ok(estadisticas.report(root, True))
                    return self._ok(stats_live(root))
                if path == "/api/spending":
                    return self._ok(spending(root))
                if path == "/api/factura.csv":             # one person's month (a partner: only their own)
                    from . import gasto

                    query = urllib.parse.parse_qs(url.query)
                    month, person = (query.get("month") or [""])[0], (who or (query.get("who") or [""])[0])
                    found = next((m for m in gasto.invoices(root, 12) if m["month"] == month), None)
                    if found is None:
                        return self._fail(404, "Mes sin datos")
                    name = f"factura-{person or 'yo'}-{month}.csv"
                    return self._send(200, ("\ufeff" + gasto.invoice_csv(found, person)).encode(), "text/csv; charset=utf-8",
                                      {"Content-Disposition": f'attachment; filename="{name}"'})
                if path == "/api/gasto":                   # «Gasto de API» (pipeline/gasto.py)
                    from .budget import settings as saved

                    report, invoices = gasto_live(root)
                    return self._ok({**report, "allChannels": channels(root), "invoices": invoices,
                                     "serverUsdMonth": float(saved(root).get("server_usd_month") or 0)})
                if path == "/api/doctor":                  # python main.py --doctor, every 10 min at most
                    from . import chequeo

                    return self._ok(chequeo.cached(root, 0 if urllib.parse.parse_qs(url.query).get("refresh") else 600))
                if path == "/api/servidor":                # «Estado del servidor» (pipeline/servidor.py)
                    from . import copia, servidor

                    status = cached(f"servidor:{root}", 5, lambda: servidor.status(root))    # every tab asks every 15 s
                    return self._ok({**status, "backup": copia.info(root)})
                if path == "/api/proxy":                   # the paid proxy, last days: success, GB, $ per finished video
                    days = float((urllib.parse.parse_qs(url.query).get("days") or ["7"])[0])
                    return self._ok(cached(f"proxy:{root}:{days}", 120, lambda: proxy_report(root, days)))
                if path == "/api/copia":                   # the newest backup, to keep it on your PC / Drive
                    from . import copia

                    last = copia.latest(root)
                    if last is None:
                        return self._fail(404, "Aún no hay copia: espera a la semanal o pulsa «Hacer copia ahora»")
                    return self._send(200, last.read_bytes(), "application/gzip",
                                      {"Content-Disposition": f'attachment; filename="{last.name}"'})
                if path == "/api/experimentos":            # «Experimentos» (pipeline/experimentos.py)
                    from . import experimentos

                    return self._ok(live(f"experimentos:{root}", 60, LIVE_STALE, lambda: experimentos.report(root, studio_videos(root)),
                                         wait=OVERVIEW_WAIT))
                if path == "/api/settings":
                    return self._ok(settings(root))
                if path == "/api/canales":                 # «Canales»: the health of every channel (channels_live)
                    return self._ok(channels_live(root))
                if path == "/api/agenda":                  # the publishing calendar (pipeline/agenda.py)
                    from . import agenda

                    theirs = partner_channels(root)
                    listed = [v for v in studio_videos(root) if v.get("channel") not in theirs]
                    return self._ok({"settings": agenda.settings(root), "weekdays": agenda.WEEKDAYS,
                                     "plan": [s for s in agenda.plan(root, days=28, listed=listed) if s.get("channel") not in theirs],
                                     "reserve": agenda.reserve(root, listed), "videos": listed})
                if path == "/api/voices":                  # GenAIPro voices per channel (pipeline/tts.py)
                    from . import tts

                    return self._ok({"voices": tts.voices(root), "channels": channels(root), **_voice_options(root),
                                     "dubbing": {c: tts.dubbing_for(root, c) for c in channels(root)},
                                     "dubLanguages": list(tts.DUB_LANGUAGES),
                                     # who speaks a new video with no mp3: its own voice or its base channel's
                                     "speaks": {c: tts.voice_for(root, c) is not None for c in channels(root)},
                                     # a simulation channel's dubbing: each language and the GenAIPro voice it would use
                                     "dubOptions": {c: _dub_options(root, c) for c, k in channel_kinds(root).items() if k == "simulacion"}})
                if path == "/api/voices/search":
                    from . import tts

                    query = urllib.parse.parse_qs(url.query)
                    provider = (query.get("provider") or [tts.default_provider(root)])[0]
                    api = tts.client_for({"provider": provider}, tts.keys(root))
                    found = api.search((query.get("q") or [""])[0], (query.get("language") or [""])[0],
                                       (query.get("gender") or [""])[0])
                    keep = ("voice_id", "name", "gender", "age", "accent", "language", "descriptive", "use_case",
                            "category", "preview_url", "description", "tags", "cloned", "engine")
                    return self._ok([{**{k: v.get(k) for k in keep}, "provider": provider} for v in found if isinstance(v, dict)])
                if path == "/api/voices/credits":
                    from . import tts

                    out = {}
                    for provider, key in tts.keys(root).items():
                        if not key:
                            continue
                        try:
                            got = tts.client_for({"provider": provider}, key if provider == "genaipro" else {provider: key}).credits()
                            out[provider] = got if isinstance(got, (int, float)) else \
                                sum(float(r.get("amount") or 0) for r in (got if isinstance(got, list) else [got]) if isinstance(r, dict))
                        except Exception as error:
                            out[provider] = None
                            out[provider + "Error"] = str(error)[:160]
                    return self._ok(out)
                if path == "/api/library":                 # «Biblioteca»: people and topics (pipeline/library.py)
                    from . import library

                    return self._ok({"entities": library.overview(root)})
                if match := re.fullmatch(r"/api/library/([a-z0-9-]+)", path):
                    from . import library

                    return self._ok(library.entity(root, match.group(1)))
                if path == "/api/library/clip":            # a clip that went on screen (?file=)
                    from . import library

                    found = library.clip_file(root, (urllib.parse.parse_qs(url.query).get("file") or [""])[0])
                    return self._file(found) if found else self._fail(404, "No existe")
                if match := re.fullmatch(r"/api/library/([a-z0-9-]+)/preview", path):
                    from . import library

                    found = library.preview(root, match.group(1), (urllib.parse.parse_qs(url.query).get("id") or [""])[0])
                    return self._file(found) if found else self._fail(404, "No existe")
                if path == "/api/upload/dates":            # Inicio: only the calendar day of each finished video
                    from . import organizar

                    return self._ok(organizar.upload_dates(root, listed=studio_videos(root)))
                if path == "/api/youtube":                 # «Para subir» → the YouTube uploads (docs/YOUTUBE.md)
                    from . import youtube_upload

                    return self._ok(youtube_upload.studio(root))
                if path == "/api/upload":                  # «Para subir» (pipeline/organizar.py)
                    theirs = partner_channels(root)
                    ready = upload_live(root)
                    return self._ok({"videos": [v for v in ready["videos"] if v.get("channel") not in theirs],
                                     "compilations": ready["compilations"],
                                     "compilationJob": job_state(root, "compilacion")})
                if path == "/api/scripts":                 # «Guiones»: what each channel's calendar still needs
                    days = int((urllib.parse.parse_qs(url.query).get("days") or ["14"])[0])
                    return self._ok({"channels": scripts_live(root, days), "days": days})
                if path == "/api/board":
                    from . import agenda

                    return self._ok({"columns": agenda.board(root, studio_videos(root)), "channels": agenda.channels(root), "kinds": channel_kinds(root)})
                if path == "/api/notify":
                    from . import notify

                    return self._ok(notify.status(RunContext.create("_web", root=root)))
                if match := re.fullmatch(r"/api/video/([^/]+)", path):
                    return self._ok(video_detail(root, urllib.parse.unquote(match.group(1))))
                if match := re.fullmatch(r"/api/material/([^/]+)", path):     # a channel's saved material
                    return self._ok(channel_material(root, urllib.parse.unquote(match.group(1))))
                if match := re.fullmatch(r"/api/video/([^/]+)/voz\.mp3", path):     # to check it is the right voice
                    slug = urllib.parse.unquote(match.group(1))
                    voice = find_video(root, slug) / "voz.mp3"
                    if slug.startswith(".") or "/" in slug or not voice.is_file():
                        return self._fail(404, "No hay voz")
                    return self._file(voice)
                if match := re.fullmatch(r"/api/review/([^/]+)", path):
                    from . import feedback

                    slug = urllib.parse.unquote(match.group(1))
                    return self._ok({"shots": feedback.shots(root, slug), "reasons": feedback.REASONS,
                                     "job": job_state(root, f"corregir-{slug}")})
                if match := re.fullmatch(r"/api/review/([^/]+)/frame/([A-Za-z0-9_-]+)\.jpg", path):
                    from . import feedback

                    image = feedback.frame(root, urllib.parse.unquote(match.group(1)), match.group(2))
                    if image is None:
                        return self._fail(404, "Sin imagen")
                    return self._file(image)
                if match := re.fullmatch(r"/api/decisions/([^/]+)", path):
                    from . import decisions

                    slug = urllib.parse.unquote(match.group(1))
                    return self._ok({"items": decisions.items(root, slug), "summary": decisions.summary(root),
                                     "job": job_state(root, f"corregir-{slug}")})
                if match := re.fullmatch(r"/api/decisions/([^/]+)/frame", path):
                    from . import decisions

                    query = urllib.parse.parse_qs(url.query)
                    image = decisions.frame(root, urllib.parse.unquote(match.group(1)), (query.get("shot") or [""])[0],
                                            (query.get("key") or [""])[0])
                    if image is None:
                        return self._fail(404, "Sin imagen")
                    return self._file(image)
                if path == "/api/search":                  # ?q=…: «¿ya lo hice?» por título o guion
                    return self._ok(search_videos(root, (urllib.parse.parse_qs(url.query).get("q") or [""])[0][:20000]))
                if match := re.fullmatch(r"/api/video/([^/]+)/repeticion", path):    # title, thumbnail and footage vs the channel
                    from . import repeticion

                    from .prueba import is_copy

                    slug = urllib.parse.unquote(match.group(1))       # a test copy repeats its original on purpose
                    return self._ok({"copy": True} if is_copy(root, slug) else repeticion.check(root, slug))
                if match := re.fullmatch(r"/api/video/([^/]+)/porque", path):        # views against the channel's normal
                    from . import porque, rescate

                    slug = urllib.parse.unquote(match.group(1))
                    curves = porque._read(root / porque.CURVES) or {}
                    return self._ok({"curve": porque.compare(curves, slug) if slug in curves else None,
                                     "report": porque.saved(root, slug), "rescue": rescate.saved(root, slug)})
                if path == "/api/piloto":                 # «Piloto automático»: switches, candidates, what it made
                    from . import autopilot

                    data = autopilot.overview(root)
                    for c in data["channels"]:
                        c["job"] = job_state(root, f"piloto-{c['channel']}")
                    return self._ok(data)
                if match := re.fullmatch(r"/api/video/([^/]+)/miniatura-ia", path):   # how the AI thumbnails go
                    return self._ok(job_state(root, f"miniatura-ia-{urllib.parse.unquote(match.group(1))}"))
                if match := re.fullmatch(r"/api/apertura/([0-9a-f]{12})", path):   # the opening clip search
                    token = match.group(1)
                    found = root / "out" / "_tareas" / f"apertura-{token}.resultado.json"
                    return self._ok({"job": job_state(root, f"apertura-{token}"),
                                     "result": json.loads(found.read_text("utf-8")) if found.is_file() else None})
                if match := re.fullmatch(r"/api/video/([^/]+)/capcut", path):       # the CapCut project
                    slug = urllib.parse.unquote(match.group(1))
                    archive = root / "out" / slug / f"{slug}-capcut.zip"
                    return self._ok({"job": job_state(root, f"capcut-{slug}"), "zip": archive.name if archive.is_file() else None,
                                     "mb": round(archive.stat().st_size / 1e6) if archive.is_file() else None})
                if match := re.fullmatch(r"/api/video/([^/]+)/exportar", path):     # the Premiere / DaVinci project
                    slug = urllib.parse.unquote(match.group(1))
                    archive = root / "out" / slug / f"{slug}-premiere.zip"
                    return self._ok({"job": job_state(root, f"exportar-{slug}"), "zip": archive.name if archive.is_file() else None,
                                     "mb": round(archive.stat().st_size / 1e6) if archive.is_file() else None})
                if match := re.fullmatch(r"/api/video/([^/]+)/pilot", path):
                    from . import piloto

                    slug = urllib.parse.unquote(match.group(1))
                    registry = piloto._registry(root)
                    return self._ok({"pilot": registry.get(slug), "others": sorted(set(registry) - {slug}),
                                     "references": [v for v in piloto.finished(root) if v != slug],
                                     "report": _json(root / "out" / slug / "piloto.json")})
                if match := re.fullmatch(r"/api/video/([^/]+)/prueba", path):       # the test copy (pipeline/prueba.py)
                    from . import prueba

                    slug = urllib.parse.unquote(match.group(1))
                    return self._ok({**prueba.state(root, slug), "job": job_state(root, f"prueba-{slug}")})
                if path == "/api/tiempos":                 # where the hours go, stage by stage (pipeline/tiempos.py)
                    from . import tiempos

                    return self._ok({"markdown": tiempos.markdown(tiempos.report(root))})
                if path == "/api/scenebench":              # the last per-shot vs scene search comparison
                    from . import scenebench

                    return self._ok({"result": _json(root / scenebench.OUTPUT),
                                     "job": job_state(root, "comparar-escenas")})
                if path == "/api/ytbench":                 # the last speed test of the ways to YouTube
                    from . import ytbench

                    found = _json(root / ytbench.OUTPUT)
                    return self._ok({"result": found, "job": job_state(root, "velocidad-youtube")})
                if path == "/api/material-primero":         # the «material primero» videos
                    from . import expediente

                    return self._ok({"videos": expediente.videos(root), "channels": channels(root)})
                if match := re.fullmatch(r"/api/material-primero/([^/]+)", path):
                    from . import expediente, material_cola
                    from .context import RunContext as MaterialContext  # an alias: never shadow the handler's name

                    slug = urllib.parse.unquote(match.group(1))
                    work = MaterialContext.create(slug, root=root).work_dir
                    return self._ok({"slug": slug, "expediente": _json(work / expediente.OUTPUT),
                                     "bloques": _json(work / "bloques.json"),
                                     "montaje": _json(work / "montaje_mf.json"),
                                     "hasVideo": (root / "out" / slug / "video-final.mp4").is_file(),
                                     "state": material_cola.status(root, slug),
                                     "watcher": watcher_alive(root), "jobs": material_cola.jobs(root, slug)})
                if path == "/api/pistas":                   # otras pistas de nichos y pruebas de 3 vídeos (radar_pistas.py)
                    return self._ok(clues(root))
                if path == "/api/radar-semanal":            # nichos-fórmula de la semana (radar_semanal.py)
                    return self._ok(weekly_radar(root))
                if match := re.fullmatch(r"/api/radar-semanal/mini/([A-Za-z0-9_-]+\.jpg)", path):   # an old thumbnail
                    from .radar_formatos import THUMBS

                    return self._file(root / THUMBS / match.group(1))
                if path == "/api/recomendaciones":          # «Qué hacer ahora»: empezar, doblar, dejar o cambiar
                    from . import recomendar

                    from . import formula

                    return self._ok({**recomendar.build(root), "formulas": formula.listing(root),
                                     "jobs": {n: job_state(root, n) for n in ("huecos-idiomas", "doblar", "formula",
                                                                               "formula-montaje")}})
                if path == "/api/punteria":                 # the automatic reviewer's score per video and channel
                    return self._ok(punteria(root))
                if path == "/api/errors":
                    from . import feedback

                    return self._ok(feedback.summary(root))
                if path == "/api/radar":
                    return self._ok(radar_state(root))
                if match := re.fullmatch(r"/api/mychannel/([^/]+)", path):
                    return self._ok(mychannel_state(root, urllib.parse.unquote(match.group(1))))
                if match := re.fullmatch(r"/files/([^/]+)/(.+)", path):
                    slug, rel = urllib.parse.unquote(match.group(1)), urllib.parse.unquote(match.group(2))
                    out = (root / "out").resolve()
                    base = (out / safe_name(slug)).resolve()
                    target = (base / rel).resolve()
                    if base.parent != out or base not in target.parents or not target.is_file():   # only out/<vídeo>/
                        return self._fail(404, "No existe")
                    return self._file(target)
            except FileNotFoundError:
                return self._fail(404, "No existe")
            except Exception as error:
                return self._fail(500, f"{type(error).__name__}: {error}")
            self._fail(404, "No existe")

        def do_POST(self) -> None:
            url = urllib.parse.urlparse(self.path)
            path = url.path
            if unsafe_path(path):
                return self._fail(400, "Ruta no válida")
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._fail(400, "Longitud no válida")
            if length < 0:
                return self._fail(400, "Longitud no válida")
            clip_upload = re.fullmatch(r"/api/video/[^/]+/material/clip", path) is not None   # checked in save_clip
            upload = (path == "/api/apertura/subir" or re.fullmatch(r"/api/video/[^/]+/voz", path) is not None
                      or path.startswith("/editor/"))
            cap = LOGIN_BODY if path == "/api/login" else MAX_UPLOAD if upload else MAX_BODY
            if length > cap and not clip_upload:
                return self._fail(413, "Archivo demasiado grande" if upload else "Petición demasiado grande")
            if path == "/api/login":
                client = self._client()
                recent = [t for t in failures.get(client, []) if time.time() - t < 600]
                failures[client] = recent
                if len(failures) > 10000:                   # never a memory sink: the oldest addresses go
                    for gone in sorted(failures, key=lambda k: max(failures[k] or [0]))[:5000]:
                        failures.pop(gone, None)
                if len(recent) >= 10:
                    return self._fail(429, "Demasiados intentos: espera 10 minutos")
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    return self._fail(400, "JSON no válido")
                given = str(body.get("password") or "")
                partner = usuarios.find(root, given) if password and given else None
                if (password and hmac.compare_digest(given.encode(), password.encode())) or partner:
                    secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                    value = usuarios.token(root, secret, partner) if partner else token()
                    return self._send(200, b'{"ok": true}', headers={
                        "Set-Cookie": f"studio={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000{secure}"})
                failures.setdefault(client, []).append(time.time())
                time.sleep(1.5)                                  # slows down guessing
                return self._fail(403, "Contraseña incorrecta")
            if path == "/api/logout":                      # anyone, even with an old cookie: it goes
                return self._send(200, b'{"ok": true}', headers={
                    "Set-Cookie": "studio=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"})
            who = self._who()
            if who is None:
                return self._fail(401, "Inicia sesión")
            if self.headers.get("Origin") and urllib.parse.urlparse(self.headers["Origin"]).netloc != self.headers.get("Host"):
                return self._fail(403, "Origen no permitido")
            # a change only from the studio's own pages: the browser says so (Sec-Fetch-Site), or the studio's own
            # header, which another site cannot send without the browser asking first
            if (self.headers.get("Sec-Fetch-Site") not in ("same-origin", "none")
                    and self.headers.get("X-Estudio") != "1"):
                return self._fail(403, "Origen no permitido")
            mine = usuarios.channels_of(root, who) if who else []
            _PERSON.who = who or ""
            if who and (upload or clip_upload) and length > 0:     # a partner's own uploads have a quota
                from . import limites

                try:
                    limites.check_disk(root, who, mine, length)
                except limites.Limit as error:
                    return self._fail(413, str(error))
            if path.startswith("/editor/"):                # the editor's changes, uploads, apply and render
                data = self.rfile.read(length)
                if self.headers.get("Content-Type") == "application/octet-stream":
                    return self._editor("POST", path, url.query, who, raw=data)
                try:
                    body = json.loads(data or b"{}")
                except ValueError:
                    return self._fail(400, "JSON no válido")
                return self._editor("POST", path, url.query, who, body)
            if path == "/api/password":                    # a partner changes their own password
                if not who:
                    return self._fail(400, "Tu contraseña es WEB_PASSWORD, en el .env del servidor")
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                    if usuarios.find(root, str(body.get("current") or "")) != who:
                        time.sleep(1.5)
                        return self._fail(403, "La contraseña actual no es esa")
                    usuarios.save(root, who, usuarios.channels_of(root, who), str(body.get("new") or ""), password)
                except ValueError as error:
                    return self._fail(400, str(error))
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                return self._send(200, b'{"ok": true}', headers={    # the new password closed the old session: a new one
                    "Set-Cookie": f"studio={usuarios.token(root, secret, who)}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000{secure}"})
            if who and not partner_may(root, mine, "POST", path):
                return self._fail(403, "No disponible")
            if path == "/api/users":                       # partners, from Ajustes: only you
                if who:
                    return self._fail(403, "No disponible")
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                    if body.get("remove"):
                        return self._ok(usuarios.remove(root, str(body["remove"])))
                    unknown = [c for c in body.get("channels") or [] if c not in channels(root)]
                    if unknown:
                        raise ValueError(f"No existe el canal {unknown[0]}")
                    saved = usuarios.save(root, str(body.get("name") or ""), list(body.get("channels") or []),
                                          str(body.get("password") or ""), password)
                    if isinstance(body.get("limits"), dict):       # their own daily caps: API $ and proxy GB
                        usuarios.set_limits(root, str(body.get("name") or "").strip().lower(), body["limits"])
                        saved = {"users": usuarios.listing(root)}
                    return self._ok(saved)
                except ValueError as error:
                    return self._fail(400, str(error))
            try:
                if path == "/api/apertura/subir":          # your own video for the opening: streamed to disk
                    ticket = secrets.token_hex(6)
                    folder = root / "out" / "_tareas"
                    folder.mkdir(parents=True, exist_ok=True)
                    for old in folder.glob("apertura-*.mp4"):          # uploads never used, after a day
                        if time.time() - old.stat().st_mtime > 86400:
                            old.unlink(missing_ok=True)
                    with (folder / f"apertura-{ticket}.mp4").open("wb") as f:
                        left = length
                        while left > 0:
                            chunk = self.rfile.read(min(left, 1 << 20))
                            if not chunk:
                                break
                            f.write(chunk)
                            left -= len(chunk)
                    from . import limites

                    limites.own_upload(root, who or "", ticket)
                    return self._ok({"file": ticket})
                if match := re.fullmatch(r"/api/video/([^/]+)/voz", path):
                    return self._ok(save_voice(root, urllib.parse.unquote(match.group(1)), self.rfile.read(length)))
                if match := re.fullmatch(r"/api/video/([^/]+)/material", path):           # links, channels, tags
                    return self._ok(set_material(root, urllib.parse.unquote(match.group(1)),
                                                 json.loads(self.rfile.read(length) or b"{}")))
                if match := re.fullmatch(r"/api/video/([^/]+)/material/clip", path):     # an own clip, streamed
                    query = urllib.parse.parse_qs(url.query)
                    return self._ok(save_clip(root, urllib.parse.unquote(match.group(1)), (query.get("name") or [""])[0],
                                              (query.get("tags") or [""])[0], self.rfile, length))
                body = json.loads(self.rfile.read(length) or b"{}")
                if who:                                    # a partner: the channel named in the body is theirs too
                    if path in PARTNER_WITH_CHANNEL and str(body.get("channel") or "") not in mine:
                        return self._fail(403, "Ese canal no es tuyo")
                    if re.fullmatch(r"/api/video/[^/]+/channel", path) and str(body.get("channel") or "") not in mine:
                        return self._fail(403, "Ese canal no es tuyo")
                    if path == "/api/agenda":              # their channels' days and hours, pinning their videos
                        if any(k in body for k in ("lead_hours", "buffer", "morning_hour")):
                            return self._fail(403, "Eso es de todo el estudio")
                        if body.get("channel") and str(body["channel"]) not in mine:
                            return self._fail(403, "Ese canal no es tuyo")
                        if body.get("assign") and video_channel(root, str(body["assign"])) not in mine:
                            return self._fail(403, "Ese vídeo no es tuyo")
                        from . import agenda

                        agenda.update(root, body)
                        return self._ok(partner_agenda(root, mine)["settings"])
                    if path == "/api/scripts/similar" and video_channel(root, str(body.get("slug") or "")) not in mine:
                        return self._fail(403, "Ese vídeo no es tuyo")
                    if path == "/api/ideas/save":          # their saved ideas: only to their channels
                        from . import niche_ideas

                        if body.get("remove"):
                            if not partner_idea_is_theirs(root, mine, str(body["remove"])):
                                return self._fail(403, "Esa idea no es tuya")
                            niche_ideas.unsave(root, str(body["remove"]))
                        elif str(body.get("channel") or "") not in mine:
                            return self._fail(403, "Elige uno de tus canales")
                        else:
                            idea_id = str((body.get("idea") or {}).get("id") or "")
                            if any(i.get("id") == idea_id and i.get("channel") not in mine for i in niche_ideas.saved(root)):
                                return self._fail(403, "Esa idea ya la guardó otra persona")   # saving replaces by id
                            niche_ideas.save(root, body.get("idea") or {}, str(body["channel"]))
                        return self._ok([i for i in niche_ideas.saved(root) if i.get("channel") in mine])
                    if path == "/api/board/idea":
                        if body.get("delete"):
                            if not partner_idea_is_theirs(root, mine, str(body["delete"])):
                                return self._fail(403, "Esa idea no es tuya")
                        elif str(body.get("channel") or "") not in mine:
                            return self._fail(403, "Elige uno de tus canales")
                    if path == "/api/telegram/link":       # a code for «/start <code>» to the bot (bot.py links it)
                        bot_token = RunContext.create("_web", root=root).env("TELEGRAM_BOT_TOKEN", required=False)
                        if not bot_token:
                            raise ValueError("El estudio aún no tiene bot de Telegram: pídeselo a quien lo administra")
                        code = usuarios.link_code(root, who)
                        bot = cached(f"botname:{bot_token[:8]}", 3600, lambda: _bot_name(bot_token))
                        return self._ok({"code": code, "bot": bot, "url": f"https://t.me/{bot}?start={code}" if bot else ""})
                    if path == "/api/telegram/unlink":
                        usuarios.unlink_chat(root, who)
                        return self._ok({"ok": True})
                    if path == "/api/channels":            # their new channel: its look only from one of theirs
                        if str(body.get("base") or "") and str(body["base"]) not in mine:
                            return self._fail(403, "Ese canal no es tuyo")
                        made = create_channel(root, body)
                        usuarios.add_channel(root, who, made["channel"])
                        return self._ok(made)
                    if path == "/api/search":
                        found = search_videos(root, str(body.get("q") or "")[:200000])
                        return self._ok({**found, "results": [r for r in found["results"] if r.get("channel") in mine], "ideas": []})
                if path == "/api/videos":
                    from . import limites

                    limites.charge(root, who or "")       # a new video is paid work: it counts in the partner's day
                    return self._ok(create_video(root, body, who or ""))
                if path == "/api/copia":                   # «Hacer copia ahora»
                    from . import copia

                    return self._ok({"made": copia.make(root).name, "backup": copia.info(root)})
                if match := re.fullmatch(r"/api/video/([^/]+)/retencion", path):   # {csv}: YouTube Studio's export
                    from . import retencion

                    slug = urllib.parse.unquote(match.group(1))
                    find_video(root, slug)
                    ctx = RunContext.create(slug, root=root)
                    if not (ctx.work_dir / "timeline.json").is_file():
                        raise ValueError("Este vídeo aún no tiene montaje")
                    text = str(body.get("csv") or "")
                    (ctx.out_dir / "retencion.csv").write_text(text, encoding="utf-8")
                    return self._ok(retencion.analyse(ctx, text))
                if match := re.fullmatch(r"/api/video/([^/]+)/doblaje", path):   # {lang, script, title} | {lang, manual}
                    from . import doblaje

                    slug, lang = urllib.parse.unquote(match.group(1)), str(body.get("lang") or "")
                    if lang not in doblaje.NAMES:
                        raise ValueError("Idioma desconocido")
                    if "on" in body:                       # «Doblar a …» / «No doblar a …»
                        return self._ok(doblaje.choose(root, slug, lang, bool(body["on"])))
                    if "manual" in body:
                        return self._ok(doblaje.mark_manual(root, slug, lang, bool(body["manual"])))
                    if body.get("approve"):                # the adapted script checked: the voice can be read
                        return self._ok(doblaje.approve(root, slug, lang))
                    return self._ok(doblaje.set_script(root, slug, lang, str(body.get("script") or ""),
                                                       str(body.get("title") or "")))
                if match := re.fullmatch(r"/api/experimentos/([^/]+)", path):     # {tags, retention30, retentionAvg, ctr}
                    from . import experimentos

                    slug = urllib.parse.unquote(match.group(1))
                    if not find_video(root, slug).is_dir():
                        raise ValueError("Vídeo desconocido")
                    return self._ok(experimentos.set_notes(root, slug, body))
                if match := re.fullmatch(r"/api/video/([^/]+)/miniatura-ia", path):   # {refs, text, count}
                    return self._ok(ai_thumbnail(root, urllib.parse.unquote(match.group(1)), body))
                if match := re.fullmatch(r"/api/video/([^/]+)/(retry|archive|hold|unhold|stop|redo)", path):
                    slug, verb = urllib.parse.unquote(match.group(1)), match.group(2)
                    if verb in ("hold", "unhold"):
                        return self._ok(hold(root, slug, verb == "hold"))
                    if verb == "redo":
                        return self._ok(redo(root, slug, [str(x) for x in body.get("stages") or ["planner"]]))
                    action = {"retry": retry, "archive": archive, "stop": stop}[verb]
                    return self._ok(action(root, slug))
                if path == "/api/settings":
                    return self._ok(settings(root, body))
                if path == "/api/search":                  # {q}: a whole pasted script does not fit in a URL
                    return self._ok(search_videos(root, str(body.get("q") or "")[:30000]))
                if path == "/api/ytbench":
                    return self._ok(background(root, "velocidad-youtube", ["--velocidad-youtube"]))
                if path == "/api/scenebench":             # offline: not one request to YouTube
                    return self._ok(background(root, "comparar-escenas", ["--comparar-escenas"]))
                if path == "/api/restart-queue":
                    return self._ok(restart_queue(root))
                if path == "/api/youtube/retry":
                    return self._ok(youtube_retry_now(root))
                if match := re.fullmatch(r"/api/video/([^/]+)/for-claude", path):
                    return self._ok({"text": for_claude(root, urllib.parse.unquote(match.group(1)))})
                if match := re.fullmatch(r"/api/video/([^/]+)/rescate", path):       # new titles and thumbnails for it
                    from . import rescate

                    slug = urllib.parse.unquote(match.group(1))
                    find_video(root, slug)
                    return self._ok({"rescue": rescate.propose(root, slug)})
                if match := re.fullmatch(r"/api/video/([^/]+)/porque", path):        # analyse it again now
                    from . import porque

                    return self._ok({"report": porque.analyse(root, urllib.parse.unquote(match.group(1)))})
                if match := re.fullmatch(r"/api/piloto/([\w-]+)", path):          # {on, perDay}
                    from . import autopilot

                    if match.group(1) not in channels(root):
                        raise ValueError("No existe ese canal")
                    return self._ok(autopilot.configure(root, match.group(1), body.get("on"), body.get("perDay")))
                if match := re.fullmatch(r"/api/piloto/([\w-]+)/(hacer|saltar)", path):   # {id}
                    from . import autopilot

                    channel, video_id = match.group(1), str(body.get("id") or "")
                    if channel not in channels(root) or not re.fullmatch(r"[\w-]{0,20}", video_id):
                        raise ValueError("Canal o vídeo no válido")
                    if match.group(2) == "saltar":
                        return self._ok(autopilot.skip(root, channel, video_id))
                    return self._ok(background(root, f"piloto-{channel}", [f"--autopiloto={channel}:{video_id}"]))
                if match := re.fullmatch(r"/api/video/([^/]+)/capcut", path):
                    slug = urllib.parse.unquote(match.group(1))
                    if not (root / "out" / slug / "video-final.mp4").is_file():
                        raise ValueError("Primero tiene que estar el vídeo terminado")
                    (root / "out" / slug / f"{slug}-capcut.zip").unlink(missing_ok=True)
                    return self._ok(background(root, f"capcut-{slug}", [f"--capcut={slug}"]))
                if match := re.fullmatch(r"/api/video/([^/]+)/exportar", path):
                    slug = urllib.parse.unquote(match.group(1))
                    if not (root / "out" / slug / "video-final.mp4").is_file():
                        raise ValueError("Primero tiene que estar el vídeo terminado")
                    (root / "out" / slug / f"{slug}-premiere.zip").unlink(missing_ok=True)
                    return self._ok(background(root, f"exportar-{slug}", [f"--exportar={slug}"]))
                if match := re.fullmatch(r"/api/video/([^/]+)/pilot", path):     # {on, reference}: the scene pilot
                    from . import piloto

                    slug = urllib.parse.unquote(match.group(1))
                    if body.get("on") is False:
                        return self._ok(piloto.disable(root, slug))
                    if body.get("report"):
                        return self._ok(piloto.report(root, slug, body.get("reference") or None))
                    return self._ok(piloto.enable(root, slug, body.get("reference") or None))
                if match := re.fullmatch(r"/api/video/([^/]+)/prueba", path):     # {} make the copy · {report}: compare
                    from . import prueba

                    slug = urllib.parse.unquote(match.group(1))
                    if body.get("report"):
                        if not prueba.state(root, slug)["of"]:
                            raise ValueError("Ese vídeo no es una copia de prueba")
                        return self._ok(background(root, f"prueba-{slug}", [f"--informe-prueba={slug}"]))
                    return self._ok(prueba.create(root, slug))
                if path == "/api/update":
                    return self._ok(update_code(root))
                if path == "/api/youtube":                 # {action: connect | code | upload | approve | reject, …}
                    from . import youtube_upload

                    return self._ok(youtube_upload.studio_action(root, body, mine if who else None))
                if path == "/api/upload/discard":          # «Para subir» → «Descartar»: {slugs: [...]}
                    slugs = body.get("slugs") or []
                    if not isinstance(slugs, list) or not slugs:
                        return self._fail(400, "Marca al menos un vídeo")
                    return self._ok(discard(root, slugs))
                if path == "/api/queue":
                    return self._ok(start_queue(root))
                if path == "/api/queue/retry-all":
                    return self._ok(retry_all(root))
                if path == "/api/agenda":                  # days and time of a channel, options, pin a video to a day
                    from . import agenda

                    return self._ok(agenda.update(root, body))
                if path == "/api/voices":                  # {channel, voice_id, name, model_id, stability, …}
                    from . import tts

                    if str(body.get("channel") or "") not in channels(root):
                        raise ValueError("Canal desconocido")
                    return self._ok(tts.set_voice(root, str(body["channel"]), body))
                if path == "/api/dubbing":                 # {channel, languages, voices: {lang: {voice_id}}, existing}
                    from . import tts

                    if str(body.get("channel") or "") not in channels(root):
                        raise ValueError("Canal desconocido")
                    return self._ok(tts.set_dubbing(root, str(body["channel"]), body))
                if path == "/api/voices/test":             # {channel | voice_id, text}: a short sample to listen to
                    from . import tts

                    voice = tts.voice_for(root, str(body.get("channel") or "")) or {}
                    if body.get("voice_id"):                # what the page has now, saved or not: provider, model, speed…
                        given = {k: body[k] for k in ("voice_id", "provider", "engine", "model_id", "language_boost")
                                 if body.get(k) not in (None, "")}
                        for k in ("speed", "pitch", "volume", "stability", "similarity", "style"):
                            if body.get(k) not in (None, ""):
                                given[k] = float(body[k])
                        if given.get("provider") != voice.get("provider"):
                            voice = {}
                        if given.get("provider") == "ai84":
                            given.setdefault("engine", "minimax")
                            if given.get("model_id") not in tts.MINIMAX_MODELS:
                                given.pop("model_id", None)
                        voice = tts.with_defaults({**voice, **given})
                        if tts.is_minimax(voice) and not voice.get("language_boost"):
                            lang = str(body.get("language") or "es")[:2]
                            voice["language_boost"] = tts.LANGUAGE_BOOST.get(lang, "auto")
                    if not voice.get("voice_id"):
                        raise ValueError("Pon el ID de la voz")
                    samples = {"pt": "Este é um teste da voz do canal. É assim que vai soar a narração dos seus vídeos.",
                               "en": "This is a test of the channel's voice. This is how your videos will sound.",
                               "de": "Das ist ein Test der Kanalstimme. So wird die Erzählung deiner Videos klingen.",
                               "fr": "Ceci est un test de la voix de la chaîne. Voici comment sonnera la narration de tes vidéos.",
                               "it": "Questa è una prova della voce del canale. Così suonerà la narrazione dei tuoi video."}
                    text = str(body.get("text") or "").strip()[:600] or samples.get(str(body.get("language") or "")[:2]) or \
                        "Esta es una prueba de la voz del canal. Así sonará la narración de tus vídeos."
                    name = f"prueba-{re.sub(r'[^a-z0-9-]', '', str(body.get('channel') or 'voz').lower())}-{int(time.time())}.mp3"
                    tts.generate(tts.keys(root), text, voice, root / "out" / "_voces" / name, log=lambda *_: None)
                    return self._ok({"url": f"/files/_voces/{name}"})
                if match := re.fullmatch(r"/api/library/([a-z0-9-]+)/remove", path):    # {id} or {} (all of it)
                    from . import library

                    library.remove(root, match.group(1), body.get("id") or None)
                    return self._ok({"ok": True})
                if path == "/api/scripts/similar":         # {slug, refresh?}: «más como este» (a video that worked)
                    from . import organizar

                    slug = str(body.get("slug") or "")
                    if not re.fullmatch(r"[\w-]{1,80}", slug):
                        raise ValueError("Vídeo no válido")
                    return self._ok(organizar.similar_ideas(root, slug, refresh=bool(body.get("refresh"))))
                if path == "/api/compilations":            # {channel}: a long compilation, in the background
                    channel = str(body.get("channel") or "")
                    if not CHANNEL.match(channel):
                        raise ValueError("Canal no válido")
                    return self._ok(background(root, "compilacion", [f"--compilar={channel}"]))
                if path == "/api/scripts/draft":           # {channel, idea: {title, note…}} → a first draft
                    from . import organizar

                    return self._ok(organizar.draft_script(root, str(body.get("channel") or ""), body.get("idea") or {}))
                if path == "/api/board/temas":             # {channel}: two weeks of topics its worlds can show
                    from . import temas

                    channel = str(body.get("channel") or "")
                    if channel not in channels(root):
                        raise ValueError("Elige un canal de simulación")
                    return self._ok({"added": temas.calendar(root, channel, int(body.get("count") or 10),
                                                             serie=str(body.get("serie") or ""))})
                if path == "/api/board/idea":
                    from . import agenda

                    if body.get("delete"):
                        agenda.remove_idea(root, str(body["delete"]))
                        return self._ok({"ok": True})
                    return self._ok(agenda.add_idea(root, str(body.get("title") or ""), str(body.get("channel") or ""),
                                                    str(body.get("note") or ""), str(body.get("date") or "")))
                if path == "/api/channels":                # a new channel profile
                    return self._ok(create_channel(root, body))
                if path == "/api/apertura":                # {channel, title, script, ask, url|file, start, end, language}
                    ticket = str(body.get("file") or "") if re.fullmatch(r"[0-9a-f]{12}", str(body.get("file") or "")) \
                        else secrets.token_hex(6)          # an uploaded video keeps its ticket
                    folder = root / "out" / "_tareas"
                    folder.mkdir(parents=True, exist_ok=True)
                    keep = ("channel", "title", "script", "ask", "url", "start", "end", "language", "subtitles")
                    request = {k: body.get(k) for k in keep}
                    if body.get("file"):
                        request["file"] = str(folder / f"apertura-{ticket}.mp4")
                    (folder / f"apertura-{ticket}.json").write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
                    (folder / f"apertura-{ticket}.resultado.json").unlink(missing_ok=True)
                    background(root, f"apertura-{ticket}", [f"--apertura={folder / f'apertura-{ticket}.json'}"])
                    return self._ok({"token": ticket})
                if path == "/api/hook":                    # {title, script, channel}: before recording
                    from . import hook

                    channel = str(body.get("channel") or "")
                    ctx = RunContext.create("_gancho", root=root, channel=channel if channel in channels(root) else None)
                    title = str(body.get("title") or "").strip()
                    if not title:
                        raise ValueError("Pon el título que vas a usar: el gancho se mide contra él")
                    return self._ok(hook.review(ctx, title, str(body.get("script") or "")))
                if path == "/api/scripts/fix":             # {script, title, channel, references}: the sentences without an
                    from . import imagen_guion, referencias          # image rewritten over something filmed

                    channel = str(body.get("channel") or "")
                    ctx = RunContext.create("_imagen", root=root, channel=channel if channel in channels(root) else None)
                    sources = referencias.read(ctx, body.get("references") or "")
                    return self._ok(imagen_guion.fix(ctx, str(body.get("script") or ""), str(body.get("title") or ""),
                                                     sources))
                if path == "/api/imagen":                  # {script, title, channel}: what can be shown, before recording
                    from . import imagen_guion

                    channel = str(body.get("channel") or "")
                    ctx = RunContext.create("_imagen", root=root, channel=channel if channel in channels(root) else None)
                    return self._ok(imagen_guion.review(ctx, str(body.get("script") or ""), str(body.get("title") or "")))
                if path == "/api/scenes":                  # {script, channel}: the lines no simulated world can show
                    from . import simulacion

                    channel = str(body.get("channel") or "")
                    ctx = RunContext.create("_escenas", root=root, channel=channel if channel in channels(root) else None)
                    if not simulacion.active(ctx):
                        raise ValueError("Ese canal no es de simulación")
                    return self._ok(simulacion.review_script(ctx, str(body.get("script") or "")))
                if path == "/api/notify":                  # {token?, studio_url?}: save, find the chat, send a test
                    from . import notify

                    return self._ok(notify.setup(RunContext.create("_web", root=root), str(body.get("token") or ""),
                                                 str(body.get("studio_url") or "")))
                if match := re.fullmatch(r"/api/review/([^/]+)/([A-Za-z0-9_-]+)", path):
                    from . import feedback

                    return self._ok(feedback.label(root, urllib.parse.unquote(match.group(1)), match.group(2),
                                                   body.get("verdict"), str(body.get("reason") or "")))
                if match := re.fullmatch(r"/api/video/([^/]+)/channel", path):      # {channel}
                    return self._ok(set_channel(root, urllib.parse.unquote(match.group(1)), str(body.get("channel") or "")))
                if match := re.fullmatch(r"/api/video/([^/]+)/published", path):    # {value: bool, url}
                    from .housekeeping import mark_published

                    return self._ok(mark_published(root, urllib.parse.unquote(match.group(1)), str(body.get("url") or ""),
                                                   bool(body.get("value", True))))
                if match := re.fullmatch(r"/api/decisions/([^/]+)/apply", path):
                    from . import decisions

                    slug = urllib.parse.unquote(match.group(1))
                    if (root / "work" / slug / "current.json").is_file() and running(_json(root / "work" / slug / "current.json")):
                        raise ValueError("Este vídeo se está haciendo ahora: espera a que termine")
                    count = decisions.apply(root, slug)
                    from .feedback import wrong_shots

                    if not count and not wrong_shots(root / "work" / slug):
                        raise ValueError("No has elegido ninguna opción todavía")
                    return self._ok({**background(root, f"corregir-{slug}", [f"--slug={slug}", "--force=fallback"]),
                                     "applied": count})
                if match := re.fullmatch(r"/api/decisions/([^/]+)/([A-Za-z0-9_-]+)", path):
                    from . import decisions

                    return self._ok(decisions.decide(root, urllib.parse.unquote(match.group(1)), match.group(2),
                                                     ok=body.get("ok"), pick=body.get("pick")))
                if match := re.fullmatch(r"/api/video/([^/]+)/fix", path):
                    return self._ok(fix_video(root, urllib.parse.unquote(match.group(1))))
                if path == "/api/radar":
                    return self._ok(background(root, "radar", ["--radar"]))
                if path == "/api/radar-semanal/ahora":      # this week's pass now (what fits in the quota)
                    return self._ok(background(root, "radar-semanal", ["--radar-semanal"]
                                               + (["--a-fondo"] if body.get("deep") else [])))
                if path == "/api/radar-semanal/marca":      # {kind: formato|canal, key, mark: favorito|descartado|""}
                    from . import radar_formatos

                    return self._ok(radar_formatos.set_mark(root, str(body.get("kind") or ""), str(body.get("key") or ""),
                                                            str(body.get("mark") or "")))
                if path == "/api/radar-diario/ahora":       # what is left of today's units, now
                    return self._ok(background(root, "radar-diario", ["--radar-diario"]))
                if path == "/api/radar-diario/marca":       # {key, mark: favorito|descartado|""}
                    from . import radar_diario

                    return self._ok(radar_diario.set_mark(root, str(body.get("key") or ""), str(body.get("mark") or "")))
                if path == "/api/radar-diario/hacer":       # {key, channel, more}: a draft on that topic
                    from . import radar_diario

                    return self._ok(radar_diario.draft(root, str(body.get("key") or ""), str(body.get("channel") or ""),
                                                       bool(body.get("more"))))
                if path == "/api/pistas/ahora":             # what is left of today's units, now
                    return self._ok(background(root, "pistas", ["--pistas"]))
                if path == "/api/pistas/marca":             # {key, mark: favorito|descartado|""}
                    from . import radar_pistas

                    return self._ok(radar_pistas.set_mark(root, str(body.get("key") or ""), str(body.get("mark") or "")))
                if path == "/api/pistas/hacer":             # {key, channel, more}: a draft on that idea
                    from . import radar_pistas

                    return self._ok(radar_pistas.draft(root, str(body.get("key") or ""), str(body.get("channel") or ""),
                                                       bool(body.get("more"))))
                if path == "/api/pistas/prueba":            # {name, channel, goal, key} | {id, videos} | {id, remove}
                    from . import prueba_nicho

                    if body.get("id") and body.get("remove"):
                        return self._ok(prueba_nicho.remove(root, str(body["id"])))
                    if body.get("id"):
                        return self._ok(prueba_nicho.set_videos(root, str(body["id"]), body.get("videos") if isinstance(body.get("videos"), list) else []))
                    return self._ok(prueba_nicho.create(root, str(body.get("name") or ""), str(body.get("channel") or ""),
                                                        body.get("goal"), str(body.get("key") or "")))
                if path == "/api/analitica/ahora":          # YouTube Analytics of the connected channels, now
                    return self._ok(background(root, "analitica", ["--analitica"]))
                if path == "/api/radar-semanal/rpm":        # {currency, general, channels: {canal: rpm}}: only in out/
                    from . import radar_formatos

                    return self._ok(radar_formatos.save_rpm(root, body))
                if path == "/api/radar-semanal/copiar":     # {key, channel, more}: a draft with that formula
                    from . import radar_formatos

                    return self._ok(radar_formatos.copy_format(root, str(body.get("key") or ""), str(body.get("channel") or ""),
                                                               bool(body.get("more"))))
                if path == "/api/radar-semanal/importar":   # {text}: channels from a pasted list or a CSV
                    from . import radar_semanal

                    return self._ok(radar_semanal.import_text(root, str(body.get("text") or "")[:2_000_000]))
                if path == "/api/recomendaciones/idiomas":  # {topic}: that topic in every language that fits today
                    topic = " ".join(str(body.get("topic") or "").split())[:120]
                    if len(topic) < 3:
                        raise ValueError("Escribe un tema")
                    return self._ok(background(root, "huecos-idiomas", [f"--huecos-idiomas={topic}"]))
                if path == "/api/material-primero/nuevo":           # «material primero»: a video from its title, then its research
                    from . import expediente

                    slug = expediente.create(root, str(body.get("title") or ""), str(body.get("channel") or ""),
                                             str(body.get("kind") or "top"), int(body.get("count") or 5),
                                             float(body.get("minutes") or 6), str(body.get("tone") or ""),
                                             [str(l) for l in (body.get("links") or [])])
                    return self._ok({"slug": slug, **material_step(root, slug, "expediente")})
                if match := re.fullmatch(r"/api/material-primero/([^/]+)/investigar", path):    # the research again
                    return self._ok(material_step(root, urllib.parse.unquote(match.group(1)), "expediente"))
                if match := re.fullmatch(r"/api/material-primero/([^/]+)/bloques", path):   # the script by blocks
                    return self._ok(material_step(root, urllib.parse.unquote(match.group(1)), "bloques"))
                if match := re.fullmatch(r"/api/material-primero/([^/]+)/montar", path):   # {confirm}: after the MB
                    if not body.get("confirm"):
                        raise ValueError("Confirma antes los MB que va a bajar por el proxy")
                    return self._ok(material_step(root, urllib.parse.unquote(match.group(1)), "montar"))
                if match := re.fullmatch(r"/api/material-primero/([^/]+)/bloque", path):    # {position, action, ref}
                    from . import bloques
                    from .context import RunContext as BlocksContext    # an alias: never shadow the handler's name

                    ctx = BlocksContext.create(urllib.parse.unquote(match.group(1)), root=root)
                    return self._ok(bloques.edit(ctx, int(body.get("position", -1)), str(body.get("action") or ""),
                                                 str(body.get("ref") or "") or None))
                if path == "/api/formula/analizar":         # {links, niche}: the formula report of 5-8 references
                    links = str(body.get("links") or "")
                    return self._ok(background(root, "formula", [f"--formula={links}",
                                                                 f"--nicho={str(body.get('niche') or '')[:80]}"]))
                if path == "/api/formula/montaje":          # {key, confirm}: only after seeing the MB through the proxy
                    from . import formula

                    report = formula.load(root, str(body.get("key") or ""))
                    if not body.get("confirm"):
                        return self._ok(formula.montage(root, report, confirm=False))
                    return self._ok(background(root, "formula-montaje", [f"--formula-montaje={report['key']}"]))
                if path == "/api/formula/crear":            # {key, name}: the channel from the formula
                    from . import formula

                    words, llm = formula.production(root)
                    return self._ok(formula.create_channel(root, formula.load(root, str(body.get("key") or "")),
                                                           str(body.get("name") or ""), llm_fn=llm))
                if path == "/api/formula/piloto":           # {key, slug}: the pilot measured next to the references
                    from . import formula

                    return self._ok({"table": formula.pilot_table(root, formula.load(root, str(body.get("key") or "")),
                                                                  str(body.get("slug") or ""))})
                if path == "/api/formula/visto":            # {key}: the owner saw the pilot: the autopilot may take it
                    from . import formula

                    formula.pilot_seen(root, str(body.get("key") or ""))
                    return self._ok({"ok": True})
                if path == "/api/recomendaciones/doblar":   # what to dub, measured again where the quota allows
                    return self._ok(background(root, "doblar", ["--doblar"]))
                if path == "/api/radar/gap":               # {topic}: measure a topic you have in mind (~400 units)
                    from . import huecos

                    return self._ok(huecos.evaluate(root, str(body.get("topic") or "")))
                if path == "/api/news":                    # «Noticias del día» now, not tomorrow morning
                    return self._ok(background(root, "noticias", ["--noticias"]))
                if path == "/api/ideas":                   # {seed: {kind: niche|video, …}, more: bool}
                    from . import niche_ideas

                    seed = body.get("seed") or {}
                    if seed.get("kind") not in ("niche", "video"):
                        raise ValueError("¿Ideas de qué?")
                    return self._ok(niche_ideas.ideas(root, seed, more=bool(body.get("more"))))
                if path == "/api/ideas/save":
                    from . import niche_ideas

                    if body.get("remove"):
                        return self._ok(niche_ideas.unsave(root, str(body["remove"])))
                    return self._ok(niche_ideas.save(root, body.get("idea") or {}, str(body.get("channel") or "")))
                if path == "/api/niche-channel":
                    from . import niche_ideas

                    return self._ok(niche_ideas.make_profile(root, str(body.get("query") or ""), str(body.get("name") or "")))
                if match := re.fullmatch(r"/api/mychannel/([^/]+)/handle", path):    # {handle}: @TheirChannel
                    channel = urllib.parse.unquote(match.group(1))
                    if channel not in channels(root):
                        return self._fail(404, "No existe")
                    settings(root, {"my_channels": {channel: str(body.get("handle") or "").strip()}})
                    return self._ok({"ok": True})
                if match := re.fullmatch(r"/api/mychannel/([^/]+)", path):
                    channel = urllib.parse.unquote(match.group(1))
                    if channel not in channels(root):
                        return self._fail(404, "No existe")
                    return self._ok(background(root, f"canal-{channel}", [f"--mi-canal={channel}"]))
            except ValueError as error:
                from .limites import Limit

                return self._fail(429 if isinstance(error, Limit) else 400, str(error))
            except FileExistsError as error:
                return self._fail(400, str(error))
            except FileNotFoundError:
                return self._fail(404, "No existe")
            except Exception as error:
                return self._fail(500, f"{type(error).__name__}: {error}")
            self._fail(404, "No existe")

    return Handler


def _reload_on_new_code(root: Path, every: float = 120.0) -> None:
    """On the server the studio keeps itself up to date: it pulls the code every 2 minutes and, when it changed,
    restarts with it (the queue does the same between videos). No more `git pull && systemctl restart`."""

    import subprocess

    def head() -> str:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()

    running_code = head()
    while running_code:
        time.sleep(every)
        try:
            from . import puerta

            puerta.pull(root, who="estudio")       # only code that passes the quick check reaches the disk
        except (OSError, subprocess.SubprocessError):
            continue
        if head() not in ("", running_code):
            print("Código nuevo (git pull): el estudio se reinicia con él", flush=True)
            os.execv(sys.executable, [sys.executable, *sys.argv])


def serve(port: int = 8080, host: str = "127.0.0.1", root: Path = PROJECT_ROOT, open_browser: bool = True) -> None:
    ctx = RunContext.create("_web", root=root)
    password = ctx.env("WEB_PASSWORD", required=False) or ""
    if host not in ("127.0.0.1", "localhost", "::1") and not password:
        raise SystemExit("Para abrir el estudio fuera de este equipo pon WEB_PASSWORD=… en .env")
    server = ThreadingHTTPServer((host, port), make_handler(root, password))
    warm_channels(root)
    if host in ("127.0.0.1", "localhost") and not sys.platform.startswith(("win", "darwin")) and not os.environ.get("DISPLAY") \
            and ctx.section("watch").get("git_pull", True):
        threading.Thread(target=_reload_on_new_code, args=(root,), daemon=True).start()
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}"
    print(f"Estudio en {url}" + (" (con contraseña)" if password else "") + " · Ctrl+C para cerrar")
    desktop = sys.platform in ("win32", "darwin") or bool(os.environ.get("DISPLAY"))     # not on a server
    if open_browser and desktop and host in ("127.0.0.1", "localhost"):
        import webbrowser

        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
