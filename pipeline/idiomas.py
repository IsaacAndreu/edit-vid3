"""Gaps in any language (prompt «qué canales empezar, cuáles doblar», part 1).

`huecos.measure` compares Spanish with English, written by hand. This measures one topic in a list of languages
(`radar.idiomas`, es en pt de fr it by default): the search translated by the model, every result checked to really
be in that language (`relevanceLanguage` is a preference, not a filter: the uploader's default language and audio
language from `videos.list`, else the title's words), and per language the same numbers as Huecos — demand,
recent competition, weight of the big channels, small channels winning, autocomplete suggestions.

Two readings come out of the table:
- where there is an audience nobody serves (to START a channel in that language);
- which language has the biggest gap against the one where the topic already works (to DUB into it).

Quota rules: the origin language and Spanish first; the rest only for topics whose origin demand passes
`radar.idiomas_min_demand`; never more than `radar.gaps_units_per_day` for all of this, and always
`radar.keep_for_queue` units left for the videos in the queue. What does not fit waits for tomorrow and says so.
The autocomplete count and the views of recent videos are SIGNS of searches, not search volume (YouTube publishes
none): the page calls them that.
"""

from __future__ import annotations

import json
import re
import statistics
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any, Callable

LANGUAGES = ("es", "en", "pt", "de", "fr", "it", "cs", "id", "pl", "nl", "tr")
NAMES = {"es": "español", "en": "inglés", "pt": "portugués", "de": "alemán", "fr": "francés", "it": "italiano",
         "cs": "checo", "id": "indonesio", "pl": "polaco", "nl": "neerlandés", "tr": "turco"}
# without radar.idiomas, the six of before: the new ones spend quota only when the owner lists them
DEFAULT_LANGUAGES = ("es", "en", "pt", "de", "fr", "it")
MIN_RESULTS = 5            # results really in the language under this: the language is not ranked (too few to say)
BUDGET_FILE = "out/_radar/cuota_idiomas.json"
SEARCH_UNITS = 100
UNITS_PER_LANGUAGE = 2 * SEARCH_UNITS + 5           # top of the year + last 30 days, plus videos/channels lookups
UNITS_FIRST = UNITS_PER_LANGUAGE + SEARCH_UNITS     # the origin also reads the all-time top (is it stale?)

# frequent short words: a title with two of them and none of another language's is in that language
WORDS = {
    "es": set("el la los las de del que y en por para con una un es su sus como más pero lo qué por qué cómo".split()),
    "en": set("the of and to in is for on with how why what this that you your from are was".split()),
    "pt": set("o a os as do da dos das que e em por para com um uma é seu sua como mais não você".split()),
    "de": set("der die das und ist nicht ein eine zu mit von für auf wie warum was ich du den dem des".split()),
    "fr": set("le la les de des du et en un une est pour pas que qui sur dans avec comment pourquoi ce".split()),
    "it": set("il lo la gli le di del della e che un una è per non con come perché più questo sono".split()),
    "cs": set("je se na ve ze do to že jak proč co jsou byl bylo není pro od při který která jako ale nebo".split()),
    "id": set("yang dan di ke dari ini itu dengan untuk tidak ada adalah akan pada dalam bisa kenapa mengapa apa "
              "bagaimana kita kamu".split()),
    "pl": set("w z na nie się jest do że jak co dlaczego czy od po ale dla są był była który która przez".split()),
    "nl": set("het een en van is op te dat niet met voor zijn waarom hoe wat je er die dit aan bij ook".split()),
    "tr": set("ve bir bu ile için ne neden nasıl çok daha olan gibi mi mı ama kadar sonra var yok".split()),
}
# letters only one of our languages uses: one of them weighs more than a frequent word
LETTERS = {"es": "ñ¿¡", "pt": "ãõ", "de": "äß", "fr": "œèëîïùû", "it": "ìò", "cs": "ěřůťďňšč", "pl": "ąęłńśźżć",
           "tr": "ğış"}
