"""Weekly radar, step 2: what to do with each niche-formula found (pipeline/radar_semanal.py groups and measures them).

- `newborn` / `exploded`: channels under `semanal_nuevo_dias` (90) days with a video over `semanal_exito` (100 000)
  views, too new to count as a niche-formula: «Acaban de explotar».
- `saturation`: how many channels upload the same thing this month in English, and whether it still works for them.
- `languages`: the gap in Spanish, Portuguese, German and French (pipeline/idiomas.py), of the best ones.
- `look`: one vision call per format over its thumbnails and YouTube's own stills of each video (i.ytimg.com, three per
  video: nothing is downloaded with yt-dlp): how it is made and what its thumbnails repeat. Whether this program can
  make it is decided here (`ABILITY`), never by the model; the palette is measured on the pixels.
- `track_changes`: title and thumbnail of every watched video, week against week. It is what the creator left on, not
  YouTube's A/B test (YouTube publishes neither its variants nor their results).
- marks: favourite or discarded formats and channels. They order the page, feed the deep search and tell the model what
  the owner likes; nothing is spent on what was discarded.
- `income`: the RPM the owner writes in the page, per own channel. Never invented, never in the repository: only in
  out/_radar/rpm.json.
- `copy_format`: a draft (title, hook, outline, thumbnail prompt) with the same formula and a new topic.
- `alert`: Telegram, once per format and channel, at most `semanal_avisos` (5) per pass.

Every limit is a key of `radar:` in config.yaml; 0 turns that part off.
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

from .context import RunContext
from .radar_semanal import FOLDER, STAGE, _date, _match, _read, _write, add, previous

MARKS = FOLDER / "marcas.json"
CHANGES = FOLDER / "cambios.json"
ALERTED = FOLDER / "avisados.json"
THUMBS = FOLDER / "minis"
COPIES = FOLDER / "copias"
RPM = Path("out") / "_radar" / "rpm.json"
Fetch = Callable[[str], "bytes | None"]


def fetch_image(url: str) -> bytes | None:
    """An image of i.ytimg.com, or None (a missing one comes back as 404 with a grey 120x90 picture)."""

    import requests

    try:
        answer = requests.get(url, timeout=15)
    except Exception:
        return None
    return answer.content if answer.status_code == 200 and len(answer.content) > 1500 else None


def thumbnail_url(video: str) -> str:
    return f"https://i.ytimg.com/vi/{video}/mqdefault.jpg"


def key_of(niche: dict[str, Any]) -> str:
    return hashlib.sha256(",".join(sorted(niche.get("channels") or [])).encode()).hexdigest()[:12]


def age_days(channel: dict[str, Any], now: datetime) -> int | None:
    """Since its first video when it is known (an old account that starts again is a new channel), else its creation."""

    when = _date(channel.get("firstVideo") or "") or _date(channel.get("created") or "")
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0, (now - when).days)


# --- 1 · just exploded -----------------------------------------------------------------------------------------------

def newborn(api: Any, cfg: dict[str, Any], watch: dict[str, Any], purse: Any, queries: list[str], now: datetime,
            niches: list[dict[str, Any]] | None = None) -> dict[str, int]:
    """Channels whose video of the last 30 days already runs, although they are far from the niche's floor."""

    from .radar_semanal import language_of
    from .ytapi import NoKeysLeft

    floor = int(cfg.get("semanal_recientes_visitas", 20_000))
    min_seconds = 60 * float(cfg.get("semanal_min_minutos", 7))
    done = new = 0
    for query in queries[:int(cfg.get("semanal_recientes", 10))]:
        if not purse.can(101):
            break
        try:
            found = api.videos(api.search(query, days=30, order="viewCount", language=language_of(query, niches or [])))
        except NoKeysLeft:
            break
        done += 1
        new += add(watch, [v["channelId"] for v in found if v.get("channelId") and v["views"] >= floor
                           and v["duration"] >= min_seconds], f"reciente «{query}»", now)
    return {"searches": done, "channels": new}


