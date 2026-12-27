"""A video that starts below its channel's normal: at 48 h, a warning with new titles and thumbnails to try.

The watcher records every video's views at fixed ages (pipeline/porque.py). When a long video passes 48 h with
`analitica.rescate_ratio` (0.7) of its channel's usual views at that age or less — and there are at least
`analitica.rescate_minimo` (3) videos to compare with — the model looks at its thumbnail and at the ones that win in its
niche and writes a diagnosis, three titles and two complete thumbnail prompts. Told once on Telegram, kept in
out/<slug>/rescate.json and shown in the video's page. Nothing is changed on YouTube: you decide and change it there.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .context import RunContext

FILE = "rescate.json"
CAUSES = ["miniatura", "título", "tema", "arranque", "no se sabe"]
SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["cause", "diagnosis", "titles", "thumbnails"],
    "properties": {"cause": {"type": "string", "enum": CAUSES}, "diagnosis": {"type": "string"},
                   "titles": {"type": "array", "items": {"type": "string"}},
                   "thumbnails": {"type": "array", "items": {"type": "string"}}}}
SYSTEM = """
Un vídeo de YouTube va por debajo de lo normal en su canal. Te paso su título, su miniatura, cómo empieza, sus cifras y
los vídeos que ganan ahora en su nicho (con las miniaturas de algunos). Propón un cambio de título y miniatura.
- cause: lo que más probablemente falla según las cifras y las imágenes. Con un CTR más bajo que el del canal, miniatura
  o título; con el CTR normal y poca gente a los 30 s, el arranque (y dilo: el cambio ayudará poco). Sin esas cifras y
  sin nada claro en las imágenes, «no se sabe».
- diagnosis: 2-3 frases en español, solo con lo que se ve en los datos y las imágenes.
- titles: 3 títulos en {language}, máximo 70 caracteres, con enfoques distintos entre sí. Prometen lo mismo que cuenta el
  vídeo: nada que su arranque no respalde, ni cifras nuevas.
- thumbnails: 2 prompts en español para un generador de imágenes, distintos entre sí. Cada uno describe la miniatura 16:9
  ENTERA en una sola imagen lista para subir: sujeto, fondo, luz, colores y composición, el texto exacto en {language} entre
  comillas (máximo 4 palabras), y las flechas o cajas si las lleva. Sin marcas ni logotipos.
