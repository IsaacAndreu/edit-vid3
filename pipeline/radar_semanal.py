"""Weekly radar, step 1: what is going viral, from WATCHED channels, grouped into niche-formulas.

(prompts: «radar semanal de nichos virales en inglés y huecos por idioma».)

Which ones to copy: with `radar.semanal_huecos: N`, the N best niches of the week are also measured in Spanish
(pipeline/huecos.py: demand, videos of the last month, small channels winning; ~400 units each) and get an OPPORTUNITY of
0-10: what works in English and is still open in Spanish goes first. The other languages are still to come.

In which languages: `radar.semanal_origen` (English alone without it). A format has one language (`lang`), and its deep
searches and its saturation are asked in it. What moves every day is radar_diario.py's.

Not by searches (100 units each) but by a watch list of small or new channels: every week their latest
uploads (playlistItems, 1 unit) and their figures (videos, 1 unit per 50). 500 channels ≈ 1 000 units a week.

The list grows from:
- a few seeded searches a week (`radar.semanal_semillas`, `semanal_busquedas` of them, rotating; by views, last 90 days);
- the «most popular» chart of each country in `radar.semanal_paises` (1 unit each);
- the daily radar's outliers and rising channels (their channel ids, already paid for);
- the DEEP search (`--a-fondo`, «Buscar a fondo» in the studio, or `radar.semanal_a_fondo: true` every week): each
  niche-formula already found is searched again by its title pattern and by what a viewer would type, to
  find the other channels making the same thing, plus the seeds that were not this week's turn (~100 units a search);
- the channels you paste or import (a CSV of any niche tool: every channel link, @handle or UC… id found in it).

A channel COUNTS when it is new (created, or its first video, within `semanal_meses`, 18), has at least
`semanal_min_largos` (5) long videos (≥ `semanal_min_minutos`, 7), their MEDIAN views reach `semanal_min_mediana`
(50 000) and it has under `semanal_max_subs` (300 000) subscribers. One video that exploded is kept to watch, not as a
niche. Channels in none of the source languages are kept apart, and looked at again when one is added.

The model groups the counting channels' titles into niche-formulas (topic + title pattern) and names them; every
figure comes from the API. A niche-formula is STRONG with 3+ new channels, or one with 8+ long videos and a median of
twice the minimum. What matters is what RISES against the previous week (channels entering, median growing).

Quota: everything goes through ytapi's ledger, never below `radar.keep_for_queue`, and at most `radar.semanal_units` a
week. What does not fit tonight goes on tomorrow from where it stopped; a week that does not finish is carried on.

    python main.py --radar-semanal                 a pass now (the rest of the week's work that fits)
    python main.py --radar-semanal --a-fondo       the same, searching deeper (also when the week is finished)
    python main.py --importar-canales FILE.csv     channels into the watch list
Result: out/_radar/semanal/<año>-W<semana>.json; the list: out/_radar/vigilados.json; studio → Radar semanal.
`radar.semanal: true` runs it from the watcher on `semanal_dia` (0 = Monday) after `semanal_hora`. Off by default.
"""

from __future__ import annotations

import json
import math
import re
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .context import RunContext

FOLDER = Path("out") / "_radar" / "semanal"
WATCH = Path("out") / "_radar" / "vigilados.json"
STAGE = "radar"

SEEDS = ["what would happen if", "why you'd never want to", "how long would you survive", "what did ancient people",
         "the untold story of", "the rise and fall of", "deep sea creatures", "prehistoric animals",
         "bodycam police", "abandoned", "how it was built", "the most dangerous", "history explained",
         "engineering disaster", "how it actually works 3d animation", "is not what you think river",
         "what if all", "why did the plane have", "explained with maps", "remote tribe", "true crime documentary", "what happened to", "inside the"]

# the same kind of searches, as a viewer of each language writes them (radar.semanal_origen)
SEEDS_BY = {
    "es": ["qué pasaría si", "por qué nadie puede", "la historia de", "cómo sobrevivir a", "auge y caída de", "criaturas del fondo del mar",
           "animales prehistóricos", "así se construyó", "el lugar más peligroso del mundo", "el error que destruyó",
           "explicado con mapas", "qué fue de", "documental completo", "lo que no te cuentan de"],
    "pt": ["o que aconteceria se", "por que ninguém consegue", "a história de", "como sobreviver a", "ascensão e queda de",
           "criaturas do fundo do mar", "animais pré-históricos", "como foi construído", "o lugar mais perigoso do mundo",
           "o erro que destruiu", "explicado com mapas", "o que aconteceu com", "documentário completo", "o que ninguém te conta sobre"],
    "ru": ["что будет если", "почему никто не может", "история", "как выжить", "взлёт и падение", "существа глубин океана",
           "доисторические животные", "как это построили", "самое опасное место в мире", "ошибка которая уничтожила",
           "на карте", "что случилось с", "документальный фильм", "о чём молчат"],
    "de": ["was wäre wenn", "warum niemand", "die geschichte von", "wie überlebt man", "aufstieg und fall", "kreaturen der tiefsee",
           "prähistorische tiere", "wie wurde gebaut", "der gefährlichste ort der welt", "der fehler der", "mit karten erklärt",
           "was wurde aus", "doku deutsch"],
    "fr": ["que se passerait-il si", "pourquoi personne ne peut", "l'histoire de", "comment survivre à", "ascension et chute de",
           "créatures des abysses", "animaux préhistoriques", "comment a été construit", "l'endroit le plus dangereux du monde",
           "l'erreur qui a détruit", "expliqué avec des cartes", "qu'est devenu", "documentaire complet"],
    "it": ["cosa succederebbe se", "perché nessuno può", "la storia di", "come sopravvivere a", "ascesa e caduta di",
           "creature degli abissi", "animali preistorici", "come è stato costruito", "il posto più pericoloso del mondo",
           "l'errore che ha distrutto", "spiegato con le mappe", "che fine ha fatto", "documentario completo"],
}
COUNTRIES = {"en": ["US", "GB"], "es": ["ES", "MX"], "pt": ["BR"], "ru": ["RU"], "de": ["DE"], "fr": ["FR"], "it": ["IT"]}