def exploded(channels: dict[str, dict[str, Any]], week: str, cfg: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    days, hit = int(cfg.get("semanal_nuevo_dias", 90)), int(cfg.get("semanal_exito", 100_000))
    out = []
    for c in channels.values():
        if c.get("week") != week or c.get("status") in ("cuenta", "otro_idioma", "grande", "viejo", "desaparecido"):
            continue                                       # the ones that count already have their box in a format
        age = age_days(c, now)
        if age is None or age > days or not c.get("long") or int(c.get("max") or 0) < hit:
            continue
        out.append({**{k: c.get(k) for k in ("id", "title", "handle", "avatar", "created", "firstVideo", "subscribers", "long",
                                             "median", "max", "perWeek", "minutes", "top", "source", "language")}, "ageDays": age})
    return sorted(out, key=lambda c: -c["max"])[:60]


# --- 10 · saturation -------------------------------------------------------------------------------------------------

def saturation_verdict(channels: int, worked: float) -> str:
    """«a tiempo»: few channels on it. «tarde»: many, and hardly any of their videos works. Between: «llenándose»."""

    if channels < 8:
        return "a tiempo"
    return "tarde" if channels >= 20 and worked < 0.15 else "llenándose"


def saturation(api: Any, niche: dict[str, Any]) -> dict[str, Any] | None:
    """This month's long videos on the format's own search, in its language (100 units): how many channels, how many work."""

    from .huecos import relevant
    from .radar_semanal import pattern_query

    query = next((q for q in [*(niche.get("queries") or []), pattern_query(str(niche.get("pattern") or ""))] if q), "")
    if not query:
        return None
    ids = api.search(query, days=30, order="date", language=str(niche.get("lang") or "en"))
    videos = [v for v in api.videos(ids) if v.get("duration", 0) >= 240 and v.get("live", "none") == "none" and relevant(v, query)]
    worked = sum(v["views"] >= 10_000 for v in videos) / len(videos) if videos else 0.0
    channels = len({v.get("channelId") for v in videos})
    return {"query": query, "videos": len(videos), "channels": channels, "worked": round(worked, 2),
            "full": len(ids) >= 50, "verdict": saturation_verdict(channels, worked)}


# --- 8 · the gap in more languages -----------------------------------------------------------------------------------

def languages(ctx: Any, root: Path, api: Any, niche: dict[str, Any], cfg: dict[str, Any],
              translate: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any] | None:
    from . import idiomas

    query = next(iter(niche.get("queries") or []), "") or str((niche.get("gap") or {}).get("query_es") or "")
    if not query:
        return None
    wanted = [str(l) for l in cfg.get("semanal_idiomas") or ["en", "es", "pt", "de", "fr"] if str(l) in idiomas.NAMES]
    budget = idiomas.Budget(root, api, {**cfg, "gaps_units_per_day": int(cfg.get("semanal_idiomas_units", 6000))})
    found = idiomas.table(api, budget, query, wanted, cfg, translate or (lambda q, langs: idiomas.translate(ctx, q, langs)),
                          origin=str(niche.get("lang") or "en") if niche.get("queries") else "")
    if not found["languages"]:
        return None
    return {"origin": found["origin"], "queries": found["queries"], "skipped": found["skipped"],
            "rows": found["readings"]["rows"]}


# --- 4 and 5 · how it is made, and its thumbnails --------------------------------------------------------------------

# what this program can do with each way of making videos (never asked to the model)
ABILITY = {
    "archivo": ("sí", "vídeo de archivo con voz: es lo que hace la herramienta"),
    "fotos": ("sí", "fotos con movimiento y voz"),
    "mapas_graficos": ("sí", "mapas y gráficos animados (Atlas, mapas, motion graphics)"),
    "imagenes_ia": ("en parte", "hace imágenes con IA sueltas, no un vídeo entero con ellas"),
    "animacion_2d": ("en parte", "solo el estilo de monigotes de los canales animados"),
    "animacion_3d": ("en parte", "solo las simulaciones que ya tiene la herramienta"),
    "videojuego": ("en parte", "solo con los juegos que tienen catálogo"),
    "video_ia": ("no", "no genera vídeo con IA"),
    "pantalla": ("no", "no graba la pantalla"),
    "persona": ("no", "necesita a alguien delante de la cámara"),
    "mezcla": ("en parte", "mezcla varias técnicas: mira los vídeos antes"),
}
LOOK_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False,
    "required": ["style", "made", "faceless", "thumb_text", "thumb_faces", "thumb_marks", "thumb_layout", "thumb_formula"],
    "properties": {
        "style": {"type": "string", "enum": list(ABILITY)},
        "made": {"type": "string"}, "faceless": {"type": "string", "enum": ["sí", "no", "no se sabe"]},
        "thumb_text": {"type": "string"}, "thumb_faces": {"type": "string"}, "thumb_marks": {"type": "string"},
        "thumb_layout": {"type": "string"}, "thumb_formula": {"type": "string"}}}