# typical pieces of words (mostly trigrams): weak signs, each counted once, that break ties and read titles with no
# frequent word («Tiefsee Doku 2026»)
PIECES = {
    "en": ("the ", "ing ", " wh", "ght", "ould"),
    "es": ("ción", "ado ", "dad ", " los "),
    "pt": ("ção", "ões", "nh", "lh"),
    "de": ("sch", "ung", "ich", "eit", "cht", "ee", "doku"),
    "fr": ("eau", "oux", "qu'", "ais ", "ent "),
    "it": ("zione", "gli", "cch", "ett"),
    "cs": ("ost", "ní ", "př", "ch"),
    "pl": ("prz", "szcz", "cz", "sz", "rz", "ie "),
    "nl": ("ij", "aa", "oo", " het ", "oe"),
    "id": ("ng ", "nya", "kan ", " ber", " men", "ang"),
    "tr": ("lar", "ler", "ği", "ın "),
}

TRANSLATE_SYSTEM = """
Te paso una búsqueda de YouTube sobre un tema. Escríbela como la escribiría alguien que busca ese tema en cada idioma
(no una traducción palabra por palabra: los términos que de verdad se usan allí), 2-6 palabras. Di también en qué
idioma crees que el tema YA funciona mejor (donde más se hace y se ve). Devuelve SOLO JSON:
{"origin": "en", "queries": {"es": "...", "en": "...", "...": "una clave por cada código de IDIOMAS"}}
""".strip()


def configured(cfg: dict[str, Any]) -> list[str]:
    """`radar.idiomas` as codes. A code this module cannot read fails here, with the list of the ones it can: it used
    to be dropped without a word (cs, id, pl, nl, tr until 20-12-2026)."""

    wanted = [str(l).strip().lower() for l in (cfg.get("idiomas") or DEFAULT_LANGUAGES)]
    unknown = [l for l in wanted if l not in WORDS]
    if unknown:
        raise ValueError(f"radar.idiomas tiene idiomas que el programa no sabe leer: {', '.join(unknown)}. "
                         f"Los que sabe: {', '.join(LANGUAGES)}")
    return list(dict.fromkeys(wanted))


def _code(value: Any) -> str | None:
    value = str(value or "").strip().lower()
    return None if not value or value in ("zxx", "und") else value.split("-")[0].split("_")[0]


def title_language(text: str) -> str | None:
    """The language of a title: one of ours, «otro» (another script: Cyrillic, Arabic, Devanagari, Chinese…) or None
    when nothing says. Frequent words weigh 2, a letter only one language uses 3, a typical piece of word 1; the best
    needs 2 and must stand alone."""

    letters = [ch for ch in str(text or "") if ch.isalpha()]
    if not letters:
        return None
    latin = sum(unicodedata.name(ch, "").startswith("LATIN") for ch in letters)
    if latin < len(letters) / 2:
        return "otro"
    low = " " + " ".join(str(text).casefold().split()) + " "
    words = re.findall(r"[^\W\d_]+", low)
    score = {code: 2 * sum(w in vocab for w in words) for code, vocab in WORDS.items()}
    for code, chars in LETTERS.items():
        score[code] += 3 * len({ch for ch in low if ch in chars})
    for code, pieces in PIECES.items():
        score[code] += sum(piece in low for piece in pieces)
    best = max(score.values())
    winners = [code for code, n in score.items() if n == best]
    return winners[0] if best >= 2 and len(winners) == 1 else None


def signals(video: dict[str, Any]) -> dict[str, str | None]:
    """The three separate signs of a result's language (F4): what the uploader says the AUDIO is, the metadata's
    default language, and what the TITLE reads as. Kept apart: an English original with a German title (or YouTube's
    dubbed track) is audio en, title de."""

    return {"audio": _code(video.get("audioLanguage")), "meta": _code(video.get("language")),
            "title": title_language(str(video.get("title") or ""))}


