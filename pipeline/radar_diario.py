"""Daily radar of what is moving NOW (the weekly one, radar_semanal.py, looks at formats).

1. «Recién nacidos»: channels under `semanal_nuevo_dias` (90) days, looked at every day by VIEWS PER HOUR. They come from
   a few searches a day in each source language and from the watch list. Between two readings (12 h or more apart) the
   speed is measured; with only one it is the views since the video came out, and the page says which of the two it is.
2. «Temas viajeros»: a video of a small channel that explodes in one language is looked for in the languages of the
   owner's own channels. Per language: how many videos on the same topic there are, the best one and the first one →
   `libre` / `a tiempo` / `llenándose` / `tarde`. Only videos really in that language count (YouTube shows translated
   titles of one same video in many languages: the language is the uploader's, idiomas.in_language).

What the model does: names the topic, writes its search in each language, and says which search results are about the
same topic (it picks ids, it never counts). A pair topic-language the model did not answer is left unmeasured, never
shown as free. Every figure comes from the YouTube API.

Quota: at most `radar.diario_units` (3 000) units a day, counted on ytapi's ledger, and never below
`radar.keep_for_queue` (nor below the same amount in searches). What does not fit waits for tomorrow.

    python main.py --radar-diario          now (what is left of today's units)
State: out/_radar/diario.json; marks: out/_radar/diario-marcas.json; studio → Radar semanal → «Temas viajeros» / «Recién nacidos».
"""

from __future__ import annotations

import hashlib
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from . import idiomas
from .context import RunContext
from .radar_semanal import STAGE, WATCH, Purse, _date, _read, _write, add, load_watch, seeds_of, sources

STATE = Path("out") / "_radar" / "diario.json"
MARKS = Path("out") / "_radar" / "diario-marcas.json"
TRY = Path("out") / "_radar" / ".intento-diario"
KEEP_DAYS = 60                       # topics, judged videos: forgotten after this
READING_GAP = 12                     # hours between two readings of a video (ytapi keeps an answer 6 h)
VERDICTS = ("libre", "a tiempo", "llenándose", "tarde")
Ask = Callable[..., dict[str, Any]]

TOPICS_SYSTEM = """
Eres analista de YouTube. Te paso vídeos de canales pequeños que acaban de explotar en un idioma, los TEMAS YA SEGUIDOS,
los IDIOMAS donde el dueño tiene canal y SUS CANALES. Junta los vídeos que cuentan lo mismo (la misma pregunta o el mismo
hecho, no solo la misma categoría) en un TEMA. Si es uno de los ya seguidos, pon su clave en "same_as".
"travels": true solo si el tema interesaría igual en otro país y se puede contar SIN CARA (voz en off con archivo, fotos,
mapas o gráficos); false si depende de un famoso, una noticia, la política, un idioma o un país concretos, si es un vlog,
un podcast, música, deporte en directo, una película o serie, o un contenido para niños.
Usa SOLO los ids que te paso, cada uno en un único tema. Devuelve SOLO JSON:
{"topics": [{"ids": ["id"], "same_as": "clave o vacío", "name": "el tema en español, máx. 60 caracteres",
  "about": "de qué va, 1 frase en español", "travels": true, "why": "por qué sí o por qué no, 1 frase corta",
  "queries": {"it": "la búsqueda que escribiría allí un espectador para encontrar ESTE tema, 3-6 palabras"},
  "channels": {"it": "el nombre exacto de SU CANAL de ese idioma donde encaja, o vacío"}}]}
"queries" lleva TODOS los idiomas de la lista IDIOMAS, con los términos que de verdad se usan allí.
""".strip()

SAME_SYSTEM = """
Te paso varios TEMAS y, de cada uno, resultados de búsqueda de YouTube en un idioma (id · título). Di qué resultados
cuentan EL MISMO TEMA (la misma pregunta o el mismo hecho); los de la misma categoría pero con otro tema, no.
Contesta TODOS los bloques, con lista vacía si ninguno es del mismo tema. Devuelve SOLO JSON:
{"same": {"b1": ["id", "id"], "b2": []}}
""".strip()

