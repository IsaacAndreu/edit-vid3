"""The two pages of the daily routine: «Para subir» (what is made and not out yet, with everything YouTube Studio
asks for) and «Guiones» (which days of the calendar have no video yet, per channel, and a first draft of a script
from an idea).

- Para subir: the finished videos not marked as uploaded, in the order they go out (the calendar's slot), each with
  the sections of youtube.txt to copy (titles, description with chapters, tags, pinned comment, community post) and
  the files to download (video, thumbnails, subtitles, shorts). «Ya está subido» marks it (housekeeping.published).
- Guiones: the calendar's next `days` days, per channel: the slots with no video at all (a script to write) and the
  ones whose video still lacks its script; the board's ideas for that channel next to them.
- Draft: one LLM call writes a script in the channel's voice (its latest script as the style reference) with `## `
  chapters, from an idea. Facts it is not sure of come marked [COMPROBAR]: it is a draft for you to fix.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

SECTIONS = ("TÍTULO", "DESCRIPCIÓN", "ETIQUETAS", "COMENTARIO FIJADO", "POST DE COMUNIDAD", "SUBTÍTULOS",
            "IDEAS PARA LA MINIATURA")


def youtube_sections(text: str) -> dict[str, str]:
    """youtube.txt → {"TÍTULO": "...", "DESCRIPCIÓN": "...", …} (a header line starts each block)."""

    out: dict[str, str] = {}
    current, lines = None, []
    for line in text.splitlines():
        header = next((s for s in SECTIONS if line.strip().upper().startswith(s)), None)
        if header and (line.strip().upper() == header or line.strip().upper().startswith(header + " (")
                       or line.strip().upper().startswith(header + ":")):
            if current:
                out[current] = "\n".join(lines).strip()
            current, lines = header, ([line.split(":", 1)[1].strip()] if ":" in line else [])
            continue
        lines.append(line)
    if current:
        out[current] = "\n".join(lines).strip()
    return out


_STILLS_RUNNING: set[str] = set()


def _stills_later(folder: Path) -> None:
    """The stills of an old video, in the background: ffmpeg over a 15-min video took the page down for minutes
    (they appear on the next visit)."""

    import threading

    if str(folder) in _STILLS_RUNNING:
        return
    _STILLS_RUNNING.add(str(folder))

    def work() -> None:
        try:
            stills_from_final(folder)
        finally:
            _STILLS_RUNNING.discard(str(folder))

    threading.Thread(target=work, daemon=True).start()


def upload_dates(root: Path, listed: list[dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    """{slug: {date, time}}: the calendar day of each finished video, without reading its files (Inicio). `listed`:
    agenda.videos already made (the studio's kept copy, web.studio_videos)."""

    from . import agenda

    listed = listed if listed is not None else agenda.videos(root)
    return {s["video"]["slug"]: {"date": s.get("date"), "time": s.get("time")}
            for s in agenda.plan(root, days=60, listed=listed) if s["video"]}


def to_upload(root: Path, listed: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    from . import agenda

    listed = listed if listed is not None else agenda.videos(root)
    slots = {s["video"]["slug"]: s for s in agenda.plan(root, days=60, listed=listed) if s["video"]}
    out = []
    for video in listed:
        if video["status"] != "hecho":
            continue
        folder = root / "out" / video["slug"]
        try:
            sections = youtube_sections((folder / "youtube.txt").read_text("utf-8"))
        except OSError:
            sections = {}
        titles = [re.sub(r"^\d+\.\s*", "", t.strip(" -•\t")) for t in sections.get("TÍTULO", "").splitlines() if t.strip()]
        files = []
        if (folder / "video-final.mp4").is_file():
            files.append({"label": "Vídeo", "path": "video-final.mp4",
                          "mb": round((folder / "video-final.mp4").stat().st_size / 1e6)})
        files += [{"label": f"Miniatura {n}", "path": f"miniaturas/{p.name}", "image": True}
                  for n, p in enumerate(sorted((folder / "miniaturas").glob("*.jpg")), start=1)]
        if not (folder / "fotogramas").is_dir() and (folder / "video-final.mp4").is_file():
            _stills_later(folder)                              # videos made before the stills existed
        files += [{"label": f"Fotograma {n}", "path": f"fotogramas/{p.name}", "still": True}
                  for n, p in enumerate(sorted((folder / "fotogramas").glob("fotograma-*.jpg"),
                                               key=lambda p: int(re.findall(r"\d+", p.stem)[-1])), start=1)]
        files += [{"label": "Recorte del protagonista (PNG)", "path": f"fotogramas/{p.name}"}
                  for p in sorted((folder / "fotogramas").glob("recorte.*"))]
        files += [{"label": f"Subtítulos ({p.stem.split('.')[-1]})", "path": p.name} for p in sorted(folder.glob("subtitulos*.srt"))]
        files += [{"label": f"Short {n}", "path": f"shorts/{p.name}"}
                  for n, p in enumerate(sorted((folder / "shorts").glob("*.mp4")), start=1)]
        slot = slots.get(video["slug"]) or {}
        out.append({
            **video, "titles": titles, "sections": {k: v for k, v in sections.items() if k != "TÍTULO"},
            "files": files, "date": slot.get("date"), "time": slot.get("time"),
            "shortsText": _read(folder / "shorts" / "shorts.txt"),
        })
    return sorted(out, key=lambda v: (v["date"] or "9999", v["doneAt"] or 0))


def stills_from_final(folder: Path, count: int = 8) -> int:
    """Stills of an already finished video (its final file, graphics included), spread over it, skipping the ends."""

    import subprocess

    video = folder / "video-final.mp4"
    try:
        duration = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                         str(video)], capture_output=True, text=True, timeout=30).stdout.strip())
    except (ValueError, subprocess.SubprocessError):
        return 0
    out = folder / "fotogramas"
    out.mkdir(exist_ok=True)
    made = 0
    for n in range(count):
        at = duration * (0.05 + 0.85 * n / max(1, count - 1))
        target = out / f"fotograma-{n + 1}.jpg"
        done = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(video), "-frames:v", "1",
                               "-q:v", "2", str(target)], capture_output=True, timeout=60)
        made += int(done.returncode == 0 and target.is_file())
    return made