LOOK_SYSTEM = """
Eres montador de vídeos de YouTube. Te paso, de un mismo FORMATO, varios vídeos: su miniatura y tres fotogramas.
Di solo lo que se ve en las imágenes, en español y en frases cortas (máximo 20 palabras cada una):
- style: cómo están hechos los FOTOGRAMAS (archivo = vídeo real de terceros o de stock; fotos; mapas_graficos;
  imagenes_ia = imágenes fijas generadas; video_ia; animacion_2d; animacion_3d; videojuego; pantalla; persona = alguien
  presenta a cámara; mezcla). made: qué se ve y cómo parece montado.
- faceless: si se puede hacer sin que nadie salga presentando.
- thumb_text: cuánto texto llevan las miniaturas, dónde y cómo. thumb_faces: caras o personajes y su tamaño.
- thumb_marks: flechas, círculos, números, brillos, comparaciones. thumb_layout: dónde va el sujeto y el fondo.
- thumb_formula: la receta para hacer otra igual con otro tema, sin copiar marcas ni personas.
Si algo no se repite entre las miniaturas, di «no se repite».
""".strip()


def seer(ctx: Any, stage: str) -> Callable[..., dict[str, Any]]:
    """Asks the judge's model (Claude) about some pictures: see(system=, parts=[texts and images], schema=)."""

    from . import claude

    model = str(ctx.section("judge").get("model") or "")
    model = model if claude.is_claude(model) else "claude-haiku-5-5"
    return lambda **kw: claude.vision_json(ctx, stage=stage, model=model, cfg={}, max_tokens=2500, **kw)[0]


def palette(images: list[bytes], count: int = 4) -> list[str]:
    """The dominant colours of the thumbnails together, as #rrggbb, most present first."""

    import cv2
    import numpy as np

    small = [cv2.resize(i, (32, 18), interpolation=cv2.INTER_AREA) for i in
             (cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR) for b in images) if i is not None]
    if not small:
        return []
    pixels = np.concatenate([s.reshape(-1, 3) for s in small]).astype(np.float32)
    count = min(count, len(np.unique(pixels, axis=0)))
    cv2.setRNGSeed(7)
    _, labels, centres = cv2.kmeans(pixels, count, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0), 3,
                                    cv2.KMEANS_PP_CENTERS)
    order = np.argsort(-np.bincount(labels.ravel(), minlength=count))
    return ["#{:02x}{:02x}{:02x}".format(*(int(round(v)) for v in centres[i][::-1])) for i in order]


def best_videos(niche: dict[str, Any], channels: dict[str, dict[str, Any]], count: int = 4) -> list[dict[str, Any]]:
    """The format's most seen videos, the best of each channel first (as the page shows them)."""

    videos = sorted(({**v, "channelId": cid} for cid in niche["channels"] for v in (channels.get(cid) or {}).get("top") or []
                     if v.get("id")), key=lambda v: -v["views"])
    seen: set[str] = set()
    first = [v for v in videos if not (v["channelId"] in seen or seen.add(v["channelId"]))]
    return [*first, *[v for v in videos if v not in first]][:count]


def look(ctx: Any, niche: dict[str, Any], channels: dict[str, dict[str, Any]], fetch: Fetch = fetch_image,
         see: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """How the format is made and what its thumbnails repeat (one vision call: a few cents at most)."""

    parts: list[str | bytes] = [f"FORMATO: {niche.get('name')} · {niche.get('pattern') or ''}"]
    thumbs: list[bytes] = []
    stills = 0
    for video in best_videos(niche, channels):
        thumb = fetch(thumbnail_url(video["id"]))
        if thumb is None:
            continue
        thumbs.append(thumb)
        parts += [f"VÍDEO «{video['title']}». Su miniatura:", thumb]
        frames = [f for f in (fetch(f"https://i.ytimg.com/vi/{video['id']}/mq{n}.jpg") for n in (1, 2, 3)) if f]
        if frames:
            stills += len(frames)
            parts += ["Fotogramas del vídeo:", *frames]
    if not thumbs or not stills:                   # without stills it would be guessing from the thumbnail
        return None
    said = (see or seer(ctx, STAGE))(system=LOOK_SYSTEM, parts=parts, schema=LOOK_SCHEMA)
    style = said.get("style") if said.get("style") in ABILITY else "mezcla"
    can, why = ABILITY[style]
    return {**{k: str(said.get(k) or "")[:240] for k in LOOK_SCHEMA["required"]}, "style": style, "can": can, "canWhy": why,
            "palette": palette(thumbs), "videos": len(thumbs)}


# --- 6 · titles and thumbnails that change ---------------------------------------------------------------------------

def picture_hash(data: bytes) -> str | None:
    import cv2
    import numpy as np

    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None:
        return None
    small = cv2.resize(image, (17, 16), interpolation=cv2.INTER_AREA).astype(int)
    bits = (small[:, 1:] > small[:, :-1]).ravel()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):064x}"