""".strip()


def saved(root: Path, slug: str) -> dict[str, Any] | None:
    from .porque import _read

    return _read(root / "out" / slug / FILE)


def needs(root: Path, slug: str, cfg: dict[str, Any]) -> bool:
    """Below normal, between 48 h and 7 days old, with enough videos to say what normal is, and not told yet."""

    from . import porque

    curves = porque._read(root / porque.CURVES) or {}
    entry = curves.get(slug) or {}
    data = porque.compare(curves, slug)
    band = next((b for b in data["normal"] if b["hours"] == 48), None)
    return bool(cfg.get("rescate", True) and float(entry.get("duration") or 0) > 180 and 48 <= float(data.get("age") or 0) < 168
                and band and band["videos"] >= int(cfg.get("rescate_minimo", 3)) and data.get("ratio") is not None
                and data["ratio"] <= float(cfg.get("rescate_ratio", 0.7)) and not saved(root, slug))


def propose(root: Path, slug: str, *, see: Callable[..., dict[str, Any]] | None = None, fetch: Any = None) -> dict[str, Any]:
    from . import analitica, porque, radar, radar_formatos
    from .organizar import LANGUAGE_NAMES

    curves = porque._read(root / porque.CURVES) or {}
    entry = curves.get(slug)
    if not entry or not entry.get("title"):
        raise ValueError("Ese vídeo aún no tiene visitas registradas (hace falta su enlace de YouTube)")
    fetch = fetch or radar_formatos.fetch_image
    data, channel = porque.compare(curves, slug), entry["channel"]
    ctx = RunContext.create(slug, root=root)
    language = str(ctx.section("align").get("language", "es"))[:2]
    own = analitica.video(root, channel, entry["id"])
    try:
        kept = json.loads((ctx.work_dir / "retencion.json").read_text("utf-8")).get("hook30")
    except (OSError, ValueError):
        kept = None
    facts = [f"TÍTULO: {entry['title']}", f"DURACIÓN: {round(float(entry.get('duration') or 0) / 60, 1)} min",
             f"VISITAS: {data.get('views')} a las {round(data.get('age') or 0)} h; lo normal del canal a esa edad: {data.get('usual') or 'sin datos'}",
             f"CTR DE LA MINIATURA: {str(own['ctr']) + ' %' if own.get('ctr') else 'sin datos'}; lo normal del canal: "
             f"{str(own['usualCtr']) + ' %' if own.get('usualCtr') else 'sin datos'}",
             f"SIGUEN VIENDO A LOS 30 S: {str(kept) + ' %' if kept is not None else 'sin datos'}",
             f"CÓMO EMPIEZA: {porque._opening(root, slug) or '(no disponible)'}"]
    best = sorted(((porque.compare(curves, s).get("ratio") or 0, e.get("title")) for s, e in curves.items()
                   if s != slug and e.get("channel") == channel and e.get("title")), key=lambda x: -x[0])[:5]
    facts += ["LO QUE MEJOR HA IDO EN EL CANAL:", *([f"- {r}x · {t}" for r, t in best if r] or ["(sin datos)"])]
    winners = (((radar.latest(root) or {}).get("channels") or {}).get(channel) or {}).get("top") or []
    facts += ["GANADORES DEL NICHO AHORA:", *([f"- x{v.get('ratio')} · {v.get('title')}" for v in winners[:12]] or ["(sin radar hoy)"])]
    parts: list[str | bytes] = ["\n".join(facts)]
    mine = fetch(radar_formatos.thumbnail_url(entry["id"]))
    parts += ["MINIATURA ACTUAL:", mine] if mine else ["(no se ha podido ver la miniatura actual)"]
    for v in winners[:3]:
        picture = fetch(radar_formatos.thumbnail_url(v["id"])) if v.get("id") else None
        if picture:
            parts += [f"MINIATURA DE UN GANADOR, «{v.get('title')}»:", picture]
    said = (see or radar_formatos.seer(ctx, "rescate"))(system=SYSTEM.replace("{language}", LANGUAGE_NAMES.get(language, "español")),
                                                      parts=parts, schema=SCHEMA)
    titles = [str(t).strip()[:120] for t in said.get("titles") or [] if str(t).strip()][:3]
    if not titles:
        raise ValueError("El modelo no propuso títulos: prueba otra vez")
    result = {"slug": slug, "channel": channel, "youtubeId": entry["id"], "title": entry["title"],
              "at": datetime.now().isoformat(timespec="seconds"),
              **{k: data.get(k) for k in ("views", "usual", "ratio", "age")}, "ctr": own.get("ctr"), "usualCtr": own.get("usualCtr"),
              "cause": said.get("cause") if said.get("cause") in CAUSES else "no se sabe", "diagnosis": str(said.get("diagnosis") or "")[:800],
              "titles": titles, "thumbnails": [str(t).strip()[:2500] for t in said.get("thumbnails") or [] if str(t).strip()][:2]}
    porque._write(ctx.out_dir / FILE, result)
    return result


def check(root: Path, slug: str, *, send: Any = None, **kw: Any) -> dict[str, Any] | None:
    """From the watcher, for a video that has just reached a checkpoint."""

    from . import notify

    if not needs(root, slug, RunContext.create("_analitica", root=root).section("analitica")):
        return None
    result = propose(root, slug, **kw)
    ctx = RunContext.create(slug, root=root)
    count = lambda n: f"{int(n or 0):,}".replace(",", ".")  # noqa: E731
    text = (f"Lleva {count(result['views'])} visitas a las {round(result['age'])} h; lo normal del canal: {count(result['usual'])}.\n"
            f"{result['diagnosis']}\n\nTítulos para probar:\n" + "\n".join(f"• {t}" for t in result["titles"])
            + f"\n\nLos prompts de miniatura, en el vídeo: {notify.studio_link(ctx, 'video/' + slug)}"
            + f"\nCambiarlo: https://studio.youtube.com/video/{result['youtubeId']}/edit")
    (send or notify.send)(ctx, f"🛟 Por debajo de lo normal · {result['title']}", text)
    return result
