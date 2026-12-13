"""Compare another model with the one that made finished videos, on the very same inputs — before switching the
judge (vision) or the planner to it:

    python -m pipeline.comparar_modelos <modelo> <vídeo> [<vídeo>…] [--hojas 40] [--planner 10] [--si]

Vision: the sheets the judge already judged (work/<vídeo>/judge/<plano>.jpg and the .json next to each one: what it
was asked and answered) go to <modelo> with the same instructions. Planner: the planner requests of each video
that are in cache/llm/ (the same instructions and sentences) are asked again to <modelo>, with the planner's
current settings (thinking off, effort low).

Without --si nothing is asked: it counts what would be sent and says roughly what it would cost. With --si it asks,
and writes out/_comparar/<modelo>/informe.md and desacuerdos.html (every disagreement with its sheet, both answers
and buttons to mark who is right). The % of agreement and the real cost per sheet, per frame and per request of
each model come from costs.json: the old model's from the video's own, the new one's from this run.

The videos and their caches stay as they were: the new answers, their costs and the lessons the judge reads live
under out/_comparar/<modelo>/trabajo/, never in work/<vídeo>/ or cache/.
"""

from __future__ import annotations

import base64
import copy
import html
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from .context import PROJECT_ROOT, RunContext

PLANNER_STAGE = "planner"
VISION_STAGE = "judge"


def scratch_context(ctx: RunContext, base: Path) -> RunContext:
    """The same video and config with work/ and cache/ moved to `base`: what the comparison asks and spends never
    lands in the video's costs.json or the shared caches. The judge's frozen lessons are copied so the prompt is
    the one the video's judge used."""

    config = copy.deepcopy(ctx.config)
    config.setdefault("paths", {})
    config["paths"] = {**config["paths"], "work": str(base / "work"), "cache": str(base / "cache")}
    lessons = ctx.cache_dir / "judge" / "_lecciones"
    if lessons.is_dir() and not (base / "cache" / "judge" / "_lecciones").is_dir():
        shutil.copytree(lessons, base / "cache" / "judge" / "_lecciones")
    scratch = RunContext(slug=ctx.slug, root=ctx.root, config=config)
    scratch.work_dir.mkdir(parents=True, exist_ok=True)
    return scratch


# ---- what was decided before ----------------------------------------------------------------------------------------

def sheets(ctx: RunContext, limit: int) -> list[dict[str, Any]]:
    """The judge's saved sheets of a video: [{sheet, json, jpg, saved}] (at most `limit`)."""

    found = []
    for path in sorted((ctx.work_dir / "judge").glob("*.json"))[:limit]:
        try:
            saved = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if path.with_suffix(".jpg").is_file() and saved.get("letters"):
            found.append({"sheet": path.stem, "json": path, "jpg": path.with_suffix(".jpg"), "saved": saved})
    return found