def _distance(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def track_changes(root: Path, videos: list[dict[str, Any]], now: datetime, fetch: Fetch = fetch_image,
                  far: int = 40) -> list[dict[str, Any]]:
    """Compares each video's title and thumbnail with the last time; keeps the log (100) and the old pictures."""

    data = _read(root / CHANGES) or {}
    known, log = dict(data.get("videos") or {}), list(data.get("log") or [])
    folder = root / THUMBS
    folder.mkdir(parents=True, exist_ok=True)
    videos = list({v["id"]: v for v in videos if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", str(v.get("id") or ""))}.values())
    with ThreadPoolExecutor(8) as pool:
        pictures = list(pool.map(lambda v: fetch(thumbnail_url(v["id"])), videos))
    fresh, today = [], now.date().isoformat()
    for video, picture in zip(videos, pictures):
        old = known.get(video["id"]) or {}
        base = {"id": video["id"], "channel": video.get("channel", ""), "at": today, "since": old.get("seen"),
                "views": video.get("views"), "viewsBefore": old.get("views")}
        if old.get("title") and old["title"] != video["title"]:
            fresh.append({**base, "kind": "título", "before": old["title"], "after": video["title"]})
        entry = {"title": video["title"], "views": video.get("views"), "seen": today,
                 "hash": old.get("hash"), "file": old.get("file")}
        code = picture_hash(picture) if picture else None
        if code and (not old.get("hash") or _distance(code, old["hash"]) > far):
            name = f"{video['id']}-{code[:10]}.jpg"
            (folder / name).write_bytes(picture)
            if old.get("file"):
                fresh.append({**base, "kind": "miniatura", "before": old["file"], "after": name, "title": video["title"]})
            entry.update(hash=code, file=name)
        known[video["id"]] = entry
    log = [*fresh, *log][:100]
    known = dict(sorted(known.items(), key=lambda kv: kv[1].get("seen") or "", reverse=True)[:3000])
    _write(root / CHANGES, {"videos": known, "log": log})
    used = {v.get("file") for v in known.values()} | {e[k] for e in log if e["kind"] == "miniatura" for k in ("before", "after")}
    for path in folder.glob("*.jpg"):                       # this folder's own pictures, no longer pointed at
        if path.name not in used:
            path.unlink(missing_ok=True)
    return fresh


# --- 9 · favourites and discarded ------------------------------------------------------------------------------------

def marks(root: Path) -> dict[str, dict[str, Any]]:
    data = _read(root / MARKS) or {}
    return {"formats": dict(data.get("formats") or {}), "channels": dict(data.get("channels") or {})}


def mark_of(niche: dict[str, Any], all_marks: dict[str, dict[str, Any]]) -> str:
    """The mark of a format that the model may have named or grouped anew since: by the channels they share."""

    kept = list(all_marks["formats"].values())
    found = _match(niche, kept[::-1])                       # the latest mark first
    return str((found or {}).get("mark") or "")


def set_mark(root: Path, kind: str, key: str, mark: str) -> dict[str, Any]:
    from .fileio import update_json
    from .radar_semanal import report

    if mark not in ("favorito", "descartado", ""):
        raise ValueError("Marca no válida")
    week = report(root).get("week") or {}
    if kind == "formato":
        niche = next((n for n in week.get("niches") or [] if key_of(n) == key), None)
        if niche is None:
            raise ValueError("Ese formato ya no está en el radar")
        entry = {"mark": mark, "name": niche.get("name", ""), "topic": niche.get("topic", ""), "channels": niche["channels"]}
        same = niche
    elif kind == "canal":
        channel = next((c for c in [*(week.get("channels") or {}).values(), *(week.get("exploded") or []),
                                    *(week.get("singles") or [])] if c.get("id") == key), None)
        if channel is None:
            raise ValueError("Ese canal ya no está en el radar")
        entry, same = {"mark": mark, "title": channel.get("title", "")}, None
    else:
        raise ValueError("¿Qué se marca?")

    def change(now: Any) -> dict[str, Any]:
        now = now if isinstance(now, dict) else {}
        part = dict(now.get("formats" if same else "channels") or {})
        part = {k: v for k, v in part.items() if k != key and not (same and _match(same, [v]) is v)}
        if mark:
            part[key] = entry
        return {**now, "formats" if same else "channels": part}

    (root / MARKS).parent.mkdir(parents=True, exist_ok=True)
    update_json(root / MARKS, change, {})
    return {"ok": True, "mark": mark}


def preferred(root: Path, niches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Favourites first, without the discarded ones: what is worth searching and paying for."""

    given = marks(root)
    said = [(mark_of(n, given), n) for n in niches]
    return [n for m, n in said if m == "favorito"] + [n for m, n in said if m == ""]


def taste(root: Path) -> str:
    """What the grouping model reads: the owner's marks and their own channels."""

    given = marks(root)
    lines = []
    for mark, label in (("favorito", "LE INTERESA"), ("descartado", "NO LE INTERESA")):
        names = [f"{v.get('name')} ({v.get('topic')})" for v in given["formats"].values() if v.get("mark") == mark]
        names += [f"el canal {v.get('title')}" for v in given["channels"].values() if v.get("mark") == mark]
        if names:
            lines.append(f"{label}: " + "; ".join(names[-30:]))
    done: dict[str, list[float]] = {}
    for v in _quiet(lambda: followed(root), []):
        if v.get("ratio") and v["verdict"] != "aún pronto":
            done.setdefault(v["format"], []).append(v["ratio"])
    if done:
        lines.append("FORMATOS QUE YA HA COPIADO (visitas frente a lo normal de su canal): "
                     + "; ".join(f"{name}: {statistics.median(r):.1f}x" for name, r in done.items()))
    own = own_channels(root)
    if own:
        lines.append("SUS CANALES (para «closest»):\n" + "\n".join(f"- {name}: {about}" for name, about in own.items()))
    return "\n".join(lines)


def _quiet(make: Callable[[], Any], default: Any) -> Any:
    try:
        return make()
    except Exception as error:
        print(f"   Radar semanal: {type(error).__name__}: {str(error)[:120]}")
        return default


def own_channels(root: Path) -> dict[str, str]:
    out = {}
    for path in sorted((root / "canales").glob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text("utf-8")) or {}
        except (OSError, yaml.YAMLError):
            data = {}
        out[path.stem] = " ".join(str(((data.get("ideas") or {}) if isinstance(data, dict) else {}).get("about") or "").split())[:140]
    return out


# --- 7 · income ------------------------------------------------------------------------------------------------------

def rpm_table(root: Path) -> dict[str, Any]:
    data = _read(root / RPM) or {}
    from . import analitica

    currency = data.get("currency") if data.get("currency") in ("€", "$") else "€"
    return {"currency": currency, "general": data.get("general"), "channels": dict(data.get("channels") or {}),
            "auto": {c: r for c, r in analitica.rpms(root).items() if r["currency"] == currency}}


def save_rpm(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    def number(value: Any) -> float | None:
        if value in (None, ""):
            return None
        try:
            got = float(str(value).replace(",", "."))
        except ValueError:
            raise ValueError("El RPM tiene que ser un número")
        if not 0 < got <= 200:
            raise ValueError("El RPM tiene que estar entre 0 y 200")
        return round(got, 2)

    own = own_channels(root)
    table = {name: number(v) for name, v in (body.get("channels") or {}).items() if name in own}
    _write(root / RPM, {"currency": "$" if body.get("currency") == "$" else "€", "general": number(body.get("general")),
                        "channels": {k: v for k, v in table.items() if v is not None}})
    return rpm_table(root)


def income(niche: dict[str, Any], table: dict[str, Any]) -> dict[str, Any] | None:
    """What a video would leave with the format's median views at YOUR RPM; None without one. In order: the one you
    typed for the closest channel, the one YouTube gives for it, your general one, the mean of the ones YouTube gives."""

    near, auto = niche.get("closest") or "", table.get("auto") or {}
    views = sum(r["longViews"] for r in auto.values())
    rpm, source = next(((value, said) for value, said in (
        (table["channels"].get(near), near), ((auto.get(near) or {}).get("rpm"), f"{near}, leído de YouTube"),
        (table.get("general"), "tu RPM general"),
        (round(sum(r["rpm"] * r["longViews"] for r in auto.values()) / views, 2) if views else None, "media de tus canales, leída de YouTube"),
    ) if value is not None), (None, ""))
    median = int((niche.get("figures") or {}).get("median") or 0)
    if rpm is None or not median:
        return None
    return {"perVideo": round(median * rpm / 1000, 2), "rpm": rpm, "source": source, "currency": table["currency"]}


# --- 3 · copy a format -----------------------------------------------------------------------------------------------

COPY_SYSTEM = """
Eres el guionista de un creador de vídeos de YouTube sin cara (voz en off). Te paso un FORMATO que está funcionando
(en inglés u otro idioma) y el CANAL donde se va a hacer. Escribe UN borrador que copie la fórmula (el tipo de promesa, el gancho, el orden)
con un TEMA NUEVO que encaje en ese canal y que no esté entre los vídeos de la lista ni entre los temas ya propuestos.
Todo en {language}. Devuelve SOLO JSON:
{"title": "título, máx. 70 caracteres", "titles": ["otros 2 títulos"], "format": "uno de: {formats}, o vacío",
 "protagonist": "de qué o quién va", "angle": "qué se cuenta y por qué engancha (1-2 frases)",
 "hook": "las 2-3 primeras frases del vídeo", "outline": ["capítulo 1: …", "… (4-7 capítulos)"],
 "footage": "qué se verá y de dónde sale", "why": "qué se copia del formato y qué cambia",
 "research": "datos que hay que comprobar antes de escribir",
 "thumbnail": "prompt completo para un generador de imágenes: miniatura 16:9 con TODO en una sola imagen (sujeto, fondo,
   colores, texto exacto entre comillas, flechas o cajas si el formato las usa), sin marcas ni caras reales de otros"}
No traduzcas ni copies títulos de la lista. No afirmes cifras, fechas ni declaraciones: van en "research".
""".strip()
LANGUAGE_NAMES = {"es": "español", "en": "inglés", "pt": "portugués de Brasil", "de": "alemán", "fr": "francés", "it": "italiano"}


def copy_format(root: Path, key: str, channel: str, more: bool = False,
                ask: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    from .radar_semanal import report

    if channel not in own_channels(root):
        raise ValueError("Elige uno de tus canales")
    week = report(root).get("week") or {}
    niche = next((n for n in week.get("niches") or [] if key_of(n) == key), None)
    if niche is None:
        raise ValueError("Ese formato ya no está en el radar")
    made = niche.get("look") or {}
    lines = [f"FORMATO: {niche['name']}", f"TEMA: {niche.get('topic') or ''}", f"FÓRMULA DEL TÍTULO: {niche.get('pattern') or ''}",
             f"POR QUÉ FUNCIONA: {niche.get('why') or ''}", f"MINIATURAS: {made.get('thumb_formula') or ''}",
             f"DURACIÓN: {(niche.get('figures') or {}).get('minutes') or '?'} minutos", "VÍDEOS QUE FUNCIONAN:"]
    lines += [f"- {v['title']} ({v['views']} visitas)" for v in best_videos(niche, week.get("channels") or {}, 12)]
    return make_draft(root, key, channel, more, ask, system=COPY_SYSTEM, name=niche["name"], lines=lines,
                      origin={"key": key, "name": niche["name"], "topic": niche.get("topic") or "", "pattern": niche.get("pattern") or "",
                              "channels": niche["channels"], "median": (niche.get("figures") or {}).get("median"), "week": week.get("week")})


def make_draft(root: Path, key: str, channel: str, more: bool, ask: Callable[..., dict[str, Any]] | None, *, system: str,
               name: str, lines: list[str], origin: dict[str, Any]) -> dict[str, Any]:
    """One draft more for `channel`, kept in COPIES with where it comes from (`origin`), or those already there."""

    from .niche_ideas import _formats

    if channel not in own_channels(root):
        raise ValueError("Elige uno de tus canales")
    path = root / COPIES / f"{key}-{hashlib.sha256(channel.encode()).hexdigest()[:8]}.json"
    drafts = (_read(path) or {}).get("drafts") or []
    if drafts and not more:
        return {"drafts": drafts, "channel": channel, "name": name}
    ctx = RunContext.create("_ideas", root=root, channel=channel)
    formats = _formats(root)
    language = str(ctx.section("align").get("language", "es"))[:2]
    lines = [*lines, f"CANAL: {channel}: {own_channels(root)[channel]}", "FORMATOS DE LA HERRAMIENTA:"]
    lines += [f"- {k}: {v}" for k, v in formats.items()]
    lines += ["TEMAS YA PROPUESTOS (no repetir):", *([f"- {d['title']}" for d in drafts] or ["(ninguno)"])]
    if ask is None:
        from .llm import complete_json

        def ask(**kw: Any) -> dict[str, Any]:
            return complete_json(ctx, stage=STAGE, section="creativo", max_tokens=4000, use_cache=False, **kw)
    system = system.replace("{language}", LANGUAGE_NAMES.get(language, language)).replace("{formats}", ", ".join(formats))
    said = ask(system=system, user="\n".join(lines))
    if not str(said.get("title") or "").strip():
        raise ValueError("El modelo no devolvió un borrador: prueba otra vez")
    draft = {k: str(said.get(k) or "")[:3000] for k in ("title", "format", "protagonist", "angle", "hook", "footage", "why",
                                                       "research", "thumbnail")}
    draft["format"] = draft["format"] if draft["format"] in formats else ""
    draft["titles"] = [str(t)[:120] for t in said.get("titles") or [] if t][:3] if isinstance(said.get("titles"), list) else []
    draft["outline"] = [str(x)[:300] for x in said.get("outline") or []][:8] if isinstance(said.get("outline"), list) else []
    draft["id"] = hashlib.sha256(f"{key}:{channel}:{draft['title']}:{time.time()}".encode()).hexdigest()[:12]
    draft["from"] = origin
    drafts = [draft, *drafts][:30]
    _write(path, {"drafts": drafts, "channel": channel, "name": name})
    return {"drafts": drafts, "channel": channel, "name": name}


# --- the copied formats: do they work for YOU? -----------------------------------------------------------------------

ORIGIN = "formato.json"                    # materiales/…/<vídeo>/: the format it was copied from, as it was that day


def origin_of(root: Path, idea_id: str) -> dict[str, Any] | None:
    """The format behind a draft of «Copiar formato», by the draft's id (what the browser sends is not trusted)."""

    for path in (root / COPIES).glob("*.json"):
        for draft in (_read(path) or {}).get("drafts") or []:
            if idea_id and draft.get("id") == idea_id:
                return draft.get("from")
    return None


def followed(root: Path) -> list[dict[str, Any]]:
    """Every video made with «Copiar formato»: its views against its own channel's normal at the same age (that is what
    says whether it works for you) and against the format's median (videos older than yours, almost always)."""

    from . import agenda, analitica, porque

    origins = {p.parent.name: _read(p) for p in (root / "materiales").rglob(ORIGIN)} if (root / "materiales").is_dir() else {}
    if not origins:
        return []
    curves = porque._read(root / porque.CURVES) or {}
    out = []
    for v in agenda.videos(root):
        origin = origins.get(v["slug"])
        if not origin:
            continue
        data = porque.compare(curves, v["slug"]) if v["slug"] in curves else {}
        age, ratio = data.get("age"), data.get("ratio")
        vid = (curves.get(v["slug"]) or {}).get("id") or ""
        verdict = ("" if v["status"] != "subido" else "aún pronto" if age is None or age < 48 else "sin comparar" if ratio is None
                   else "te funciona" if ratio >= 1.2 else "no te funciona" if ratio <= 0.8 else "como siempre")
        own = analitica.video(root, v["channel"], vid) if vid else {}
        out.append({"slug": v["slug"], "title": data.get("title") or v["title"] or v["slug"], "channel": v["channel"], "status": v["status"],
                    "youtubeId": vid, "format": origin.get("name", ""), "formatChannels": origin.get("channels") or [],
                    "formatMedian": origin.get("median"), "views": data.get("views"), "ageHours": round(age) if age else None,
                    "usual": data.get("usual"), "ratio": ratio, "verdict": verdict, "revenue": own.get("revenue"), "currency": own.get("currency"),
                    "ctr": own.get("ctr")})
    return sorted(out, key=lambda r: (r["ratio"] is None, -(r["ratio"] or 0)))


# --- 2 · Telegram ----------------------------------------------------------------------------------------------------

def alert(ctx: Any, root: Path, state: dict[str, Any], cfg: dict[str, Any], send: Callable[..., None] | None = None) -> int:
    """New formats worth a look and channels that just exploded, each told once."""

    most = int(cfg.get("semanal_avisos", 5))
    if most <= 0:
        return 0
    told = _read(root / ALERTED) or {}
    formats, channels = list(told.get("formats") or []), set(told.get("channels") or [])
    given = marks(root)
    k = lambda n: f"{n / 1e6:.1f} M" if n >= 1e6 else f"{n / 1e3:.0f} mil"
    lines: list[str] = []
    first = previous(root, str(state.get("week") or "9999-W99")) is None      # nothing to be new against
    for n in [] if first else state.get("niches") or []:
        f = n["figures"]
        if len(lines) >= most or n["trend"]["label"] != "nuevo" or n.get("ungrouped") or mark_of(n, given) == "descartado" \
                or not (f["strong"] or f["channelCount"] >= 2 or n.get("opportunity", 0) >= 6) \
                or any(set(ids) & set(n["channels"]) for ids in formats):
            continue
        formats.append(n["channels"])
        lines.append(f"🆕 {n['name']} · {f['channelCount']} canal{'es' if f['channelCount'] != 1 else ''} · mediana {k(f['median'])}"
                     + (f" · oportunidad {n['opportunity']}/10" if n.get("opportunity") is not None else "")
                     + (f"\n   «{n['pattern']}»" if n.get("pattern") else ""))
    for c in state.get("exploded") or []:
        if len(lines) >= most:
            break
        if c["id"] in channels or (given["channels"].get(c["id"]) or {}).get("mark") == "descartado":
            continue
        channels.add(c["id"])
        best = (c.get("top") or [{}])[0]
        lines.append(f"💥 {c['title']} · {c['ageDays']} días · {k(c['max'])} visitas\n   «{best.get('title', '')}»\n"
                     f"   https://www.youtube.com/channel/{c['id']}")
    if not lines:
        return 0
    from . import notify

    (send or notify.send)(ctx, "🔭 Radar semanal: formatos nuevos y canales que explotan",
                          "\n".join(lines) + "\n\n" + notify.studio_link(ctx, "radar-semanal"))
    _write(root / ALERTED, {"formats": formats[-500:], "channels": sorted(channels)[-3000:]})
    return len(lines)


# --- the pass --------------------------------------------------------------------------------------------------------

def _kept(niche: dict[str, Any], kept: list[dict[str, Any]], field: str) -> Any:
    """What an earlier pass of this week measured for the same channels (the model may name them anew)."""

    mine = set(niche["channels"])
    for old in kept:
        both = mine & set(old.get("channels") or [])
        if old.get(field) and both and len(both) > 0.5 * max(len(mine), len(old["channels"])):
            return old[field]
    return None


def extras(ctx: Any, root: Path, api: Any, state: dict[str, Any], cfg: dict[str, Any], purse: Any,
           kept: list[dict[str, Any]], now: datetime, *, fetch: Fetch = fetch_image, see: Any = None, translate: Any = None,
           send: Any = None) -> None:
    """Everything of this file on the week's formats, once they are measured and in order. One part failing never stops
    the others, nor the week."""

    chosen = [n for n in preferred(root, state["niches"]) if not n.get("ungrouped")]

    def part(field: str, limit: int, make: Callable[[dict[str, Any]], Any], units: int = 0) -> None:
        for niche in chosen[:max(0, limit)]:
            value = _kept(niche, kept, field)
            if value is None and (not units or purse.can(units)):
                try:
                    value = make(niche)
                except Exception as error:
                    print(f"   Radar semanal, {field} de «{niche['name']}»: {type(error).__name__}: {str(error)[:120]}")
                    if type(error).__name__ in ("NoKeysLeft", "BudgetReached", "ModelRetired"):
                        return
            if value:
                niche[field] = value

    part("crowd", int(cfg.get("semanal_saturacion", 12)), lambda n: saturation(api, n), 102)
    part("langs", int(cfg.get("semanal_idiomas_nichos", 3)), lambda n: languages(ctx, root, api, n, cfg, translate), 1200)
    part("look", int(cfg.get("semanal_mirar", 8)), lambda n: look(ctx, n, state["channels"], fetch, see))
    if cfg.get("semanal_cambios", True):
        videos = [{**v, "channel": c.get("title", "")} for c in [*state["channels"].values(), *(state.get("exploded") or [])]
                  for v in (c.get("top") or [])[:8]]
        try:
            changed = track_changes(root, videos[:400], now, fetch)
            if changed:
                print(f"   Radar semanal: {len(changed)} títulos o miniaturas han cambiado desde la última vez")
        except Exception as error:
            print(f"   Radar semanal, cambios: {type(error).__name__}: {str(error)[:120]}")
    try:
        alert(ctx, root, state, cfg, send)
    except Exception as error:
        print(f"   Radar semanal, aviso: {type(error).__name__}: {str(error)[:120]}")


def dress(root: Path, week: dict[str, Any] | None) -> dict[str, Any] | None:
    """The week as the page shows it: keys, marks and income, which change without a new pass."""

    if not week:
        return week
    given, table = marks(root), rpm_table(root)
    done = _quiet(lambda: followed(root), [])

    def mine(niche: dict[str, Any]) -> dict[str, Any] | None:
        same = [v for v in done if _match(niche, [{"name": v["format"], "channels": v["formatChannels"]}])]
        ratios = [v["ratio"] for v in same if v["ratio"] and v["verdict"] != "aún pronto"]
        return {"videos": len(same), "ratio": round(statistics.median(ratios), 2) if ratios else None} if same else None

    niches = [{**n, "key": key_of(n), "mark": mark_of(n, given), "income": income(n, table), "mine": mine(n)} for n in week.get("niches") or []]
    order = {"favorito": 0, "": 1, "descartado": 3}
    niches.sort(key=lambda n: order.get(n["mark"], 1) + (n["mark"] == "" and n.get("interest") == "bajo"))   # stable
    return {**week, "niches": niches}


def page(root: Path) -> dict[str, Any]:
    """What the page needs besides the week."""

    from . import analitica

    return {"copied": _quiet(lambda: followed(root), []), "analytics": _quiet(lambda: analitica.summary(root), []),
            "marks": {k: v.get("mark") for k, v in marks(root)["channels"].items()},
            "changes": (_read(root / CHANGES) or {}).get("log") or [], "rpm": rpm_table(root), "own": list(own_channels(root))}