DRAFT_SYSTEM = """
Eres el guionista de un creador de vídeos de YouTube sin cara (voz en off). Te paso un TEMA que ha explotado en otros
idiomas y el CANAL donde se va a hacer. Escribe UN borrador de un vídeo PROPIO sobre ese tema, con un enfoque y una
estructura propios, que no esté entre los ya propuestos. Todo en {language}. Devuelve SOLO JSON:
{"title": "título, máx. 70 caracteres", "titles": ["otros 2 títulos"], "format": "uno de: {formats}, o vacío",
 "protagonist": "de qué o quién va", "angle": "qué se cuenta y por qué engancha (1-2 frases)",
 "hook": "las 2-3 primeras frases del vídeo", "outline": ["capítulo 1: …", "… (4-7 capítulos)"],
 "footage": "qué se verá y de dónde sale", "why": "por qué funciona el tema y qué aporta tu enfoque",
 "research": "datos que hay que comprobar antes de escribir",
 "thumbnail": "prompt completo para un generador de imágenes: miniatura 16:9 con TODO en una sola imagen (sujeto, fondo,
   colores, texto exacto entre comillas, flechas o cajas si hacen falta), sin marcas ni caras reales de otros"}
No traduzcas ni copies los títulos de la lista ni su guion. No afirmes cifras, fechas ni declaraciones: van en "research".
""".strip()