def sources(cfg: dict[str, Any]) -> list[str]:
    """The languages whose channels count (`semanal_origen`): English alone unless the config says more."""

    from .idiomas import NAMES

    wanted = cfg.get("semanal_origen") or ["en"]
    wanted = [wanted] if isinstance(wanted, str) else wanted
    return [l for l in dict.fromkeys(str(w).lower()[:2] for w in wanted) if l in NAMES] or ["en"]


def seeds_of(cfg: dict[str, Any], lang: str) -> list[str]:
    return [str(s) for s in (cfg.get("semanal_semillas") or SEEDS)] if lang == "en" else SEEDS_BY.get(lang, [])

GROUP_SYSTEM = """
Eres analista de nichos de YouTube. Te paso canales NUEVOS que funcionan (mediana alta de visitas en vídeos
largos), cada uno con su idioma y sus títulos más vistos. Agrúpalos en NICHOS-FÓRMULA: un mismo tema contado con una misma fórmula
(el patrón de título, el tipo de pregunta o promesa). Dos canales del mismo tema con fórmulas distintas van en grupos
distintos, y dos idiomas distintos también; un canal que no se parece a ninguno va solo. Usa SOLO los ids que te paso, cada uno en un único grupo.
Devuelve SOLO JSON: {"niches": [{"name": "nombre corto en español", "topic": "el tema, en español",
  "pattern": "el patrón de título, en el idioma de los canales, con X donde cambia (p. ej. «Why You'd Never Want To Meet a X»)",
  "faceless": "sí | no | no se sabe (por los títulos: si parece hecho sin cara, con voz en off y archivo)",
  "why": "por qué funciona la fórmula, una frase en español, solo con lo que se ve en los títulos",
  "queries": ["2 búsquedas, en el idioma de los canales, que escribiría un espectador para encontrar OTROS canales que hacen lo mismo"],
  "titles_es": ["3 títulos en español con la misma fórmula y otros temas"],
  "interest": "alto | medio | bajo: cuánto encaja con lo que LE INTERESA y NO LE INTERESA al dueño; sin esas listas, medio",
  "closest": "el nombre exacto de SUS CANALES donde mejor encajaría, o vacío si en ninguno",
  "channels": ["UC…"]}]}
""".strip()


# --- small helpers -------------------------------------------------------------------------------------------------

def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(path)


def week_of(now: datetime) -> str:
    year, week, _ = now.isocalendar()
    return f"{year}-W{week:02d}"