def planner_requests(ctx: RunContext, limit: int) -> list[dict[str, Any]]:
    """The planner's cached requests for this video (cache/llm/: same title in the request), newest first."""

    try:
        title = json.loads((ctx.work_dir / "words.json").read_text("utf-8")).get("title") or ""
    except (OSError, ValueError):
        return []
    if not title:
        return []
    found = []
    for path in sorted((ctx.cache_dir / "llm").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            entry = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        request = entry.get("request") or {}
        if f"TÍTULO: {title}" in str(request.get("user") or "") and isinstance(entry.get("parsed"), dict):
            found.append({"request": request, "parsed": entry["parsed"], "path": path})
        if len(found) >= limit:
            break
    return found


# ---- agreement ------------------------------------------------------------------------------------------------------

def vision_agreement(old: dict[str, Any], new: dict[str, Any]) -> dict[str, bool]:
    a, b = list(old.get("ranking") or []), list(new.get("ranking") or [])
    return {"sameFirst": (a[:1] == b[:1]), "sameAccept": bool(a) == bool(b), "sameSet": set(a) == set(b)}


def _leaves(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, inner in value.items():
            out.update(_leaves(inner, f"{prefix}.{key}" if prefix else str(key)))
        return out
    if isinstance(value, list):
        out = {}
        for i, inner in enumerate(value):
            out.update(_leaves(inner, f"{prefix}[{i}]"))
        return out
    return {prefix: value}


def planner_agreement(old: dict[str, Any], new: dict[str, Any]) -> float:
    """Shots (by id): the share with the same type. Anything else: the share of equal values, field by field."""

    def by_id(data: dict[str, Any]) -> dict[str, Any]:
        return {str(s.get("id")): s for s in data.get("shots") or [] if isinstance(s, dict) and s.get("id")}

    a, b = by_id(old), by_id(new)
    if a:
        return sum(1 for k, s in a.items() if k in b and b[k].get("type") == s.get("type")) / len(a)
    la, lb = _leaves(old), _leaves(new)
    keys = set(la) | set(lb)
    return sum(1 for k in keys if la.get(k) == lb.get(k)) / len(keys) if keys else 1.0


# ---- cost -----------------------------------------------------------------------------------------------------------

def _entries(work_dir: Path) -> list[dict[str, Any]]:
    try:
        return json.loads((work_dir / "costs.json").read_text("utf-8")).get("entries") or []
    except (OSError, ValueError, AttributeError):
        return []


def spent(work_dir: Path, stage: str, only_model: str | None = None) -> tuple[float, int, set[str]]:
    """(dollars, requests, models) of `stage` in a costs.json; models marked «sin precio» count, at 0."""

    usd, calls, models = 0.0, 0, set()
    for entry in _entries(work_dir):
        operation = str(entry.get("operation") or "")
        name = operation.split(" ")[0]
        if entry.get("stage") != stage or (only_model and name != only_model):
            continue
        usd += float(entry.get("usd") or 0)
        calls += 1
        models.add(operation)
    return usd, calls, models


def estimate(n_sheets: int, n_planner: int, prices: dict[str, Any] | None, *, pixels: float = 1600 * 900,
             instructions_chars: int = 6000, planner_in_chars: int = 24000, planner_out_tokens: int = 3000) -> float:
    """A rough figure before anything is asked: a sheet ≈ its pixels / 750 tokens (at most ~1600), the instructions
    ≈ chars / 4, ~500 tokens of verdict; a planner request ≈ chars / 4 in and ~3000 out. No price: 0."""

    if not prices:
        return 0.0
    image = min(1600.0, pixels / 750)
    vision_in = image + instructions_chars / 4 + 300
    per_sheet = (vision_in * float(prices["input"]) + 500 * float(prices["output"])) / 1e6
    per_request = (planner_in_chars / 4 * float(prices["input"]) + planner_out_tokens * float(prices["output"])) / 1e6
    return n_sheets * per_sheet + n_planner * per_request


# ---- run ------------------------------------------------------------------------------------------------------------

def run(root: Path, model: str, slugs: list[str], *, max_sheets: int = 40, max_planner: int = 10,
        go: bool = False) -> dict[str, Any]:
    from . import claude, judge
    from .schemas import ShotsFile

    base = root / "out" / "_comparar" / model / "trabajo"
    report: dict[str, Any] = {"model": model, "videos": [], "vision": [], "planner": [], "asked": go}
    pending_sheets = pending_planner = 0
    pixels: list[float] = []
    for slug in slugs:
        ctx = RunContext.create(slug, root=root)
        found, requests = sheets(ctx, max_sheets), planner_requests(ctx, max_planner)
        pending_sheets += len(found)
        pending_planner += len(requests)
        for item in found[:3]:
            import cv2

            image = cv2.imread(str(item["jpg"]))
            if image is not None:
                pixels.append(float(image.shape[0] * image.shape[1]))
        report["videos"].append({"slug": slug, "sheets": len(found), "planner": len(requests)})
        if not go:
            continue
        scratch = scratch_context(ctx, base)
        scratch.config.setdefault("judge", {})["_model_override"] = model
        try:
            shots = {s.id: s for s in ShotsFile.model_validate(ctx.read_json("shots.json")).shots}
        except Exception:
            shots = {}
        for item in found:
            import cv2

            saved, shot, sheet = item["saved"], shots.get(str(item["saved"].get("shotId"))), cv2.imread(str(item["jpg"]))
            if shot is None or sheet is None:
                continue
            try:
                new = judge.call_judge(scratch, shot, sheet, str(saved["letters"]), str(saved.get("topic") or ""),
                                       bool(saved.get("hook")), str(saved.get("subject") or ""),
                                       str(saved.get("sources") or ""))
            except Exception as error:                     # one failed sheet: written down, the rest go on
                new = {"ranking": [], "reason": f"ERROR: {type(error).__name__}: {str(error)[:200]}", "error": True}
            old = saved.get("verdict") or {}
            report["vision"].append({"slug": slug, "sheet": item["sheet"], "text": shot.text, "jpg": str(item["jpg"]),
                                     "letters": saved["letters"], "old": old, "new": new,
                                     **vision_agreement(old, new)})
        section = scratch.section("planner")
        cfg = {**{k: v for k, v in section.items() if k != "usd_per_mtok"},
               "usd_per_mtok": section.get("claude_usd_per_mtok"), "model": model}
        for item in requests:
            request = item["request"]
            try:
                new, _ = claude.ask_json(scratch, stage=PLANNER_STAGE, system=str(request.get("system") or ""),
                                         content=str(request.get("user") or ""), cfg=cfg,
                                         max_tokens=max(int(cfg.get("claude_max_tokens", 4000)),
                                                        int(request.get("max_tokens") or 4000)))
            except Exception as error:
                new = {"error": f"{type(error).__name__}: {str(error)[:200]}"}
            report["planner"].append({"slug": slug, "old_model": request.get("model"), "old": item["parsed"],
                                      "new": new, "agreement": planner_agreement(item["parsed"], new)})
    prices = None
    if slugs:
        prices = claude.prices_for(RunContext.create(slugs[0], root=root), model)
    report["estimate"] = estimate(pending_sheets, pending_planner, prices,
                                  pixels=sum(pixels) / len(pixels) if pixels else 1600 * 900)
    report["pending"] = {"sheets": pending_sheets, "planner": pending_planner, "priced": prices is not None}
    report["costs"] = costs(root, model, slugs, base, report)
    return report


def costs(root: Path, model: str, slugs: list[str], base: Path, report: dict[str, Any]) -> dict[str, Any]:
    """The real cost per sheet, per frame and per planner request of the old model(s) (the videos' costs.json) and
    of `model` (this run's)."""

    out: dict[str, Any] = {}
    per_candidate = 3
    if slugs:
        per_candidate = int(RunContext.create(slugs[0], root=root).section("judge").get("frames_per_candidate", 3))
    frames = sum(len(str(row["letters"])) * per_candidate for row in report["vision"])
    for who, stage in (("vision", VISION_STAGE), ("planner", PLANNER_STAGE)):
        old_usd = old_calls = new_usd = new_calls = 0.0
        old_models: set[str] = set()
        for slug in slugs:
            ctx = RunContext.create(slug, root=root)
            usd, calls, models = spent(ctx.work_dir, stage)          # the video's own: all from before
            old_usd, old_calls = old_usd + usd, old_calls + calls
            old_models |= models
            usd, calls, _ = spent(base / "work" / slug, stage, only_model=model)
            new_usd, new_calls = new_usd + usd, new_calls + calls
        out[who] = {"old_models": sorted(old_models), "old_per_call": old_usd / old_calls if old_calls else None,
                    "new_per_call": new_usd / new_calls if new_calls else None, "new_total": new_usd,
                    "new_calls": int(new_calls)}
    rows = len(report["vision"]) or 1
    if out["vision"]["new_per_call"] is not None and frames:
        out["vision"]["new_per_frame"] = out["vision"]["new_total"] / frames
    if out["vision"]["old_per_call"] is not None and frames:
        out["vision"]["old_per_frame"] = out["vision"]["old_per_call"] * rows / frames
    return out


# ---- reports --------------------------------------------------------------------------------------------------------

def _money(value: float | None) -> str:
    return "—" if value is None else f"{value:.5f} $"


def markdown(report: dict[str, Any]) -> str:
    model = report["model"]
    lines = [f"# {model} frente al modelo con que se hicieron los vídeos", ""]
    for video in report["videos"]:
        lines.append(f"- {video['slug']}: {video['sheets']} hojas del juez · {video['planner']} peticiones del planner")
    pending = report["pending"]
    lines += ["", f"Coste estimado de pedirlo todo a {model}: ~{report['estimate']:.3f} $"
              + ("" if pending["priced"] else " (sin precio en config.yaml: estimación imposible)")]
    if not report["asked"]:
        lines += ["", "No se ha pedido nada (falta --si)."]
        return "\n".join(lines) + "\n"
    vision, planner, costs_ = report["vision"], report["planner"], report["costs"]
    share = lambda rows, key: f"{100 * sum(1 for r in rows if r[key]) / len(rows):.0f} %" if rows else "—"   # noqa: E731
    lines += ["", "## Juez (visión)", "",
              f"- Hojas comparadas: {len(vision)} · con error: {sum(1 for r in vision if r['new'].get('error'))}",
              f"- Misma primera elección: {share(vision, 'sameFirst')}",
              f"- Mismo «acepta / lo rechaza todo»: {share(vision, 'sameAccept')}",
              f"- Mismas opciones aceptadas: {share(vision, 'sameSet')}",
              f"- Coste por hoja: antes {_money(costs_['vision']['old_per_call'])} "
              f"({', '.join(costs_['vision']['old_models']) or 'sin datos'}) · {model} {_money(costs_['vision']['new_per_call'])}",
              f"- Coste por fotograma: antes {_money(costs_['vision'].get('old_per_frame'))} · "
              f"{model} {_money(costs_['vision'].get('new_per_frame'))}",
              "", "## Planner", ""]
    if planner:
        mean = sum(r["agreement"] for r in planner) / len(planner)
        lines += [f"- Peticiones comparadas: {len(planner)} · coincidencia media: {100 * mean:.0f} %",
                  f"- Coste por petición: antes {_money(costs_['planner']['old_per_call'])} "
                  f"({', '.join(costs_['planner']['old_models']) or 'sin datos'}) · {model} "
                  f"{_money(costs_['planner']['new_per_call'])}"]
    else:
        lines.append("- Sin peticiones del planner de estos vídeos en cache/llm/.")
    lines += ["", f"Total gastado ahora: {costs_['vision']['new_total'] + costs_['planner']['new_total']:.4f} $",
              "", "Los desacuerdos, con su hoja, en desacuerdos.html (marca quién acierta)."]
    return "\n".join(lines) + "\n"


def disagreements_html(report: dict[str, Any]) -> str:
    """One self-contained page: each sheet where the two disagree, in base64, with both answers and buttons to mark
    who is right (kept in this browser; «Descargar marcas» saves them as JSON)."""

    model = html.escape(report["model"])
    cards = []
    for n, row in enumerate(r for r in report["vision"] if not r["sameFirst"] or not r["sameAccept"]):
        try:
            image = base64.b64encode(Path(row["jpg"]).read_bytes()).decode()
        except OSError:
            image = ""
        old, new = row["old"], row["new"]
        key = html.escape(f"{row['slug']}/{row['sheet']}")
        answer = lambda v: html.escape(f"{''.join(v.get('ranking') or []) or 'rechaza todo'} — {v.get('reason') or ''}")  # noqa: E731
        buttons = "".join(f'<label><input type="radio" name="m{n}" value="{v}" data-key="{key}"> {t}</label>'
                          for v, t in (("antes", "Acierta el de antes"), ("nuevo", f"Acierta {model}"),
                                       ("los dos", "Los dos valen"), ("ninguno", "Ninguno")))
        cards.append(f"""<section class="card"><h2>{key}</h2><p class="text">{html.escape(row['text'])}</p>
<img alt="hoja {key}" src="data:image/jpeg;base64,{image}">
<div class="answers"><p><b>Antes:</b> {answer(old)}</p><p><b>{model}:</b> {answer(new)}</p></div>
<div class="mark">{buttons}</div></section>""")
    for n, row in enumerate(r for r in report["planner"] if r["agreement"] < 1):
        key = html.escape(f"{row['slug']}/planner-{n + 1}")
        old = html.escape(json.dumps(row["old"], ensure_ascii=False, indent=1)[:4000])
        new = html.escape(json.dumps(row["new"], ensure_ascii=False, indent=1)[:4000])
        buttons = "".join(f'<label><input type="radio" name="p{n}" value="{v}" data-key="{key}"> {t}</label>'
                          for v, t in (("antes", "Mejor el de antes"), ("nuevo", f"Mejor {model}"),
                                       ("los dos", "Igual de bien"), ("ninguno", "Los dos mal")))
        cards.append(f"""<section class="card"><h2>{key} · {100 * row['agreement']:.0f} % igual</h2>
<div class="cols"><pre>{old}</pre><pre>{new}</pre></div><div class="mark">{buttons}</div></section>""")
    body = "\n".join(cards) or "<p>Sin desacuerdos.</p>"
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Desacuerdos de modelos</title><style>
:root{{--bg:#fafafa;--card:#fff;--ink:#1d1d1f;--muted:#666;--line:#ddd}}
@media (prefers-color-scheme: dark){{:root{{--bg:#151517;--card:#1f1f22;--ink:#eee;--muted:#aaa;--line:#333}}}}
body{{background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,sans-serif;margin:0 auto;max-width:1100px;padding:16px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 16px;margin:16px 0}}
h2{{font-size:15px;margin:0 0 6px}} .text{{color:var(--muted)}} img{{max-width:100%;border-radius:4px}}
.mark label{{margin-right:14px;white-space:nowrap}} .cols{{display:grid;grid-template-columns:1fr 1fr;gap:8px}}
pre{{white-space:pre-wrap;font-size:12px;max-height:320px;overflow:auto;border:1px solid var(--line);padding:6px}}
@media (max-width:640px){{.cols{{grid-template-columns:1fr}}}}
</style></head><body><h1>Desacuerdos: antes frente a {model}</h1>
<p><button id="save">Descargar marcas</button> <span id="count"></span></p>
{body}
<script>
const KEY = "comparar-{model}";
let marks = {{}};
try {{ marks = JSON.parse(localStorage.getItem(KEY) || "{{}}"); }} catch (e) {{ marks = {{}}; }}
const show = () => document.getElementById("count").textContent = Object.keys(marks).length + " marcadas";
document.querySelectorAll("input[type=radio]").forEach(input => {{
  if (marks[input.dataset.key] === input.value) input.checked = true;
  input.addEventListener("change", () => {{
    marks[input.dataset.key] = input.value;
    try {{ localStorage.setItem(KEY, JSON.stringify(marks)); }} catch (e) {{}}
    show();
  }});
}});
document.getElementById("save").addEventListener("click", () => {{
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(marks, null, 1)], {{type: "application/json"}}));
  link.download = "marcas-{model}.json"; link.click();
}});
show();
</script></body></html>
"""


def main(argv: list[str]) -> None:
    args, options = [a for a in argv if not a.startswith("--")], [a for a in argv if a.startswith("--")]
    if len(args) < 2:
        raise SystemExit("Uso: python -m pipeline.comparar_modelos <modelo> <vídeo> [<vídeo>…] "
                         "[--hojas 40] [--planner 10] [--si]")

    def number(name: str, default: int) -> int:
        for i, a in enumerate(argv):
            if a == f"--{name}" and i + 1 < len(argv):
                return int(argv[i + 1])
            if a.startswith(f"--{name}="):
                return int(a.split("=", 1)[1])
        return default

    numbers = {argv[i + 1] for i, a in enumerate(argv[:-1]) if a in ("--hojas", "--planner")}
    model, slugs = args[0], [a for a in args[1:] if a not in numbers]
    report = run(PROJECT_ROOT, model, slugs, max_sheets=number("hojas", 40), max_planner=number("planner", 10),
                 go="--si" in options)
    text = markdown(report)
    print(text)
    if report["asked"]:
        folder = PROJECT_ROOT / "out" / "_comparar" / model
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "informe.md").write_text(text, encoding="utf-8")
        (folder / "desacuerdos.html").write_text(disagreements_html(report), encoding="utf-8")
        print(f"→ {folder / 'informe.md'} y {folder / 'desacuerdos.html'}")


if __name__ == "__main__":
    main(sys.argv[1:])
