"""Stage 4 — local analysis and scoring (no paid APIs).

Coarse pass (every candidate):
  YouTube storyboard thumbnails and image candidates are embedded with CLIP and compared
  with the shot's prompts. The first/last 5 % of each video, blank tiles and near-duplicate
  consecutive thumbnails are skipped; per video at most `max_frames_per_video` are encoded.
Fine pass (only the best `fine_windows` moments per shot):
  a ~10 s 360p window around each moment is downloaded, cut into sub-shots with
  PySceneDetect, sampled every `fine_sample_seconds`, and the best ≤5 s span inside one
  sub-shot is scored: CLIP + entity mention in the source transcript + sharpness + motion.
  Black, frozen, text-heavy and talking-head spans are discarded.

Writes work/<slug>/scores/<shot_id>.json (+ _summary.json). De-duplication across shots
(pHash / timestamp overlap) happens when a clip is actually assigned, in stage 5.
"""

from __future__ import annotations

import re

import json
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from pydantic import ValidationError

from ..context import RunContext
from .. import tope
from ..schemas import Candidate, Option, OptionScores, Shot, ShotCandidates, ShotScores, ShotsFile
from ..sourcing import needs_footage, youtube_source
from ..budget import ApiSearchesShort, BudgetReached
from ..sourcing.common import SourceUnavailable, key, tokens
from ..sourcing.youtube import Refused, YouTubeSource
from . import detectors as det
from .clip import ClipScorer


STAGE = "analysis"
OUTPUT = "scores"
VERSION = 5  # bump when the scoring logic changes: invalidates per-shot results
SUMMARY = "_summary.json"
ROUNDS = "_rondas.json"          # windows and distinct videos of the fine pass (analysis.adaptive), for the report


# --- coarse: storyboard thumbnails ------------------------------------------------------


def storyboard_frames(candidate: Candidate, root: Path, cfg: dict[str, Any]) -> tuple[list[float], list[np.ndarray]]:
    board = candidate.storyboard
    assert board is not None
    duration = float(candidate.durationSeconds or board.frames * board.interval)
    margin = duration * float(cfg.get("edge_margin", 0.05))
    sheets: dict[int, np.ndarray | None] = {}
    times: list[float] = []
    tiles: list[np.ndarray] = []
    previous: np.ndarray | None = None
    for index in range(board.frames):
        t = index * board.interval
        if t < margin or t + board.interval > duration - margin:
            continue
        sheet_index, x, y = board.locate(index)
        if sheet_index not in sheets:
            sheets[sheet_index] = cv2.imread(str(root / board.sheets[sheet_index])) if sheet_index < len(board.sheets) else None
        sheet = sheets[sheet_index]
        if sheet is None or y + board.tileHeight > sheet.shape[0] or x + board.tileWidth > sheet.shape[1]:
            continue
        tile = sheet[y : y + board.tileHeight, x : x + board.tileWidth]
        if det.detail(tile) < 8 or det.luma(tile) < 18:  # blank, black or fade
            continue
        if previous is not None and det.difference(tile, previous) < float(cfg.get("dedupe_difference", 4)):
            continue
        previous = tile
        times.append(t)
        tiles.append(tile)
    limit = frames_limit(duration, cfg)
    if len(tiles) > limit:
        keep = np.linspace(0, len(tiles) - 1, limit).round().astype(int)
        times = [times[i] for i in keep]
        tiles = [tiles[i] for i in keep]
    return times, tiles


def frames_limit(duration: float, cfg: dict[str, Any]) -> int:
    """How many storyboard thumbnails of a video CLIP looks at: `max_frames_per_video` (40) was one every 27 s in a
    20 min video, for a shot of 2-4 s. Now one every `frames_every_seconds` (6) up to `max_frames_cap` (120), never
    fewer than before. The thumbnails come straight from i.ytimg.com: only CPU, no proxy, no YouTube request."""

    base = int(cfg.get("max_frames_per_video", 40))
    cap = int(cfg.get("max_frames_cap", 120))
    every = float(cfg.get("frames_every_seconds", 6.0) or 0)
    wanted = int(duration / every) if every > 0 else base
    return max(base, min(cap, wanted))


def chapter_moment(chapters: list[dict[str, Any]], shot: Shot) -> float | None:
    """The start of the source's own chapter about this shot (YouTube chapters: «03:12 The fall on the beam»): its
    title names the shot's moment or event words, or its entity. None when no chapter does."""

    if not chapters or shot.broll is None:
        return None
    wanted = tokens(" ".join([shot.broll.moment or "", shot.broll.event or ""])) - MOMENT_STOP
    best, at = 0.0, None
    for chapter in chapters:
        title = str(chapter.get("title") or "")
        words = tokens(title)
        score = (len(words & wanted) / max(1, min(len(wanted), 4)) if wanted else 0.0) \
            + 0.5 * entity_match(title, shot.broll.entities)
        if score > best + 1e-6:
            best, at = score, float(chapter.get("start_time") or 0)
    return at if best >= 0.75 else None


def source_chapters(root: Path, cache_dir: Path, candidate_id: str) -> list[dict[str, Any]]:
    """The chapters yt-dlp already brought with the video's details (cache/videos/<id>/ytdlp-info.json): no request."""

    if not candidate_id.startswith("yt:"):
        return []
    try:
        import json

        data = json.loads((cache_dir / "videos" / candidate_id.removeprefix("yt:") / "ytdlp-info.json").read_text("utf-8"))
    except (OSError, ValueError):
        return []
    return [c for c in (data.get("chapters") or []) if isinstance(c, dict)]


def coarse_moments(times: np.ndarray, sims: np.ndarray, interval: float, per_video: int) -> list[tuple[float, float]]:
    """Best (time, similarity) moments of one video, at least 3 thumbnails apart."""

    picked: list[tuple[float, float]] = []
    for i in np.argsort(-sims):
        t = float(times[i])
        if all(abs(t - p) >= 3 * interval for p, _ in picked):
            picked.append((t, float(sims[i])))
        if len(picked) >= per_video:
            break
    return picked


# --- per-source cached features (also precomputed during sourcing) ---------------------