def _read(path: Path) -> str:
    try:
        return path.read_text("utf-8").strip()
    except OSError:
        return ""


def scripts_needed(root: Path, days: int = 14, listed: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Per channel with a calendar: the coming days with no video (a script to write), the videos still without
    a script, and the board's ideas for it."""

    from . import agenda

    listed = listed if listed is not None else agenda.videos(root)
    slots = agenda.plan(root, days=days, listed=listed)
    ideas = agenda.board(root, listed)["idea"]
    per: dict[str, dict[str, Any]] = {}
    for slot in slots:
        if slot["past"]:
            continue
        entry = per.setdefault(slot["channel"], {"channel": slot["channel"], "empty": [], "noScript": [], "slots": 0})
        entry["slots"] += 1
        if slot["video"] is None:
            entry["empty"].append({"date": slot["date"], "time": slot["time"], "deadline": slot["deadline"]})
        elif slot["video"]["status"] == "falta guion":
            entry["noScript"].append({"date": slot["date"], "slug": slot["video"]["slug"]})
    ready = {}
    for video in listed:
        if video["status"] in ("hecho", "en cola", "haciendo", "error", "falta voz"):
            ready[video["channel"]] = ready.get(video["channel"], 0) + (video["status"] != "falta voz")
    wins = winners(root, listed=listed)
    for channel, entry in per.items():
        entry["winners"] = wins.get(channel, [])
        entry["missing"] = len(entry["empty"]) + len(entry["noScript"])
        entry["ideas"] = [i for i in ideas if i["channel"] in (channel, "")][:8]
        entry["ready"] = ready.get(channel, 0)
    return sorted(per.values(), key=lambda e: (-e["missing"], e["channel"]))


def scripts_text(root: Path, days: int = 7) -> str:
    """For the Sunday message: how many scripts each channel needs for the coming week."""

    needed = [e for e in scripts_needed(root, days) if e["missing"]]
    if not needed:
        return "📝 Guiones: la semana que viene está cubierta en todos los canales."
    total = sum(e["missing"] for e in needed)
    lines = [f"📝 Te faltan {total} guion(es) para los próximos {days} días:"]
    for e in needed:
        when = ", ".join(_short_day(x["date"]) for x in [*e["empty"], *e["noScript"]])
        lines.append(f"  • {e['channel']}: {e['missing']} ({when})")
    return "\n".join(lines)


def _short_day(iso: str) -> str:
    names = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
    d = date.fromisoformat(iso)
    return f"{names[d.weekday()]} {d.day}"


# --- a first draft of a script --------------------------------------------------------------------------------

LANGUAGE_NAMES = {"en": "inglés", "pt": "portugués de Brasil", "fr": "francés", "de": "alemán", "it": "italiano",
                  "pl": "polaco"}

DRAFT_SYSTEM = """
Eres el guionista de un canal documental de YouTube. Escribe el GUION COMPLETO de un vídeo a partir de una idea,
con la voz y el estilo del guion de referencia del canal (ritmo, tono, cómo arranca y cómo cierra), sin copiar sus
frases. Devuelve SOLO JSON: {"title": "título de trabajo", "script": "el guion"}.
Reglas del guion:
- Texto para leer en voz alta (lo lee una voz sintética): frases cortas, sin acotaciones, sin emojis, sin listas.
- La PRIMERA frase es el momento más fuerte de toda la historia (la caída, el récord, el instante decisivo), nunca
  contexto histórico ni una definición («En 1896…», «X es uno de los deportes más…»).
- En los primeros 15-20 s, una promesa CONCRETA de algo que se verá al final, sin desvelarlo («y el número 1 nadie lo
  ha repetido nunca»; no vale «el último te sorprenderá»).
- Nada de presentar el canal ni «hoy vamos a ver», «en este vídeo», «bienvenidos» o «suscríbete» antes del segundo 15.
- 4-7 capítulos marcados con una línea propia «## TÍTULO EN MAYÚSCULAS» (no antes del arranque).
- Cifras, fechas y nombres solo si estás seguro. Si no lo estás, escribe el dato y detrás [COMPROBAR].
- Cierra con una pregunta a la audiencia y una frase que lleve al siguiente vídeo.
""".strip()


# guion.retencion (off): how the attention is held all through, not only in the hook (MrBeast's rules on what keeps
# a viewer: the title kept in the first minute, re-engagement around minutes 3 and 6, rising stakes, long explanations
# in the back half, no announced ending). Measured in «Estadísticas» (average view duration and percentage).
RETENTION = """
Reglas de retención (todo el vídeo, no solo el arranque):
- Lo que promete el título aparece ya en el primer minuto; nunca prometas algo que el vídeo no tiene.
- Primer minuto: lo más interesante delante, sin rodeos. Después del minuto 1 deja de anunciar lo que va a venir:
  cuéntalo.
- Mucha historia en los primeros 3 minutos para que quien mira se implique; nada de ritmo de documental pausado.
- Hacia la palabra {at3} (minuto 3) un momento fuerte que vuelva a enganchar: lo más sorprendente hasta ahí. Hacia la
  palabra {at6} (minuto 6) otro que empuje la historia hacia delante.
- Escalada: cada bloque más fuerte que el anterior; lo mejor y la resolución, al final.
- Las explicaciones largas (contexto, antecedentes, cifras de fondo) van en la segunda mitad, nunca en los 3 primeros
  minutos.
- Ningún momento muerto: cada frase añade algo nuevo.
- Una sola cosa concreta queda a medias en los primeros 30 segundos (lo que alguien dijo al oído, lo que había en una
  carta, quién lo delató) y se resuelve en el último minuto. Una, no varias, y siempre resuelta.
- Cada cifra importante se traduce enseguida a algo que se pueda sentir: en qué puesto quedaría, cuánto tarda una persona
  normal, a cuánto equivale en algo de casa. Una cifra sin comparación no se recuerda.
- Relevo: dos o tres veces la voz deja la frase a punto y la termina el protagonista con sus palabras reales, en su propio
  párrafo y entre comillas («Cuando le preguntaron si dolía, contestó:» y la cita). Solo citas que existan; si no estás
  seguro de las palabras exactas, [COMPROBAR].
- Justo antes de la mayor revelación, una frase muy corta y sola en su párrafo.
- Nunca anuncies el final («para terminar», «por último», «en resumen») salvo para crear expectación por el desenlace.
""".strip()
ABRUPT_END = "- Cierra en seco tras la resolución: una sola frase final que lleve al siguiente vídeo, sin resumen ni despedida."


def retention_rules(ctx: Any) -> str:
    """The retention rules with the word counts of minutes 3 and 6 at the voice's pace, or «» when off."""

    if not ctx.section("guion").get("retencion", False):
        return ""
    per_minute = float(ctx.section("gancho").get("words_per_second", 2.6)) * 60
    return RETENTION.format(at3=int(round(3 * per_minute, -1)), at6=int(round(6 * per_minute, -1)))


def draft_system(ctx: Any) -> str:
    rules = retention_rules(ctx)
    if not rules:
        return DRAFT_SYSTEM
    closing = "- Cierra con una pregunta a la audiencia y una frase que lleve al siguiente vídeo."
    return DRAFT_SYSTEM.replace(closing, ABRUPT_END) + "\n" + rules


def _reference_script(root: Path, channel: str) -> str:
    from .context import video_folders
    from .web import _channel_of

    mine = [f for f in video_folders(root) if (f / "guion.txt").is_file() and _channel_of(root, f) == channel]
    if not mine:
        return ""
    latest = max(mine, key=lambda f: (f / "guion.txt").stat().st_mtime)
    return (latest / "guion.txt").read_text("utf-8")[:3500]


def _words_per_video(root: Path, channel: str) -> int:
    from .context import video_folders
    from .web import _channel_of

    counts = [len((f / "guion.txt").read_text("utf-8").split()) for f in video_folders(root)
              if (f / "guion.txt").is_file() and _channel_of(root, f) == channel]
    return int(sum(counts) / len(counts)) if counts else 0


# guion.estructura: how every block of a channel's scripts is built (a preset name or your own text). The reference
# channels repeat one shape video after video; a draft that follows it is shown with what was filmed.
STRUCTURES = {
    "juego_errores": (
        "1. El error o el mito, dicho como lo dice la gente («todo el mundo cree que…»).\n"
        "2. La fuente: dónde se ve de verdad (el tráiler y su minuto, la captura oficial, la misión), con su nombre.\n"
        "3. El ejemplo en el juego: la escena concreta que lo demuestra, descrita para poder enseñarla.\n"
        "4. Cómo evitarlo o qué significa de verdad, en una o dos frases claras.\n"
        "Cada bloque cabe en 45-90 segundos y el siguiente arranca con otro error, sin rótulos de capítulo."),
    "juego": (
        "1. Lo que se ve: una escena, un tráiler o una captura concreta del juego, con su nombre y su minuto.\n"
        "2. Qué significa: el detalle que casi nadie ha visto y por qué importa.\n"
        "3. La comparación: lo real que imita, o lo que hacía el juego anterior.\n"
        "4. Qué esperar: la consecuencia para quien lo juegue."),
    "atleta": (
        "1. Gancho con lo último que le pasó (o el momento cumbre): la competición, la fecha, el lugar y la nota o el "
        "resultado; si existe, una frase suya literal de ese día.\n"
        "2. El origen, con fechas y lugares que se puedan rotular.\n"
        "3. El ascenso, contado con competiciones concretas (cada una con su año, su sede y su resultado).\n"
        "4. La caída o el obstáculo, con el momento grabado en que pasó.\n"
        "5. El momento cumbre narrado paso a paso, como se vio en directo.\n"
        "6. Qué fue después, con un dato.\n"
        "A lo largo del vídeo, sus propias palabras: citas literales entre comillas, con dónde y cuándo las dijo "
        "(una entrevista, una rueda de prensa), que vuelven como hilo. Lo que no tiene imagen (lo que sintió, una "
        "cifra suelta) va en frases cortas."),
}


def script_structure(config: dict[str, Any], has_format: bool = False) -> str:
    """The channel's `guion.estructura` (a STRUCTURES name or its own text); a channel about a video game with no
    format of its own gets «juego»; else ''."""

    from .canal_juego import is_game_channel

    wanted = str((config.get("guion") or {}).get("estructura") or "").strip()
    if wanted:
        return STRUCTURES.get(wanted, wanted)
    if not has_format and is_game_channel(config):
        return STRUCTURES["juego"]
    return ""


MATERIAL_BRIEF = ("MATERIAL QUE YA EXISTE (lo que ya funcionó en otros vídeos y lo que el canal ha subido): cuando "
                  "cuentes algo, apóyalo en estos momentos grabados si encajan, con su fecha y su lugar; no los "
                  "inventes ni los nombres si no salen en la historia.")


def existing_material(root: Path, channel: str, text: str, per_entity: int = 6, entities: int = 4,
                      clips: int = 20) -> str:
    """What can already be shown for an idea, without any search: the library's best sources for the people and
    topics the idea names (cache/library: sources that went on screen or were approved before), and the tags of the
    clips the channel uploaded as material de partida (materiales/<canal>/…). '' when there is nothing."""

    from . import library, material
    from .sourcing.common import tokens

    said = tokens(text)
    lines: list[str] = []
    try:
        known = library.overview(root)
    except Exception:
        known = []
    matched = 0
    for entry in known:
        words = {t for t in tokens(entry["name"]) if len(t) >= 4}
        if not words or not words <= said or matched >= entities:
            continue
        try:
            sources = [s for s in library.entity(root, entry["key"])["sources"] if s["kind"] == "videos"][:per_entity]
        except (FileNotFoundError, KeyError, ValueError):
            continue
        if not sources:
            continue
        matched += 1
        lines.append(f"{entry['name']}:")
        lines += [f"- {s['title'][:110]}" + (f" ({s['channel'][:40]})" if s.get("channel") else "") for s in sources]
    tagged: list[str] = []
    base = root / "materiales" / channel if channel else None
    for folder in ([base, *sorted(p for p in base.iterdir() if p.is_dir())] if base and base.is_dir() else []):
        for tags in material.read(folder)["clips"].values():
            if tags.strip() and tags.strip() not in tagged:
                tagged.append(tags.strip())
    if tagged:
        lines.append("Clips propios del canal:")
        lines += [f"- {t[:120]}" for t in tagged[:clips]]
    return (MATERIAL_BRIEF + "\n" + "\n".join(lines)) if lines else ""


def draft_script(root: Path, channel: str, idea: dict[str, Any]) -> dict[str, Any]:
    """{title, script, words} for the «Nuevo vídeo» form."""

    from .context import RunContext
    from .llm import complete_json

    title = str(idea.get("title") or "").strip()
    if not title:
        raise ValueError("La idea necesita un título")
    ctx = RunContext.create("_guiones", root=root, channel=channel or None)
    # the channel's own length (ideas.words) when it says one: the average of its scripts kept every new script as
    # long as the old ones (buscandolaverdad: 15 min where 6-9 was wanted); else that average, else 2000
    words = int(ctx.section("ideas").get("words") or 0) or _words_per_video(root, channel) or 2000
    format_name = str(idea.get("format") or "")
    if format_name:
        from .formats import spec

        writing = str(spec(root, format_name).get("escritura") or "").strip()
    else:                                        # the channel's own format, if it has one
        format_name = str(ctx.config.get("format") or "")
        writing = str((ctx.format or {}).get("escritura") or "").strip()
    brief = [f"CANAL: {channel}", f"IDEA: {title}"]
    for key, label in (("note", "NOTA"), ("info", "INFORMACIÓN DEL VÍDEO"), ("angle", "ÁNGULO"), ("hook", "GANCHO"),
                       ("research", "COMPROBAR")):
        if idea.get(key):
            brief.append(f"{label}: {idea[key]}")
    if idea.get("outline"):
        brief.append("ESQUEMA:\n" + "\n".join(f"- {x}" for x in idea["outline"]))
    brief.append(f"LONGITUD: unas {words} palabras (como los vídeos del canal).")
    language = str(ctx.section("align").get("language", "es"))[:2]
    if language != "es":                         # a German or Brazilian channel: the voice reads this text as is
        name = LANGUAGE_NAMES.get(language, language)
        brief.append(f"IDIOMA: escribe el guion y el título en {name}, natural para ese público (nunca traducido).")
    if writing:
        brief.append(f"ESTRUCTURA OBLIGATORIA DEL FORMATO «{format_name}»:\n{writing}")
    structure = script_structure(ctx.config, has_format=bool(writing))
    if structure:
        brief.append(f"ESTRUCTURA DEL CANAL (cada bloque del guion sigue estos pasos):\n{structure}")
    from .simulacion import writing as simulation_writing

    from . import atlas, cine, mapas

    shown = simulation_writing(ctx) or cine.writing(ctx) or mapas.writing(ctx) or atlas.writing(ctx)   # drawn channels: what they can show
    if shown:
        brief.append(shown)
    from .stickman import drawn

    drawn_video = drawn(ctx)
    if drawn_video:                              # simulations, stick figures, maps, atlas: never a chapter card
        brief.append("SIN CAPÍTULOS: no escribas ninguna línea «## ». El vídeo nunca se para en un rótulo: las partes "
                     "se enlazan con la propia voz.")
    from .porque import lessons

    learned = lessons(root, channel)
    if learned:                                  # what worked and what flopped in the channel's own videos
        brief.append("LECCIONES DE LOS VÍDEOS ANTERIORES DEL CANAL (aplícalas):\n" + "\n".join(f"- {x}" for x in learned))
    reference = _reference_script(root, channel)
    if reference:
        brief.append(f"GUION DE REFERENCIA DEL CANAL (solo el estilo):\n{reference}")
    if idea.get("references"):                   # «Enlaces de referencia»: what the script is written from
        from .referencias import read as read_references

        sources = read_references(ctx, idea["references"])
        if sources:
            brief.append("MATERIAL DE REFERENCIA (lo que cuentan estos vídeos y páginas: úsalo como fuente de los "
                         "hechos, fechas y citas; no copies sus frases ni su orden; lo que no salga aquí ni sepas "
                         "seguro, márcalo [COMPROBAR]):\n" + sources)
    existing = existing_material(root, channel, " ".join(
        [title, str(idea.get("note") or ""), str(idea.get("angle") or ""), " ".join(idea.get("outline") or [])]))
    if existing:                                 # what can already be shown: the script leans on it
        brief.append(existing)
    # guion.model: the drafts with another model than the planner's
    section = "guion" if ctx.section("guion").get("model") else "planner"
    result = complete_json(ctx, stage="guiones", section=section, system=draft_system(ctx), user="\n\n".join(brief),
                           max_tokens=max(9000, int(words * 2.4)), use_cache=False)       # long documentaries too
    script = str(result.get("script") or "").strip()
    if drawn_video:                              # and if the model wrote them anyway, they go
        script = "\n".join(line for line in script.splitlines() if not line.strip().startswith("## ")).strip()
    if len(script.split()) < 200:
        raise RuntimeError("El borrador ha salido demasiado corto; vuelve a probar")
    return {"title": str(result.get("title") or title).strip(), "script": script + "\n", "words": len(script.split()),
            "check": script.count("[COMPROBAR]"), "format": format_name}


# --- «doblar lo que gana»: more of what works -------------------------------------------------------------------

SIMILAR = "out/_ideas_similares"

SIMILAR_SYSTEM = """
Eres el estratega de contenidos de un canal documental de YouTube. Te paso un vídeo del canal que ha funcionado
MUCHO mejor que los demás (su título, su formato y el arranque del guion) y los temas que el canal ya ha hecho.
Propón {count} temas NUEVOS que repitan lo que hizo funcionar ese vídeo (el mismo tipo de historia, de gancho y de
promesa del título, para el mismo público), sin repetir ninguno de los hechos. Devuelve SOLO JSON:
{"ideas": [{"title": "título de trabajo con gancho", "note": "el ángulo en 1 frase: por qué es «otro como ese»"}]}
""".strip()


def winners(root: Path, top: int = 3, listed: list[dict[str, Any]] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Per channel, the videos that beat the channel's usual on YouTube (from Estadísticas), best first."""

    try:
        from .estadisticas import report

        videos = report(root, listed=listed)["videos"]
    except Exception:
        return {}
    out: dict[str, list[dict[str, Any]]] = {}
    for v in videos:
        yt = v.get("youtube") or {}
        if not yt.get("views"):
            continue
        out.setdefault(v["channel"], []).append({"slug": v["slug"], "title": yt.get("title") or v["title"],
                                                 "views": yt["views"], "vsChannel": yt.get("vsChannel"),
                                                 "thumbnail": yt.get("thumbnail") or ""})
    for channel, rows in out.items():
        rows.sort(key=lambda r: (-(r["vsChannel"] or 0), -r["views"]))
        good = [r for r in rows if (r["vsChannel"] or 0) >= 1.3]
        out[channel] = (good or rows[:1] if len(rows) >= 2 else [])[:top]
        for r in out[channel]:
            r["format"] = _format_name(root, r["slug"])
    return {c: r for c, r in out.items() if r}


def _format_name(root: Path, slug: str) -> str:
    try:
        from .context import RunContext

        return str(RunContext.create(slug, root=root).config.get("format") or "")
    except Exception:
        return ""


def similar_ideas(root: Path, slug: str, count: int = 5, refresh: bool = False) -> dict[str, Any]:
    """New topics «like this one that worked»: same kind of story, hook and audience, none already done."""

    import json

    from . import agenda
    from .context import RunContext, find_video
    from .llm import complete_json

    cache = root / SIMILAR / f"{slug}.json"
    if cache.is_file() and not refresh:
        return json.loads(cache.read_text("utf-8"))
    folder = find_video(root, slug)
    ctx = RunContext.create(slug, root=root)
    title = (folder / "titulo.txt").read_text("utf-8").strip() if (folder / "titulo.txt").is_file() else slug
    script = (folder / "guion.txt").read_text("utf-8")[:1500] if (folder / "guion.txt").is_file() else ""
    channel = next((v["channel"] for v in agenda.videos(root) if v["slug"] == slug), "")
    done = [v["title"] or v["slug"] for v in agenda.videos(root) if v["channel"] == channel]
    format_name = str(ctx.config.get("format") or "")
    result = complete_json(ctx, stage="ideas", section="creativo", max_tokens=1200, use_cache=False,
                           system=SIMILAR_SYSTEM.replace("{count}", str(count)),
                           user=f"VÍDEO QUE FUNCIONÓ: {title}\nFORMATO: {format_name or '(el del canal)'}\n\nARRANQUE DEL GUION:\n{script}"
                                f"\n\nTEMAS YA HECHOS (no repetir):\n" + "\n".join(f"- {t}" for t in done[-80:]))
    ideas = [{"title": str(i.get("title") or "").strip(), "note": str(i.get("note") or "").strip(), "format": format_name}
             for i in (result.get("ideas") or []) if isinstance(i, dict) and str(i.get("title") or "").strip()][:count]
    data = {"slug": slug, "title": title, "channel": channel, "format": format_name, "ideas": ideas}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data