def classify(video: dict[str, Any], lang: str) -> str:
    """«nativo» (in `lang`), «doblado» (another language's original with a title in `lang`: competition, but not a
    native channel), «otro» or «desconocido» (nothing says: never counted as another language)."""

    sign = signals(video)
    spoken = sign["audio"] or sign["meta"]
    if spoken:
        if spoken == lang:
            return "nativo"
        return "doblado" if sign["title"] == lang else "otro"
    if sign["title"] is None:
        return "desconocido"
    return "nativo" if sign["title"] == lang else "otro"


def in_language(video: dict[str, Any], lang: str) -> bool | None:
    """Is this result natively in `lang`? True, False (another language, or a dubbed original), None (nothing says:
    unknown stays unknown)."""

    kind = classify(video, lang)
    return True if kind == "nativo" else None if kind == "desconocido" else False


# --- the quota ---------------------------------------------------------------------------------------------------

class Budget:
    """`radar.gaps_units_per_day` for the gaps per language, counted apart in out/_radar/cuota_idiomas.json, and
    never below `radar.keep_for_queue` units of the day's API quota (the searches of the videos in the queue)."""

    def __init__(self, root: Path, api: Any, cfg: dict[str, Any], today: str | None = None) -> None:
        self.root, self.api = root, api
        self.cap = int(cfg.get("gaps_units_per_day", 3000))
        self.reserve = int(cfg.get("keep_for_queue", 3000))
        self.today = today or date.today().isoformat()
        try:
            data = json.loads((root / BUDGET_FILE).read_text("utf-8"))
        except (OSError, ValueError):
            data = {}
        self.spent = int(data.get("spent", 0)) if data.get("day") == self.today else 0

    def left(self) -> int:
        api_left = None
        try:
            api_left = int(self.api.quota()["left"]) - self.reserve
        except Exception:
            api_left = None
        mine = self.cap - self.spent
        return max(0, mine if api_left is None else min(mine, api_left))

    def allows(self, units: int) -> bool:
        return units <= self.left()

    def spend(self, units: int) -> None:
        self.spent += units
        path = self.root / BUDGET_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"day": self.today, "spent": self.spent}), encoding="utf-8")

    def topics_today(self, languages: int) -> int:
        """How many topics still fit today, measured in `languages` languages each."""

        per_topic = UNITS_FIRST + UNITS_PER_LANGUAGE * max(0, languages - 1)
        return self.left() // per_topic


# --- measuring ----------------------------------------------------------------------------------------------------