def _date(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def _months_ago(text: str, now: datetime) -> float | None:
    when = _date(text)
    return (now - when).days / 30.44 if when else None


CHANNEL_ID = re.compile(r"\b(UC[A-Za-z0-9_-]{22})\b")
HANDLE = re.compile(r"(?:youtube\.com/)?(@[A-Za-z0-9._-]{3,30})")


def parse_channels(text: str) -> list[str]:
    """Every channel id (UC…) or @handle in any text — a pasted list, a CSV exported from a niche tool."""

    found = CHANNEL_ID.findall(text) + [h for h in HANDLE.findall(text) if not h.endswith((".com", ".csv"))]
    return list(dict.fromkeys(found))


# --- the watch list ------------------------------------------------------------------------------------------------

def load_watch(root: Path) -> dict[str, Any]:
    data = _read(root / WATCH) or {}
    data.setdefault("channels", {})
    data.setdefault("pending", [])          # @handles still to resolve into ids (1 unit each)
    return data


def add(watch: dict[str, Any], ids: list[str], source: str, now: datetime) -> int:
    """New channels into the watch list (ids) or its pending handles. How many were new."""

    added = 0
    for item in ids:
        if item.startswith("@"):
            if item not in watch["pending"] and not any(c.get("handle", "").lower() == item.lower()
                                                        for c in watch["channels"].values()):
                watch["pending"].append(item)
                added += 1
        elif item not in watch["channels"]:
            watch["channels"][item] = {"id": item, "source": source, "added": now.date().isoformat(), "status": "nuevo"}
            added += 1
    return added


def import_text(root: Path, text: str, source: str = "importado", now: datetime | None = None) -> dict[str, Any]:
    """«Importar una lista»: the channels in a pasted text or a CSV, into the watch list (measured on the next pass)."""

    now = now or datetime.now(timezone.utc)
    watch = load_watch(root)
    found = parse_channels(text)
    added = add(watch, found, source, now)
    _write(root / WATCH, watch)
    return {"found": len(found), "added": added, "watched": len(watch["channels"]) + len(watch["pending"])}


# --- one channel ---------------------------------------------------------------------------------------------------

def spoken(videos: list[dict[str, Any]], languages: list[str]) -> str | None:
    """Which of `languages` the channel is in: most of its videos that say anything (audio language, language, title
    words). "" when it is in none of them, None when nothing says."""

    from .idiomas import in_language

    anything = False
    for lang in languages:
        said = [s for s in (in_language(v, lang) for v in videos) if s is not None]
        anything = anything or bool(said)
        if said and sum(said) >= 0.6 * len(said):
            return lang
    return "" if anything else None


def evaluate(channel: dict[str, Any], videos: list[dict[str, Any]], cfg: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The channel's figures from its latest uploads, and whether it counts."""

    min_seconds = 60 * float(cfg.get("semanal_min_minutos", 7))
    long = [v for v in videos if v.get("duration", 0) >= min_seconds and v.get("live", "none") == "none"]
    views = sorted(v["views"] for v in long)
    median = int(statistics.median(views)) if views else 0
    seen_all = channel.get("videoCount") is not None and len(videos) >= int(channel.get("videoCount") or 0)
    first = min((v["published"] for v in videos), default="") if seen_all and videos else ""
    dates = sorted(d for d in (_date(v["published"]) for v in long) if d)
    weeks = max(1.0, (dates[-1] - dates[0]).days / 7) if len(dates) > 1 else 1.0
    created = _months_ago(channel.get("created", ""), now)
    started = _months_ago(first, now) if first else None
    months = float(cfg.get("semanal_meses", 18))
    new = (created is not None and created <= months) or (started is not None and started <= months)
    subs = channel.get("subscribers")
    lang = spoken(videos, sources(cfg))
    figures = {
        "title": channel.get("title", ""), "handle": channel.get("handle", ""),
        "avatar": channel.get("thumbnail", ""), "created": channel.get("created", ""),
        "firstVideo": first or None, "subscribers": subs, "videoCount": channel.get("videoCount"),
        "uploads": channel.get("uploads", ""), "long": len(long), "median": median, "max": views[-1] if views else 0,
        "perWeek": round(len(long) / weeks, 1) if len(dates) > 1 else None,
        "minutes": round(statistics.median(v["duration"] for v in long) / 60, 1) if long else None,
        "lastUpload": max((v["published"] for v in videos), default="") or None, "new": new, "language": lang, "asked": sources(cfg),
        "top": [{"id": v["id"], "title": v["title"], "views": v["views"], "minutes": round(v["duration"] / 60, 1),
                 "published": v["published"][:10]} for v in sorted(long, key=lambda v: -v["views"])[:8]],
    }
    floor = int(cfg.get("semanal_min_mediana", 50_000))
    if lang == "":
        status = "otro_idioma"
    elif subs is not None and subs >= int(cfg.get("semanal_max_subs", 300_000)):
        status = "grande"
    elif not new:
        status = "viejo"
    elif len(long) >= int(cfg.get("semanal_min_largos", 5)) and median >= floor:
        status = "cuenta"
    elif figures["max"] >= floor:
        status = "exito_suelto"         # one video exploded: watched, not a niche
    else:
        status = "pequeño"
    return {**figures, "status": status}


def due(entry: dict[str, Any], week: str, now: datetime, languages: list[str] | None = None) -> bool:
    """Checked this week already? Old, big or other-language channels only every 4 weeks (they rarely change), but one
    left out for its language is looked at again as soon as `languages` has one it was not asked about."""

    if entry.get("week") == week:
        return False
    if entry.get("status") == "otro_idioma" and set(languages or []) - set(entry.get("asked") or ["en"]):
        return True
    if entry.get("status") in ("viejo", "grande", "otro_idioma") and entry.get("checked"):
        when = _date(entry["checked"])
        return when is None or (now - when).days >= 28
    return True


# --- the quota of the week -----------------------------------------------------------------------------------------

class Purse:
    """What this pass may still spend: the week's `semanal_units` minus what it spent, and never below
    `keep_for_queue` of the day's quota (measured on ytapi's own ledger)."""

    def __init__(self, api: Any, state: dict[str, Any], cfg: dict[str, Any]) -> None:
        self.api, self.state = api, state
        self.week = int(cfg.get("semanal_units", 20_000))
        self.keep = int(cfg.get("keep_for_queue", 3000))
        self.start = self._used()

    def _used(self) -> int:
        try:
            return int(self.api.quota().get("used", 0))
        except Exception:
            return 0

    def spent_now(self) -> int:
        return max(0, self._used() - self.start)

    def can(self, units: int) -> bool:
        try:
            left = int(self.api.quota().get("left", 0))
        except Exception:
            left = 0
        return (int(self.state.get("units", 0)) + self.spent_now() + units <= self.week
                and left - units >= self.keep)

    def close(self) -> None:
        self.state["units"] = int(self.state.get("units", 0)) + self.spent_now()
        self.start = self._used()


# --- growing the list ----------------------------------------------------------------------------------------------

def grow(root: Path, api: Any, cfg: dict[str, Any], watch: dict[str, Any], purse: Purse, now: datetime) -> dict[str, int]:
    """Seeded searches, the countries' «most popular» and the daily radar's channels into the watch list."""

    from .ytapi import NoKeysLeft

    floor = int(cfg.get("semanal_min_mediana", 50_000))
    min_seconds = 60 * float(cfg.get("semanal_min_minutos", 7))
    got = {"busquedas": 0, "populares": 0, "radar": 0}
    asked: list[tuple[str, str]] = []
    for lang in sources(cfg):
        seeds = seeds_of(cfg, lang)
        per_week = int(cfg.get("semanal_busquedas", 6)) if lang == "en" else int(cfg.get("semanal_busquedas_idioma", 3))
        start = (now.isocalendar()[1] * per_week) % max(1, len(seeds))
        asked += [(seeds[(start + i) % len(seeds)], lang) for i in range(min(per_week, len(seeds)))]
    for query, lang in asked:
        if not purse.can(101):
            break
        try:
            ids = api.search(query, days=90, order="viewCount", language=lang)
            found = [v for v in api.videos(ids) if v["views"] >= floor and v["duration"] >= min_seconds]
        except NoKeysLeft:
            break
        got["busquedas"] += add(watch, [v["channelId"] for v in found if v.get("channelId")], f"búsqueda «{query}»", now)
    for region in [str(r) for r in (cfg.get("semanal_paises") or [c for l in sources(cfg) for c in COUNTRIES.get(l, [])])]:
        if not purse.can(1):
            break
        try:
            found = [v for v in api.popular(region) if v["duration"] >= min_seconds]
        except NoKeysLeft:
            break
        except RuntimeError as error:                      # a country with no chart: the others go on
            print(f"   Radar semanal: sin lista de populares de {region} ({str(error)[:80]})")
            continue
        got["populares"] += add(watch, [v["channelId"] for v in found if v.get("channelId")], f"populares {region}", now)
    for report in sorted((root / "out" / "_radar").glob("2*.json"))[-7:]:      # the daily radar's last week
        data = _read(report) or {}
        ids = [str(v.get("channelId")) for v in (data.get("rising") or []) if v.get("channelId")]
        for info in (data.get("channels") or {}).values():
            ids += [str(v.get("channelId")) for v in (info.get("top") or []) if v.get("channelId")]
        got["radar"] += add(watch, ids, "radar diario", now)
    return got


def pattern_query(pattern: str) -> str:
    """«Why You'd Never Want To Meet a X» → «Why You'd Never Want To Meet a»: the fixed words of a title pattern, or
    '' when they are too few to find anything."""

    words = [w for w in re.sub(r"[«»\"()\[\]…|]", " ", pattern or "").split() if not re.fullmatch(r"[XYZN#]['’]?s?[?!.,:]*", w)]
    return " ".join(words)[:90] if len(words) >= 3 else ""


def deep_queries(niches: list[dict[str, Any]], cfg: dict[str, Any], week: int) -> list[str]:
    """What the deep search asks: up to two searches per niche-formula (`semanal_fondo_nichos`, 12), its title pattern
    and a viewer's words; then the seeds that are not this week's turn. `semanal_fondo_busquedas` (40) at most."""

    asked: list[str] = []
    for niche in [n for n in niches if not n.get("ungrouped")][:int(cfg.get("semanal_fondo_nichos", 12))]:
        own = [pattern_query(str(niche.get("pattern") or "")), *[str(q).strip()[:90] for q in niche.get("queries") or []]]
        asked += [q for q in own if q][:2]
    seeds = [str(s) for s in (cfg.get("semanal_semillas") or SEEDS)]
    per_week = min(int(cfg.get("semanal_busquedas", 6)), len(seeds))
    start = (week * per_week) % max(1, len(seeds))
    asked += (seeds[start:] + seeds[:start])[per_week:]
    unique = list({q.casefold(): q for q in asked}.values())
    return unique[:int(cfg.get("semanal_fondo_busquedas", 40))]


def language_of(query: str, niches: list[dict[str, Any]]) -> str:
    """The language a deep query is searched in: that of the format it comes from (the seeds are in English)."""

    for niche in niches:
        own = [pattern_query(str(niche.get("pattern") or "")), *[str(q).strip()[:90] for q in niche.get("queries") or []]]
        if query.casefold() in [q.casefold() for q in own]:
            return str(niche.get("lang") or "en")
    return "en"


def deepen(api: Any, cfg: dict[str, Any], watch: dict[str, Any], purse: Purse, niches: list[dict[str, Any]],
           now: datetime) -> dict[str, Any]:
    """The channels that make the same as the ones already found, into the watch list."""

    from .ytapi import NoKeysLeft

    floor = int(cfg.get("semanal_min_mediana", 50_000))
    min_seconds = 60 * float(cfg.get("semanal_min_minutos", 7))
    queries = deep_queries(niches, cfg, now.isocalendar()[1])
    done = new = 0
    for query in queries:
        if not purse.can(101):
            break
        try:
            found = api.videos(api.search(query, days=180, order="viewCount", language=language_of(query, niches)))
        except NoKeysLeft:
            break
        done += 1
        new += add(watch, [v["channelId"] for v in found if v.get("channelId") and v["views"] >= floor
                           and v["duration"] >= min_seconds], f"a fondo «{query}»", now)
    return {"searches": done, "planned": len(queries), "channels": new, "at": now.isoformat(timespec="seconds")}


def resolve_pending(api: Any, watch: dict[str, Any], purse: Purse, now: datetime) -> None:
    """The pasted @handles into channel ids (1 unit each)."""

    for handle in list(watch["pending"]):
        if not purse.can(1):
            return
        try:
            channel = api.channel(handle)
        except Exception as error:
            if "Cuota" in str(error) or type(error).__name__ == "NoKeysLeft":
                return
            channel = None
        watch["pending"].remove(handle)
        if channel:
            add(watch, [channel["id"]], "pegado", now)


def refresh(api: Any, cfg: dict[str, Any], watch: dict[str, Any], week: str, purse: Purse, now: datetime) -> int:
    """This week's figures of every channel due, as far as the purse goes. How many are still due."""

    from .ytapi import NoKeysLeft

    most = int(cfg.get("semanal_max_vigilados", 1500))
    due_ids = [cid for cid, e in watch["channels"].items() if due(e, week, now, sources(cfg))][:most]
    for start in range(0, len(due_ids), 50):
        batch = due_ids[start:start + 50]
        if not purse.can(1 + 2 * len(batch)):
            break
        try:
            infos = {c["id"]: c for c in api.channels(batch)}
        except NoKeysLeft:
            break
        for cid in batch:
            entry = watch["channels"][cid]
            info = infos.get(cid)
            if not info:
                entry.update(status="desaparecido", week=week, checked=now.isoformat(timespec="seconds"))
                continue
            subs = info.get("subscribers")
            created = _months_ago(info.get("created", ""), now)
            # plainly big, or old with too many videos to see the first one: not worth 2 units every week
            if (subs is not None and subs >= int(cfg.get("semanal_max_subs", 300_000))) or \
                    (created is not None and created > float(cfg.get("semanal_meses", 18)) and info.get("videoCount", 0) > 50):
                entry.update(title=info.get("title", ""), handle=info.get("handle", ""), subscribers=subs,
                             created=info.get("created", ""), status="grande" if subs and subs >= int(cfg.get("semanal_max_subs", 300_000)) else "viejo",
                             week=week, checked=now.isoformat(timespec="seconds"))
                continue
            if not purse.can(2):
                return len([c for c in due_ids if due(watch["channels"][c], week, now, sources(cfg))])
            try:
                videos = api.uploads(info["uploads"], 50) if info.get("uploads") else []
            except NoKeysLeft:
                return len([c for c in due_ids if due(watch["channels"][c], week, now, sources(cfg))])
            figures = evaluate(info, videos, cfg, now)
            history = dict(entry.get("history") or {})
            history[week] = {"median": figures["median"], "long": figures["long"], "subscribers": figures["subscribers"]}
            entry.update(figures, history=dict(sorted(history.items())[-12:]), week=week,
                         checked=now.isoformat(timespec="seconds"))
    return len([c for c in due_ids if due(watch["channels"][c], week, now, sources(cfg))])


# --- niche-formulas ------------------------------------------------------------------------------------------------

def group(ctx: Any, counting: list[dict[str, Any]], ask: Callable[..., dict[str, Any]] | None = None,
          taste: str = "") -> list[dict[str, Any]]:
    """The model's grouping of the counting channels (names, topic, pattern): words only, never figures."""

    if not counting:
        return []
    from .idiomas import NAMES

    listing = "\n\n".join(f"{c['id']} · {c.get('title', '')} · {NAMES.get(c.get('language') or 'en', '')} · {c.get('long')} vídeos largos, mediana {c.get('median')}\n"
                          + "\n".join(f"  - {t['title']}" for t in (c.get("top") or [])[:8]) for c in counting)
    if ask is None:
        from .llm import complete_json

        def ask(**kw: Any) -> dict[str, Any]:
            return complete_json(ctx, stage=STAGE, section="planner", max_tokens=12000, use_cache=False, **kw)
    try:
        answer = ask(system=GROUP_SYSTEM, user=(taste + "\n\n" if taste else "") + "CANALES:\n\n" + listing)
    except Exception as error:
        print(f"   Radar semanal: el modelo no agrupó ({str(error)[:120]}): un nicho por canal")
        answer = {}
    known = {c["id"] for c in counting}
    taken: set[str] = set()
    groups = []
    for raw in (answer.get("niches") or []) if isinstance(answer, dict) else []:
        ids = [str(i) for i in raw.get("channels") or [] if str(i) in known and str(i) not in taken]
        if ids:
            taken.update(ids)
            groups.append({"name": str(raw.get("name") or "")[:80], "topic": str(raw.get("topic") or "")[:200],
                           "pattern": str(raw.get("pattern") or "")[:160], "faceless": str(raw.get("faceless") or "")[:20],
                           "why": str(raw.get("why") or "")[:300],
                           "queries": [str(q)[:90] for q in raw.get("queries") or [] if q][:2] if isinstance(raw.get("queries"), list) else [],
                           "titles_es": [str(t)[:120] for t in raw.get("titles_es") or [] if t][:3] if isinstance(raw.get("titles_es"), list) else [],
                           "interest": raw.get("interest") if raw.get("interest") in ("alto", "medio", "bajo") else "",
                           "closest": str(raw.get("closest") or "")[:80], "channels": ids})
    for c in counting:                        # anything the model left out: a niche of its own, named by its channel
        if c["id"] not in taken:
            groups.append({"name": c.get("title", c["id"]), "topic": "", "pattern": "", "faceless": "", "channels": [c["id"]],
                           "ungrouped": True})
    return groups


def figures(niche: dict[str, Any], channels: dict[str, dict[str, Any]], cfg: dict[str, Any]) -> dict[str, Any]:
    """The niche's numbers, all from the API: channels, videos, median of medians, duration, rhythm, strength."""

    members = [channels[c] for c in niche["channels"] if c in channels]
    medians = sorted(m.get("median", 0) for m in members)
    floor = int(cfg.get("semanal_min_mediana", 50_000))
    out = {
        "channelCount": len(members), "videos": sum(int(m.get("long") or 0) for m in members),
        "median": int(statistics.median(medians)) if medians else 0, "best": max(medians, default=0),
        "minutes": round(statistics.median([m["minutes"] for m in members if m.get("minutes")]), 1)
        if any(m.get("minutes") for m in members) else None,
        "perWeek": round(statistics.median([m["perWeek"] for m in members if m.get("perWeek")]), 1)
        if any(m.get("perWeek") for m in members) else None,
        "newest": max((m.get("created") or "" for m in members), default="")[:10] or None,
    }
    out["strong"] = len(members) >= 3 or any(int(m.get("long") or 0) >= 8 and int(m.get("median") or 0) >= 2 * floor
                                             for m in members)
    return out


def _match(niche: dict[str, Any], before: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The same niche last week: most channels in common (half or more of the smaller one), else the same name."""

    mine = set(niche["channels"])
    best, overlap = None, 0.0
    for old in before:
        theirs = set(old.get("channels") or [])
        share = len(mine & theirs) / max(1, min(len(mine), len(theirs)))
        if share > overlap:
            best, overlap = old, share
    if best is not None and overlap >= 0.5:
        return best
    return next((o for o in before if o.get("name", "").casefold() == niche.get("name", "").casefold()), None)


def trend(niche: dict[str, Any], before: list[dict[str, Any]]) -> dict[str, Any]:
    old = _match(niche, before)
    if old is None:
        return {"label": "nuevo", "newChannels": len(niche["channels"]), "medianChange": None}
    entered = [c for c in niche["channels"] if c not in set(old.get("channels") or [])]
    was = int((old.get("figures") or {}).get("median") or 0)
    now = int(niche["figures"]["median"])
    change = round((now - was) / was, 2) if was else None
    rising = bool(entered) or (change is not None and change >= 0.15)
    falling = change is not None and change <= -0.15 and not entered
    return {"label": "sube" if rising else "baja" if falling else "estable", "newChannels": len(entered),
            "entered": entered, "medianChange": change}


def rank(niches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strong first, then rising, then by the median of their channels' medians."""

    order = {"sube": 0, "nuevo": 1, "estable": 2, "baja": 3}
    return sorted(niches, key=lambda n: (not n["figures"]["strong"], order.get(n["trend"]["label"], 2),
                                         -n["figures"]["median"]))


GAP_UNITS = 420                  # one topic measured by huecos.py: 4 searches and the lookups
GAP_KEYS = ("name", "query_es", "score", "verdict", "demand", "recent", "bigShare", "smallWins", "englishGap", "fit", "ideas",
            "date")


def opportunity(niche: dict[str, Any]) -> float:
    """0-10: 60 % how open the topic is in Spanish (huecos.score), 40 % how proven the formula is in English (its
    median, its number of new channels, its trend). «saturado» or «sin demanda» never passes 4."""

    f, gap = niche["figures"], niche["gap"]
    proof = min(6.0, max(0.0, (math.log10(max(1, f["median"])) - 4.5) * 4)) + min(3.0, float(f["channelCount"]))
    proof += {"sube": 1.0, "baja": -2.0}.get(niche["trend"]["label"], 0.0)
    value = 0.6 * float(gap["score"]) + 0.4 * max(0.0, min(10.0, proof))
    return round(min(value, 4.0) if gap.get("verdict") in ("saturado", "sin demanda") else value, 1)


def gaps(root: Path, api: Any, state: dict[str, Any], cfg: dict[str, Any], purse: "Purse", kept: list[dict[str, Any]],
         measure: Callable[..., dict[str, Any]] | None = None) -> int:
    """Spanish gap of the week's best niches. `kept`: those of an earlier pass of the same week (not paid twice).
    Returns how many are still to measure (no quota today)."""

    wanted = int(cfg.get("semanal_huecos", 0) or 0)
    if wanted <= 0:
        return 0
    if measure is None:
        from .huecos import evaluate as measure
    waiting = 0
    from .radar_formatos import preferred

    for niche in [n for n in preferred(root, state["niches"]) if not n.get("ungrouped") and n.get("topic")][:wanted]:
        mine = set(niche["channels"])                   # the same topic, or (worded anew by the model) the same channels
        old = next((o for o in kept if o.get("gap") and (both := set(o["channels"]) & mine) and (
            o.get("topic") == niche["topic"] or len(both) > 0.5 * max(len(mine), len(o["channels"])))), None)
        if old:
            niche["gap"] = old["gap"]
        elif not purse.can(GAP_UNITS):
            waiting += 1
            continue
        else:
            try:
                found = measure(root, niche["topic"], api)
            except Exception as error:
                print(f"   Radar semanal: no se midió «{niche['name']}» en español ({str(error)[:120]})")
                continue
            niche["gap"] = {k: found.get(k) for k in GAP_KEYS}
        niche["opportunity"] = opportunity(niche)
    state["niches"].sort(key=lambda n: -n.get("opportunity", -1.0))        # stable: the unmeasured keep their order
    return waiting


def previous(root: Path, week: str) -> dict[str, Any] | None:
    for path in sorted((root / FOLDER).glob("*-W*.json"), reverse=True):
        if path.stem < week:
            data = _read(path)
            if data and data.get("done"):
                return data
    return None


def build(ctx: Any, root: Path, watch: dict[str, Any], week: str, cfg: dict[str, Any],
          ask: Callable[..., dict[str, Any]] | None = None, now: datetime | None = None) -> dict[str, Any]:
    from . import radar_formatos

    channels = watch["channels"]
    counting = [c for c in channels.values() if c.get("status") == "cuenta" and c.get("week") == week]
    niches = []
    for raw in group(ctx, counting, ask, radar_formatos.taste(root)):
        raw["figures"] = figures(raw, channels, cfg)
        raw["lang"] = statistics.mode(channels[c].get("language") or "en" for c in raw["channels"])
        niches.append(raw)
    before = (previous(root, week) or {}).get("niches") or []
    for niche in niches:
        niche["trend"] = trend(niche, before)
    singles = sorted((c for c in channels.values() if c.get("status") == "exito_suelto" and c.get("week") == week),
                     key=lambda c: -(c.get("max") or 0))
    summary: dict[str, int] = {}
    for c in channels.values():
        summary[c.get("status", "nuevo")] = summary.get(c.get("status", "nuevo"), 0) + 1
    return {"niches": rank(niches), "singles": [{k: c.get(k) for k in ("id", "title", "handle", "max", "long", "median",
                                                                        "subscribers", "created", "top", "language")} for c in singles[:40]],
            "channels": {c["id"]: {k: c.get(k) for k in ("id", "title", "handle", "created", "firstVideo", "subscribers",
                                                         "long", "median", "max", "perWeek", "minutes", "top", "source", "language")}
                         for c in counting},
            "exploded": radar_formatos.exploded(channels, week, cfg, now or datetime.now(timezone.utc)),
            "watch": summary}


# --- the pass ------------------------------------------------------------------------------------------------------

def run(root: Path, *, api: Any = None, ask: Callable[..., dict[str, Any]] | None = None,
        now: datetime | None = None, measure: Callable[..., dict[str, Any]] | None = None, deep: bool = False,
        extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """This week's pass, as far as the quota goes: grow the list once, measure what is due, and when nothing is due
    any more, group and rank. The week's file says where it stands (done or not, units spent).
    `deep`: search first for more channels like those already found, also in a finished week."""

    from . import radar_formatos
    from .ytapi import YouTubeAPI

    ctx = RunContext.create("_radar", root=root)
    cfg = ctx.section("radar")
    now = now or datetime.now(timezone.utc)
    week = week_of(now)
    path = root / FOLDER / f"{week}.json"
    state = _read(path) or {"week": week, "started": now.isoformat(timespec="seconds"), "units": 0, "done": False}
    if state.get("done") and not deep:
        return state
    api = api or YouTubeAPI(ctx)
    if not getattr(api, "keys", True):
        raise SystemExit("El radar semanal necesita YOUTUBE_API_KEY en .env")
    watch = load_watch(root)
    purse = Purse(api, state, cfg)
    if not state.get("grown"):
        state["grown"] = grow(root, api, cfg, watch, purse, now)
        print(f"   Radar semanal: lista de vigilancia +{sum(state['grown'].values())} canales "
              f"({', '.join(f'{k} {v}' for k, v in state['grown'].items())})")
    # favourites first, without the discarded ones
    found = radar_formatos.preferred(root, state.get("niches") or (previous(root, week) or {}).get("niches") or [])
    if deep or not state.get("young"):
        state["young"] = radar_formatos.newborn(api, cfg, watch, purse, deep_queries(found, cfg, now.isocalendar()[1]), now, found)
    if deep or (cfg.get("semanal_a_fondo", False) and not state.get("deep")):
        state["deep"] = deepen(api, cfg, watch, purse, found, now)
        print(f"   Radar semanal, a fondo: {state['deep']['searches']} de {state['deep']['planned']} búsquedas · "
              f"+{state['deep']['channels']} canales nuevos en la lista")
    resolve_pending(api, watch, purse, now)
    left = refresh(api, cfg, watch, week, purse, now)
    _write(root / WATCH, watch)
    state.update(left=left, watched=len(watch["channels"]), updated=now.isoformat(timespec="seconds"))
    # grouped with what is measured so far, every pass: a week the quota never finishes still shows its list
    kept = state.get("niches") or []
    state.update(build(ctx, root, watch, week, cfg, ask, now), done=not left)
    if not left:                             # the gaps only once every channel is measured: the order is final
        state["gapsLeft"] = gaps(root, api, state, cfg, purse, kept, measure)
        state["done"] = not state["gapsLeft"]
        if state["done"]:
            radar_formatos.extras(ctx, root, api, state, cfg, purse, kept, now, **(extra or {}))
    else:                                    # what an earlier pass measured is not lost
        state["gapsLeft"] = 0
    purse.close()
    if state["gapsLeft"]:
        print(f"   Radar semanal: quedan {state['gapsLeft']} nichos por medir en español (sigue en la próxima pasada)")
    if left:
        print(f"   Radar semanal: quedan {left} canales por medir esta semana (sigue en la próxima pasada) · "
              f"{state['units']} unidades gastadas")
    elif state["done"]:
        state["finished"] = now.isoformat(timespec="seconds")
    _write(path, state)
    strong = [n for n in state["niches"] if n["figures"]["strong"]]
    print(f"   Radar semanal {week}{'' if state['done'] else ' (a medias)'}: {len(state['niches'])} nichos-fórmula ({len(strong)} fuertes) de "
          f"{len(state['channels'])} canales que cuentan · {state['units']} unidades")
    return state


def latest(root: Path) -> dict[str, Any] | None:
    weeks = sorted((root / FOLDER).glob("*-W*.json"))
    return _read(weeks[-1]) if weeks else None


def report(root: Path) -> dict[str, Any]:
    """What the studio's page shows: the latest week (finished or not), the weeks kept, the watch list's size."""

    weeks = sorted(p.stem for p in (root / FOLDER).glob("*-W*.json"))
    current = latest(root) or {}
    done = current if current.get("niches") is not None else previous(root, "9999-W99")
    watch = load_watch(root)
    if done:                                 # what the watch list knows besides the week's file: how each channel moves
        known = watch["channels"]
        done = {**done, "channels": {cid: {**c, **{k: known.get(cid, {}).get(k) for k in ("avatar", "history", "lastUpload", "videoCount")}}
                                     for cid, c in (done.get("channels") or {}).items()}}
    from . import radar_formatos

    done = radar_formatos.dress(root, done)
    summary: dict[str, int] = {}
    for c in watch["channels"].values():
        summary[c.get("status", "nuevo")] = summary.get(c.get("status", "nuevo"), 0) + 1
    return {"current": {k: current.get(k) for k in ("week", "done", "left", "gapsLeft", "units", "watched", "updated", "grown", "deep")},
            "week": done, "weeks": weeks, **radar_formatos.page(root), "watch": summary, "pending": len(watch["pending"])}


# --- when ----------------------------------------------------------------------------------------------------------

DAYS = {"lunes": 0, "martes": 1, "miércoles": 2, "miercoles": 2, "jueves": 3, "viernes": 4, "sábado": 5, "sabado": 5,
        "domingo": 6}


def is_due(root: Path, config: dict[str, Any], now: datetime | None = None) -> bool:
    """On, and either this week's pass has not finished and it is past `semanal_dia`/`semanal_hora`, or a pass is
    half way (it goes on any night). Never twice in 3 hours."""

    from .radar import _local_now

    cfg = config.get("radar") or {}
    if not cfg.get("semanal", False):
        return False
    local = now or _local_now(config)
    state = _read(root / FOLDER / f"{week_of(local)}.json") or {}
    if state.get("done"):
        return False
    marker = root / FOLDER / ".intento"
    if marker.is_file() and time.time() - marker.stat().st_mtime < 3 * 3600:
        return False
    if state:                                            # started this week: carry on (the quota is new each day)
        return local.hour >= int(cfg.get("semanal_hora", 2))
    day = cfg.get("semanal_dia", 0)
    day = DAYS.get(str(day).lower(), day) if not isinstance(day, int) else day
    return local.weekday() > int(day) or (local.weekday() == int(day) and local.hour >= int(cfg.get("semanal_hora", 2)))


def run_if_due(root: Path) -> None:
    try:
        if not is_due(root, RunContext.create("_radar", root=root).config):
            return
    except Exception:                                  # no config.yaml (tests) or a broken one: the videos go on
        return
    marker = root / FOLDER / ".intento"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(datetime.now().isoformat())
    try:
        run(root)
    except BaseException as error:                     # SystemExit (no keys) included: the videos go on
        if isinstance(error, KeyboardInterrupt):
            raise
        print(f"Radar semanal: {str(error)[:200]}")
