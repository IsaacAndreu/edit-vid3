"""Upload finished videos to YouTube with the YouTube Data API (OAuth, one authorization per channel). docs/YOUTUBE.md.

Setup, once per machine and channel (the Google Cloud OAuth client is a «Desktop app», one project only):

1. Put the client JSON at ``data/youtube-auth/client_secret.json`` (never in git).
2. ``python main.py --youtube-auth --canal X``: open the printed link, pick the channel's account (or brand channel) and
   allow; the browser then fails to load ``http://localhost…``, which is expected: paste that address back. The
   refresh token is kept in ``data/youtube-auth/<canal>.json``.

Uploading: ``python main.py --upload SLUG`` sends ``out/<slug>/video-final.mp4`` with the title, description and tags
of ``out/<slug>/youtube.txt`` and the thumbnail when there is one, always as **private** and scheduled (``publishAt``)
for its day in the studio's calendar (pipeline/agenda.py: the channel's publishing days and time, or the day the
video is pinned to): ``per_day`` normal videos a publishing day per channel, and the videos marked
``tendencia: true`` in their config.yaml as soon as possible, on top of the day's normal one. With
``youtube_upload.auto: true`` the watcher's hourly round uploads every finished video by itself. The result goes to
``out/<slug>/published.json`` and Telegram; a scheduled video is also marked in ``publicado.json`` so the studio counts
it as uploaded. Nothing is ever made public by this program.

Quota (YouTube Data API docs, read 2026-11-21): videos.insert has its own bucket of 100 calls a day per project (1 per
upload), apart from the 10,000 daily units of the other methods (thumbnails.set costs 50, videos.list 1). Every quota
resets at midnight Pacific time. ``uploads_per_day`` (20) is the program's own cap, long videos and Shorts together.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlparse

FOLDER = Path("data") / "youtube-auth"
CLIENT_FILE = "client_secret.json"
MARKER = "published.json"                  # out/<slug>/: what this module did with the video
SHORTS_MARKER = "published-shorts.json"    # out/<slug>/: its Shorts already on YouTube
# upload: send videos · readonly: read the channel's uploads · force-ssl: schedule and edit · analytics: retention
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/youtube.force-ssl", "https://www.googleapis.com/auth/yt-analytics.readonly"]
INCOME = "https://www.googleapis.com/auth/yt-analytics-monetary.readonly"     # the RPM (pipeline/analitica.py), only the owner's
REDIRECT = "http://localhost:8765"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
CHUNK = 16 * 1024 * 1024
THUMBNAIL_MAX = 2 * 1024 * 1024            # YouTube's limit for a custom thumbnail
DEFAULTS: dict[str, Any] = {
    "auto": False, "dry_run": False, "category_id": "22", "notify": True, "title_option": 1,
    "schedule": True, "per_day": 1, "timezone": "Europe/Madrid", "min_lead_hours": 2,
    "fill_ahead": True, "max_days_ahead": 0, "backlog_all": False,
    "trends_asap": True, "trend_extra": 1, "max_per_day": 3, "gap_hours": 3,
    "uploads_per_day": 20, "fix_private": True,
    "shorts": False, "shorts_per_day": 1, "shorts_time": "12:00", "shorts_after_hour": 20, "shorts_reserve": 1,
    "review": {"enabled": True, "first": True, "every": 10},
}
FULL_VIDEO = {"es": "Vídeo completo", "en": "Full video", "pt": "Vídeo completo", "de": "Ganzes Video",
              "fr": "Vidéo complète", "it": "Video completo"}


class UploadError(RuntimeError):
    pass


# --- settings and files ----------------------------------------------------------------------------------------------

def settings(root: Path, channel: str | None = None) -> dict[str, Any]:
    """``youtube_upload`` of config.yaml, with the channel's own values (canales/<canal>.yaml) on top."""

    from .context import RunContext

    own = RunContext.create("_youtube", root=root, channel=channel or None).config.get("youtube_upload") or {}
    merged = {**DEFAULTS, **own}
    merged["review"] = {**DEFAULTS["review"], **(own.get("review") if isinstance(own.get("review"), dict) else {})}
    return merged


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(moment: datetime | None = None) -> str:
    return (moment or _now()).astimezone(timezone.utc).isoformat(timespec="seconds")