def frames_key(candidate_id: str, cfg: dict[str, Any]) -> str:
    settings = (cfg.get("edge_margin", 0.05), cfg.get("max_frames_per_video", 40), cfg.get("dedupe_difference", 4),
                cfg.get("max_frames_cap", 120), cfg.get("frames_every_seconds", 6.0))
    return f"{candidate_id.replace(':', '_')}-{key(*settings)[:8]}"


def video_features(clip: ClipScorer, candidate: Candidate, root: Path, cfg: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """(times, CLIP vectors) of a video's storyboard thumbnails — cached globally."""

    return clip.cached(frames_key(candidate.id, cfg), lambda: storyboard_frames(candidate, root, cfg))


def image_features(
    clip: ClipScorer, detectors: det.Detectors, candidate: Candidate, root: Path
) -> tuple[np.ndarray, dict[str, Any]] | None:
    """(CLIP vector, checks) of an image candidate — cached globally."""

    from ..sourcing.common import cached_json

    if not candidate.imagePath:
        return None
    image_key = f"img_{key(candidate.imagePath)}"
    picture = None

    def load():
        nonlocal picture
        if picture is None:
            picture = cv2.imread(str(root / candidate.imagePath))
        return picture

    if load() is None and not (clip.cache_dir / f"{image_key}.npz").is_file():
        return None
    _, vectors = clip.cached(image_key, lambda: ([0.0], [load()]))
    checks = cached_json(
        clip.cache_dir / f"{image_key}.checks-v2.json",
        lambda: {"sharpness": det.sharpness(load()), "textArea": detectors.text_area(load()), "phash": det.phash(load())},
    )
    return vectors[0].astype(np.float32), checks


# --- fine: 360p window ------------------------------------------------------------------


def read_frames(path: Path, offsets: list[float]) -> list[tuple[float, np.ndarray]]:
    """The frame at each offset (seconds), in the order asked, read in one pass: jumping to each one decoded again
    from the last keyframe every time (0.9 s against 0.13 s for 18 frames of a 9 s window)."""

    capture = cv2.VideoCapture(str(path))
    fps = capture.get(cv2.CAP_PROP_FPS) or 30.0
    wanted: dict[int, list[int]] = {}
    for n, offset in enumerate(offsets):
        wanted.setdefault(max(0, int(offset * fps + 0.5)), []).append(n)   # half up, like the seek did
    found: dict[int, np.ndarray] = {}
    index, last = 0, max(wanted, default=-1)
    while index <= last and capture.grab():
        if index in wanted:
            ok, frame = capture.retrieve()
            if ok:
                for n in wanted[index]:
                    found[n] = frame
        index += 1
    capture.release()
    return [(offsets[n], found[n]) for n in range(len(offsets)) if n in found]


def video_length(path: Path) -> float:
    capture = cv2.VideoCapture(str(path))
    fps = capture.get(cv2.CAP_PROP_FPS) or 30
    count = capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    capture.release()
    return float(count / fps) if fps else 0.0


def scene_spans(path: Path, lo: float, hi: float, threshold: float) -> list[tuple[float, float]]:
    """Sub-shots of path between file offsets lo and hi (seconds)."""

    import logging

    from scenedetect import ContentDetector, detect

    logging.getLogger("pyscenedetect").setLevel(logging.WARNING)
    try:
        scenes = detect(str(path), ContentDetector(threshold=threshold), start_time=lo, end_time=hi)
    except Exception as error:
        print(f"   (cortes de escena no detectados en {path.name}: {type(error).__name__}: {str(error)[:80]})")
        scenes = []
    spans = [(max(lo, s.get_seconds()), min(hi, e.get_seconds())) for s, e in scenes]
    return [(a, b) for a, b in spans if b > a] or [(lo, hi)]


def file_start(path: Path) -> float:
    """Source second at which a cached a360_<start>_<end>.mp4 file begins."""

    try:
        return float(path.stem.split("_")[1])
    except (IndexError, ValueError):
        return 0.0


def fine_options(
    *,
    window_path: Path,
    window: tuple[float, float],
    needed: float,
    shot_vector: np.ndarray,
    clip: ClipScorer,
    detectors: det.Detectors,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Best span per sub-shot of `window` (source seconds) inside a downloaded file.

    The file may cover more than the window (a cached longer download is reused).
    Returned start/end are source seconds.
    """

    offset = file_start(window_path)
    length = video_length(window_path)
    lo, hi = max(0.0, window[0] - offset), min(length, window[1] - offset)
    if hi - lo <= 0:
        return []
    step = float(cfg.get("fine_sample_seconds", 1.0))
    samples = read_frames(window_path, [round(t, 2) for t in np.arange(lo + 0.1, max(lo + 0.2, hi - 0.1), step)])
    if not samples:
        return []
    sims = clip.embed_images([f for _, f in samples]) @ shot_vector
    results = []
    for scene_start, scene_end in scene_spans(window_path, lo, hi, float(cfg.get("scene_threshold", 27))):
        span = min(needed, scene_end - scene_start)
        if span < min(needed, float(cfg.get("min_span_seconds", 1.2))):
            continue
        best: tuple[float, float] | None = None
        for start in np.arange(scene_start, scene_end - span + 1e-6, 0.5):
            inside = [s for (t, _), s in zip(samples, sims) if start <= t <= start + span]
            if inside and (best is None or float(np.mean(inside)) > best[1]):
                best = (float(start), float(np.mean(inside)))
        if best is None:
            continue
        start, clip_score = best
        frames = [f for _, f in read_frames(window_path, [start + span * q for q in (0.2, 0.5, 0.8)])]
        if len(frames) < 2:
            continue
        middle = frames[len(frames) // 2]
        text_area = detectors.text_area(middle)
        faces = [detectors.face_area(f) for f in frames]
        big_centred = [a for a, cx in faces if a >= float(cfg.get("talking_head_face_area", 0.05)) and 0.2 <= cx <= 0.8]
        motion = det.difference(frames[0], frames[-1])
        discarded = None
        if det.luma(middle) < 20:
            discarded = "fotograma negro"
        elif motion < float(cfg.get("frozen_difference", 0.5)):
            discarded = "imagen congelada"
        elif text_area > float(cfg.get("max_text_area", 0.08)) and not edge_text_only(detectors, frames, cfg):
            discarded = f"texto en pantalla ({text_area:.0%})"
        elif len(big_centred) >= 2:
            discarded = "presentador hablando a cámara"
        results.append({
            "start": offset + start,
            "end": offset + start + span,
            "scores": {
                "clip": round(clip_score, 4),
                "sharpness": round(float(np.mean([det.sharpness(f) for f in frames])), 3),
                "motion": round(min(1.0, motion / 20.0), 3),
                "textArea": round(text_area, 4),
                "faceArea": round(max(a for a, _ in faces), 4),
            },
            "discarded": discarded,
            "phash": det.phash(middle),
        })
    return results


def edge_text_only(detectors: det.Detectors, frames: list[np.ndarray], cfg: dict[str, Any]) -> bool:
    """analysis.crop_edge_text (true): the text is only on the edges (a news channel's subtitles, its tag on top) and
    cutting it off zooms in by at most `max_edge_crop` (35 %): the fragment stays; ingest crops it (ingest.py)."""

    if not cfg.get("crop_edge_text", True):
        return False
    edges = detectors.text_edges(frames)
    return edges is not None and sum(edges) <= float(cfg.get("max_edge_crop", 0.35))


def entity_match(text: str, entities: list[str]) -> float:
    """1.0 if `text` names the shot's primary entity, 0.5 if it names a secondary one, else 0.

    "Names" = at least 75 % of the entity's words (≥4 letters): "Gran Casino de Ciudad Real"
    does not name "Gran Casino de Madrid" just because it shares "gran" and "casino".
    """

    found = tokens(text)
    for rank, entity in enumerate(entities):
        words = {t for t in tokens(entity) if len(t) >= 4}
        if words and len(words & found) >= math.ceil(0.75 * len(words)):
            return 1.0 if rank == 0 else 0.5
    return 0.0


def entity_score(captions: list[tuple[float, float, str]], title: str, entities: list[str], start: float, end: float) -> float:
    """Spec: bonus when the source's transcript (around the fragment) names the shot's entities."""

    near = " ".join(text for a, b, text in captions if b >= start - 10 and a <= end + 10)
    return max(entity_match(near, entities), 0.5 * entity_match(title, entities))


def total_score(scores: dict[str, float], weights: dict[str, float]) -> float:
    return round(
        float(weights.get("clip", 1.0)) * scores.get("clip", 0.0)
        + float(weights.get("entity", 0.10)) * scores.get("entity", 0.0)
        + float(weights.get("sharpness", 0.02)) * scores.get("sharpness", 0.0)
        + float(weights.get("motion", 0.01)) * scores.get("motion", 0.0)
        + float(weights.get("moment", 0.12)) * scores.get("moment", 0.0),
        4,
    )


# --- stage ------------------------------------------------------------------------------


def make_models(ctx: RunContext) -> tuple[ClipScorer, det.Detectors]:
    cfg = ctx.section("analysis")
    clip = ClipScorer(
        cache_dir=ctx.cache_dir,
        model=str(cfg.get("model", "ViT-B-32")),
        pretrained=str(cfg.get("pretrained", "laion2b_s34b_b79k")),
        batch_size=int(cfg.get("batch_size", 64)),
    )
    return clip, det.Detectors(cache_dir=ctx.cache_dir, ocr_side=int(cfg.get("ocr_side", 480)))


def prompts_for(shot: Shot, with_queries: bool = False) -> list[str]:
    """What CLIP compares the pictures with: what is SEEN — the narrated moment and the visual intent. The searches
    (and the entity before the moment) are proper names and years ViT-B-32 cannot see; averaged in, they pulled the
    ranking that decides which three options the judge sees. `analysis.clip_queries: true` puts them back."""

    assert shot.broll is not None
    if with_queries:
        moment = [f"{shot.broll.entities[0]} {shot.broll.moment}" if shot.broll.entities else shot.broll.moment] \
            if shot.broll.moment else []
        return list(dict.fromkeys([*moment, shot.broll.visualIntent, *shot.broll.queries]))
    return list(dict.fromkeys([*([shot.broll.moment] if shot.broll.moment else []), shot.broll.visualIntent]))


MOMENT_STOP = set("the a an on in of at to and with his her their from first after before into over".split())


def moment_score(captions: list[tuple[float, float, str]], moment: str | None, start: float, end: float) -> float:
    """The commentators say what happens a second or two after it («and she falls!», «backflip!»): the share of the
    moment's words heard around the fragment. CLIP alone cannot tell a fall from a landing."""

    if not moment or not captions:
        return 0.0
    words = [w for w in re.findall(r"[a-z]+", moment.lower()) if len(w) >= 4 and w not in MOMENT_STOP]
    stems = list(dict.fromkeys(w[:4] for w in words))     # fall/falls/falling, land/lands/landing…
    if not stems:
        return 0.0
    near = " ".join(text for a, b, text in captions if b >= start - 3 and a <= end + 6).lower()
    heard = {w[:4] for w in re.findall(r"[a-z]+", near)}
    # the action (its first word: «falls», «cries», «crosses») counts most; the rest («quad lutz», «podium») less
    rest = stems[1:]
    return round(0.6 * (stems[0] in heard) + 0.4 * (sum(s in heard for s in rest) / len(rest) if rest else stems[0] in heard), 3)


def said_moment(captions: list[tuple[float, float, str]], moment: str | None, entities: list[str], needed: float,
                min_score: float = 0.6) -> float | None:
    """Where the source SAYS what the shot narrates: the news report or the commentator describes it as it shows it
    («…and that is when she lunged at Nassar»). The second of the source whose words around it best match the shot's
    moment (and its people), or None when nothing matches well enough. CLIP finds a courtroom; this finds THE moment."""

    if not moment or not captions:
        return None
    best, at = 0.0, None
    for start, _, _ in captions:
        near = " ".join(text for a, b, text in captions if b >= start - 3 and a <= start + needed + 6)
        score = moment_score(captions, moment, start, start + needed) + 0.4 * entity_match(near, entities)
        if score > best + 1e-6:
            best, at = score, start
    return at if best >= min_score else None


def said_target(shot: Any, more: bool = False) -> str | None:
    """What a shot's «said» window looks for in the source's subtitles: its narrated moment; with
    `analysis.said_more` (off: more windows to download) also, for a literal idea, what must be seen (its visual
    intent), and for any other shot about a named person or thing, where the source names it ("" = names only)."""

    broll = getattr(shot, "broll", None)
    if broll is None:
        return None
    if broll.moment:
        return broll.moment
    if not more:
        return None
    idea = getattr(shot, "idea", None)
    if idea is not None and idea.kind == "rotulo":
        return None
    if idea is not None and idea.kind == "literal":
        return broll.visualIntent
    return "" if broll.entities else None


def said_name(captions: list[tuple[float, float, str]], entities: list[str], needed: float) -> float | None:
    """The first second where the source names the shot's main person or thing (and keeps talking about it): for
    a long report or documentary, the part about them rather than whatever CLIP liked."""

    if not entities or not captions:
        return None
    for start, _, _ in captions:
        near = " ".join(text for a, b, text in captions if b >= start and a <= start + needed + 6)
        if entity_match(near, entities[:1]) >= 1.0:
            return start
    return None


def inputs(ctx: RunContext) -> list:
    return [ctx.work_dir / "shots.json", ctx.work_dir / "candidates"]


def run(ctx: RunContext) -> None:
    analyse(ctx)


# When the fine pass stops asking, never what a shot analysed until then is worth: out of the fingerprints. Added to
# config.yaml on 21-12, they made every analysis already done out of date: gym29 and gym1.2 went back from the render
# to hours of downloads that never came.
LIMIT_KEYS = ("give_up_windows", "fine_max_minutes")


def without_limits(cfg: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in cfg.items() if k not in LIMIT_KEYS}


def reusable(path: Path, hashes: tuple[str | None, ...]) -> bool:
    """A scores file worth keeping: made from these inputs, and not while the proxy was down (its windows never
    came, the notes say «no responde»: an analysis of nothing, kept as final until now)."""

    if not path.is_file():
        return False
    try:
        done = ShotScores.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, ValueError):
        return False
    return done.inputsHash in hashes and not any("no responde" in n for n in done.notes)


def analyse(ctx: RunContext, only: set[str] | None = None, *, shots: list[Shot] | None = None,
            candidates_folder: str = "candidates", folder: str = OUTPUT) -> None:
    """Score every footage shot (or just `only`, for quick experiments). `shots`/`candidates_folder`/`folder`: score
    other candidates of some shots elsewhere (the fallback's second search) without touching this stage's files."""

    cfg = ctx.section("analysis")
    weights = cfg.get("weights", {})
    started = time.monotonic()
    own = shots is None and folder == OUTPUT                 # this stage's own run (summary, its files)
    shots = shots if shots is not None else [
        s for s in ShotsFile.model_validate(ctx.read_json("shots.json")).shots
        if needs_footage(s) and (only is None or s.id in only)
    ]
    candidates = {
        s.id: ShotCandidates.model_validate_json((ctx.work_dir / candidates_folder / f"{s.id}.json").read_text(encoding="utf-8"))
        for s in shots
    }
    out_dir = ctx.work_dir / folder
    out_dir.mkdir(parents=True, exist_ok=True)

    config_key = key(without_limits(cfg), VERSION)
    with_limits = key(cfg, VERSION)                          # as the shots analysed on 21/22-12 were hashed: kept too
    todo: list[Shot] = []
    shot_hash: dict[str, str] = {}
    from .. import sin_youtube

    offline = sin_youtube.active()
    for shot in shots:
        usual = shot_hash[shot.id] = key(shot.model_dump(), candidates[shot.id].model_dump(), config_key)
        good = [usual, key(shot.model_dump(), candidates[shot.id].model_dump(), with_limits)]
        if offline and any(c.source == "youtube" for c in candidates[shot.id].candidates):
            # YouTube windows that are not on disk cannot come now: a result of its own, redone after the pause
            shot_hash[shot.id] = key(usual, sin_youtube.NOTE)
            good += [key(h, sin_youtube.NOTE) for h in good]
        path = out_dir / f"{shot.id}.json"
        if reusable(path, tuple(good)):                      # analysed with YouTube: kept, even without it
            continue
        todo.append(shot)
    print(f"   {len(shots) - len(todo)} planos ya analizados; {len(todo)} pendientes")
    if not todo:
        if own:
            _write_summary(ctx, shots)
        return

    clip, detectors = make_models(ctx)
    with_queries = bool(cfg.get("clip_queries", False))
    shot_vectors = {s.id: clip.shot_vector(prompts_for(s, with_queries)) for s in todo}

    # 1. Coarse embeddings, once per source (cached globally).
    videos: dict[str, Candidate] = {}
    images: dict[str, Candidate] = {}
    for shot in todo:
        for c in candidates[shot.id].candidates:
            (videos if c.kind == "video" else images)[c.id] = c
    frame_index: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for number, (cid, c) in enumerate(videos.items(), start=1):
        frame_index[cid] = video_features(clip, c, ctx.root, cfg)
        if number % 50 == 0:
            print(f"   miniaturas: {number}/{len(videos)} vídeos ({time.monotonic() - started:.0f} s)")
    image_vectors: dict[str, np.ndarray] = {}
    image_checks: dict[str, dict[str, Any]] = {}
    for cid, c in images.items():
        features = image_features(clip, detectors, c, ctx.root)
        if features is not None:
            image_vectors[cid], image_checks[cid] = features
    print(f"   Pasada gruesa: {len(videos)} vídeos, {len(image_vectors)} imágenes ({time.monotonic() - started:.0f} s)")

    # 2. Coarse options per shot and the fine windows worth downloading.
    per_video = int(cfg.get("moments_per_video", 2))
    fine_windows = int(cfg.get("fine_windows", 2))
    pad = float(cfg.get("window_padding", 2.0))
    coarse: dict[str, list[dict[str, Any]]] = {}
    jobs: dict[tuple[str, float, float], list[str]] = {}
    limit_for: dict[str, int] = {}
    picked: dict[str, list[str]] = {}

    def plan(shot: Shot, count: int) -> list[tuple[str, float, float]]:
        """The next fine windows of a shot, best coarse moments of different videos first, up to `count` videos."""

        needed = min(shot.duration, tope.seconds(ctx))
        added: list[tuple[str, float, float]] = []
        for option in coarse[shot.id]:
            if len(picked[shot.id]) >= count:
                break
            c = option["candidate"]
            if c.kind != "video" or c.id in picked[shot.id]:  # the best moments of different videos
                continue
            duration = float(c.durationSeconds or 0)
            margin = duration * float(cfg.get("edge_margin", 0.05))
            a = max(margin, option["t"] - pad)
            b = min(duration - margin, option["t"] + c.storyboard.interval + pad)
            if b - a < needed:
                continue
            job = (c.id, round(a, 2), round(b, 2))
            jobs.setdefault(job, []).append(shot.id)
            option["window"] = (round(a, 2), round(b, 2))
            picked[shot.id].append(c.id)
            added.append(job)
        return added

    for shot in todo:
        vector = shot_vectors[shot.id]
        options: list[dict[str, Any]] = []
        for c in candidates[shot.id].candidates:
            if c.kind == "video" and c.id in frame_index:
                times, vectors = frame_index[c.id]
                if len(times) == 0:
                    continue
                sims = vectors.astype(np.float32) @ vector
                title_entity = 0.5 * entity_match(c.title, shot.broll.entities)
                for t, sim in coarse_moments(times, sims, c.storyboard.interval, per_video):
                    options.append({"candidate": c, "t": t, "clip": sim, "entity": title_entity})
            elif c.kind == "image" and c.id in image_vectors:
                options.append({"candidate": c, "t": None, "clip": float(image_vectors[c.id] @ vector),
                                "entity": entity_match(c.title, shot.broll.entities)})
        entity_weight = float(weights.get("entity", 0.10))
        options.sort(key=lambda o: -(o["clip"] + entity_weight * o["entity"]))
        coarse[shot.id] = options
        picked[shot.id] = []
        # Named places/people are where CLIP is weakest: give the fine pass (and the judge) more to see.
        limit_for[shot.id] = fine_windows + (int(cfg.get("extra_windows_with_entities", 1)) if shot.broll.entities else 0)

    # analysis.adaptive (off by default): first only the best `adaptive_first` videos of each shot; the next ones
    # (up to the usual number) only for the shots none of those gave a usable fragment — the same thresholds, so
    # a hard shot still sees as much as before and an easy one costs fewer 360p downloads and video details.
    adaptive = bool(cfg.get("adaptive", False))
    first = int(cfg.get("adaptive_first", 2))
    round_one = [job for shot in todo for job in plan(shot, min(first, limit_for[shot.id]) if adaptive else limit_for[shot.id])]

    # analysis.hd_windows_top (0, off): the best N windows of each shot come down at once in the HD the clip will be
    # cut from, not at 360p: fewer requests (ingest finds them), more bytes (the windows that do not win are HD too).
    # Compare with python main.py --youtube-stats (MB and minutes of «archivo a360» + «archivo hd») on and off.
    hd_top = int(cfg.get("hd_windows_top", 0) or 0)
    hd_jobs: set[tuple[str, float, float]] = set()
    if hd_top:
        for shot in todo:
            mine = [job for job in round_one if shot.id in jobs.get(job, []) and job[0].startswith("yt:")]
            hd_jobs.update(list(dict.fromkeys(mine))[:hd_top])
    from ..sourcing.youtube import cap_height

    ingest_cfg = ctx.section("ingest")
    hd_format = cap_height(str(ingest_cfg.get("format", "bv*[height<=1080][vcodec^=avc1]/bv*[height<=1080]/b[height<=1080]")),
                           ingest_cfg.get("max_height"))

    # 3. Fine pass: downloads in threads, analysis in this thread as they arrive.
    yt_cfg = ctx.section("sourcing").get("youtube", {})
    youtube = youtube_source(ctx)
    fine: dict[tuple[str, float, float], list[dict[str, Any]]] = {}
    notes: dict[str, list[str]] = {s.id: [] for s in todo}
    whole_from = int(cfg.get("whole_video_windows", 3))   # 3+ windows: one 360p download pays off
    # as many downloads as YouTube slots there are: `concurrency` per way out (each proxy, or the server). With two
    # proxies the analysis used 3 of 6 and waited on the 360p windows (mega5: 1.081 windows, 54 min)
    ways = max(1, len(getattr(youtube, "_pacers", None) or [None]))
    workers = max(int(yt_cfg.get("concurrency", 3)), getattr(youtube, "concurrency", 0)) * ways
    watch = WindowWatch(int(cfg.get("give_up_windows", 100) or 0), float(cfg.get("fine_max_minutes", 120) or 0), started)

    # 4. Assemble a shot's result: as soon as all its windows are in (a restart then goes on from there instead of
    # starting the whole fine pass again: patilong lost 1.2 h three times to a restart in the middle).
    written: set[str] = set()

    def assemble(shot: Shot) -> None:
        needed = min(shot.duration, tope.seconds(ctx))
        entities = shot.broll.entities if shot.broll else []
        options: list[Option] = []
        for option in coarse[shot.id]:
            c: Candidate = option["candidate"]
            if c.kind == "image":
                checks = image_checks[c.id]
                scores = {"clip": round(option["clip"], 4), "sharpness": round(checks["sharpness"], 3),
                          "textArea": round(checks["textArea"], 4)}
                if entities and entity_match(c.title, entities):
                    scores["entity"] = entity_match(c.title, entities)
                too_much_text = checks["textArea"] > float(cfg.get("max_text_area_image", 0.12))
                options.append(Option.model_validate({
                    "candidateId": c.id, "source": c.source, "kind": "image", "pass": "fine",
                    "analysisPath": c.imagePath, "scores": scores, "total": total_score(scores, weights),
                    "discarded": f"texto en pantalla ({checks['textArea']:.0%})" if too_much_text else None,
                    "phash": checks["phash"],
                }))
                continue
            window = option.get("window")
            refined = fine.get((shot.id, c.id, *window)) if window else None
            if refined:
                captions = youtube.captions(c.id.removeprefix("yt:")) if c.id.startswith("yt:") and (entities or shot.broll.moment) else []
                for item in refined:
                    scores = {**item["scores"], "entity": entity_score(captions, c.title, entities, item["start"], item["end"]),
                              "moment": moment_score(captions, shot.broll.moment, item["start"], item["end"])}
                    options.append(Option.model_validate({
                        "candidateId": c.id, "source": c.source, "kind": "video", "pass": "fine",
                        "start": round(item["start"], 3), "end": round(item["end"], 3),
                        "analysisPath": str(Path(item["path"]).relative_to(ctx.root)),
                        "scores": scores, "total": total_score(scores, weights),
                        "discarded": item["discarded"], "phash": item["phash"],
                        **({"hint": "indice"} if option.get("indice") else {}),
                    }))
            else:
                # Not refined (outside the top windows or download failed): keep the thumbnail estimate.
                start = option["t"]
                scores = {"clip": round(option["clip"], 4), "entity": option["entity"]}
                options.append(Option.model_validate({
                    "candidateId": c.id, "source": c.source, "kind": "video", "pass": "coarse",
                    "start": round(start, 3), "end": round(start + needed, 3),
                    "scores": scores, "total": total_score(scores, weights),
                }))
        min_clip = float(cfg.get("min_clip", 0.20))
        min_clip_entity = float(cfg.get("min_clip_entity", 0.15))  # the source names the place/person
        # a scene the index matched by its description is not dropped for a low CLIP score (game footage scores low
        # against a sentence even when it is that very scene): the judge decides
        options = [
            o if o.discarded or o.hint == "indice" or o.scores.clip >= (min_clip_entity if o.scores.entity >= 0.5 else min_clip)
            else o.model_copy(update={"discarded": f"poco relevante (CLIP {o.scores.clip:.2f})"})
            for o in options
        ]
        options.sort(key=lambda o: (o.discarded is not None, o.pass_ != "fine", -o.total))
        result = ShotScores(
            shotId=shot.id, inputsHash=shot_hash[shot.id], needed=round(needed, 3),
            prompts=prompts_for(shot, with_queries), options=options, notes=notes[shot.id],
        )
        ctx.write_json(f"{folder}/{shot.id}.json", result.model_dump(by_alias=True, exclude_none=True))
        written.add(shot.id)

    pending: dict[str, int] = {}

    def finished(job: tuple[str, float, float]) -> None:
        """One window less for its shots; a shot with all its windows in is assembled and saved now."""
        for sid in jobs.get(job, []):
            if sid not in pending:
                continue
            pending[sid] -= 1
            if pending[sid] <= 0 and not adaptive and sid not in written:
                assemble(next(s for s in todo if s.id == sid))

    def fine_pass(batch: list[tuple[str, float, float]]) -> None:
        # A video with several windows comes down once, whole at 360p, and the windows are cut from it.
        by_video: dict[str, list[tuple[str, float, float]]] = {}
        for job in dict.fromkeys(batch):
            by_video.setdefault(job[0], []).append(job)

        def download(video: str) -> list[tuple[tuple[str, float, float], Path | Exception]]:
            its = by_video[video]
            if not video.startswith("yt:"):          # historical footage (sourcing/archive.py): cut from its local preview
                from ..sourcing.archive import cut

                preview = ctx.root / str(videos[video].previewPath or "")
                out = []
                for job in its:
                    target = ctx.cache_dir / "archive" / "windows" / key(video)[:20] / f"a360_{job[1]:.2f}_{job[2]:.2f}.mp4"
                    try:
                        out.append((job, cut(preview, job[1], job[2], target)))
                    except Exception as error:
                        out.append((job, error))
                return out
            if len(its) >= whole_from and not watch.out_of_time():
                try:
                    youtube.prefetch_sections(video.removeprefix("yt:"))
                except (ApiSearchesShort, BudgetReached):
                    raise
                except Refused as error:        # its extraction did not pass: the video is dropped, no windows
                    return [(job, error) for job in its]
                except Exception as error:      # its windows go one by one, as without prefetch
                    print(f"   {video}: sin vídeo entero a 360p ({type(error).__name__}: {str(error)[:100]})")
            out: list[tuple[tuple[str, float, float], Path | Exception]] = []
            for job in its:
                if watch.out_of_time():
                    out.append((job, _Skipped("sin tiempo")))
                    continue
                try:
                    if job in hd_jobs:
                        # analysis.hd_windows_top: this window in the clip's final quality (and 1 s more, ingest's
                        # margin): ingest finds it on disk (RANGE_FAMILY) instead of asking the same seconds again
                        end = min(job[2] + 1.0, float(videos[video].durationSeconds or job[2] + 1.0))
                        out.append((job, youtube.download_range(video.removeprefix("yt:"), job[1], end,
                                                                fmt=hd_format, prefix="hd")))
                        continue
                    out.append((job, youtube.download_section(video.removeprefix("yt:"), job[1], job[2])))
                except (ApiSearchesShort, BudgetReached):
                    raise                      # the proxy down or the quota: the stage stops and the video waits
                except (SourceUnavailable, Exception) as error:
                    out.append((job, error))
            return out

        done = 0
        total = sum(len(v) for v in by_video.values())
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(download, video) for video in by_video]
            arrived = ((job, result) for future in as_completed(futures) for job, result in future.result())
            for job, result in arrived:
                done += 1
                watch.arrived(result)
                if isinstance(result, _Skipped):
                    finished(job)
                    continue
                if isinstance(result, Exception):
                    for sid in jobs[job]:
                        notes[sid].append(f"{job[0]} {job[1]}-{job[2]}: {str(result)[:120]}")
                    finished(job)
                    continue
                path = result
                for sid in jobs[job]:
                    shot = next(s for s in todo if s.id == sid)
                    fine[(sid, *job)] = [
                        {**o, "path": path}
                        for o in fine_options(
                            window_path=path,
                            window=(job[1], job[2]),
                            needed=min(shot.duration, tope.seconds(ctx)),
                            shot_vector=shot_vectors[sid],
                            clip=clip,
                            detectors=detectors,
                            cfg=cfg,
                        )
                    ]
                finished(job)
                if done % 50 == 0:
                    print(f"   ventanas: {done}/{total} ({time.monotonic() - started:.0f} s) · {watch.line()} · "
                          f"{len(written)} planos guardados")

    # analysis.said_windows (true): for shots with a narrated moment, a window where the source's subtitles SAY it,
    # in its best `said_videos` videos (their subtitles were already read for the scores: no new searches)
    said = 0
    if cfg.get("said_windows", True) and youtube is not None:
        more = bool(cfg.get("said_more", False))
        for shot in todo:
            target = said_target(shot, more)
            if target is None:
                continue
            needed = min(shot.duration, tope.seconds(ctx))
            seen_videos: list[Candidate] = []
            for option in coarse[shot.id]:
                c = option["candidate"]
                if c.kind == "video" and c.id.startswith("yt:") and c not in seen_videos:
                    seen_videos.append(c)
                if len(seen_videos) >= int(cfg.get("said_videos", 3)):
                    break
            for c in seen_videos:
                try:
                    captions = youtube.captions(c.id.removeprefix("yt:"))
                except Exception as error:
                    print(f"   {c.id}: subtítulos no disponibles ({type(error).__name__}: {str(error)[:100]})")
                    continue
                t = (said_moment(captions, target, shot.broll.entities, needed) if target else
                     said_name(captions, shot.broll.entities, needed))
                if t is None:
                    continue
                duration = float(c.durationSeconds or 0)
                margin = duration * float(cfg.get("edge_margin", 0.05))
                a, b = round(max(margin, t - pad), 2), round(min(duration - margin, t + needed + pad), 2)
                if b - a < needed or any(o.get("window") and o["candidate"].id == c.id and o["window"][0] < b and a < o["window"][1]
                                         for o in coarse[shot.id]):
                    continue
                job = (c.id, a, b)
                jobs.setdefault(job, []).append(shot.id)
                coarse[shot.id].append({"candidate": c, "t": t, "clip": 0.0, "entity": 0.0, "window": (a, b), "said": True})
                round_one.append(job)
                said += 1
                break                                    # one «said» window per shot
        if said:
            print(f"   Momentos localizados por lo que dice la fuente: {said} planos")
    # analysis.chapter_windows (false): a window at the start of the source's own chapter about the shot (its title
    # names the moment, the event or the person). Finding it costs nothing (the details already on disk); its 360p
    # window is one more download for the shots where a chapter matches, so it is off until measured
    by_chapter = 0
    if cfg.get("chapter_windows", False):
        for shot in todo:
            if not shot.broll:
                continue
            needed = min(shot.duration, tope.seconds(ctx))
            for option in coarse[shot.id]:
                c = option["candidate"]
                if c.kind != "video" or not c.id.startswith("yt:"):
                    continue
                t = chapter_moment(source_chapters(ctx.root, ctx.cache_dir, c.id), shot)
                if t is None:
                    continue
                duration = float(c.durationSeconds or 0)
                margin = duration * float(cfg.get("edge_margin", 0.05))
                a = round(max(margin, t), 2)
                b = round(min(duration - margin, a + needed + 2 * pad + 4), 2)
                if b - a < needed or any(o.get("window") and o["candidate"].id == c.id and o["window"][0] < b
                                         and a < o["window"][1] for o in coarse[shot.id]):
                    continue
                job = (c.id, a, b)
                jobs.setdefault(job, []).append(shot.id)
                coarse[shot.id].append({"candidate": c, "t": a, "clip": 0.0, "entity": 0.0, "window": (a, b),
                                        "chapter": True})
                round_one.append(job)
                by_chapter += 1
                break                                    # one chapter window per shot
        if by_chapter:
            print(f"   Momentos localizados por los capítulos de la fuente: {by_chapter} planos")
    # analysis.index_windows (on when there is material de partida): the scene of each material source whose
    # description best fits the shot (pipeline/indice.py: described once per source, kept for every video)
    by_index = 0
    if cfg.get("index_windows", True):
        from ..indice import best_scene, proves, scenes_for, shot_words, with_speech

        indexed = index_sources(ctx)
        speech = bool((ctx.section("indice") or {}).get("transcripcion", False))   # point 5: the scene where it is said
        library_indexed = indexed.library

        for shot in todo:
            if not shot.broll:
                continue
            needed = min(shot.duration, tope.seconds(ctx))
            words = shot_words(shot)
            seen_sources: set[str] = set()
            for option in list(coarse[shot.id]):
                c = option["candidate"]
                if c.kind != "video" or c.id in seen_sources or not indexed(c):
                    continue
                seen_sources.add(c.id)
                try:
                    scenes = scenes_for(ctx, c, clip, cfg)
                    weight = 0
                    if speech and c.id.startswith("yt:"):
                        scenes = with_speech(scenes, youtube.captions(c.id.removeprefix("yt:")))
                        weight = 2 if proves(shot) else 1
                    scene = best_scene(scenes, words, said_weight=weight)
                except Exception as error:
                    print(f"   {c.id}: sin índice de escenas ({type(error).__name__}: {str(error)[:100]})")
                    continue
                if scene is None:
                    continue
                duration = float(c.durationSeconds or 0)
                a = round(max(0.0, float(scene["start"])), 2)
                b = round(min(duration or a + needed + 2 * pad, max(float(scene["end"]), a + needed + 2 * pad)), 2)
                if b - a < needed:
                    continue
                job = (c.id, a, b)
                jobs.setdefault(job, []).append(shot.id)
                coarse[shot.id].append({"candidate": c, "t": a, "clip": 0.0, "entity": 0.0, "window": (a, b),
                                        "indice": True})
                round_one.append(job)
                by_index += 1
        if by_index:
            print(f"   Escenas del material de partida{' y de la biblioteca' if library_indexed else ''} por su "
                  f"descripción: {by_index} ventanas")
    print(f"   Pasada fina: {len(set(round_one))} ventanas de ~{2 * pad + 5:.0f} s a 360p"
          + (f" ({len(hd_jobs)} de ellas ya en HD, hd_windows_top {hd_top})" if hd_jobs else "")
          + (f" (adaptativa: los {first} mejores vídeos de cada plano primero)" if adaptive else ""))
    for job in set(round_one):
        for sid in jobs.get(job, []):
            pending[sid] = pending.get(sid, 0) + 1
    fine_pass(round_one)
    round_two: list[tuple[str, float, float]] = []
    second_shots = 0
    if adaptive:
        min_clip = float(cfg.get("min_clip", 0.20))
        min_clip_entity = float(cfg.get("min_clip_entity", 0.15))
        accept = float(ctx.section("judge").get("min_accept", 0.22))

        def usable(shot: Shot) -> bool:
            """A fine fragment that would pass this stage's filters and the judge's score floor."""

            for (sid, *job), items in fine.items():
                if sid != shot.id:
                    continue
                for item in items:
                    scores = item["scores"]
                    floor = min_clip_entity if scores.get("entity", 0) >= 0.5 else min_clip
                    if not item["discarded"] and scores.get("clip", 0) >= floor and total_score(scores, weights) >= accept:
                        return True
            return False

        for shot in ([] if watch.out_of_time() else todo):     # out of time: no second round
            if len(picked[shot.id]) < limit_for[shot.id] and not usable(shot):
                added = plan(shot, limit_for[shot.id])
                second_shots += bool(added)
                round_two += added
        if round_two:
            print(f"   Segunda ronda: {len(set(round_two))} ventanas más para {second_shots} planos sin fragmento útil")
            fine_pass(round_two)
    if own:
        ctx.write_json(f"{folder}/{ROUNDS}", {
            "adaptive": adaptive, "first": first if adaptive else None,
            "windows": len(set(round_one)) + len(set(round_two)), "windowsSecondRound": len(set(round_two)),
            "shotsSecondRound": second_shots, "videos": len({job[0] for job in jobs}),
            "seconds": round(time.monotonic() - started, 1)})

    for shot in todo:
        if shot.id not in written:
            assemble(shot)
    youtube.close()
    if own:
        _write_summary(ctx, shots)
    print(f"   Análisis completo en {time.monotonic() - started:.0f} s")


class WindowWatch:
    """The fine pass's limits (21-12: pati1_4 spent 8 h in analysis, windows 350/635 and «0 planos guardados», after
    YouTube refused the whole video at 360p with «no eres un bot» and every window went alone; the watchdog's limit
    for that video was higher still).

    - analysis.give_up_windows (100): after that many windows with not one downloaded, the stage gives up — as
      YouTubeBlocked when the errors are YouTube refusing (the queue waits for YouTube, it is not a failure of the
      video), else as an error with the last reason.
    - analysis.fine_max_minutes (120): past that, no more windows are asked; each shot is assembled with what came
      (the coarse options and the windows already in), and the second round is skipped. Only a stage that would have
      taken longer sees a difference. 0 turns either off."""

    BLOCKED = re.compile(r"bot|sign in|429|too many|bloque", re.I)

    def __init__(self, give_up: int, max_minutes: float, started: float) -> None:
        self.give_up, self.max_seconds, self.started = give_up, 60 * max_minutes, started
        self.ok = self.failed = 0
        self.last_error = ""
        self.blocked = 0
        self.over = False

    def arrived(self, result: Any) -> None:
        if isinstance(result, Exception):
            if isinstance(result, _Skipped):
                return
            self.failed += 1
            self.last_error = str(result)[:200]
            self.blocked += bool(self.BLOCKED.search(self.last_error))
        else:
            self.ok += 1
        if self.give_up and not self.ok and self.failed >= self.give_up:
            message = (f"El análisis se rinde: {self.failed} ventanas a 360p y ninguna se pudo bajar "
                       f"(última: {self.last_error[:160]}).")
            if self.blocked > self.failed / 2:
                from ..ytpause import YouTubeBlocked

                raise YouTubeBlocked(message + " YouTube ha bloqueado las descargas: el vídeo espera a que vuelva.")
            raise RuntimeError(message)

    def out_of_time(self, now: float | None = None) -> bool:
        if not self.over and self.max_seconds and (now if now is not None else time.monotonic()) - self.started > self.max_seconds:
            self.over = True
            print(f"   Pasada fina: más de {self.max_seconds / 60:.0f} min (analysis.fine_max_minutes); no pido más ventanas "
                  f"y sigo con lo que hay ({self.ok} bajadas, {self.failed} fallidas)")
        return self.over

    def line(self) -> str:
        return f"{self.ok} bajadas, {self.failed} fallidas"


class _Skipped(Exception):
    """A window not asked for: the fine pass ran out of time."""


def _write_summary(ctx: RunContext, shots: list[Shot]) -> None:
    usable_fine = no_usable = 0
    discards: dict[str, int] = {}
    for shot in shots:
        scores = ShotScores.model_validate_json((ctx.work_dir / OUTPUT / f"{shot.id}.json").read_text(encoding="utf-8"))
        usable = [o for o in scores.options if o.discarded is None]
        usable_fine += any(o.pass_ == "fine" and o.kind == "video" for o in usable)
        no_usable += not usable
        for option in scores.options:
            if option.discarded:
                reason = option.discarded.split(" (")[0]
                discards[reason] = discards.get(reason, 0) + 1
    summary = {"shots": len(shots), "shotsWithCheckedVideo": usable_fine, "shotsWithoutUsableOption": no_usable,
               "discardReasons": discards}
    ctx.write_json(f"{OUTPUT}/{SUMMARY}", summary)
    print(f"   Planos con fragmento de vídeo verificado: {usable_fine}/{len(shots)} · sin ninguna opción: {no_usable}")
    if discards:
        print("   Descartes: " + ", ".join(f"{k} {v}" for k, v in sorted(discards.items(), key=lambda kv: -kv[1])))


def validate(ctx: RunContext) -> bool:
    shots = [s for s in ShotsFile.model_validate(ctx.read_json("shots.json")).shots if needs_footage(s)]
    for shot in shots:
        ShotScores.model_validate_json((ctx.work_dir / OUTPUT / f"{shot.id}.json").read_text(encoding="utf-8"))
    json.loads((ctx.work_dir / OUTPUT / SUMMARY).read_text(encoding="utf-8"))
    return True


def index_sources(ctx: Any) -> Any:
    """Which video candidates get their scenes indexed (pipeline/indice.py): the material de partida always; with
    `indice.library` (off: one cheap vision call per new source, kept for every video after) also library sources
    (people and topics that worked before), up to `indice.library_sources` (12) a video. `.library`: those taken."""

    from ..material import chosen_material

    own = dict(ctx.section("indice") or {})
    left = [int(own.get("library_sources", 12)) if own.get("library", False) else 0]
    taken: set[str] = set()

    def indexed(c: Any) -> bool:
        if chosen_material(c):
            return True
        if not str(getattr(c, "query", "") or "").startswith("biblioteca:"):
            return False
        if c.id in taken:
            return True
        if left[0] <= 0:
            return False
        left[0] -= 1
        taken.add(c.id)
        return True

    indexed.library = taken          # type: ignore[attr-defined]
    return indexed