class DayPurse(Purse):
    """Today's `diario_units`, with the queue's reserve; a search also leaves the queue its searches of the day."""

    def __init__(self, api: Any, state: dict[str, Any], cfg: dict[str, Any]) -> None:
        super().__init__(api, state, {**cfg, "semanal_units": int(cfg.get("diario_units", 3000))})

    def search(self) -> bool:
        try:
            left = self.api.quota().get("searchesLeft")
        except Exception:
            left = None
        return (left is None or int(left) > self.keep // 100) and self.can(101)


# --- small pieces ----------------------------------------------------------------------------------------------------

def load(root: Path) -> dict[str, Any]:
    data = _read(root / STATE)
    data = data if isinstance(data, dict) else {}
    for key in ("topics", "readings", "judged"):
        data[key] = data.get(key) if isinstance(data.get(key), dict) else {}
    data["young"] = data.get("young") if isinstance(data.get("young"), list) else []
    return data


def _hours(since: str, now: datetime) -> float | None:
    when = _date(since)
    if when is None:
        return None
    when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    return max(1.0, (now - when).total_seconds() / 3600)


def channel_languages(root: Path) -> dict[str, str]:
    """The language of each own channel: its `align.language`, else the config's."""

    from .context import channel_profile
    from .radar_formatos import own_channels

    try:
        base = str((RunContext.create("_radar", root=root).config.get("align") or {}).get("language") or "es")
    except Exception:
        base = "es"
    out = {}
    for name in own_channels(root):
        try:
            said = (channel_profile(root, name).get("align") or {}).get("language")
        except Exception:
            said = None
        out[name] = str(said or base)[:2].lower()
    return out


def targets(root: Path, cfg: dict[str, Any]) -> list[str]:
    """Where a topic is looked for: `viajeros_idiomas`, else the languages of the own channels."""

    wanted = cfg.get("viajeros_idiomas") or list(channel_languages(root).values())
    return [l for l in dict.fromkeys(str(w).lower()[:2] for w in wanted) if l in idiomas.LANGUAGES]


def speed(video: dict[str, Any], readings: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Views per hour: measured between two readings, else since the video came out. Keeps the new reading."""

    views, old = int(video.get("views") or 0), readings.get(video["id"]) or {}
    apart = _hours(old["at"], now) if old.get("at") else None
    if apart is not None and apart >= READING_GAP:
        out = {"perHour": round(max(0, views - int(old["views"])) / apart), "measured": True}
    elif old.get("speed") is not None:                 # looked at again too soon: what it said is still the best known
        return dict(old["speed"])
    else:
        out = {"perHour": round(views / (_hours(video.get("published", ""), now) or 1e9)), "measured": False}
    readings[video["id"]] = {"at": now.isoformat(timespec="seconds"), "views": views, "speed": out}
    return out


def verdict(copies: list[dict[str, Any]], hit: int) -> str:
    """`tarde`: 8 videos or more. `a tiempo`: 3 at most and none of them has reached `hit` views. Between: `llenándose`."""

    if not copies:
        return "libre"
    if len(copies) >= 8:
        return "tarde"
    return "a tiempo" if len(copies) <= 3 and max(int(c.get("views") or 0) for c in copies) < hit else "llenándose"


def _row(video: dict[str, Any], lang: str, subs: int | None = None) -> dict[str, Any]:
    return {"id": video["id"], "title": video.get("title", ""), "channel": video.get("channel", ""),
            "channelId": video.get("channelId", ""), "views": int(video.get("views") or 0),
            "published": str(video.get("published") or ""), "lang": lang, "subscribers": subs}


# --- what is looked at every day ---------------------------------------------------------------------------------------

def fresh(api: Any, cfg: dict[str, Any], purse: DayPurse, now: datetime) -> tuple[list[dict[str, Any]], int]:
    """The day's searches (`diario_busquedas` per source language, a different seed each day; one over the last week and
    the next over the last month): long videos, each with the language it really is in. And how many were made."""

    from .ytapi import NoKeysLeft

    per = int(cfg.get("diario_busquedas", 2))
    min_seconds = 60 * float(cfg.get("semanal_min_minutos", 7))
    langs, found, done = sources(cfg), {}, 0
    for turn in range(per):                               # one of each language first: a short day reaches them all
        for lang in langs:
            seeds = seeds_of(cfg, lang)
            if not seeds:
                continue
            if not purse.search():
                return list(found.values()), done
            query = seeds[(now.toordinal() * per + turn) % len(seeds)]
            try:
                videos = api.videos(api.search(query, days=30 if turn % 2 else 7, order="viewCount", language=lang))
            except NoKeysLeft:
                return list(found.values()), done
            done += 1
            for v in videos:
                if v.get("duration", 0) < min_seconds or v.get("live", "none") != "none" or not v.get("channelId"):
                    continue
                said = next((l for l in langs if idiomas.in_language(v, l)), None)
                if said:
                    found.setdefault(v["id"], {**v, "lang": said, "query": query})
    return list(found.values()), done


def newborns(root: Path, api: Any, cfg: dict[str, Any], state: dict[str, Any], purse: DayPurse,
             videos: list[dict[str, Any]], now: datetime) -> dict[str, dict[str, Any]]:
    """state["young"]: the channels just born, fastest first. Returns the subscribers etc. of every channel seen."""

    from .radar_formatos import age_days, marks
    from .ytapi import NoKeysLeft

    days, floor = int(cfg.get("semanal_nuevo_dias", 90)), int(cfg.get("semanal_recientes_visitas", 20_000))
    most_subs, min_seconds = int(cfg.get("semanal_max_subs", 300_000)), 60 * float(cfg.get("semanal_min_minutos", 7))
    watch = load_watch(root)["channels"]
    no = {k for k, v in marks(root)["channels"].items() if v.get("mark") == "descartado"}
    best: dict[str, dict[str, Any]] = {}
    for v in sorted(videos, key=lambda v: -v["views"]):
        best.setdefault(v["channelId"], v)
    watched = [c for c in watch.values() if c.get("status") not in ("otro_idioma", "grande", "viejo", "desaparecido")
               and c.get("checked") and (age := age_days(c, now)) is not None and age <= days]
    before = {c["id"]: c for c in state["young"]}
    asked = list(dict.fromkeys([*best, *before, *[c["id"] for c in sorted(watched, key=lambda c: -int(c.get("max") or 0))]]))
    asked = [c for c in asked if c not in no]
    infos: dict[str, dict[str, Any]] = {}
    try:
        for start in range(0, len(asked), 50):
            if purse.can(1):
                infos.update({c["id"]: c for c in api.channels(asked[start:start + 50])})
    except NoKeysLeft:
        pass

    def born(c: dict[str, Any]) -> bool:                 # created lately, or an old account with hardly any video
        age = age_days({"created": c.get("created")}, now)
        return (c.get("subscribers") or 0) < most_subs and ((age is not None and age <= days) or int(c.get("videoCount") or 0) <= 20)

    chosen = [infos[c] for c in asked if c in infos and born(infos[c])]
    chosen.sort(key=lambda c: -max((best.get(c["id"]) or {}).get("views", 0), int((watch.get(c["id"]) or {}).get("max") or 0),
                                   int((before.get(c["id"]) or {}).get("max") or 0)))
    young, looked = [], set()
    for info in chosen[:int(cfg.get("diario_canales", 100))]:
        if not info.get("uploads") or not purse.can(2):
            continue
        try:
            uploads = api.uploads(info["uploads"], 30)
        except NoKeysLeft:
            break
        except RuntimeError:                             # an empty or hidden uploads list
            continue
        looked.add(info["id"])
        whole = len(uploads) >= int(info.get("videoCount") or 0)
        first = min((v["published"] for v in uploads), default="") if whole else ""
        age = age_days({"firstVideo": first, "created": info.get("created")}, now)
        long = [v for v in uploads if v.get("duration", 0) >= min_seconds and v.get("live", "none") == "none"]
        lang = next((l for l in sources(cfg) if any(idiomas.in_language(v, l) for v in long)), None)
        if age is None or age > days or not long or lang is None or max(v["views"] for v in long) < floor:
            continue
        rows = [{**{k: v.get(k) for k in ("id", "title", "views", "published")}, "minutes": round(v["duration"] / 60, 1),
                 **speed(v, state["readings"], now)} for v in long]
        rows.sort(key=lambda v: -v["perHour"])
        young.append({"id": info["id"], "title": info.get("title", ""), "avatar": info.get("thumbnail", ""), "language": lang,
                      "subscribers": info.get("subscribers"), "created": info.get("created", ""), "firstVideo": first or None,
                      "ageDays": age, "long": len(long), "max": max(v["views"] for v in long), "perHour": rows[0]["perHour"],
                      "measured": rows[0]["measured"], "top": rows[:4], "at": now.isoformat(timespec="seconds"),
                      "found": (before.get(info["id"]) or {}).get("found") or now.date().isoformat(),
                      "source": (before.get(info["id"]) or {}).get("source")
                      or (f"búsqueda «{best[info['id']]['query']}»" if info["id"] in best else "lista de vigilancia")})
    # what did not fit today stays as it was, while it is young
    young += [c for cid, c in before.items() if cid not in looked and cid not in no
              and (age_days(c, now) or 0) <= days and (_hours(c.get("at", ""), now) or 1e9) < 72]
    state["young"] = sorted(young, key=lambda c: -c["perHour"])[:60]
    new = [c["id"] for c in state["young"] if c["id"] not in watch]
    # an old small channel with a video that runs: radar_pistas.py looks at whether it has changed subject
    turned = [c for c, i in infos.items() if c not in watch and c not in new and c in best and not born(i)
              and (i.get("subscribers") or 0) < most_subs and best[c]["views"] >= int(cfg.get("semanal_exito", 100_000))]
    if new or turned:                                    # read again: another pass may have written it meanwhile
        fresh_watch = load_watch(root)
        add(fresh_watch, new, "radar diario de recién nacidos", now)
        add(fresh_watch, turned, "radar diario (canal antiguo)", now)
        _write(root / WATCH, fresh_watch)
    return infos


# --- topics that travel ------------------------------------------------------------------------------------------------

def candidates(root: Path, cfg: dict[str, Any], state: dict[str, Any], videos: list[dict[str, Any]],
               infos: dict[str, dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """Videos of small channels with `viajeros_visitas` (100 000) views, and at least as many as subscribers, in
    `viajeros_dias` (45) days, not judged yet; the fastest first."""

    hit, days = int(cfg.get("viajeros_visitas", 100_000)), int(cfg.get("viajeros_dias", 45))
    most_subs = int(cfg.get("semanal_max_subs", 300_000))
    known = sources(cfg)
    rows = [_row(v, v["lang"], (infos.get(v["channelId"]) or {}).get("subscribers")) for v in videos if v["channelId"] in infos]
    for c in state["young"]:
        rows += [_row({**v, "channel": c["title"], "channelId": c["id"]}, c["language"], c.get("subscribers")) for v in c["top"]]
    for c in load_watch(root)["channels"].values():      # what the weekly radar has already paid for
        if c.get("status") in ("cuenta", "exito_suelto", "pequeño") and (c.get("language") or "en") in known:
            rows += [_row({**v, "channel": c.get("title", ""), "channelId": c["id"]}, c.get("language") or "en", c.get("subscribers"))
                     for v in c.get("top") or [] if v.get("id")]
    followed = {s["id"] for t in state["topics"].values() for s in t["sources"]}
    out: dict[str, dict[str, Any]] = {}
    for v in rows:
        age, subs = _hours(v["published"], now), v["subscribers"]
        if v["views"] < hit or age is None or age > days * 24 or v["id"] in state["judged"] or v["id"] in followed \
                or (subs is not None and (subs >= most_subs or v["views"] < subs)):
            continue
        out.setdefault(v["id"], v)
    return sorted(out.values(), key=lambda v: -v["views"] / (_hours(v["published"], now) or 1e9))[:int(cfg.get("viajeros_nuevos", 25))]


def name_topics(root: Path, state: dict[str, Any], found: list[dict[str, Any]], wanted: list[str], ask: Ask, now: datetime) -> int:
    """The model groups the new videos into topics. How many new topics are followed."""

    from .radar_formatos import own_channels

    if not found or not wanted:
        return 0
    own, about = channel_languages(root), own_channels(root)
    live = sorted(state["topics"].items(), key=lambda kv: kv[1]["added"], reverse=True)[:60]
    user = "\n".join(["VÍDEOS:", *[f"{v['id']} · {idiomas.NAMES.get(v['lang'], v['lang'])} · {v['views']} visitas · {v['title']}" for v in found],
                      "TEMAS YA SEGUIDOS:", *([f"{k}: {t['name']}. {t['about']}" for k, t in live] or ["(ninguno)"]),
                      "IDIOMAS: " + ", ".join(f"{l} ({idiomas.NAMES[l]})" for l in wanted),
                      "SUS CANALES:", *[f"- {name} ({lang}): {about.get(name, '')}" for name, lang in own.items()]])
    answer = ask(system=TOPICS_SYSTEM, user=user)
    known, today, new = {v["id"]: v for v in found}, now.date().isoformat(), 0
    for raw in (answer.get("topics") or []) if isinstance(answer, dict) else []:
        if not isinstance(raw, dict):
            continue
        ids = [i for i in dict.fromkeys(str(x) for x in raw.get("ids") or []) if i in known]
        if not ids:
            continue
        rows = [known.pop(i) for i in ids]
        for i in ids:
            state["judged"][i] = today
        same = state["topics"].get(str(raw.get("same_as") or ""))
        if same:
            same["sources"] += rows
            continue
        queries = raw.get("queries") if isinstance(raw.get("queries"), dict) else {}
        queries = {l: str(queries[l]).strip()[:90] for l in wanted if str(queries.get(l) or "").strip()}
        if raw.get("travels") is not True or not str(raw.get("name") or "").strip() or not queries:
            continue
        fits = raw.get("channels") if isinstance(raw.get("channels"), dict) else {}
        key = hashlib.sha256(ids[0].encode()).hexdigest()[:12]
        state["topics"][key] = {
            "name": str(raw["name"])[:80], "about": str(raw.get("about") or "")[:300], "why": str(raw.get("why") or "")[:200],
            "sources": rows, "queries": queries, "added": today, "langs": {},
            "channels": {l: str(fits.get(l)) for l in queries if own.get(str(fits.get(l) or "")) == l}}
        new += 1
    return new


def original(topic: dict[str, Any]) -> dict[str, Any]:
    """The first of the videos the radar has seen (there may be an older one it has not)."""

    return min(topic["sources"], key=lambda s: s["published"] or "9999")


def pairs(state: dict[str, Any], cfg: dict[str, Any], given: dict[str, str], now: datetime) -> list[tuple[str, str]]:
    """What to measure, in order: topic-language pairs never measured (the fastest topic first), then those still open
    measured `viajeros_repetir` (4) days ago or more. Not the original's language, nor topics discarded or too old."""

    days, again = int(cfg.get("viajeros_dias", 45)), int(cfg.get("viajeros_repetir", 4))
    first, later = [], []
    for key, t in state["topics"].items():
        origin = original(t)
        age = _hours(origin["published"], now)
        if given.get(key) == "descartado" or age is None or age > (days + 15) * 24:
            continue
        rate = max(s["views"] / (_hours(s["published"], now) or 1e9) for s in t["sources"])
        order = (given.get(key) != "favorito", -rate)
        for lang in t["queries"]:
            if lang == origin["lang"]:
                continue
            seen = t["langs"].get(lang)
            if not seen:
                first.append((order, key, lang))
            elif seen["verdict"] != "tarde" and (_hours(seen["at"], now) or 1e9) >= again * 24 - 6:
                later.append((order, key, lang))
    return [(k, l) for _, k, l in [*sorted(first), *sorted(later)]]


def measure(state: dict[str, Any], api: Any, cfg: dict[str, Any], purse: DayPurse, todo: list[tuple[str, str]], ask: Ask,
            now: datetime, days: int | None = None) -> int:
    """Each pair: one search in that language, only the videos really in it, and the model picks those on the same topic.
    How many pairs could not be measured today."""

    from .ytapi import NoKeysLeft

    days, hit = days or int(cfg.get("viajeros_dias", 45)) * 2, int(cfg.get("viajeros_visitas", 100_000))
    blocks: list[dict[str, Any]] = []
    for key, lang in todo:
        if not purse.search():
            break
        try:
            videos = api.videos(api.search(state["topics"][key]["queries"][lang], days=days, order="relevance", language=lang))
        except NoKeysLeft:
            break
        long = [v for v in videos if v.get("duration", 0) >= 240 and v.get("live", "none") == "none"]
        said = [(v, idiomas.in_language(v, lang)) for v in long]
        blocks.append({"key": key, "lang": lang, "videos": [v for v, ok in said if ok][:30], "unsure": sum(ok is None for _, ok in said)})
    done = 0
    for start in range(0, len(blocks), 8):
        part = blocks[start:start + 8]
        listed = [(f"b{n}", b) for n, b in enumerate(part, 1) if b["videos"]]
        same: dict[str, Any] = {}
        if listed:
            lines = []
            for name, b in listed:
                t = state["topics"][b["key"]]
                lines += [f"\n{name} · TEMA: {t['name']}. {t['about']} · como «{original(t)['title']}» · en {idiomas.NAMES[b['lang']]}",
                          *[f"{v['id']} · {v['title']}" for v in b["videos"]]]
            try:
                answer = ask(system=SAME_SYSTEM, user="\n".join(lines))
                same = answer.get("same") if isinstance(answer, dict) and isinstance(answer.get("same"), dict) else {}
            except Exception as error:
                print(f"   Radar diario: el modelo no comparó los temas ({type(error).__name__}: {str(error)[:100]})")
                same = {}
        names = {id(b): name for name, b in listed}
        for b in part:
            picked = same.get(names.get(id(b), "")) if b["videos"] else []
            if not isinstance(picked, list):              # no answer for this one: not measured, never «libre»
                continue
            t = state["topics"][b["key"]]
            ids = {str(i) for i in picked}
            copies = {v["id"]: _row(v, b["lang"]) for v in b["videos"] if v["id"] in ids}
            copies.update({s["id"]: s for s in t["sources"] if s["lang"] == b["lang"]})
            rows = sorted(copies.values(), key=lambda v: -v["views"])
            t["langs"][b["lang"]] = {
                "copies": len(rows), "best": rows[0] if rows else None, "first": min((r["published"] for r in rows), default="")[:10] or None,
                "looked": len(b["videos"]), "unsure": b["unsure"], "verdict": verdict(rows, hit), "at": now.isoformat(timespec="seconds")}
            done += 1
    return len(todo) - done


def refresh_sources(state: dict[str, Any], api: Any, purse: DayPurse, now: datetime) -> None:
    """Today's views of the followed videos (1 unit per 50)."""

    from .ytapi import NoKeysLeft

    rows = {s["id"]: s for t in state["topics"].values() for s in t["sources"]}
    ids = list(rows)
    for start in range(0, len(ids), 50):
        if not purse.can(1):
            return
        try:
            for v in api.videos(ids[start:start + 50]):
                if v["id"] in rows:
                    rows[v["id"]]["views"] = int(v["views"])
                    if v.get("published"):
                        rows[v["id"]]["published"] = v["published"]
                    rows[v["id"]].update(speed({**rows[v["id"]]}, state["readings"], now))
        except NoKeysLeft:
            return


def prune(state: dict[str, Any], given: dict[str, str], now: datetime) -> None:
    old = (now - timedelta(days=KEEP_DAYS)).date().isoformat()
    state["topics"] = {k: t for k, t in state["topics"].items() if t["added"] >= old or given.get(k) == "favorito"}
    state["judged"] = {k: d for k, d in state["judged"].items() if d >= old}
    state["readings"] = {k: r for k, r in state["readings"].items() if (_hours(r.get("at", ""), now) or 1e9) < 15 * 24}


# --- Telegram ------------------------------------------------------------------------------------------------------------

def _k(n: int) -> str:
    return f"{n / 1e6:.1f} M" if n >= 1e6 else f"{n / 1e3:.0f} mil"


def alert(ctx: Any, root: Path, state: dict[str, Any], cfg: dict[str, Any], given: dict[str, str], now: datetime,
          send: Callable[..., None] | None = None) -> int:
    """`diario_avisos` (3) a day at most, each topic and each channel once ever; the topics leave room for a channel."""

    from .radar_formatos import ALERTED

    most = int(cfg.get("diario_avisos", 3)) - int(state.get("alerts") or 0)
    if most <= 0:
        return 0
    told = _read(root / ALERTED) or {}
    channels = set(told.get("channels") or [])
    fast = [c for c in state["young"] if c["perHour"] >= int(cfg.get("diario_visitas_hora", 1000)) and c["id"] not in channels]
    lines: list[str] = []
    topics = []
    for key, t in state["topics"].items():
        open_ = [l for l, x in t["langs"].items() if x["verdict"] in ("libre", "a tiempo")]
        if open_ and not t.get("told") and given.get(key) != "descartado":
            topics.append((max(s["views"] for s in t["sources"]), key, open_))
    for _, key, open_ in sorted(topics, reverse=True)[:max(1, most - 1) if fast else most]:
        t = state["topics"][key]
        first = original(t)
        t["told"] = now.date().isoformat()
        lines.append(f"🧭 {t['name']}\n   En {idiomas.NAMES.get(first['lang'], first['lang'])} hace {round((_hours(first['published'], now) or 0) / 24)} días: "
                     f"{_k(first['views'])} visitas\n   " + " · ".join(f"{idiomas.NAMES[l]}: {t['langs'][l]['verdict']}" + (
                         f" ({t['langs'][l]['copies']})" if t["langs"][l]["copies"] else "") for l in open_)
                     + f"\n   https://www.youtube.com/watch?v={first['id']}")
    for c in fast[:most - len(lines)]:
        channels.add(c["id"])
        lines.append(f"⚡ {c['title']} · {c['ageDays']} días · {c['perHour']} visitas por hora\n   «{c['top'][0]['title']}»\n"
                     f"   https://www.youtube.com/channel/{c['id']}")
    if not lines:
        return 0
    from . import notify

    (send or notify.send)(ctx, "🧭 Radar diario: temas que viajan y canales recién nacidos",
                          "\n".join(lines) + "\n\n" + notify.studio_link(ctx, "radar-semanal"))
    _write(root / ALERTED, {**told, "channels": sorted(channels)[-3000:]})
    state["alerts"] = int(state.get("alerts") or 0) + len(lines)
    return len(lines)


# --- the pass --------------------------------------------------------------------------------------------------------------

def run(root: Path, *, api: Any = None, ask: Ask | None = None, now: datetime | None = None,
        send: Callable[..., None] | None = None) -> dict[str, Any]:
    from .ytapi import YouTubeAPI

    ctx = RunContext.create("_radar", root=root)
    cfg = ctx.section("radar")
    now = now or datetime.now(timezone.utc)
    state = load(root)
    today = now.date().isoformat()
    if state.get("day") != today:
        state.update(day=today, units=0, alerts=0, done=False)
    api = api or YouTubeAPI(ctx)
    if not getattr(api, "keys", True):
        raise SystemExit("El radar diario necesita YOUTUBE_API_KEY en .env")
    if ask is None:
        from .llm import complete_json

        def ask(**kw: Any) -> dict[str, Any]:
            return complete_json(ctx, stage=STAGE, section="planner", max_tokens=8000, use_cache=False, **kw)
    purse, given = DayPurse(api, state, cfg), marks(root)
    prune(state, given, now)
    refresh_sources(state, api, purse, now)
    videos, searches = fresh(api, cfg, purse, now)
    infos = newborns(root, api, cfg, state, purse, videos, now)
    state["error"] = ""
    travels = bool(cfg.get("viajeros", True))
    if travels:
        try:
            name_topics(root, state, candidates(root, cfg, state, videos, infos, now), targets(root, cfg), ask, now)
        except Exception as error:                       # the videos are not judged: asked again tomorrow
            state["error"] = f"El modelo no nombró los temas: {type(error).__name__}: {str(error)[:120]}"
            print(f"   Radar diario: {state['error']}")
        state["left"] = measure(state, api, cfg, purse, pairs(state, cfg, given, now), ask, now)
    purse.close()
    state.update(searches=searches, updated=now.isoformat(timespec="seconds"), done=bool(searches or infos or not int(cfg.get("diario_busquedas", 2))))
    try:
        alert(ctx, root, state, cfg, given, now, send)
    except Exception as error:
        print(f"   Radar diario, aviso: {type(error).__name__}: {str(error)[:120]}")
    _write(root / STATE, state)
    print(f"   Radar diario {today}: {len(state['young'])} canales recién nacidos · {len(state['topics'])} temas viajeros"
          f" ({state.get('left') or 0} mediciones para otro día) · {state['units']} unidades")
    return state


# --- marks, page, draft ------------------------------------------------------------------------------------------------------

def marks(root: Path) -> dict[str, str]:
    data = _read(root / MARKS)
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def set_mark(root: Path, key: str, mark: str) -> dict[str, Any]:
    from .fileio import update_json

    if mark not in ("favorito", "descartado", ""):
        raise ValueError("Marca no válida")
    if key not in load(root)["topics"]:
        raise ValueError("Ese tema ya no está en el radar")
    (root / MARKS).parent.mkdir(parents=True, exist_ok=True)
    update_json(root / MARKS, lambda old: {**{k: v for k, v in (old if isinstance(old, dict) else {}).items() if k != key},
                                           **({key: mark} if mark else {})}, {})
    return {"ok": True, "mark": mark}


def report(root: Path, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    state, given = load(root), marks(root)
    order = {"favorito": 0, "": 1, "descartado": 2}
    topics = []
    for key, t in state["topics"].items():
        first = original(t)
        topics.append({"key": key, "mark": given.get(key, ""), **{k: t.get(k) for k in ("name", "about", "why", "queries", "langs", "channels", "added")},
                       "first": first, "days": round((_hours(first["published"], now) or 0) / 24),
                       "sources": sorted(t["sources"], key=lambda s: s["published"]),
                       "open": sum(x["verdict"] in ("libre", "a tiempo") for x in t["langs"].values())})
    topics.sort(key=lambda t: (order.get(t["mark"], 1), t["open"] == 0, -max(s["views"] for s in t["sources"])))
    return {**{k: state.get(k) for k in ("day", "updated", "units", "searches", "left", "error")}, "young": state["young"], "topics": topics,
            "own": channel_languages(root)}


def draft(root: Path, key: str, channel: str, more: bool = False, ask: Ask | None = None) -> dict[str, Any]:
    """«Hacerlo»: a draft of an own video on the topic, for one of the own channels, in its language."""

    from . import radar_formatos as rf

    topic = load(root)["topics"].get(key)
    if topic is None:
        raise ValueError("Ese tema ya no está en el radar")
    lines = [f"TEMA: {topic['name']}. {topic['about']}", "VÍDEOS QUE HAN EXPLOTADO:"]
    lines += [f"- {s['title']} ({idiomas.NAMES.get(s['lang'], s['lang'])}, {s['views']} visitas)" for s in topic["sources"][:12]]
    lang = channel_languages(root).get(channel)
    there = topic["langs"].get(lang or "") or {}
    if (there.get("best") or {}).get("title"):
        lines += [f"EL MÁS VISTO YA EN EL IDIOMA DEL CANAL (haz otra cosa): {there['best']['title']}"]
    return rf.make_draft(root, key, channel, more, ask, system=DRAFT_SYSTEM, name=topic["name"], lines=lines,
                         origin={"key": key, "name": topic["name"], "topic": topic["about"], "pattern": "", "channels": [],
                                 "median": None, "kind": "tema viajero"})


# --- when ----------------------------------------------------------------------------------------------------------------

def is_due(root: Path, config: dict[str, Any], now: datetime | None = None) -> bool:
    from .radar import _local_now

    cfg = config.get("radar") or {}
    if not cfg.get("diario", False) or (now or _local_now(config)).hour < int(cfg.get("diario_hora", 10)):
        return False
    state = _read(root / STATE) or {}
    if state.get("day") == datetime.now(timezone.utc).date().isoformat() and state.get("done"):
        return False
    marker = root / TRY
    return not (marker.is_file() and time.time() - marker.stat().st_mtime < 3 * 3600)


def run_if_due(root: Path) -> None:
    try:
        if not is_due(root, RunContext.create("_radar", root=root).config):
            return
    except Exception:                                    # no config.yaml (tests) or a broken one: the videos go on
        return
    (root / TRY).parent.mkdir(parents=True, exist_ok=True)
    (root / TRY).write_text(datetime.now().isoformat())
    try:
        run(root)
    except BaseException as error:                       # SystemExit (no keys) included: the videos go on
        if isinstance(error, KeyboardInterrupt):
            raise
        print(f"Radar diario: {str(error)[:200]}")
