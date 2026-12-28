"""Stage 9 — quality gate before rendering: out/<slug>/qa/, manifest.json, creditos.txt.

Checks the final plan (timeline + the media files on disk) and writes:
- qa/contact-sheet.jpg — one tile per shot, in order, flagged tiles framed in red/amber;
- qa/report.md — low-score shots, third-party clips over 5 s (must be 0), repeated
  fragments, shots without credit, share per source, API spend;
- qa/qa.json — the same, machine-readable;
- manifest.json — provenance of every shot (URL, channel, timestamps, scores, decision);
- creditos.txt — third-party sources, ready to paste into the YouTube description;
- youtube.txt — title, description, chapters with timestamps, credits and tags for YouTube Studio.

Blockers (third-party clip > 5 s, third-party media without credit, missing file or a
timeline that does not match the narration) stop the pipeline: the render never starts.
"""

from __future__ import annotations

import json
import math
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .analysis import detectors as det
from .context import RunContext
from . import library, publish
from .costs import COSTS_FILE
from .judge import register_used
from . import tope
from .schemas import ColdOpenFile, FallbackFile, SelectionFile, ShotsFile, Timeline
from .timeline import past_the_end


STAGE = "qa"
THIRD_PARTY = {"youtube"}
FREE_IMAGES = {"wikimedia", "openverse", "pixabay"}


class QABlocked(RuntimeError):
    """The plan breaks a non-negotiable rule; the render must not start."""


def category(source: str) -> str:
    if source in THIRD_PARTY:
        return "terceros (YouTube)"
    if source in FREE_IMAGES:
        return "imágenes libres"
    if source == "web":
        return "fotos web"
    if source == "pexels":
        return "Pexels"
    if source == "generated":
        return "generado"
    return source