def _when(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.astimezone()      # a naive time is the server's local time


def marker(root: Path, slug: str) -> dict[str, Any]:
    return _read(root / "out" / slug / MARKER)


def channel_of(root: Path, slug: str) -> str:
    """The channel of a video: the one its upload recorded, else its profile (materiales/<canal>/<slug>/…)."""

    from .context import RunContext

    known = str(marker(root, slug).get("channel") or "")
    if known:
        return known
    try:
        return str(RunContext.create(slug, root=root).channel or "")
    except Exception:              # a folder in out/ whose materials are gone
        return ""


def is_trend(root: Path, slug: str) -> bool:
    """``tendencia: true`` in the video's config.yaml (or its series): a topic that is hot now, out as soon as possible."""

    from .context import RunContext

    try:
        return bool(RunContext.create(slug, root=root).config.get("tendencia"))
    except Exception:
        return False


def _slugs(root: Path) -> list[str]:
    out = root / "out"
    return sorted(f.name for f in out.iterdir() if f.is_dir() and not f.name.startswith("_")) if out.is_dir() else []


# --- OAuth -----------------------------------------------------------------------------------------------------------

def _session(http: Any = None) -> Any:
    if http is not None:
        return http
    import requests

    return requests.Session()


def client(root: Path) -> dict[str, str]:
    path = root / FOLDER / CLIENT_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise UploadError(f"Falta el cliente OAuth de Google en {FOLDER / CLIENT_FILE} (el JSON «Aplicación de escritorio»)") from error
    info = data.get("installed") or data.get("web") or {}
    if not info.get("client_id") or not info.get("client_secret"):
        raise UploadError(f"{FOLDER / CLIENT_FILE} no es un cliente OAuth válido")
    return {"client_id": info["client_id"], "client_secret": info["client_secret"], "token_uri": info.get("token_uri") or TOKEN_URL}


def token_path(root: Path, channel: str) -> Path:
    from .context import safe_name

    safe_name(channel)
    return root / FOLDER / f"{channel}.json"


def authorization_link(root: Path, income: bool = True) -> tuple[str, str]:
    """(link to open, PKCE verifier to keep until the code comes back). `income`: also to read what the channel earns,
    never asked to a partner."""

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    query = {
        "client_id": client(root)["client_id"], "redirect_uri": REDIRECT, "response_type": "code",
        "scope": " ".join([*SCOPES, INCOME] if income else SCOPES), "access_type": "offline", "prompt": "consent select_account",
        "code_challenge": challenge, "code_challenge_method": "S256", "include_granted_scopes": "true",
    }
    return f"{AUTH_URL}?{urlencode(query)}", verifier


def code_from(pasted: str) -> str:
    """The ``code`` of the pasted address (or the bare code)."""

    pasted = pasted.strip()
    if pasted.startswith("http"):
        values = parse_qs(urlparse(pasted).query)
        if values.get("error"):
            raise UploadError(f"Google respondió: {values['error'][0]}")
        if not values.get("code"):
            raise UploadError("La dirección pegada no tiene ?code=…: copia la de la barra del navegador tras «Permitir»")
        return values["code"][0]
    return pasted


def authorize(root: Path, channel: str, pasted: str, verifier: str, *, http: Any = None) -> dict[str, Any]:
    """Exchange the code, find which YouTube channel it belongs to and keep the refresh token."""

    http = _session(http)
    info = client(root)
    response = http.post(info["token_uri"], data={
        "code": code_from(pasted), "client_id": info["client_id"], "client_secret": info["client_secret"],
        "redirect_uri": REDIRECT, "grant_type": "authorization_code", "code_verifier": verifier,
    }, timeout=30)
    if not response.ok:
        raise UploadError(f"Google no aceptó el código: HTTP {response.status_code} {response.text[:200]}")
    tokens = response.json()
    if not tokens.get("refresh_token"):
        raise UploadError("Google no devolvió refresh_token: quita el acceso en myaccount.google.com/permissions y repite")
    me = http.get(f"{API}/channels", params={"part": "snippet", "mine": "true"},
                  headers={"Authorization": f"Bearer {tokens['access_token']}"}, timeout=30)
    items = (me.json().get("items") or []) if me.ok else []
    saved = {
        "channel": channel,
        "refreshToken": tokens["refresh_token"],
        "youtubeChannelId": items[0]["id"] if items else "",
        "youtubeChannelTitle": ((items[0].get("snippet") or {}).get("title") if items else "") or "",
        "scope": tokens.get("scope", ""),
        "authorizedAt": _stamp(),
    }
    path = token_path(root, channel)
    _write(path, saved)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return saved


def access_token(root: Path, channel: str, *, http: Any = None) -> str:
    saved = _read(token_path(root, channel))
    if not saved.get("refreshToken"):
        raise UploadError(f"El canal {channel} no está autorizado: python main.py --youtube-auth --canal {channel}")
    info = client(root)
    response = _session(http).post(info["token_uri"], data={
        "client_id": info["client_id"], "client_secret": info["client_secret"],
        "refresh_token": saved["refreshToken"], "grant_type": "refresh_token",
    }, timeout=30)
    if not response.ok:
        raise UploadError(f"La autorización de {channel} ya no vale (HTTP {response.status_code}): repite --youtube-auth --canal {channel}")
    return str(response.json()["access_token"])


def authorized_channels(root: Path) -> list[str]:
    """Channels with a saved authorization (the folder also holds the daily counters)."""

    folder = root / FOLDER
    names = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        if path.name == CLIENT_FILE or path.stem.startswith(("uploads-", "last-")):
            continue
        if _read(path).get("refreshToken"):
            names.append(path.stem)
    return names


# --- when a video goes out -------------------------------------------------------------------------------------------

def trend_extra(cfg: dict[str, Any], channel: str) -> int:
    """Trend videos a channel may get on top of its normal ones each day (a number, or {channel: n})."""

    value = cfg.get("trend_extra")
    if isinstance(value, dict):
        value = value.get(channel, 0)
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def daily_cap(cfg: dict[str, Any], channel: str) -> int:
    regular = max(1, int(cfg.get("per_day", 1) or 1))
    return max(regular, min(int(cfg.get("max_per_day", 3) or 3), regular + trend_extra(cfg, channel)))


def channel_times(root: Path, channel: str) -> list[tuple[datetime, bool]]:
    """(when it goes or went public, is it a trend video) of the channel's videos: the ones this module scheduled and
    the ones marked as uploaded by hand in the studio (publicado.json), which count as normal videos."""

    from . import housekeeping

    times: list[tuple[datetime, bool]] = []
    for slug in _slugs(root):
        mark = marker(root, slug)
        if mark.get("rejected"):
            continue
        if mark.get("youtubeId"):
            if mark.get("channel") == channel and (moment := _when(mark.get("publishAt"))):
                times.append((moment, bool(mark.get("trend"))))
            continue
        by_hand = housekeeping.published(root, slug)
        if by_hand and (moment := _when(by_hand.get("at"))) and channel_of(root, slug) == channel:
            times.append((moment, False))
    return times


def calendar(root: Path, channel: str, slug: str | None = None) -> dict[str, Any]:
    """The studio's calendar for this channel (pipeline/agenda.py): its publishing weekdays and time, the day this
    video is pinned to (if any) and the days pinned to the channel's other videos still to go up."""

    from . import agenda

    data = agenda.load(root)
    rule = agenda.rule(root, channel, data)
    pinned, reserved = "", []
    for name, day in (data.get("assigned") or {}).items():
        if name == slug:
            pinned = str(day)
        elif not marker(root, name).get("youtubeId") and channel_of(root, name) == channel:
            reserved.append(str(day))
    # a channel switched off in the calendar has no publishing days of its own: any day, at its time
    days = set(rule["days"]) if rule["enabled"] and rule["days"] else set(range(7))
    return {"days": days, "time": rule["time"], "pinned": pinned, "reserved": reserved}


def publish_slot(root: Path, channel: str, cfg: dict[str, Any], *, trend: bool = False, now: datetime | None = None,
                 times: list[tuple[datetime, bool]] | None = None, slug: str | None = None) -> datetime | None:
    """When this video should go public (UTC), by the studio's calendar: a normal video on the channel's next
    publishing day with room, at the channel's time (``per_day`` normal ones a day), or on the day it is pinned to;
    a day pinned to another video is kept for it. Trend videos as soon as possible, any day, on top of the normal
    ones: at most ``daily_cap`` videos a day, ``gap_hours`` apart. A full day moves the video to the next one."""

    from datetime import date as _date
    from zoneinfo import ZoneInfo

    if not cfg.get("schedule", True):
        return None
    plan = calendar(root, channel, slug)
    zone = ZoneInfo(str(cfg.get("timezone") or "Europe/Madrid"))
    hour, minute = (int(part) for part in plan["time"].split(":", 1))
    now = (now or _now()).astimezone(zone)
    earliest = (now + timedelta(hours=float(cfg.get("min_lead_hours", 2)))).replace(second=0, microsecond=0)
    gap = timedelta(hours=float(cfg.get("gap_hours", 3) or 0))
    taken = [(moment.astimezone(zone), is_trend_video) for moment, is_trend_video in
             (times if times is not None else channel_times(root, channel))]
    regular = max(1, int(cfg.get("per_day", 1) or 1))
    cap = daily_cap(cfg, channel)

    def place(day: Any, kept_for_others: bool) -> datetime | None:
        same_day = sorted(moment for moment, _trend in taken if moment.date() == day)
        regulars = sum(1 for moment, is_trend_video in taken if moment.date() == day and not is_trend_video)
        if kept_for_others:
            regulars += plan["reserved"].count(day.isoformat())
        if len(same_day) >= cap or not (trend or regulars < regular):
            return None
        base = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
        if trend and cfg.get("trends_asap", True) and day == now.date():
            base = earliest
        if not trend and base < earliest:
            return None                        # a normal video keeps the channel's time: too late that day
        candidate = max(base, earliest)
        for _attempt in range(cap + 2):
            close = [moment for moment in same_day if abs(moment - candidate) < gap]
            if not close:
                break
            candidate = max(close) + gap
        if candidate.date() == day and not any(abs(moment - candidate) < gap for moment in same_day):
            return candidate.astimezone(timezone.utc)
        return None

    if plan["pinned"] and not trend:           # the day you pinned it to in the calendar, whatever weekday it is
        try:
            pinned = _date.fromisoformat(plan["pinned"])
        except ValueError:
            pinned = None
        if pinned is not None and pinned >= now.date() and (found := place(pinned, False)):
            return found
    day = now.date()
    for _ in range(366):
        if (trend or day.weekday() in plan["days"]) and (found := place(day, True)):
            return found
        day += timedelta(days=1)
    return None


# --- what is sent ----------------------------------------------------------------------------------------------------

def _clean(text: str, limit: int) -> str:
    text = str(text or "").replace("<", "‹").replace(">", "›").strip()     # YouTube rejects «<» and «>»
    data = text.encode("utf-8")
    return data[:limit].decode("utf-8", errors="ignore").strip() if len(data) > limit else text


HEADINGS = ("TÍTULO", "DESCRIPCIÓN", "ETIQUETAS", "COMENTARIO FIJADO", "POST DE COMUNIDAD", "SUBTÍTULOS", "MINIATURA",
            "TEXTOS DE MINIATURA", "FOTOGRAMAS")


def read_package(path: Path) -> dict[str, Any]:
    """{titles, description, tags} of an out/<slug>/youtube.txt (pipeline/publish.py and package.write_titles)."""

    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise UploadError(f"Falta {path.parent.name}/youtube.txt (¿terminó el vídeo?)") from error
    blocks: dict[str, list[str]] = {}
    current = ""
    for line in lines:
        heading = next((h for h in HEADINGS if line.startswith(h) and line == line.strip()
                        and (line == h or line[len(h)] in " (:")), "")
        if heading:
            current = heading
            blocks.setdefault(current, [])
        elif current:
            blocks[current].append(line)
    titles = [re.sub(r"^\d+\.\s+", "", t).strip() for t in blocks.get("TÍTULO", []) if t.strip()]
    description = "\n".join(blocks.get("DESCRIPCIÓN", [])).strip()
    tags = [t.strip() for t in " ".join(blocks.get("ETIQUETAS", [])).split(",") if t.strip()]
    return {"titles": titles, "description": description, "tags": tags}


def generated_media(root: Path, slug: str) -> bool:
    """The video shows pictures made with AI (its credits file counts them). Drawings count too: declaring one too
    many costs nothing, a missing declaration can."""

    try:
        return "generada(s) con IA" in (root / "out" / slug / "creditos.txt").read_text("utf-8")
    except OSError:
        return False


def metadata(root: Path, slug: str, cfg: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """(videos.insert body, channel) from out/<slug>/youtube.txt. Always private."""

    from .context import RunContext

    package = read_package(root / "out" / slug / "youtube.txt")
    if not package["titles"]:
        raise UploadError(f"{slug}: youtube.txt no tiene título")
    ctx = RunContext.create(slug, root=root)
    channel = str(ctx.channel or "")
    if not channel:
        raise UploadError(f"{slug}: el vídeo no tiene canal")
    language = str(ctx.section("align").get("language", "es")).split("-")[0]
    option = min(len(package["titles"]), max(1, int(cfg.get("title_option", 1) or 1)))
    tags = list(package["tags"])
    while tags and len(",".join(tags)) > 450:
        tags.pop()
    body = {
        "snippet": {"title": _clean(package["titles"][option - 1], 100), "description": _clean(package["description"], 4900),
                    "tags": tags, "categoryId": str(cfg.get("category_id") or "22"),
                    "defaultLanguage": language, "defaultAudioLanguage": language},
        "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
                   # YouTube asks to declare generated pictures that could pass for real ones (support 14328491)
                   **({"containsSyntheticMedia": True} if generated_media(root, slug) else {})},
    }
    return body, channel


def thumbnail_file(root: Path, slug: str) -> Path | None:
    """Your own thumbnail (materiales/<vídeo>/miniatura.jpg|png), else the AI one, else the first automatic one; only
    files YouTube takes (under 2 MB)."""

    from .context import find_video

    out = root / "out" / slug
    options: list[Path] = []
    try:
        folder = find_video(root, slug)
        options += [folder / "miniatura.jpg", folder / "miniatura.png"]
    except Exception:
        pass
    options += [out / "miniatura.jpg", out / "miniatura.png", *sorted((out / "miniaturas-ia").glob("*.jpg")),
                out / "miniaturas" / "miniatura-1.jpg"]
    return next((p for p in options if p.is_file() and 0 < p.stat().st_size <= THUMBNAIL_MAX), None)


def send_file(http: Any, token: str, video: Path, body: dict[str, Any], *, sleep: Callable[[float], Any] = time.sleep) -> str:
    """A resumable videos.insert of ``video`` with ``body``; returns the new video's id."""

    if body.get("status", {}).get("privacyStatus") != "private":
        raise UploadError("Solo se sube en privado")       # the rule of this module, whatever the caller built
    size = video.stat().st_size
    start = http.post(
        f"{UPLOAD}/videos", params={"uploadType": "resumable", "part": "snippet,status"}, json=body,
        headers={"Authorization": f"Bearer {token}", "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
        timeout=60,
    )
    if not start.ok or not start.headers.get("Location"):
        raise UploadError(f"YouTube no aceptó la subida: HTTP {start.status_code} {start.text[:300]}")
    location = start.headers["Location"]
    offset, result, failures = 0, None, 0
    with video.open("rb") as handle:
        while offset < size:
            handle.seek(offset)
            chunk = handle.read(CHUNK)
            end = offset + len(chunk) - 1
            response = http.put(location, data=chunk, headers={
                "Authorization": f"Bearer {token}", "Content-Length": str(len(chunk)), "Content-Range": f"bytes {offset}-{end}/{size}",
            }, timeout=300)
            if response.status_code in (200, 201):
                result = response.json()
                break
            if response.status_code == 308:
                received = response.headers.get("Range", "")
                offset = int(received.rsplit("-", 1)[1]) + 1 if received else 0
                failures = 0
                continue
            failures += 1
            if response.status_code < 500 or failures > 5:
                raise UploadError(f"La subida se cortó: HTTP {response.status_code} {response.text[:300]}")
            sleep(min(60, 2 ** failures))
    if not result or not result.get("id"):
        raise UploadError("YouTube terminó la subida sin devolver el vídeo")
    return str(result["id"])


# --- review: some uploads wait for a person --------------------------------------------------------------------------

def uploaded(root: Path, channel: str | None = None) -> list[tuple[str, dict[str, Any]]]:
    """(slug, marker) of the videos this module sent to YouTube."""

    rows = []
    for slug in _slugs(root):
        mark = marker(root, slug)
        if mark.get("youtubeId") and (channel is None or mark.get("channel") == channel):
            rows.append((slug, mark))
    return rows


def hold_reason(root: Path, channel: str, cfg: dict[str, Any]) -> str:
    """Why this upload waits for a person ('' = it is scheduled): the channel's first upload, and 1 of every
    ``review.every``. A held video is private with no date, so YouTube never publishes it on its own."""

    review = cfg.get("review") or {}
    if not review.get("enabled", True):
        return ""
    count = len(uploaded(root, channel))
    if count == 0 and review.get("first", True):
        return "primer vídeo del canal"
    every = int(review.get("every", 0) or 0)
    if every > 0 and count > 0 and count % every == 0:
        return f"revisión de 1 de cada {every}"
    return ""


def _mark_published(root: Path, slug: str, video_id: str, publish_at: str) -> None:
    """The studio's own «subido» mark (housekeeping.PUBLISHED), dated on the day the video goes out."""

    from . import housekeeping

    moment = _when(publish_at)
    local = (moment.astimezone() if moment else datetime.now().astimezone()).strftime("%Y-%m-%dT%H:%M:%S")
    _write(root / "out" / slug / housekeeping.PUBLISHED, {"at": local, "url": f"https://www.youtube.com/watch?v={video_id}"})


# --- the upload ------------------------------------------------------------------------------------------------------

def _notifier(root: Path) -> Callable[[str], Any]:
    def send(text: str) -> Any:
        from . import notify
        from .context import RunContext

        return notify.telegram(RunContext.create("_youtube", root=root), text)

    return send


def upload(root: Path, slug: str, *, http: Any = None, notify: Callable[[str], Any] | None = None,
           now: datetime | None = None, sleep: Callable[[float], Any] = time.sleep) -> dict[str, Any]:
    """Send one finished video, private and scheduled; returns what was written to published.json."""

    from .context import safe_name

    from . import prueba

    safe_name(slug)
    if prueba.is_copy(root, slug):
        raise UploadError(f"{slug}: es una copia de prueba, no se sube")
    out = root / "out" / slug
    video = out / "video-final.mp4"
    if not video.is_file() or (out / ".haciendo").is_file():
        raise UploadError(f"{slug}: no hay vídeo final que subir")
    previous = marker(root, slug)
    if previous.get("youtubeId"):
        return previous                        # never twice
    body, channel = metadata(root, slug, settings(root))
    cfg = settings(root, channel)
    body["snippet"]["categoryId"] = str(cfg.get("category_id") or "22")
    trend = is_trend(root, slug)
    held = hold_reason(root, channel, cfg)
    slot = None if held else publish_slot(root, channel, cfg, trend=trend, now=now, slug=slug)
    if slot is not None:
        body["status"]["publishAt"] = slot.strftime("%Y-%m-%dT%H:%M:%SZ")
    if cfg.get("dry_run"):
        return {"dryRun": True, "channel": channel, "title": body["snippet"]["title"], "trend": trend,
                "held": bool(held), "heldReason": held, "publishAt": body["status"].get("publishAt", ""),
                "thumbnail": getattr(thumbnail_file(root, slug), "name", "")}
    # Two uploads of the same video at once (the hourly round and a command) would both pass the check above: the first
    # takes this lock, the second gives up. A lock older than 3 hours is a dead process.
    lock = out / ".subiendo"
    try:
        if lock.is_file() and time.time() - lock.stat().st_mtime > 3 * 3600:
            lock.unlink()
        handle = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(handle, str(os.getpid()).encode())
        os.close(handle)
    except FileExistsError:
        raise UploadError(f"{slug}: ya se está subiendo en otro proceso") from None
    try:
        http = _session(http)
        token = access_token(root, channel, http=http)
        video_id = send_file(http, token, video, body, sleep=sleep)
        value: dict[str, Any] = {
            "youtubeId": video_id, "url": f"https://www.youtube.com/watch?v={video_id}", "privacy": "private",
            "channel": channel, "youtubeChannelId": str(_read(token_path(root, channel)).get("youtubeChannelId") or ""),
            "title": body["snippet"]["title"], "trend": trend, "uploadedBy": "api", "uploadedAt": _stamp(),
            **({"publishAt": body["status"]["publishAt"]} if body["status"].get("publishAt") else {}),
            **({"held": True, "heldReason": held} if held else {}),
        }
        _write(out / MARKER, value)            # the video is on YouTube: written before anything else can fail
        _count_upload(root, now)
        note = ""
        thumbnail = thumbnail_file(root, slug)
        if thumbnail is not None:
            kind = "image/png" if thumbnail.suffix == ".png" else "image/jpeg"
            response = http.post(f"{UPLOAD}/thumbnails/set", params={"videoId": video_id, "uploadType": "media"},
                                 data=thumbnail.read_bytes(), headers={"Authorization": f"Bearer {token}", "Content-Type": kind}, timeout=120)
            # Custom thumbnails need a channel verified by phone: a refusal leaves YouTube's automatic one.
            value["thumbnailSet"] = bool(response.ok)
            note = "" if response.ok else f" · miniatura no aceptada (HTTP {response.status_code})"
            _write(out / MARKER, value)
        if value.get("publishAt"):
            _mark_published(root, slug, video_id, value["publishAt"])
    finally:
        lock.unlink(missing_ok=True)
    notify = notify or (_notifier(root) if cfg.get("notify", True) else None)
    if notify is not None:
        if held:
            state = f"RETENIDO para revisión ({held}): apruébalo con python main.py --youtube-approve {slug}"
        elif value.get("publishAt"):
            local = _when(value["publishAt"]).astimezone()
            state = f"privado, programado para el {local:%d/%m a las %H:%M} (hora del servidor)"
        else:
            state = "privado, sin fecha"
        try:
            notify(f"📤 {slug} subido a YouTube · {channel}\n{state}{note}\n{value['title']}\n"
                   f"https://studio.youtube.com/video/{video_id}/edit")
        except Exception:
            pass
    return value


def schedule_on_youtube(root: Path, channel: str, video_id: str, stamp: str, *, http: Any = None) -> None:
    """Keep the video private with ``publishAt`` = ``stamp`` (UTC, «…Z»), and its other status fields as they are."""

    http = _session(http)
    headers = {"Authorization": f"Bearer {access_token(root, channel, http=http)}"}
    current = http.get(f"{API}/videos", params={"part": "status", "id": video_id}, headers=headers, timeout=30)
    items = (current.json().get("items") or []) if current.ok else []
    if not items:
        raise UploadError("YouTube no encuentra el vídeo")
    status = {key: value for key, value in items[0]["status"].items()
              if key in {"embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids"}}
    status.update({"privacyStatus": "private", "publishAt": stamp})
    response = http.put(f"{API}/videos", params={"part": "status"}, headers=headers, timeout=30,
                        json={"id": video_id, "status": status})
    if not response.ok:
        raise UploadError(f"YouTube no aceptó la fecha: HTTP {response.status_code} {' '.join(str(response.text or '').split())[:160]}")


def _schedule(root: Path, slug: str, mark: dict[str, Any], *, http: Any = None, now: datetime | None = None) -> dict[str, Any]:
    channel = str(mark.get("channel") or "")
    cfg = settings(root, channel)
    slot = publish_slot(root, channel, cfg, trend=bool(mark.get("trend")), now=now, slug=slug)
    if slot is None:
        raise UploadError(f"{slug}: no hay hueco (¿youtube_upload.schedule apagado?)")
    stamp = slot.strftime("%Y-%m-%dT%H:%M:%SZ")
    if not cfg.get("dry_run"):
        schedule_on_youtube(root, channel, str(mark["youtubeId"]), stamp, http=http)
        mark = {key: value for key, value in mark.items() if key not in ("held", "heldReason")}
        mark.update({"publishAt": stamp, "updatedAt": _stamp()})
        _write(root / "out" / slug / MARKER, mark)
        _mark_published(root, slug, str(mark["youtubeId"]), stamp)
    return {**mark, "publishAt": stamp}


def approve(root: Path, slug: str, *, http: Any = None, now: datetime | None = None) -> dict[str, Any]:
    """A held video is scheduled in its channel's next free place."""

    mark = marker(root, slug)
    if not mark.get("youtubeId"):
        raise UploadError(f"{slug}: no consta como subido")
    if mark.get("publishAt") and not mark.get("held"):
        return mark
    mark.pop("rejected", None)
    mark.pop("rejectedReason", None)
    return _schedule(root, slug, mark, http=http, now=now)


def reject(root: Path, slug: str, reason: str = "") -> dict[str, Any]:
    """A held video stays private on YouTube and is never scheduled by the rounds; delete it there by hand."""

    mark = marker(root, slug)
    if not mark.get("youtubeId"):
        raise UploadError(f"{slug}: no consta como subido")
    mark.update({"rejected": True, "rejectedReason": reason.strip(), "updatedAt": _stamp()})
    mark.pop("held", None)
    _write(root / "out" / slug / MARKER, mark)
    return mark


# --- the hourly round ------------------------------------------------------------------------------------------------

def quota_day(now: datetime | None = None) -> str:
    """The YouTube quota day: it starts at midnight Pacific time, not UTC."""

    from zoneinfo import ZoneInfo

    return (now or _now()).astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()


def uploads_today(root: Path, now: datetime | None = None) -> int:
    return int(_read(root / FOLDER / f"uploads-{quota_day(now)}.json").get("count", 0) or 0)


def _count_upload(root: Path, now: datetime | None = None) -> None:
    _write(root / FOLDER / f"uploads-{quota_day(now)}.json", {"count": uploads_today(root, now) + 1})


def backlog(root: Path, channel: str, cfg: dict[str, Any] | None = None) -> list[str]:
    """Finished videos of the channel not on YouTube yet: trend videos first, then the oldest. Only the ones finished
    after the channel was authorized (``backlog_all: true`` = every one): a channel with years of videos uploaded by
    hand and never marked must not send them all again."""

    from . import housekeeping, prueba

    cfg = cfg or settings(root, channel)
    since = None if cfg.get("backlog_all") else _when(_read(token_path(root, channel)).get("authorizedAt"))
    rows = []
    for slug in _slugs(root):
        folder = root / "out" / slug
        video = folder / "video-final.mp4"
        if not video.is_file() or (folder / ".haciendo").is_file() or not (folder / "youtube.txt").is_file():
            continue
        if marker(root, slug).get("youtubeId") or housekeeping.published(root, slug):
            continue
        if since is not None and video.stat().st_mtime < since.timestamp():
            continue
        if channel_of(root, slug) != channel or prueba.is_copy(root, slug):
            continue
        rows.append((not is_trend(root, slug), video.stat().st_mtime, slug))
    return [slug for *_rest, slug in sorted(rows)]


def fill_days(root: Path, *, upload_fn: Callable[..., dict[str, Any]] | None = None, now: datetime | None = None) -> list[dict[str, Any]]:
    """Every authorized channel's finished videos go up, each scheduled on its channel's next free day; trend videos
    first, then round by round (every channel's first, every channel's second…) so the day's quota is shared."""

    upload_fn = upload_fn or upload
    room = max(0, int(settings(root).get("uploads_per_day", 20)) - uploads_today(root, now))
    candidates = []
    for channel in authorized_channels(root):
        cfg = settings(root, channel)
        waiting = backlog(root, channel, cfg)
        if not cfg.get("fill_ahead", True):
            waiting = waiting[:1]
        for position, slug in enumerate(waiting):
            candidates.append((not is_trend(root, slug), position, channel, slug))
    results: list[dict[str, Any]] = []
    full: set[str] = set()
    for _regular, _position, channel, slug in sorted(candidates):
        if channel in full:
            continue
        if room <= 0:
            results.append({"channel": channel, "slug": slug, "status": "quota", "reason": "tope de subidas de hoy"})
            continue
        cfg = settings(root, channel)
        ahead = float(cfg.get("max_days_ahead", 0) or 0)
        if ahead:
            slot = publish_slot(root, channel, cfg, trend=is_trend(root, slug), now=now, slug=slug)
            if slot is not None and (slot - (now or _now())).days >= ahead:
                full.add(channel)              # far enough ahead: the rest waits for a later round
                continue
        try:
            value = upload_fn(root, slug)
        except Exception as error:             # one channel failing never stops the others
            results.append({"channel": channel, "slug": slug, "status": "failed", "reason": str(error)[:200]})
            continue
        if value.get("dryRun"):
            results.append({"channel": channel, "slug": slug, "status": "dry_run", "publishAt": value.get("publishAt"),
                            "held": value.get("held")})
            full.add(channel)                  # nothing was scheduled: the next one would get the same place
            continue
        room -= 1
        results.append({"channel": channel, "slug": slug, "status": "held" if value.get("held") else "uploaded",
                        "publishAt": value.get("publishAt")})
    return results


# --- what YouTube really has -----------------------------------------------------------------------------------------

PROBLEMS = {"private_no_date": "privado sin fecha", "past_date": "privado con la fecha pasada", "missing": "no está en YouTube",
            "failed": "subida rota"}


def audit(root: Path, *, http: Any = None, now: datetime | None = None, channel: str | None = None) -> list[dict[str, Any]]:
    """Ask YouTube for our uploads (videos.list by id: 1 quota unit per 50) and say where each one is: público,
    programado, retenido, rechazado, or one of PROBLEMS."""

    now = now or _now()
    rows: list[dict[str, Any]] = []
    by_channel: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for slug, mark in uploaded(root, channel):
        by_channel.setdefault(str(mark.get("channel") or ""), []).append((slug, mark))
    http = _session(http)
    for name, items in sorted(by_channel.items()):
        try:
            headers = {"Authorization": f"Bearer {access_token(root, name, http=http)}"}
        except UploadError as error:
            rows += [{"slug": slug, "channel": name, "state": "sin autorización", "problem": "", "note": str(error)[:120]} for slug, _ in items]
            continue
        for offset in range(0, len(items), 50):
            chunk = items[offset:offset + 50]
            response = http.get(f"{API}/videos", params={"part": "status", "id": ",".join(str(m["youtubeId"]) for _, m in chunk)},
                                headers=headers, timeout=30)
            found = {str(i.get("id")): (i.get("status") or {}) for i in (response.json().get("items") or [])} if response.ok else None
            for slug, mark in chunk:
                row = {"slug": slug, "channel": name, "youtubeId": mark["youtubeId"], "problem": "", "state": ""}
                status = None if found is None else found.get(str(mark["youtubeId"]))
                if found is None:
                    row["state"] = f"HTTP {response.status_code}"
                elif status is None:
                    row.update(state=PROBLEMS["missing"], problem="missing")
                elif status.get("uploadStatus") in ("failed", "rejected", "deleted"):
                    row.update(state=PROBLEMS["failed"], problem="failed")
                elif status.get("privacyStatus") == "public":
                    row["state"] = "público"
                elif mark.get("rejected"):
                    row["state"] = "rechazado"
                elif mark.get("held"):
                    row["state"] = "retenido para revisión"
                elif status.get("privacyStatus") == "private" and not status.get("publishAt"):
                    row.update(state=PROBLEMS["private_no_date"], problem="private_no_date")
                elif status.get("publishAt") and (when := _when(status["publishAt"])) and when < now - timedelta(hours=1):
                    row.update(state=PROBLEMS["past_date"], problem="past_date")
                else:
                    row.update(state="programado", publishAt=status.get("publishAt") or "")
                rows.append(row)
    return rows


def fix_private(root: Path, *, http: Any = None, now: datetime | None = None, apply: bool = True,
                notify: Callable[[str], Any] | None = None) -> list[dict[str, Any]]:
    """The safety net: our uploads that are private with no date (or past their date) get the next free place. With
    the review switched off, the held ones are released too. Rejected ones stay as they are."""

    fixed = []
    for row in audit(root, http=http, now=now):
        mark = marker(root, row["slug"])
        review_on = (settings(root, row["channel"]).get("review") or {}).get("enabled", True)
        released = bool(mark.get("held")) and not review_on and not mark.get("rejected")
        if row["problem"] not in ("private_no_date", "past_date") and not released:
            continue
        if not settings(root, row["channel"]).get("fix_private", True) and not released:
            continue
        if not apply:
            fixed.append({**row, "fix": "se programaría en el siguiente hueco"})
            continue
        try:
            done = _schedule(root, row["slug"], mark, http=http, now=now)
            fixed.append({**row, "fix": f"programado para {done['publishAt']}"})
        except Exception as error:
            fixed.append({**row, "fix": f"no se pudo: {str(error)[:120]}"})
    if apply and fixed and notify is not None:
        try:
            notify("🛟 YouTube: vídeos privados reprogramados\n" + "\n".join(f"{r['slug']}: {r['fix']}" for r in fixed))
        except Exception:
            pass
    return fixed


# --- Shorts ----------------------------------------------------------------------------------------------------------

def _short_texts(folder: Path) -> dict[str, dict[str, str]]:
    """{short-N.mp4: {title, description}} from out/<slug>/shorts/shorts.txt (pipeline/shorts.py)."""

    texts: dict[str, dict[str, str]] = {}
    current = ""
    try:
        lines = (folder / "shorts.txt").read_text(encoding="utf-8").splitlines()
    except OSError:
        return texts
    for line in lines:
        if match := re.match(r"(short-\d+\.mp4)", line):
            current = match.group(1)
            texts[current] = {"title": "", "description": ""}
        elif current and line.startswith("TÍTULO:"):
            texts[current]["title"] = line.split(":", 1)[1].strip()
        elif current and line.startswith("DESCRIPCIÓN:"):
            texts[current]["description"] = line.split(":", 1)[1].strip()
    return texts


def pending_shorts(root: Path, channel: str) -> list[tuple[str, Path, datetime | None]]:
    """(slug, file, when its long video goes out) of the Shorts not on YouTube, of long videos already uploaded."""

    rows = []
    for slug, mark in uploaded(root, channel):
        if mark.get("held") or mark.get("rejected") or not mark.get("publishAt"):
            continue
        done = _read(root / "out" / slug / SHORTS_MARKER)
        for path in sorted((root / "out" / slug / "shorts").glob("short-*.mp4")):
            if path.name not in done:
                rows.append((slug, path, _when(mark["publishAt"])))
    return sorted(rows, key=lambda row: (row[2] or _now(), row[1].name))


def short_slot(root: Path, channel: str, cfg: dict[str, Any], *, not_before: datetime | None, now: datetime) -> datetime | None:
    """The next day with fewer than ``shorts_per_day`` Shorts, at ``shorts_time``, never before its long video."""

    from zoneinfo import ZoneInfo

    zone = ZoneInfo(str(cfg.get("timezone") or "Europe/Madrid"))
    hour, minute = (int(part) for part in str(cfg.get("shorts_time") or "12:00").split(":", 1))
    taken: dict[str, int] = {}
    for slug, _mark in uploaded(root, channel):
        for item in _read(root / "out" / slug / SHORTS_MARKER).values():
            if isinstance(item, dict) and (moment := _when(item.get("publishAt"))):
                day = moment.astimezone(zone).date().isoformat()
                taken[day] = taken.get(day, 0) + 1
    earliest = max(now + timedelta(hours=float(cfg.get("min_lead_hours", 2))), (not_before or now) + timedelta(minutes=30))
    day = earliest.astimezone(zone).date()
    for _ in range(366):
        candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
        if candidate >= earliest and taken.get(day.isoformat(), 0) < int(cfg.get("shorts_per_day", 1) or 1):
            return candidate.astimezone(timezone.utc)
        day += timedelta(days=1)
    return None


def shorts_round(root: Path, *, http: Any = None, now: datetime | None = None, force: bool = False) -> list[dict[str, Any]]:
    """One Short per channel and round, with the quota the long videos left: only in the last hours of YouTube's quota
    day (from ``shorts_after_hour``, Pacific time; ``force`` = now) and keeping ``shorts_reserve`` uploads free."""

    from zoneinfo import ZoneInfo

    now = now or _now()
    base = settings(root)
    if not force and now.astimezone(ZoneInfo("America/Los_Angeles")).hour < int(base.get("shorts_after_hour", 20)):
        return []
    results: list[dict[str, Any]] = []
    for channel in authorized_channels(root):
        cfg = settings(root, channel)
        if not cfg.get("shorts"):
            continue
        waiting = pending_shorts(root, channel)
        if not waiting:
            continue
        slug, path, parent_at = waiting[0]
        if int(base.get("uploads_per_day", 20)) - uploads_today(root, now) - int(base.get("shorts_reserve", 1)) <= 0:
            results.append({"channel": channel, "slug": slug, "short": path.name, "status": "quota"})
            continue
        slot = short_slot(root, channel, cfg, not_before=parent_at, now=now)
        if slot is None:
            continue
        mark = marker(root, slug)
        language = str(_language(root, slug))
        texts = _short_texts(path.parent).get(path.name, {})
        title = _clean(texts.get("title") or mark.get("title") or slug, 90)
        title = title if "#shorts" in title.lower() else f"{title} #shorts"
        description = f"{FULL_VIDEO.get(language, FULL_VIDEO['en'])}: {mark['url']}\n\n{texts.get('description', '')}".strip()
        stamp = slot.strftime("%Y-%m-%dT%H:%M:%SZ")
        body = {"snippet": {"title": title, "description": _clean(description, 4900), "categoryId": str(cfg.get("category_id") or "22"),
                            "defaultLanguage": language, "defaultAudioLanguage": language},
                "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False, "publishAt": stamp}}
        if cfg.get("dry_run"):
            results.append({"channel": channel, "slug": slug, "short": path.name, "status": "dry_run", "publishAt": stamp})
            continue
        try:
            session = _session(http)
            video_id = send_file(session, access_token(root, channel, http=session), path, body)
        except Exception as error:
            results.append({"channel": channel, "slug": slug, "short": path.name, "status": "failed", "reason": str(error)[:200]})
            continue
        done = _read(root / "out" / slug / SHORTS_MARKER)
        done[path.name] = {"youtubeId": video_id, "url": f"https://www.youtube.com/shorts/{video_id}", "publishAt": stamp,
                           "uploadedAt": _stamp()}
        _write(root / "out" / slug / SHORTS_MARKER, done)
        _count_upload(root, now)
        results.append({"channel": channel, "slug": slug, "short": path.name, "status": "uploaded", "publishAt": stamp})
    return results


def _language(root: Path, slug: str) -> str:
    from .context import RunContext

    try:
        return str(RunContext.create(slug, root=root).section("align").get("language", "es")).split("-")[0]
    except Exception:
        return "es"


# --- the watcher and the command line --------------------------------------------------------------------------------

LAST_ROUND = "last-round.json"


def run_if_due(root: Path, *, now: datetime | None = None) -> dict[str, Any] | None:
    """From the watcher, once an hour: the safety net, then the uploads (``auto: true`` only), then one Short per channel."""

    now = now or _now()
    if not authorized_channels(root):
        return None
    last = _when(_read(root / FOLDER / LAST_ROUND).get("at"))
    if last is not None and now - last < timedelta(minutes=55):
        return None
    result = round_now(root, now=now)
    return result


def round_now(root: Path, *, now: datetime | None = None, http: Any = None, force_shorts: bool = False) -> dict[str, Any]:
    base = settings(root)
    result: dict[str, Any] = {"at": _stamp(now), "fixed": [], "uploads": [], "shorts": []}
    _write(root / FOLDER / LAST_ROUND, result)         # first: a round that fails is not tried again every 20 s
    if not base.get("dry_run"):
        try:
            result["fixed"] = fix_private(root, http=http, now=now, notify=_notifier(root))
        except Exception as error:
            result["fixedError"] = str(error)[:200]
    if base.get("auto"):
        result["uploads"] = fill_days(root, now=now) if http is None else fill_days(
            root, now=now, upload_fn=lambda r, s: upload(r, s, http=http, now=now))
    result["shorts"] = shorts_round(root, http=http, now=now, force=force_shorts)
    _write(root / FOLDER / LAST_ROUND, result)
    return result


def status(root: Path, *, now: datetime | None = None) -> list[dict[str, Any]]:
    """Per authorized channel, without asking YouTube: waiting, scheduled ahead, held, and its next free place."""

    now = now or _now()
    rows = []
    for channel in authorized_channels(root):
        cfg = settings(root, channel)
        marks = [mark for _slug, mark in uploaded(root, channel)]
        ahead = [m for m in marks if (when := _when(m.get("publishAt"))) and when > now]
        slot = publish_slot(root, channel, cfg, now=now)
        rows.append({"channel": channel, "youtube": _read(token_path(root, channel)).get("youtubeChannelTitle") or "",
                     "auto": bool(cfg.get("auto")), "dryRun": bool(cfg.get("dry_run")),
                     "income": INCOME in str(_read(token_path(root, channel)).get("scope") or "").split(),
                     "waiting": len(backlog(root, channel, cfg)), "scheduled": len(ahead),
                     "held": sum(1 for m in marks if m.get("held")), "uploaded": len(marks),
                     "nextSlot": slot.strftime("%Y-%m-%dT%H:%M:%SZ") if slot else ""})
    return rows


# --- the studio («Para subir») ---------------------------------------------------------------------------------------

_PENDING: dict[str, str] = {}              # channel → PKCE verifier, between «Conectar» and the pasted address
JOBS: dict[str, dict[str, Any]] = {}       # slug → {state: subiendo | error, error, at}: uploads started from the studio


def _allowed(channel: str, channels: list[str] | None) -> None:
    if channels is not None and channel not in channels:
        raise ValueError("Ese canal no es tuyo")


def studio(root: Path, channels: list[str] | None = None, *, now: datetime | None = None) -> dict[str, Any]:
    """What «Para subir» shows, without asking YouTube. ``channels``: a partner's own (None = every channel)."""

    from .web import channels as profiles

    now = now or _now()
    authorized = set(authorized_channels(root))
    known = {row["channel"]: row for row in status(root, now=now)}
    rows = []
    for channel in sorted(set(profiles(root)) | authorized):
        if channels is not None and channel not in channels:
            continue
        row = known.get(channel) or {"channel": channel}
        rows.append({**row, "authorized": channel in authorized})
    videos = {}
    for slug, mark in uploaded(root):
        if channels is not None and mark.get("channel") not in channels:
            continue
        if mark.get("held") or mark.get("rejected"):
            videos[slug] = {"channel": mark.get("channel"), "held": bool(mark.get("held")), "rejected": bool(mark.get("rejected")),
                            "reason": mark.get("heldReason") or mark.get("rejectedReason") or "", "title": mark.get("title") or "",
                            "studio": f"https://studio.youtube.com/video/{mark['youtubeId']}/edit"}
    base = settings(root)
    return {"client": (root / FOLDER / CLIENT_FILE).is_file(), "channels": rows, "videos": videos,
            "jobs": {slug: job for slug, job in JOBS.items() if channels is None or job.get("channel") in channels},
            "uploadsToday": uploads_today(root, now), "uploadsPerDay": int(base.get("uploads_per_day", 20)),
            "dryRun": bool(base.get("dry_run"))}


def _upload_job(root: Path, slug: str, channel: str) -> None:
    try:
        value = upload(root, slug)
        JOBS[slug] = ({"state": "prueba", "channel": channel, "at": _stamp(), "result": value} if value.get("dryRun")
                      else {"state": "hecho", "channel": channel, "at": _stamp()})
    except Exception as error:
        JOBS[slug] = {"state": "error", "channel": channel, "at": _stamp(), "error": str(error)[:300]}


def studio_action(root: Path, body: dict[str, Any], channels: list[str] | None = None, *, http: Any = None,
                  background: bool = True) -> dict[str, Any]:
    """{action: connect | code | upload | approve | reject, …} from the studio. A partner only on their own channels.
    Errors come back as ValueError (the studio shows them as they are)."""

    action = str(body.get("action") or "")
    try:
        if action in ("connect", "code"):
            channel = str(body.get("channel") or "")
            _allowed(channel, channels)
            from .web import channels as profiles

            if channel not in profiles(root):
                raise ValueError("Canal desconocido")
            if action == "connect":
                link, _PENDING[channel] = authorization_link(root, income=channels is None)
                return {"link": link}
            if channel not in _PENDING:
                raise ValueError("Pulsa primero «Conectar con YouTube» y abre el enlace")
            saved = authorize(root, channel, str(body.get("pasted") or ""), _PENDING[channel], http=http)
            _PENDING.pop(channel, None)
            return {"channel": channel, "youtube": saved["youtubeChannelTitle"] or saved["youtubeChannelId"]}
        slug = str(body.get("slug") or "")
        from .context import safe_name

        safe_name(slug)
        channel = channel_of(root, slug)
        _allowed(channel, channels)
        if action == "upload":
            if channel not in authorized_channels(root):
                raise ValueError(f"El canal {channel} no está conectado con YouTube")
            if (JOBS.get(slug) or {}).get("state") == "subiendo":
                raise ValueError("Ya se está subiendo")
            if marker(root, slug).get("youtubeId"):
                raise ValueError("Ese vídeo ya está en YouTube")
            if uploads_today(root) >= int(settings(root).get("uploads_per_day", 20)):
                raise ValueError("Tope de subidas de hoy (youtube_upload.uploads_per_day)")
            JOBS[slug] = {"state": "subiendo", "channel": channel, "at": _stamp()}
            if background:
                import threading

                threading.Thread(target=_upload_job, args=(root, slug, channel), name=f"youtube-{slug}", daemon=True).start()
            else:
                _upload_job(root, slug, channel)
            return {"slug": slug, **JOBS[slug]}
        if action == "approve":
            return {"slug": slug, "publishAt": approve(root, slug, http=http)["publishAt"]}
        if action == "reject":
            reject(root, slug, str(body.get("reason") or ""))
            return {"slug": slug, "rejected": True}
    except UploadError as error:
        raise ValueError(str(error)) from error
    raise ValueError("Acción desconocida")