def measure_language(api: Any, query: str, lang: str, first: bool = False) -> dict[str, Any]:
    """The numbers of one topic in one language, counting only the results really in that language."""

    from .huecos import _age_days, relevant, suggestions

    def keep(videos: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        """Long videos (no lives) by kind: nativo, doblado, otro, desconocido."""

        groups: dict[str, list[dict[str, Any]]] = {"nativo": [], "doblado": [], "otro": [], "desconocido": []}
        for v in videos:
            if v.get("duration", 0) >= 240 and v.get("live", "none") == "none":
                groups[classify(v, lang)].append(v)
        return groups

    year = keep(api.videos(api.search(query, days=365, order="viewCount", language=lang, max_results=50)))
    top = year["nativo"][:20]
    known_top = len(year["nativo"]) + len(year["doblado"]) + len(year["otro"])
    long_top = known_top + len(year["desconocido"])
    month = keep(api.videos(api.search(query, days=30, order="date", language=lang, max_results=50)))
    # the competition: the natives, and the unknown ones that carry a word of the search in this language («Tiefsee
    # Doku 2026» for «Tiefsee Doku»). Counting them is better than reading 45 German videos as no competition
    recent = [v for v in month["nativo"] + month["desconocido"] if relevant(v, query)]
    stale = 0.0
    if first:
        alltime = keep(api.videos(api.search(query, order="viewCount", language=lang, max_results=10)))["nativo"]
        stale = statistics.median([_age_days(v["published"]) / 365 for v in alltime]) if alltime else 0.0
    ids = sorted({v["channelId"] for v in top if v.get("channelId")})
    subs = {c["id"]: c.get("subscribers") for c in (api.channels(ids) if ids else [])}
    views = [v["views"] for v in top]
    total = sum(views) or 1
    small = [v for v in top if subs.get(v["channelId"]) is not None and subs[v["channelId"]] < 50_000
             and v["views"] >= max(10_000, 2 * subs[v["channelId"]])]
    keep_fields = ("id", "title", "channel", "views", "url", "published")
    dubbed = sorted(year["doblado"], key=lambda v: -v["views"])
    return {
        "lang": lang, "query": query,
        "demand": int(statistics.median(views)) if views else 0,
        "perDay": int(statistics.median([v["views"] / _age_days(v["published"]) for v in top])) if top else 0,
        "recent": len(recent), "recentChannels": len({v["channelId"] for v in recent}),
        "bigShare": round(sum(v["views"] for v in top if (subs.get(v["channelId"]) or 0) >= 500_000) / total, 2),
        "smallWins": len(small), "staleYears": round(stale, 1),
        "inLanguage": round(len(top) / max(1, known_top), 2) if known_top else None,   # results really in it
        "checked": known_top, "results": long_top, "natives": len(year["nativo"]),
        "unknown": len(year["desconocido"]), "recentUnknown": sum(v in month["desconocido"] for v in recent),
        # originals in another language with a title in this one (YouTube's dubbed tracks, translated titles): if
        # they hold the top, the gap is smaller than the natives say
        "dubbed": len(dubbed), "dubbedViews": int(statistics.median([v["views"] for v in dubbed])) if dubbed else 0,
        "dubbedExamples": [{**{k: v.get(k) for k in keep_fields}, **{f"{k}Language": x for k, x in signals(v).items()}}
                           for v in dubbed[:3]],
        "suggestions": suggestions(query, lang),       # a SIGN people type it, not a search volume
        # who holds the results (for dubbing networks: the same brand in two languages, nichos.py)
        "channelNames": sorted({str(v.get("channel")) for v in year["nativo"] + year["doblado"] if v.get("channel")})[:40],
        # dubbed originals among the 10 most viewed results really read in the language
        "dubbedTop": sum(v in year["doblado"] for v in sorted(year["nativo"] + year["doblado"], key=lambda v: -v["views"])[:10]),
        "examples": [{**{k: v.get(k) for k in keep_fields}, "subscribers": subs.get(v["channelId"]),
                      **{f"{k}Language": x for k, x in signals(v).items()}}
                     for v in sorted(small or top, key=lambda v: -v["views"])[:3]],
    }


def translate(ctx: Any, query: str, languages: list[str]) -> dict[str, Any]:
    from .llm import complete_json

    answer = complete_json(ctx, stage="radar", section="planner", max_tokens=500, system=TRANSLATE_SYSTEM,
                           user=f"BÚSQUEDA: {query}\nIDIOMAS: {', '.join(languages)}")
    queries = {str(k)[:2]: " ".join(str(v).split())[:80] for k, v in (answer.get("queries") or {}).items()
               if str(k)[:2] in languages and str(v).strip()}
    origin = str(answer.get("origin") or "").lower()[:2]
    return {"origin": origin if origin in languages else "", "queries": queries}


def table(api: Any, budget: Budget, query: str, languages: list[str], cfg: dict[str, Any],
          translate_fn: Callable[[str, list[str]], dict[str, Any]], origin: str = "") -> dict[str, Any]:
    """The topic in every language that fits: {"origin", "queries", "languages": {lang: numbers}, "skipped":
    {lang: why}, "readings": …}."""

    told = translate_fn(query, languages)
    queries = {**told.get("queries", {})}
    origin = origin or told.get("origin") or "en"
    queries.setdefault(origin, query)
    order = [origin] + (["es"] if origin != "es" and "es" in languages else [])
    order += [l for l in languages if l not in order]
    minimum = int(cfg.get("idiomas_min_demand", 20_000))
    measured: dict[str, dict[str, Any]] = {}
    skipped: dict[str, str] = {}
    for lang in order:
        if lang not in queries:
            skipped[lang] = "sin búsqueda traducida"
            continue
        if lang not in order[:2] and measured.get(origin, {}).get("demand", 0) < minimum:
            skipped[lang] = f"el tema no pasa el mínimo en {NAMES.get(origin, origin)} ({minimum} visitas de mediana)"
            continue
        units = UNITS_FIRST if lang == origin else UNITS_PER_LANGUAGE
        if not budget.allows(units):
            skipped[lang] = "no cabe en la cuota de hoy: mañana"
            continue
        measured[lang] = measure_language(api, queries[lang], lang, first=lang == origin)
        budget.spend(units)
    return {"origin": origin, "queries": queries, "languages": measured, "skipped": skipped,
            "readings": readings(measured, origin)}


def readings(measured: dict[str, dict[str, Any]], origin: str) -> dict[str, Any]:
    """Per language a 0-10 score and a verdict (Huecos' formula, with the gap taken against the origin language),
    then the two readings: where to START (an audience nobody serves) and where to DUB (biggest gap against the
    origin, where the topic already works)."""

    from .huecos import score

    base = measured.get(origin, {}).get("demand", 0)
    rows = []
    for lang, m in measured.items():
        natives = m.get("natives", MIN_RESULTS)
        if natives < MIN_RESULTS:
            # nothing recognised in the language: its «gap» would be the origin's whole demand (900 000 times).
            # Shown, never ranked
            rows.append({"lang": lang, "score": 0.0, "verdict": "sin resultados reconocidos" if not natives else
                         f"pocos resultados en el idioma ({natives})", "gap": 0.0, "demand": m["demand"],
                         "recent": m["recent"], "smallWins": m["smallWins"], "inLanguage": m.get("inLanguage"),
                         "unranked": True, "dubbed": m.get("dubbed", 0), "unknown": m.get("unknown", 0)})
            continue
        gap = round(base / max(m["demand"], 1), 1) if lang != origin and base else 0.0
        value, verdict = score({**m, "englishGap": gap})
        if verdict == "hueco en inglés":
            verdict = f"hueco frente al {NAMES.get(origin, origin)}"
        rows.append({"lang": lang, "score": value, "verdict": verdict, "gap": gap, "demand": m["demand"],
                     "recent": m["recent"], "smallWins": m["smallWins"], "inLanguage": m.get("inLanguage"),
                     "dubbed": m.get("dubbed", 0), "unknown": m.get("unknown", 0)})
    rows.sort(key=lambda r: -r["score"])
    start = [r for r in rows if not r.get("unranked") and
             (r["verdict"] in ("hueco",) or r["verdict"].startswith("hueco frente"))]
    works = base >= 20_000 and measured.get(origin, {}).get("verdict") != "sin demanda"
    dub = sorted((r for r in rows if not r.get("unranked") and r["lang"] != origin and r["gap"] >= 2 and r["recent"] <= 20),
                 key=lambda r: -r["gap"])
    return {"rows": rows, "start": start, "dub": dub[:3] if works else [],
            "dubNote": None if works else "el tema aún no funciona bien en su idioma de origen: no hay de dónde doblar"}


def save(root: Path, topic_key: str, result: dict[str, Any]) -> dict[str, Any]:
    """Next to the topic in Huecos (out/_radar/huecos.json → item["idiomas"]), dated."""

    from .huecos import _read, _write

    data = _read(root)
    item = data["items"].setdefault(topic_key, {"name": topic_key, "query_es": topic_key})
    item["idiomas"] = {**result, "date": date.today().isoformat()}
    _write(root, data)
    return item