def clip_seconds(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(result.stdout.strip() or 0)


def middle_frame(path: Path, kind: str) -> np.ndarray | None:
    if kind == "image":
        return cv2.imread(str(path))
    capture = cv2.VideoCapture(str(path))
    count = capture.get(cv2.CAP_PROP_FRAME_COUNT) or 1
    capture.set(cv2.CAP_PROP_POS_FRAMES, count // 2)
    ok, frame = capture.read()
    capture.release()
    return frame if ok else None


def mmss(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def inputs(ctx: RunContext) -> list:
    return [ctx.work_dir / "timeline.json", ctx.work_dir / "selection.json", ctx.work_dir / "fallback.json",
            ctx.work_dir / "coldopen.json",
            ctx.work_dir / "media" / "_ingest.json"]


def clip_limit(ctx: Any, shot: Any, cap: float) -> float:
    """How long one third-party clip may run on screen: the channel's cap; a clip with its own sound (cold open,
    quote) up to 15 s; the opening up to what it was chosen with, apertura.max_seconds (20) — newgym5: a 17 s
    opening, valid where it was picked, blocked the render against a stricter 15 s here."""

    if not shot.coldOpen:
        return cap
    from .apertura import longest as opening_seconds

    return max(15.0, cap, opening_seconds(ctx) if shot.id == "apertura" else 0.0)


def same_file_runs(shots: list, fps: int) -> list[tuple[str, str, str, float]]:
    """Runs of two or more shots in a row showing the same file: (src, first shot, last shot, seconds on screen)."""

    runs: list[tuple[str, str, str, float]] = []
    current: list = []
    for shot in [*shots, None]:
        src = shot.media.src if shot is not None and shot.media is not None else None
        if current and src == current[0].media.src:
            current.append(shot)
            continue
        if len(current) >= 2:
            seconds = sum(s.durationInFrames * float(s.media.rate or 1.0) for s in current) / fps
            runs.append((current[0].media.src, current[0].id, current[-1].id, round(seconds, 2)))
        current = [shot] if src else []
    return runs


def empty_spans(timeline: Timeline) -> list[tuple[str, float]]:
    """(shot id, seconds) of every footage shot that shows nothing: no media of its own and the longest stretch of it
    no graphic (board, card, chart) covers."""

    groups = [(g.from_, g.from_ + g.durationInFrames) for g in timeline.groups]
    out = []
    for shot in timeline.shots:
        if shot.type != "broll" or shot.media is not None or shot.groupId:
            continue
        start, end = shot.from_, shot.from_ + shot.durationInFrames
        cuts = sorted((max(a, start), min(b, end)) for a, b in groups if a < end and start < b)
        gap, at = 0, start
        for a, b in cuts:
            gap = max(gap, a - at)
            at = max(at, b)
        gap = max(gap, end - at)
        if gap > 0:
            out.append((shot.id, round(gap / timeline.fps, 2)))
    return out


def run(ctx: RunContext) -> None:
    cfg = ctx.section("qa")
    qa_dir = ctx.out_dir / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    timeline = Timeline.model_validate(ctx.read_json("timeline.json"))
    selections = {s.shotId: s for s in SelectionFile.model_validate(ctx.read_json("selection.json")).selections}
    fallback = {i.shotId: i for i in FallbackFile.model_validate(ctx.read_json("fallback.json")).items}
    ingest = {m["shotId"]: m for m in ctx.read_json("media/_ingest.json")["media"]}
    cold = {}
    if (ctx.work_dir / "coldopen.json").is_file():
        opening = ColdOpenFile.model_validate(ctx.read_json("coldopen.json"))
        cold = {str((ctx.root / c.path).relative_to(ctx.work_dir)): c for c in [*opening.clips, *opening.moments]}
    fps = timeline.fps

    def _in_work(path: str) -> str:
        try:
            return str((ctx.root / path).resolve().relative_to(ctx.work_dir.resolve())).replace("\\", "/")
        except ValueError:
            return path

    owners: dict[str, str] = {}               # media file (relative to work/<slug>) → the shot that chose it
    for shot_id, media in ingest.items():
        owners.setdefault(_in_work(str(media.get("path") or "")), shot_id)
    for shot_id, item in fallback.items():
        owners.setdefault(_in_work(item.path), shot_id)

    blockers: list[str] = []
    warnings: list[str] = []
    rows: list[dict[str, Any]] = []   # manifest entries

    # --- per-shot facts ------------------------------------------------------------------
    for shot in timeline.shots:
        start_s, end_s = shot.from_ / fps, (shot.from_ + shot.durationInFrames) / fps
        entry: dict[str, Any] = {
            "shotId": shot.id, "type": shot.type, "start": round(start_s, 3), "end": round(end_s, 3),
            "text": shot.text, "chapterTitle": shot.chapterTitle,
        }
        if shot.media is None:
            rows.append(entry)
            continue
        path = ctx.work_dir / shot.media.src
        entry.update({"media": shot.media.src, "kind": shot.media.kind, "source": shot.media.source,
                      "credit": shot.media.credit, "category": category(shot.media.source)})
        if not path.is_file():
            blockers.append(f"{shot.id}: falta el fichero {shot.media.src}")
            rows.append(entry)
            continue
        if shot.media.kind == "video":
            seconds = clip_seconds(path)
            entry["clipSeconds"] = round(seconds, 3)
            # seconds of THEIR footage on screen: a chapter shot held for the chapter pause plays its clip slowed
            # down (rate < 1), so it shows no more of it than the file has (pati: 4.8 s + 0.5 s pause blocked the render)
            # The render plays the file from its start for exactly this long, so this is what counts; the file's
            # own length can run a little over (audio track or container padding: avion9 s202 «5.27 s» showed 5 s)
            shown = shot.durationInFrames / fps * float(shot.media.rate or 1.0)
            if past_the_end(shot, seconds, fps):     # a lent clip from its later seconds
                blockers.append(f"{shot.id}: pide {shot.media.start + shown:.2f} s de un clip de {seconds:.2f} s")
            cap = tope.seconds(ctx)                # content.max_third_party_seconds of this video
            limit = clip_limit(ctx, shot, cap)
            if shot.media.source in THIRD_PARTY and shown > limit + 1 / fps:
                blockers.append(f"{shot.id}: clip de terceros de {shown:.2f} s (máximo {limit:.0f} s)")
            elif shot.media.source in THIRD_PARTY and seconds > limit + 1:
                warnings.append(f"{shot.id}: el fichero dura {seconds:.2f} s (en pantalla solo {shown:.2f} s)")
        if shot.media.source not in ("generated", "propio") and not (shot.media.credit or "").startswith("Fuente: "):
            blockers.append(f"{shot.id}: material de terceros sin crédito")
        # provenance
        if shot.media.layout == "person":
            entry.update({"decidedBy": "people", "caption": shot.media.caption})
        elif shot.coldOpen and shot.media.src in cold:
            clip = cold[shot.media.src]
            entry.update({
                "decidedBy": "coldopen", "coldOpen": True, "withAudio": True, "candidateId": clip.candidateId,
                "url": clip.url, "title": clip.title, "channel": clip.channel, "sourceStart": clip.start,
                "sourceEnd": clip.end, "attribution": clip.attribution,
            })
        elif shot.id in ingest and shot.id not in fallback:
            selection = selections[shot.id]
            entry.update({
                "decidedBy": selection.decidedBy, "candidateId": selection.candidateId, "url": selection.url,
                "title": selection.title, "channel": selection.channel, "license": selection.license,
                "sourceStart": ingest[shot.id].get("start"), "sourceEnd": ingest[shot.id].get("end"),
                "score": selection.score, "attribution": selection.attribution,
            })
            if selection.judge:
                entry["judge"] = selection.judge.model_dump(exclude_none=True)
            if selection.master:
                entry["master"] = True
        elif shot.id in fallback:
            item = fallback[shot.id]
            entry.update({
                "decidedBy": f"fallback:{item.method}", "candidateId": item.candidateId, "url": item.url,
                "sourceStart": item.start, "sourceEnd": item.end, "fallbackReason": item.reason,
                "attribution": item.attribution, "score": item.clip,
            })
        else:
            # media this shot did not choose itself (decidedBy was null: «sin dato» in up to 119 shots of a video):
            # the clip of another shot it continues, or something the timeline put there — said which
            owner = owners.get(shot.media.src)
            entry["decidedBy"] = f"heredado:{owner}" if owner else f"otro:{shot.media.src.split('/')[0]}"
        frame = middle_frame(path, shot.media.kind)
        entry["_frame"] = frame
        entry["phash"] = det.phash(frame) if frame is not None else None
        rows.append(entry)

    # nothing on screen: a shot of footage with no clip, photo or graphic over it (newideas: blank screens at 0:36,
    # 1:36, 2:16… with only the small subtitle). Over `qa.max_empty_seconds` (1) the render does not start.
    for shot_id, seconds in empty_spans(timeline):
        if seconds > float(cfg.get("max_empty_seconds", 1.0)):
            blockers.append(f"{shot_id}: {seconds:.1f} s sin clip, foto ni gráfico (pantalla vacía). El montaje ya "
                            "pone una pizarra en cada hueco: si queda uno, algo se rompió. Para que salga igualmente: "
                            "`qa: {max_empty_seconds: 999}` en materiales/<vídeo>/config.yaml y reintentar")

    narration = round(float(ctx.read_json("words.json")["durationSeconds"]) * fps)
    if timeline.durationInFrames != (narration + timeline.audio.voiceFrom + sum(b for _, b in timeline.audio.voiceGaps)
                                     + timeline.endscreenFrames):
        blockers.append("La duración del timeline no coincide con la de la narración")

    # --- low scores -------------------------------------------------------------------------
    min_score = float(cfg.get("low_score", ctx.section("judge").get("min_score", 0.30)))
    low: list[str] = []
    for entry in rows:
        judge = entry.get("judge") or {}
        reasons = []
        if entry.get("score") is not None and entry["score"] < min_score and not judge:
            reasons.append(f"nota {entry['score']:.2f}")
        if judge and judge.get("confidence", 1) < float(cfg.get("low_confidence", 0.6)):
            reasons.append(f"juez poco seguro ({judge['confidence']:.2f})")
        if entry.get("source") == "generated":
            reasons.append("imagen generada")
        if reasons:
            entry["flag"] = "low"
            low.append(f"{entry['shotId']} ({mmss(entry['start'])}) — {', '.join(reasons)} — «{entry['text'][:60]}»")

    # the same file on screen in a row (a clip lent to the shot next to it): one long clip, whatever the shots say
    # (27-11: a 12 s clip and its 9 s neighbour, 21 s of one source with the cap at 12 — QA looked shot by shot)
    for src, first, last, seconds in same_file_runs(timeline.shots, fps):
        source = next((s.media.source for s in timeline.shots if s.media and s.media.src == src), "")
        if source in THIRD_PARTY and seconds > tope.seconds(ctx) + 1 / fps:
            blockers.append(f"{first}…{last}: el mismo clip {seconds:.1f} s seguidos (máximo {tope.seconds(ctx):.0f} s)")

    # --- repeats: same source with overlapping timestamps, or near-identical pictures --------
    repeats: list[str] = []
    media_rows = [e for e in rows if e.get("media")]
    compared = [e for e in media_rows if not e.get("coldOpen")]   # the cold open is a deliberate teaser
    for i, a in enumerate(compared):
        for b in compared[i + 1:]:
            same_source = a.get("candidateId") and a.get("candidateId") == b.get("candidateId")
            if same_source and a.get("sourceStart") is not None and b.get("sourceStart") is not None:
                overlap = a["sourceStart"] < b["sourceEnd"] and b["sourceStart"] < a["sourceEnd"]
            else:
                overlap = bool(same_source)
            close = a.get("phash") and b.get("phash") and det.hamming(a["phash"], b["phash"]) <= int(cfg.get("max_phash_distance", 6))
            if (same_source and not overlap and a.get("sourceEnd") is not None and b.get("sourceStart") is not None
                    and abs(float(b["sourceStart"]) - float(a["sourceEnd"])) < 0.6):
                close = False        # the action running on across a cut (judge.continuation): one excerpt, not a repeat
            if overlap or close:
                why = "mismo tramo de la misma fuente" if overlap else "imagen casi idéntica"
                repeats.append(f"{a['shotId']} ↔ {b['shotId']}: {why}")
                a.setdefault("flag", "repeat")
                b.setdefault("flag", "repeat")
    if repeats:
        warnings.append(f"{len(repeats)} posibles repeticiones")

    boards = [s.id for s in timeline.shots if s.media is None and s.type == "broll"]
    if boards:   # timeline.pizarra: nothing could fill them, they show their key words on the chalkboard
        warnings.append(f"{len(boards)} planos sin imagen, en pizarra: {', '.join(boards[:12])}")

    # --- shares, cost ---------------------------------------------------------------------------
    by_count = Counter(e["category"] for e in media_rows)
    by_time: Counter = Counter()
    for e in media_rows:
        by_time[e["category"]] += e["end"] - e["start"]
    footage_time = sum(by_time.values()) or 1
    costs = json.loads((ctx.work_dir / COSTS_FILE).read_text("utf-8")) if (ctx.work_dir / COSTS_FILE).is_file() else {"entries": []}
    spend: Counter = Counter()
    for item in (costs.get("entries") or []):
        spend[f"{item['stage']} · {item['operation']}"] += float(item.get("usd", 0))
    total_usd = sum(spend.values())

    # --- final review: one look at what will really be on screen (pipeline/revision.py) ------------------------
    from . import revision

    problems = revision.review(ctx, rows, ShotsFile.model_validate(ctx.read_json("shots.json")).context
                               if (ctx.work_dir / "shots.json").is_file() else "")
    if cfg.get("review", True):
        revision.write(ctx, problems, sum(1 for r in rows if r.get("_frame") is not None))
    for p in problems:
        next(r for r in rows if r["shotId"] == p["shotId"]).setdefault("flag", "low")
    if problems:
        warnings.append(f"{len(problems)} planos a revisar según la revisión final (qa/revision.md): "
                        + ", ".join(f"{mmss(p['start'])} {p['kind']}" for p in problems[:8]))

    # --- outputs ----------------------------------------------------------------------------
    sheet = contact_sheet(rows, timeline.shots, columns=int(cfg.get("columns", 14)))
    cv2.imwrite(str(qa_dir / "contact-sheet.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 82])
    from . import informe_planos

    try:                                  # out/<slug>/qa/planos.html: why each shot is what it is
        informe_planos.write(qa_dir / "planos.html", ctx.slug, rows)
    except Exception as error:            # a review aid: never blocks
        print(f"   Informe de planos no escrito: {str(error)[:120]}")
    manifest = [{k: v for k, v in e.items() if not k.startswith("_") and v is not None} for e in rows]
    (ctx.out_dir / "manifest.json").write_text(
        json.dumps({"slug": ctx.slug, "title": timeline.title, "fps": fps, "shots": manifest}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    credits = credits_text(rows)
    (ctx.out_dir / "creditos.txt").write_text(credits, encoding="utf-8")
    from .rights import write as rights_report

    warnings += rights_report(ctx, rows, timeline.durationInFrames / fps)     # out/<slug>/derechos.md
    datacheck = ctx.work_dir / "datacheck.json"
    if datacheck.is_file():                                                   # out/<slug>/datos-graficos.md
        dropped = [r for r in json.loads(datacheck.read_text("utf-8")).get("results", []) if r.get("verdict") == "wrong"]
        if dropped:
            warnings.append(f"{len(dropped)} gráficos quitados por datos erróneos (datos-graficos.md): corrige esas frases del guion")
    publish.write(ctx, timeline, rows)
    register_used(ctx, rows)
    library.remember(ctx, rows)
    status = "BLOQUEADO" if blockers else "OK"
    report = render_report(ctx.slug, timeline, status, blockers, warnings, low, repeats, by_count, by_time, footage_time,
                           spend, total_usd, rows)
    (qa_dir / "report.md").write_text(report, encoding="utf-8")
    (qa_dir / "qa.json").write_text(json.dumps({
        "status": status, "blockers": blockers, "warnings": warnings, "lowScore": low, "repeats": repeats,
        "overFiveSeconds": sum("máximo 5 s" in b for b in blockers),
        "withoutCredit": sum("sin crédito" in b for b in blockers),
        "shareByShots": dict(by_count), "shareBySeconds": {k: round(v / footage_time, 4) for k, v in by_time.items()},
        "costUsd": round(total_usd, 4),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"   QA {status}: {len(blockers)} bloqueos · {len(low)} planos flojos · {len(repeats)} repeticiones")
    print("   Reparto (tiempo en pantalla): " + ", ".join(f"{k} {v / footage_time:.0%}" for k, v in by_time.most_common()))
    print(f"   Coste acumulado: {total_usd:.3f} $ · informe: {(qa_dir / 'report.md').relative_to(ctx.root)}")
    if blockers:
        raise QABlocked("QA bloquea el render: " + " | ".join(blockers[:6]))


# --- helpers ---------------------------------------------------------------------------------


def contact_sheet(rows: list[dict[str, Any]], shots: list, columns: int = 14) -> np.ndarray:
    tile_w, tile_h, label_h = 256, 144, 22
    colours = {"low": (0, 170, 255), "repeat": (0, 0, 230)}  # BGR: amber, red
    tiles = []
    for entry, shot in zip(rows, shots):
        frame = entry.get("_frame")
        if frame is None:
            tile = np.full((tile_h, tile_w, 3), 26, np.uint8)
            title = (shot.text or "")[:30]
            cv2.putText(tile, "DATOS", (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 212, 255), 2)
            cv2.putText(tile, title, (10, 95), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (220, 220, 220), 1)
        else:
            tile = cv2.resize(frame, (tile_w, tile_h), interpolation=cv2.INTER_AREA)
        if entry.get("flag"):
            cv2.rectangle(tile, (0, 0), (tile_w - 1, tile_h - 1), colours[entry["flag"]], 5)
        label = np.zeros((label_h, tile_w, 3), np.uint8)
        text = f"{entry['shotId']} {mmss(entry['start'])} {shot.type[:5]} {(entry.get('source') or '')[:8]}"
        cv2.putText(label, text, (4, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1)
        tiles.append(np.vstack([tile, label]))
    while len(tiles) % columns:
        tiles.append(np.zeros_like(tiles[0]))
    return np.vstack([np.hstack(tiles[i : i + columns]) for i in range(0, len(tiles), columns)])


def credits_text(rows: list[dict[str, Any]]) -> str:
    """Grouped by source, in order of first appearance, with the times each one is used."""

    groups: dict[str, dict[str, Any]] = {}
    generated = 0
    for entry in rows:
        source = entry.get("source")
        if not source:
            continue
        if source == "generated":
            generated += 1
            continue
        if source == "propio":                 # your own clips (material de partida): nobody to credit
            continue
        key = entry.get("url") or entry.get("candidateId") or entry["shotId"]
        group = groups.setdefault(key, {"entry": entry, "times": []})
        group["times"].append(mmss(entry["start"]))
    sections = {"terceros (YouTube)": [], "fotos web": [], "imágenes libres": [], "Pexels": []}
    for group in groups.values():
        e = group["entry"]
        times = ", ".join(dict.fromkeys(group["times"]))
        if e["source"] == "youtube":
            line = f"- {e.get('channel') or e['credit'].removeprefix('Fuente: ')} — «{e.get('title', '')}»: {e.get('url')} ({times})"
        else:
            line = f"- {e.get('attribution') or e['credit'].removeprefix('Fuente: ')} ({times})"
        sections.setdefault(category(e["source"]), []).append(line)
    parts = ["FUENTES Y CRÉDITOS", ""]
    titles = {"terceros (YouTube)": "Vídeos de terceros (fragmentos de menos de 5 s):",
              "fotos web": "Fotografías (web):",
              "imágenes libres": "Imágenes con licencia libre:", "Pexels": "Pexels:"}
    for name, lines in sections.items():
        if lines:
            parts += [titles.get(name, name), *lines, ""]
    if generated:
        parts += [f"{generated} imagen(es) generada(s) con IA.", ""]
    return "\n".join(parts)


def render_report(slug, timeline, status, blockers, warnings, low, repeats, by_count, by_time, footage_time,
                  spend, total_usd, rows) -> str:
    third = [e for e in rows if e.get("source") in THIRD_PARTY]
    longest = max((e.get("clipSeconds", 0) for e in third), default=0)
    lines = [
        f"# QA — {timeline.title} ({slug})", "",
        f"**Estado: {status}** · {len(timeline.shots)} planos · {timeline.durationInFrames / timeline.fps / 60:.1f} min", "",
        "| Comprobación | Resultado |", "|---|---|",
        f"| Clips de terceros de más de 5 s | **{sum('máximo 5 s' in b for b in blockers)}** (el más largo: {longest:.2f} s) |",
        f"| Planos de terceros sin crédito | **{sum('sin crédito' in b for b in blockers)}** |",
        f"| Posibles repeticiones | {len(repeats)} |",
        f"| Planos flojos a revisar | {len(low)} |",
        f"| Coste total de APIs | {total_usd:.3f} $ |", "",
    ]
    if blockers:
        lines += ["## Bloqueos (el render no se lanza)", "", *[f"- {b}" for b in blockers], ""]
    lines += ["## Reparto por fuente", "", "| Fuente | Planos | Tiempo en pantalla |", "|---|---|---|"]
    for name, seconds in by_time.most_common():
        lines.append(f"| {name} | {by_count[name]} | {seconds / footage_time:.0%} ({seconds:.0f} s) |")
    lines += ["", "## Planos flojos (marco ámbar en la hoja de contactos)", ""]
    lines += [f"- {item}" for item in low] or ["- Ninguno"]
    lines += ["", "## Posibles repeticiones (marco rojo)", ""]
    lines += [f"- {item}" for item in repeats] or ["- Ninguna"]
    lines += ["", "## Coste por etapa", "", "| Etapa · operación | USD |", "|---|---|"]
    lines += [f"| {k} | {v:.4f} |" for k, v in spend.most_common()]
    lines += [f"| **Total** | **{total_usd:.4f}** |", "",
              "Nota: el coste es acumulado del proyecto (incluye re-ejecuciones y pruebas).", ""]
    return "\n".join(lines)


def validate(ctx: RunContext) -> bool:
    status = json.loads((ctx.out_dir / "qa" / "qa.json").read_text("utf-8"))["status"]
    if status != "OK":
        raise QABlocked("La última QA está bloqueada")
    return (ctx.out_dir / "manifest.json").is_file() and (ctx.out_dir / "creditos.txt").is_file()
