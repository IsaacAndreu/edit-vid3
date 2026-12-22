"""The test copy: a finished video made again with today's engine, to compare the two edits of ONE script and voice.

    python main.py --prueba <vídeo hecho>             (or its page in the studio → «Copia de prueba»)
    python main.py --informe-prueba <vídeo>-prueba    (or the copy's page → «Comparar con el original»)

The copy is materiales/<…>/<vídeo>-prueba/, with the same script, voice, title and settings, and `prueba: {de: …}`
in its config.yaml. It never leaves the server: no upload, no dubs, no Shorts, no thumbnails; it is not in the calendar
or in a compilation, and it is not taken for the original by its title. The clips the original used are free for it
(judge.avoid_other_videos would forbid it the good ones), and the ones it uses are not counted as used.

The report runs the same reviewer, with the same model, over both finished videos. A handful of flagged shots is
noise, and the internet of the day changes the footage too: the numbers help, watching both decides.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

import yaml

from .context import RunContext, find_video, load_config, safe_name

SUFFIX = "-prueba"
REPORT = "prueba.json"
WRONG = ("no_tiene_que_ver", "persona_equivocada", "dibujo_animado", "texto_marca_agua", "roto")
REPEATS = ("repetido", "toma_repetida")
# what the original left behind that is not the video itself: dubs, scripts and voices in other languages
_LEAVE = ("guion-*.txt", "titulo-*.txt", "voz-*", "adaptacion-*", "*.error", "*.subiendo")


def original(root: Path, slug: str) -> str:
    """The video this one is a test copy of ('' = it is an ordinary video)."""

    path = find_video(root, slug) / "config.yaml"
    try:
        value = (load_config(path) if path.is_file() else {}).get("prueba")
    except Exception:                  # a config that does not read: the other checks say so
        value = None
    return str(value.get("de") or "") if isinstance(value, dict) else ""


def is_copy(root: Path, slug: str) -> bool:
    """Its own config says so. By its name only when its folder is gone (a deleted copy leaves its finished video in
    out/): a video of yours that happens to be called «…-prueba» is uploaded as always."""

    return bool(original(root, slug)) or (slug.endswith(SUFFIX) and not find_video(root, slug).is_dir())


# paid extras a copy has no use for (the dubs are refused in pipeline/doblaje.py)
_WITHOUT = {"shorts": {"enabled": False}, "miniaturas": {"enabled": False, "ia": False}}


def create(root: Path, slug: str) -> dict[str, Any]:
    """The copy of a finished video, ready for the queue."""

    from . import stickman
    from .atlas_guion import is_atlas_folder
    from .context import deep_merge
    from .housekeeping import REMOVED, is_done

    safe_name(slug)
    if is_copy(root, slug):
        raise ValueError(f"{slug} ya es una copia de prueba")
    source = find_video(root, slug)
    if not (source / "guion.txt").is_file() or not (source / "voz.mp3").is_file():
        raise ValueError(f"{slug}: faltan guion.txt o voz.mp3 en su carpeta")
    if not is_done(root, slug) or (root / "out" / slug / REMOVED).is_file() \
            or not (root / "work" / slug / "timeline.json").is_file():
        raise ValueError(f"{slug} no está terminado o ya se borraron sus archivos: no habría con qué comparar")
    if any(part.startswith(("_", ".")) for part in source.relative_to(root / "materiales").parts):
        raise ValueError(f"{slug} está quitado de la lista (materiales/_hechos): su copia no entraría en la cola")
    path = source / "config.yaml"
    config = load_config(path) if path.is_file() else {}
    ctx = RunContext.create(slug, root=root)
    if (config.get("dub") or {}).get("of") or (config.get("shorts") or {}).get("of") or config.get("compilation") \
            or is_atlas_folder(source, ctx.config) or stickman.drawn(ctx):
        raise ValueError(f"{slug} es un doblaje, un Short, una compilación, un Atlas o un vídeo dibujado: elige un vídeo largo con metraje")
    name = slug + SUFFIX
    target = source.parent / name
    if find_video(root, name).exists() or (root / "out" / name).exists() or (root / "work" / name).exists():
        raise ValueError(f"Ya existe {name}")
    # built aside and renamed at the end: the queue never sees half a folder
    building = source.parent / f".{name}"
    if building.exists():
        shutil.rmtree(building)
    shutil.copytree(source, building, ignore=lambda folder, names: {
        n for n in names if n.startswith(".") or (Path(folder) == source and any(Path(n).match(p) for p in _LEAVE))})
    merged = deep_merge(config, {**_WITHOUT, "prueba": {"de": slug}})
    (building / "config.yaml").write_text(yaml.safe_dump(merged, allow_unicode=True, sort_keys=False), encoding="utf-8")
    building.replace(target)
    return {"ok": True, "video": name, "original": slug}


# --- the comparison ----------------------------------------------------------------------------------------------

def measure(result: dict[str, Any]) -> dict[str, Any]:
    """A reviewer's result in the numbers that answer «¿se repite?» and «¿es lo que se dice?»."""

    counts: dict[str, int] = {}
    for row in result.get("flagged") or []:
        counts[row["problem"]] = counts.get(row["problem"], 0) + 1
    shots = int(result.get("shots") or 0)
    per100 = lambda names: round(100 * sum(counts.get(n, 0) for n in names) / shots, 1) if shots else None   # noqa: E731
    return {"shots": shots, "repeats": per100(REPEATS), "wrong": per100(WRONG), "borrowed": per100(("hueco_tapado",)),
            "asText": result.get("asText"), "counts": counts, "stopped": bool(result.get("stoppedAtBudget")),
            "unread": len(result.get("unreadable") or [])}


def report(root: Path, copy: str, review: Any = None, max_usd: float = 2.0) -> dict[str, Any]:
    """Both videos through the same reviewer → out/<copy>/prueba.json and prueba.md."""

    from .costs import total_cost
    from .housekeeping import is_done

    slug = original(root, copy)
    if not slug:
        raise ValueError(f"{copy} no es una copia de prueba")
    if not is_done(root, copy):
        raise ValueError(f"{copy} aún no está terminado")
    if review is None:
        from .revisor import review
    spent = {name: round(total_cost(RunContext.create(name, root=root)), 2) for name in (slug, copy)}   # before paying this
    model = RunContext.create(copy, root=root).section("revisor").get("model")     # one judge for both
    old, new = (measure(review(root, name, model, max_usd)) for name in (slug, copy))
    rows = [{"label": label, "original": old[key], "copy": new[key],
             "better": None if None in (old[key], new[key]) or old[key] == new[key] else new[key] < old[key]}
            for label, key in (("Imágenes repetidas (por 100 planos)", "repeats"),
                               ("Planos que no encajan o con defectos (por 100)", "wrong"),
                               ("Huecos tapados con otro clip (por 100)", "borrowed"),
                               ("Planos que se quedaron en texto", "asText"))]
    notes = []
    for name, m in ((slug, old), (copy, new)):
        if m["stopped"] or m["unread"]:
            notes.append(f"{name}: revisión incompleta" + (" (llegó al tope de gasto)" if m["stopped"] else "")
                         + (f" ({m['unread']} planos sin poder leer)" if m["unread"] else "") + "; compara con cuidado.")
    notes.append("Son dos vídeos: una diferencia de 1 o 2 planos por cada 100 no dice nada. Míralos enteros antes de decidir.")
    result = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "original": slug, "copy": copy, "rows": rows, "notes": notes,
              "usd": {"original": spent[slug], "copy": spent[copy]},
              "detail": {"original": old, "copy": new}}
    out = root / "out" / copy
    (out / REPORT).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "prueba.md").write_text(markdown(result), encoding="utf-8")
    return result


def markdown(result: dict[str, Any]) -> str:
    show = lambda x: "—" if x is None else str(x).replace(".", ",")            # noqa: E731
    lines = [f"# {result['copy']} frente a {result['original']}", "", "| | Original | Motor nuevo | |", "|---|---|---|---|"]
    for row in result["rows"]:
        mark = "" if row["better"] is None else "mejor" if row["better"] else "peor"
        lines.append(f"| {row['label']} | {show(row['original'])} | {show(row['copy'])} | {mark} |")
    lines.append(f"| Gasto apuntado ($) | {show(result['usd']['original'])} | {show(result['usd']['copy'])} | |")
    return "\n".join([*lines, "", *[f"- {n}" for n in result["notes"]]]) + "\n"


def state(root: Path, slug: str) -> dict[str, Any]:
    """What the video's page shows."""

    from .housekeeping import is_done

    of = original(root, slug)
    copy = slug if of else slug + SUFFIX
    try:
        found = json.loads((root / "out" / copy / REPORT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found = None
    return {"of": of, "copy": copy if of or find_video(root, copy).is_dir() else "", "done": is_done(root, copy), "report": found}
