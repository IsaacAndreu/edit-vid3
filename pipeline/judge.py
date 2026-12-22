"""Stage 5 — pick one fragment/image per shot; a vision model judges only the doubtful shots.

Per shot, the usable options from stage 4 are ranked by their local score plus a small
priority bonus per source (third-party footage first). A shot is *doubtful* when the top
two are closer than `judge.margin` or the best is below `judge.min_score`; only then is
the vision judge called, with one contact sheet (3 frames of each of the top options).
The judge ranks the acceptable options (or rejects them all → fallback, stage 7).

Assignment then walks the shots in order and never reuses a fragment: same source video
with overlapping timestamps, or a near-identical picture (pHash), counts as a repeat.
Judge calls run in parallel before that walk and are cached (cache/judge/), so re-runs
are free; spend is logged in costs.json.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict

from .analysis import detectors as det
from .context import RunContext
from .costs import record_cost
from .material import chosen_material
from . import tope
from .schemas import (
    Candidate,
    JudgeVerdict,
    Option,
    Selection,
    SelectionFile,
    Shot,
    ShotCandidates,
    ShotScores,
    ShotsFile,
)
from .sourcing import needs_footage
from .sourcing.common import blocked_by_title, cached_json, tokens


STAGE = "judge"
OUTPUT = "selection.json"
LETTERS = "ABCDE"
TILE = (320, 180)

JUDGE_INSTRUCTIONS = """
You are the picture editor of a fast-paced YouTube documentary (any niche; the topic is given). For ONE shot you get the
narration, a description of the ideal image, and a contact sheet: each row (A, B, C) is one
candidate, shown by 3 frames of the exact fragment that would be used (a still photo is
repeated). Rank the candidates that are ACCEPTABLE for this shot, best first.

B-roll illustrates the idea being narrated; it does not have to match every detail of the
description. Accept a candidate when it clearly fits what is being said (the subject, the
place, the mood). The description is a guide, not a checklist. It is written by an automatic
planner and can be wrong: when it asks for something outside the video's topic (a restaurant
kitchen, an office checklist, a filing cabinet in a video about casinos), ignore it and judge
against the topic and the narration. Look carefully at what each frame really shows before
naming it.

Reject (leave out of the ranking) a candidate that:
- is unrelated to the narration, or shows a different named place/person/brand;
- is dominated by on-screen text, titles, lower-thirds, watermark banners, UI or screenshots;
- is a presenter/vlogger talking to camera, a reaction face, or a channel intro/outro (an interview
  of the very person the video is about is fine when the narration quotes or describes them);
- is blurry, black, frozen, a cartoon/animation or video-game footage (unless asked), or a slide;
- has burned-in subtitles, captions or text over the MIDDLE of the picture. Text only along the bottom or top edge
  (a news channel's subtitles or lower-third, its tag in a corner) is fine: it is cropped out automatically;
- is a screen recording or tutorial of software, a spreadsheet, a form, a website or an app — UNLESS the narration
  is about that app, website or interface itself (how a service signs people up or makes it hard to cancel, an
  app's design, a platform's settings): then a clear recording of that screen IS the right footage, accept it;
- takes the viewer out of the video's topic: a comparison or metaphor illustrated literally
  (a restaurant kitchen for "it is not like opening a restaurant"), or generic office/stock
  footage for an abstract idea, when footage of the topic itself would fit.
When the video is about a specific person (VIDEO SUBJECT), the footage must belong to their
world: the same sport/discipline, and preferably the person themselves or the exact event of
the shot (EVENT). A podium, arena or crowd from another sport or another competition is
off-topic, even if "a podium" matches the words. Prefer the identifiable person/event over
generic footage of the same sport. Protagonist first: unless the narration names someone else
or a specific place, rank candidates that show the VIDEO SUBJECT above everything else; footage
of anonymous athletes, children or strangers is a last resort, and for HOOK shots of such a
video only the subject's standout moments are acceptable. Identity: the person on screen must be the one the narration is about. If the narration is about a
man, reject footage or photos whose main subject is a woman (and vice versa), unless the narration
names that other person; never show a different, identifiable athlete as if it were the subject.
Another event is off-topic too: when the narration is about one specific incident, flight, accident, case or
company, reject footage whose title or frames are clearly about a DIFFERENT specific one (another crash, another
flight number, another company's scandal) — viewers take it as the event being told. Same for TV dramatizations
and re-enactments (actors playing pilots or victims) presented as real footage.
Other creators' videos about the SAME subject as this one (another channel's «top 6 humanoids you can buy», «the
strange history of the backflip», «8 deli meat brands to avoid») are re-edits with their own voice: prefer the
original source (the manufacturer, the federation, the broadcaster, the news) whenever it is among the candidates.
The source video titles listed under the sheet are hints
(they can be clickbait or compilations): trust what the frames show first.
A NAMED SKILL OR ELEMENT (a gymnastics vault, release, dismount or element: Amanar, Cheng, Produnova, Yurchenko double
pike, Kovacs, Miyachi, Nabieva, a quad axel, a triple-double…) cannot be told apart in three frames: there the
titles decide. Prefer a candidate whose title names THAT skill or the athlete who made it; reject one whose title names
a DIFFERENT skill of the same apparatus (an «Amanar» or a «Cheng» for a Produnova shot), since viewers who know
the sport spot it at once.
When the shot is marked HOOK (the first seconds of the video), be strict: accept only striking,
good-quality footage that is unmistakably about the topic; reject amateur, dull or generic shots.
Prefer real footage of the exact named entity over generic footage, and moving footage over
stills when both fit. Return an empty ranking only if none is acceptable.

First describe every candidate in "candidates": what its frames really show (a few plain
words), whether it is a screen / UI / chart / document dominated by text (false for a clear recording of the very
app or website the narration is about), and whether it belongs to the video's topic (for a video about a person: same sport/discipline, not another
athlete shown as if they were the subject). Then rank. A candidate flagged as screen or off-topic is
never used, whatever the ranking says.
Be brief (you are billed per word): "shows" is at most 10 words, "reason" one sentence of at most 20 words.
"""

class VerdictCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    letter: Literal["A", "B", "C", "D", "E"]
    shows: str
    screenOrText: bool
    onTopic: bool


class Verdict(BaseModel):
    """VERDICT_SCHEMA as a Pydantic model: Claude's structured output (claude.ask_json). The 0-1 range of score and
    confidence is not in the schema (structured outputs refuse ranges): call_judge clamps them."""

    model_config = ConfigDict(extra="forbid")
    candidates: list[VerdictCandidate]
    ranking: list[Literal["A", "B", "C", "D", "E"]]
    score: float
    reason: str
    confidence: float


VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "letter": {"type": "string", "enum": list(LETTERS)},
                    "shows": {"type": "string"},
                    "screenOrText": {"type": "boolean"},
                    "onTopic": {"type": "boolean"},
                },
                "required": ["letter", "shows", "screenOrText", "onTopic"],
                "additionalProperties": False,
            },
        },
        "ranking": {"type": "array", "items": {"type": "string", "enum": list(LETTERS)}},
        "score": {"type": "number", "minimum": 0, "maximum": 1},
        "reason": {"type": "string"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "required": ["candidates", "ranking", "score", "reason", "confidence"],
    "additionalProperties": False,
}


# --- contact sheet ---------------------------------------------------------------------


def _video_frames(option: Option, candidate: Candidate, root: Path, count: int = 3) -> list[np.ndarray]:
    assert option.start is not None and option.end is not None
    span = option.end - option.start
    times = [option.start + span * (0.2 + 0.6 * i / max(1, count - 1)) for i in range(count)] if count > 1 \
        else [option.start + span / 2]
    frames: list[np.ndarray] = []
    if option.analysisPath:
        path = root / option.analysisPath
        try:
            offset = float(path.stem.split("_")[1])
        except (IndexError, ValueError):
            offset = 0.0
        capture = cv2.VideoCapture(str(path))
        for t in times:
            capture.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t - offset) * 1000)
            ok, frame = capture.read()
            if ok:
                frames.append(frame)
        capture.release()
    elif candidate.storyboard is not None:  # coarse-only option: the storyboard thumbnails around it
        board = candidate.storyboard
        # a 2-4 s fragment falls inside ONE thumbnail (they are 2-10 s apart): the judge saw the same picture three
        # times. Different thumbnails around it instead — the one of the fragment in the middle
        centre = min(board.frames - 1, int((option.start + span / 2) / board.interval))
        indices = sorted({max(0, min(board.frames - 1, centre + d)) for d in range(-(count // 2), count - count // 2)})
        for index in indices:
            sheet_index, x, y = board.locate(index)
            sheet = cv2.imread(str(root / board.sheets[sheet_index]))
            if sheet is not None:
                frames.append(sheet[y : y + board.tileHeight, x : x + board.tileWidth])
    # The last storyboard sheet can be smaller than its grid: an out-of-range tile crops to nothing.
    return [f for f in frames if f.size > 0]


def contact_sheet(options: list[Option], candidates: dict[str, Candidate], root: Path, *, frames: int = 3,
                  tile_width: int = TILE[0]) -> np.ndarray:
    """One row per option: `frames` pictures of the exact fragment (judge.frames_per_candidate, 3) at `tile_width`
    (judge.tile_width, 320) — more or bigger ones cost more tokens per call: options, measured before switching."""

    tile = (int(tile_width), int(round(tile_width * 9 / 16)))
    label_width = 70
    rows = []
    for letter, option in zip(LETTERS, options):
        candidate = candidates[option.candidateId]
        if option.kind == "image":
            picture = cv2.imread(str(root / option.analysisPath)) if option.analysisPath else None
            pictures = [picture] * frames if picture is not None else []
        else:
            pictures = _video_frames(option, candidate, root, frames)
        tiles = [cv2.resize(f, tile, interpolation=cv2.INTER_AREA) for f in pictures[:frames]]
        while len(tiles) < frames:
            tiles.append(np.zeros((tile[1], tile[0], 3), np.uint8))
        label = np.full((tile[1], label_width, 3), 30, np.uint8)
        cv2.putText(label, letter, (14, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.8, (255, 255, 255), 3)
        cv2.putText(label, "FOTO" if option.kind == "image" else "VIDEO", (6, 130), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1)
        rows.append(np.hstack([label, *tiles]))
        rows.append(np.full((4, label_width + frames * tile[0], 3), 90, np.uint8))
    return np.vstack(rows[:-1])


# --- policy ----------------------------------------------------------------------------


def ranked(options: list[Option], bonus: dict[str, float]) -> list[tuple[float, Option]]:
    usable = [o for o in options if o.discarded is None]
    return sorted(((o.total + float(bonus.get(o.source, 0.0)), o) for o in usable), key=lambda item: -item[0])


def source_cap(cfg: dict[str, Any], shots: int) -> int:
    """How many shots one source video may fill: `judge.max_per_source`, else 5 and one more per 40 shots — a long
    video about one subject (avion9, Concorde, 283 shots) has few archive sources and 4 left half of it empty."""

    return int(cfg.get("max_per_source") or max(5, round(shots / 40)))


def overused(candidate_id: str, selections: list[Selection], limit: int) -> bool:
    """A source video already on screen `limit` times in this video: the next shot looks for another one."""

    return limit > 0 and sum(1 for s in selections if s.candidateId == candidate_id) >= limit


def prefer_variety(usable: list[Option], selections: list[Selection], margin: float, back_to_back: float = 0.0,
                   same_event: Any = None) -> Option | None:
    """The first usable option; with `judge.variety_margin`, a source not on screen yet when it scores at most that
    much less (replayed on two videos: 0.02 keeps the same quality and brings repeated sources down by a quarter).
    With `back_to_back` (judge.back_to_back_margin), never the previous shot's source again when another source
    scores at most that much less (pati7esc, scene search: 6 shots in a row from one video, 1.7 searching per shot),
    unless it is the night the story turns on (`same_event(option)`: its own broadcast may run on)."""

    if not usable:
        return None
    first = usable[0]
    previous = next((s.candidateId for s in reversed(selections) if getattr(s, "status", "selected") == "selected"), None)
    if back_to_back > 0 and previous and first.candidateId == previous and not (same_event and same_event(first)):
        other = next((o for o in usable if o.candidateId != previous and o.total >= first.total - back_to_back), None)
        if other is not None:
            first = other
            usable = [o for o in usable if o.candidateId != previous]
    if margin <= 0 or not any(s.candidateId == first.candidateId for s in selections):
        return first
    shown = {s.candidateId for s in selections}
    return next((o for o in usable if o.candidateId not in shown and o.total >= first.total - margin), first)


def _event_key(shot: Any) -> str:
    """What groups shots around one master video and lets a cut run on: the shot's idea (planner.ideas: its cuts come
    from one source and one moment, bloque 1.3), else its story event."""

    idea = getattr(shot, "idea", None)
    if idea is not None:
        return f"idea:{idea.id}"
    broll = getattr(shot, "broll", None)
    return " ".join(str(getattr(broll, "event", "") or "").casefold().split())


def event_masters(shots: list[Any], verdicts: dict[str, Any], candidates: dict[str, Any]) -> dict[str, str]:
    """The «master» video of each story event: the source the judge accepted for most shots of that event (its first
    choice counts double, a title naming the event counts more). The reference true-crime channels tell each case
    with the footage of THAT case (the trial's own broadcast), not a different clip per sentence from anywhere: the
    people on screen are then the people of the story. A master needs the judge's yes in two shots of the event, or
    in one when its title names the event. Videos only; one per event."""

    tally: dict[str, dict[str, float]] = {}
    shots_for: dict[str, dict[str, set[str]]] = {}
    titled: dict[str, set[str]] = {}
    for shot in shots:
        event = _event_key(shot)
        if not event or shot.id not in verdicts:
            continue
        accepted = verdicts[shot.id][2]
        for rank, option in enumerate(accepted):
            candidate = candidates.get(option.candidateId)
            if candidate is None or option.kind != "video":
                continue
            score = 2.0 if rank == 0 else 1.0
            if chosen_material(candidate):           # material de partida the judge accepted: the master first
                score += 2.0
            if own_event(candidate.title, shot):
                score += 1.0
                titled.setdefault(event, set()).add(option.candidateId)
            tally.setdefault(event, {})
            tally[event][option.candidateId] = tally[event].get(option.candidateId, 0.0) + score
            shots_for.setdefault(event, {}).setdefault(option.candidateId, set()).add(shot.id)
    masters: dict[str, str] = {}
    for event, scores in tally.items():
        best = max(scores, key=lambda c: (scores[c], c))
        if len(shots_for[event][best]) >= 2 or best in titled.get(event, set()):
            masters[event] = best
    return masters


def per_idea(doubtful: list[Any], hook_seconds: float) -> tuple[list[Any], dict[str, str]]:
    """(the shots to judge now, {follower shot → the leading shot of its idea}): the first doubtful shot of each idea
    outside the hook leads; the hook and shots without an idea are judged as always."""

    leaders: list[Any] = []
    followers: dict[str, str] = {}
    first: dict[str, str] = {}
    for shot in doubtful:
        idea = getattr(shot, "idea", None)
        if idea is None or shot.start < hook_seconds or idea.kind == "rotulo":
            leaders.append(shot)
        elif idea.id in first:
            followers[shot.id] = first[idea.id]
        else:
            first[idea.id] = shot.id
            leaders.append(shot)
    return leaders, followers


def following(plan: list[Option], accepted: list[Option]) -> list[Option]:
    """A follower's own options from the sources the judge accepted for its idea's first shot, in the judge's order."""

    rank: dict[str, int] = {}
    for n, option in enumerate(accepted):
        rank.setdefault(option.candidateId, n)
    return sorted((o for o in plan if o.candidateId in rank), key=lambda o: rank[o.candidateId])


def continuation(shot: Any, shots: list[Any], selections: list[Any], picked: dict[str, Option], judged: list[Option],
                 master: str | None, cfg: dict[str, Any], cap: float = 5.0) -> Option | None:
    """judge.continue_action (true): the previous shot took a strong moment of its event's master video (motion or the
    narrated action heard), and the judge accepted that master for this shot too: this shot plays what comes right
    after it, so the action runs on across the cut instead of jumping elsewhere. Both together never pass the 5 s a
    third-party clip may last (`cap`: content.max_third_party_seconds, pipeline/tope.py), so it is still one excerpt."""

    if not cfg.get("continue_action", True) or not master or not selections or not judged:
        return None
    index = next((i for i, s in enumerate(shots) if s.id == shot.id), 0)
    if index == 0:
        return None
    before, last = shots[index - 1], selections[-1]
    option = picked.get(before.id)
    if (option is None or last.shotId != before.id or last.candidateId != master or last.kind != "video"
            or last.start is None or _event_key(before) != _event_key(shot)
            or not any(o.candidateId == master for o in judged)):
        return None
    if option.scores.motion < float(cfg.get("continue_motion", 0.3)) and option.scores.moment < 0.5:
        return None
    first = min(before.duration, cap)
    # the whole unbroken run so far (a run of three would be 2 + 2 + 2 s of one excerpt)
    run, k = first, index - 1
    while k > 0 and len(selections) >= index - k + 1:
        prev_sel, cur_sel = selections[-(index - k + 1)], selections[-(index - k)]
        prev_len = min(shots[k - 1].duration, cap)
        if (prev_sel.candidateId != cur_sel.candidateId or prev_sel.start is None or cur_sel.start is None
                or abs(prev_sel.start + prev_len - cur_sel.start) > 0.05):
            break
        run += prev_len
        k -= 1
    if run + shot.duration > cap:
        return None
    start = round(last.start + first, 3)
    end = round(start + shot.duration, 3)
    # only seconds the judge saw and accepted for THIS shot (an accepted fragment of the master overlapping them);
    # `judge.continue_unseen: true` brings back the old rule (any accepted fragment of the master)
    if not cfg.get("continue_unseen", False) and not any(
            o.candidateId == master and o.start is not None and o.end is not None and o.start < end and start < o.end
            for o in judged):
        return None
    return option.model_copy(update={"start": start, "end": end})


def own_event(title: str | None, shot: Any) -> bool:
    """The source is footage of the shot's own event: its title names at least two words of the event besides the
    people (competition, place, year: «Beijing 2022 free skate»). The original broadcast of the night a story turns
    on can fill more shots than the usual cap (Valieva's free skate: the fall, the tears, the coach)."""

    broll = getattr(shot, "broll", None)
    if not broll or not broll.event:
        return False
    need = tokens(broll.event) - tokens(" ".join(broll.entities))
    return len(need) >= 2 and len(need & tokens(title or "")) >= 2


def is_doubtful(scores: list[float], margin: float, min_score: float) -> bool:
    if not scores:
        return False
    return scores[0] < min_score or (len(scores) > 1 and scores[0] - scores[1] < margin)


USED_REGISTRY = "used_fragments.json"   # in cache/: what every video of the channel already put on screen


def used_elsewhere(ctx: RunContext) -> dict[str, list[tuple[float | None, float | None]]]:
    """Fragments/pictures other videos already used, and those marked wrong in the studio's «Errores»:
    candidateId → [(start, end)] (None = a picture, or the whole source)."""

    from .feedback import wrong_fragments

    out: dict[str, list[tuple[float | None, float | None]]] = wrong_fragments(ctx.root)   # marked wrong in «Errores»
    path = ctx.cache_dir / USED_REGISTRY
    if not ctx.section("judge").get("avoid_other_videos", True) or not path.is_file():
        return out
    try:
        registry = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return out
    twin = str((ctx.config.get("prueba") or {}).get("de") or "")     # a test copy may use what its original used
    for slug, entries in registry.items():
        if slug in (ctx.slug, twin):
            continue
        for cid, start, end in entries:
            out.setdefault(cid, []).append((start, end))
    return out


def seen_elsewhere(option: Option, elsewhere: dict[str, list[tuple[float | None, float | None]]]) -> bool:
    for start, end in elsewhere.get(option.candidateId, []):
        if option.start is None or start is None:
            return True                          # the same picture, or a still of that video
        if option.start < end + 0.5 and start < option.end + 0.5:
            return True
    return False


def register_used(ctx: RunContext, rows: list[dict[str, Any]]) -> None:
    """Record this video's on-screen sources so later videos of the channel avoid them."""

    if ctx.config.get("prueba"):             # a test copy (pipeline/prueba.py) is never published: its clips stay free
        return

    path = ctx.cache_dir / USED_REGISTRY
    try:
        registry = json.loads(path.read_text("utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        registry = {}
    registry[ctx.slug] = [[r["candidateId"], r.get("sourceStart"), r.get("sourceEnd")]
                          for r in rows if r.get("candidateId") and r.get("source") not in (None, "generated")]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(registry, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def is_repeat(option: Option, used: list[Selection], max_hamming: int) -> bool:
    for previous in used:
        if previous.candidateId == option.candidateId:
            if option.kind == "image":
                return True
            if previous.start is not None and option.start is not None and option.end is not None:
                if option.start < previous.end + 0.5 and previous.start < option.end + 0.5:
                    return True
        if option.phash and previous.phash and det.hamming(option.phash, previous.phash) <= max_hamming:
            return True
    return False


# --- judge call ------------------------------------------------------------------------


def surrounding(shots: list[Any], shot_id: str, n: int = 2) -> str:
    """The narration around a shot (n shots before and after): a shot alone is often half a phrase («de 2023.»,
    «Cuatro tornillos de gran tamaño que,») and the judge cannot tell what it is about."""

    ids = [s.id for s in shots]
    if shot_id not in ids:
        return ""
    i = ids.index(shot_id)
    return " ".join(s.text for s in shots[max(0, i - n): i + n + 1])[:500]


ROLE_BRIEF = {
    "accion": "the ACTION itself (the broadcast of the moment).",
    "angulo": "ANOTHER ANGLE or the replay of the same moment (from the stands, behind the goal, slow motion).",
    "reaccion": "the REACTION (the crowd, the bench, a fan, the rival) — not the play itself.",
    "comentario": "the ORIGINAL COMMENTARY (a radio or TV narration of that moment, ideally with its own on-screen "
                  "caption or a studio/booth view).",
    "testimonio": "a TESTIMONY: a press conference or an interview of someone about it.",
    "despues": "what came AFTER (the celebration, leaving the pitch, the next day's front pages).",
    "prueba": "the PROOF: the screen, the scene or the document that shows what is claimed.",
}


def shot_brief(shot: Shot, topic: str = "", hook: bool = False, subject: str = "", around: str = "") -> str:
    broll = shot.broll
    assert broll is not None
    lines = [f"Video topic: {topic}"] if topic else []
    if subject:
        lines.append(f"VIDEO SUBJECT: {subject}")
    if broll.event:
        lines.append(f"EVENT of this shot: {broll.event}")
    if hook:
        lines.append("HOOK: this is one of the first seconds of the video.")
    lines += [
        f"Narration (Spanish): {shot.text}",
        f"The shot should show: {broll.visualIntent}",
    ]
    if around and around.strip() != shot.text.strip():
        lines.insert(len(lines) - 2, f"What is being said around it (Spanish, judge the footage by THIS meaning): {around}")
    if broll.moment:
        lines.append(f"EXACT MOMENT narrated: {broll.moment}. Accept only footage where THIS action can be seen; the "
                     "right person doing something else (another jump, a clean landing for a fall, a calm moment for "
                     "tears) does not fit this shot — reject it.")
    idea = getattr(shot, "idea", None)
    if idea is not None and idea.kind == "literal":
        lines.append("LITERAL: what is narrated was filmed and THAT must be seen. Accept only footage of this very "
                     "thing; the right person doing something else, or a similar scene from another time, is a reject.")
    elif idea is not None and idea.kind == "ambiente":
        lines.append("AMBIENT: this line has no image of its own. Footage of who or what it is about, in that period "
                     "or event, is right; the exact scene is not required. Still reject other people and other eras.")
    cover = getattr(shot, "coverage", None)
    if cover is not None:          # planner.cobertura: the function this shot fills in the telling of a key event
        lines.append(f"FUNCTION in the event «{cover.name}»: {ROLE_BRIEF.get(cover.role, cover.role)} Rank first the "
                     "candidate that fills THIS function; one that only shows the same event in another way (the play "
                     "when the reaction is asked for) comes after it.")
    if idea is not None and idea.mustShow:
        lines.append(f"Must be on screen: {', '.join(idea.mustShow)}")
    if idea is not None and idea.mustNotShow:
        lines.append(f"Must NOT be on screen (reject if clearly shown): {', '.join(idea.mustNotShow)}")
    if idea is not None and idea.era:
        lines.append(f"Time / event: {idea.era} — footage from another time or event does not fit")
    if broll.entities:
        lines.append(f"Named entities: {', '.join(broll.entities)}")
    if broll.mustContain:
        lines.append(f"Ideally visible (nice to have, not required): {', '.join(broll.mustContain)}")
    if broll.avoid:
        lines.append(f"Avoid: {', '.join(broll.avoid)}")
    return "\n".join(lines)


def portrait_bytes(path: Path, side: int = 320) -> bytes | None:
    """The person's cutout (people.json) as a small JPEG on white, for the judge to compare faces with."""

    image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if image is None:
        return None
    if image.ndim == 3 and image.shape[2] == 4:            # rembg cutout: transparent background → white
        alpha = image[:, :, 3:4].astype(np.float32) / 255.0
        image = (image[:, :, :3].astype(np.float32) * alpha + 255.0 * (1 - alpha)).astype(np.uint8)
    scale = side / max(image.shape[:2])
    if scale < 1:
        image = cv2.resize(image, (round(image.shape[1] * scale), round(image.shape[0] * scale)), interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return encoded.tobytes() if ok else None


def call_judge(ctx: RunContext, shot: Shot, sheet: np.ndarray, letters: str, topic: str = "",
               hook: bool = False, subject: str = "", sources: str = "", around: str = "",
               portraits: list[tuple[str, bytes]] | None = None) -> dict[str, Any]:
    cfg = ctx.section("judge")
    model = str(cfg.get("model", "claude-haiku-5-5"))
    if not hook and cfg.get("model_rest"):   # judge.model_rest: a cheaper model outside the hook (the hook keeps `model`)
        model = str(cfg["model_rest"])
    if hook and cfg.get("model_hook"):       # judge.model_hook: a stronger model for the first seconds only
        model = str(cfg["model_hook"])
    idea = getattr(shot, "idea", None)
    if not hook and idea is not None and idea.kind == "literal" and cfg.get("model_literal"):
        # judge.model_literal (off): the stronger model where a wrong clip is a lie (newgym3: the cheap judge
        # accepted gymnastics for «las abejas» and Simone for «Jordan Chiles»; gpt-5-mini rejected both)
        model = str(cfg["model_literal"])
    model = str(cfg.get("_model_override") or model)      # pipeline/rejuzgar.py: the same sheets, another model
    from . import claude

    if str(cfg.get("provider", "openai")) != "openai" and not claude.is_claude(model):
        raise ValueError("judge.provider: solo 'openai' está implementado (modelo con visión); Claude se elige "
                         "con judge.model: claude-…")
    ok, encoded = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise RuntimeError("No se pudo codificar la hoja de contactos.")
    image_bytes = encoded.tobytes()
    prompt = f"{shot_brief(shot, topic, hook, subject, around)}\nCandidates on the sheet: {', '.join(letters)}."
    if sources:
        prompt += f"\nSource of each candidate:\n{sources}"
    portraits = portraits or []
    if portraits:
        names = ", ".join(name for name, _ in portraits)
        prompt += (f"\nREFERENCE PHOTO(S) after the sheet: {names} — who this shot is about. When a candidate's main person "
                   "is clearly visible, compare the face, hair and build with the reference: if it is clearly a DIFFERENT "
                   "person, reject the candidate, whatever its title says. If the person is small, turned away or "
                   "masked, judge by the context instead.")
    # what is the same for every shot of the channel goes in the instructions, in front: OpenAI then reads that
    # prefix from its cache (a tenth of the price) instead of billing it again on each of the ~280 calls of a video
    instructions = JUDGE_INSTRUCTIONS
    if cfg.get("note"):                      # the channel's own rule (canales/<canal>.yaml → judge.note)
        instructions += f"\n\nChannel rule: {' '.join(str(cfg['note']).split())}"
    taught = _lessons(ctx)
    if taught:
        instructions += ("\n\nThe editor's past corrections on this channel (learn the standard, not the clips):\n" + taught)
    cache_key = hashlib.sha256(
        json.dumps([model, instructions, prompt, cfg.get("reasoning_effort", "low"), cfg.get("detail", "auto")]
                   + claude.cache_tag(cfg)).encode()
        + image_bytes + b"".join(data for _, data in portraits)
    ).hexdigest()[:32]

    def produce() -> dict[str, Any]:
        if claude.is_claude(model):     # judge.model: claude-… — the same sheet, prompt and verdict schema, on Claude
            content: list[dict[str, Any]] = [{"type": "text", "text": prompt}, claude.image_block(image_bytes)]
            for name, data in portraits:
                content += [{"type": "text", "text": f"Reference photo: {name}"}, claude.image_block(data)]
            # thinking off, effort low (judge.claude_thinking / judge.claude_effort), the verdict as Verdict
            verdict, _ = claude.ask_json(ctx, stage=STAGE, system=instructions, content=content, output=Verdict,
                                         max_tokens=int(cfg.get("claude_max_tokens", 8000)),
                                         cfg={"model": model, "claude_thinking": cfg.get("claude_thinking"),
                                              "claude_effort": cfg.get("claude_effort"),
                                              "usd_per_mtok": cfg.get("claude_usd_per_mtok")})
            for field in ("score", "confidence"):        # the schema's 0-1 range is not enforced for Claude
                verdict[field] = min(1.0, max(0.0, float(verdict.get(field) or 0)))
            return verdict

        from openai import OpenAI

        client = OpenAI(api_key=ctx.env("OPENAI_API_KEY"), timeout=180, max_retries=2)
        response = client.responses.create(
            model=model,
            instructions=instructions,
            prompt_cache_key=f"judge:{ctx.channel or 'default'}",
            reasoning={"effort": str(cfg.get("reasoning_effort", "low"))},
            input=[{
                "role": "user",
                "content": [
                    {"type": "input_text", "text": prompt},
                    {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(image_bytes).decode(),
                     "detail": str(cfg.get("detail", "auto"))},
                    *[part for name, data in portraits for part in (
                        {"type": "input_text", "text": f"Reference photo: {name}"},
                        {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(data).decode(),
                         "detail": "low"})],
                ],
            }],
            text={"format": {"type": "json_schema", "name": "shot_verdict", "strict": True, "schema": VERDICT_SCHEMA}},
        )
        prices = ((cfg.get("usd_per_mtok_literal") if cfg.get("model_literal") and model == str(cfg["model_literal"]) else None)
                  or (cfg.get("usd_per_mtok_rest") if model != str(cfg.get("model", "claude-haiku-5-5")) else None)
                  or cfg.get("usd_per_mtok", {}))
        usage = response.usage
        cached = int(getattr(getattr(usage, "input_tokens_details", None), "cached_tokens", 0) or 0)
        fresh = usage.input_tokens - cached
        usd = (fresh * float(prices.get("input", 0.25)) + cached * float(prices.get("input_cache_hit", float(prices.get("input", 0.25)) / 10))
               + usage.output_tokens * float(prices.get("output", 2.0))) / 1e6
        record_cost(ctx, stage=STAGE, provider="openai", operation=model, usd=usd,
                    details={"shot": shot.id, "inputTokens": usage.input_tokens, "cachedTokens": cached, "outputTokens": usage.output_tokens})
        return json.loads(response.output_text)

    path = ctx.cache_dir / "judge" / f"{cache_key}.json"
    if path.is_file():                       # the same frames judged before: not asked (nor paid) again
        from .ahorro import record

        record(ctx.work_dir, "judge")
    return usable(cached_json(path, produce), letters)


LESSONS_DIR = "_lecciones"     # in cache/judge/: the lessons each channel's judge is using now


def frozen_lessons(ctx: RunContext) -> str:
    """The lessons, renewed only every `judge.lessons_refresh` (10) new corrections. They are part of the judge's
    prompt, so of its cache key too: renewed on every new «Errores» label, each one made every shot judged again pay
    its call again. Frozen, the same shot and sheet hit the cache until enough corrections have piled up to matter."""

    from . import feedback

    cfg = ctx.section("judge")
    channel = ctx.channel or ""
    count = len(feedback.lesson_entries(ctx.root, channel))
    path = ctx.cache_dir / "judge" / LESSONS_DIR / f"{hashlib.sha1(channel.encode()).hexdigest()[:12]}.json"
    try:
        stored = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        stored = None
    refresh = max(1, int(cfg.get("lessons_refresh", 10)))
    if stored is not None and 0 <= count - int(stored.get("count", 0)) < refresh:
        return str(stored.get("text") or "")
    text = feedback.lessons(ctx.root, channel, int(cfg.get("lessons", 10)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"channel": channel, "count": count, "text": text}, ensure_ascii=False), encoding="utf-8")
    if stored is not None:
        print(f"   Juez: lecciones renovadas ({count - int(stored.get('count', 0))} correcciones nuevas)")
    return text


def _lessons(ctx: RunContext) -> str:
    """Your «Errores» corrections on this channel (pipeline/feedback.py), once per video."""

    if not ctx.section("judge").get("learn", True):
        return ""
    cached = getattr(ctx, "_judge_lessons", None)
    if cached is None:
        from . import feedback

        try:
            cached = frozen_lessons(ctx)
        except Exception:
            cached = ""
        try:
            object.__setattr__(ctx, "_judge_lessons", cached)
        except Exception:
            pass
    return cached


def source_lines(options: list[Option], candidates: dict[str, Candidate]) -> str:
    """One line per letter: where the fragment comes from (title · channel), a hint for the judge."""

    lines = []
    for letter, option in zip(LETTERS, options):
        c = candidates[option.candidateId]
        lines.append(f"{letter}: {c.source} · \"{(c.title or '')[:90]}\" · {(c.channel or '')[:40]}")
    return "\n".join(lines)


def usable(verdict: dict[str, Any], letters: str) -> dict[str, Any]:
    """The ranking without letters off the sheet, repeated, or flagged as screen/off-topic."""

    flagged = {c["letter"] for c in (verdict.get("candidates") or []) if c.get("screenOrText") or not c.get("onTopic", True)}
    ranking = [x for x in dict.fromkeys((verdict.get("ranking") or [])) if x in letters and x not in flagged]
    return {**verdict, "ranking": ranking}


# --- stage -----------------------------------------------------------------------------


def inputs(ctx: RunContext) -> list:
    return [ctx.work_dir / "shots.json", ctx.work_dir / "candidates", ctx.work_dir / "scores"]


def run(ctx: RunContext) -> None:
    cfg = ctx.section("judge")
    started = time.monotonic()
    shots_file = ShotsFile.model_validate(ctx.read_json("shots.json"))
    shots = [s for s in shots_file.shots if needs_footage(s)]
    topic = shots_file.context or shots_file.title
    subject = shots_file.subject
    candidates: dict[str, Candidate] = {}
    scores: dict[str, ShotScores] = {}
    for shot in shots:
        for c in ShotCandidates.model_validate_json((ctx.work_dir / "candidates" / f"{shot.id}.json").read_text("utf-8")).candidates:
            candidates[c.id] = c
        scores[shot.id] = ShotScores.model_validate_json((ctx.work_dir / "scores" / f"{shot.id}.json").read_text("utf-8"))
    stray = 0
    for shot_id, shot_scores in scores.items():           # options of a candidate this run no longer has (two runs
        kept = [o for o in shot_scores.options if o.candidateId in candidates]    # of one video wrote different lists)
        stray += len(shot_scores.options) - len(kept)
        if len(kept) != len(shot_scores.options):
            scores[shot_id] = shot_scores.model_copy(update={"options": kept})
    if stray:
        print(f"   {stray} opciones de candidatos que ya no existen, descartadas (¿dos procesos con el mismo vídeo?)")
    gone = _unreachable(ctx)
    if gone:                                              # no HD through the proxy: never chosen, the next one is
        dropped = 0
        for shot_id, shot_scores in scores.items():
            kept = [o for o in shot_scores.options if o.candidateId not in gone]
            dropped += len(shot_scores.options) - len(kept)
            if len(kept) != len(shot_scores.options):
                scores[shot_id] = shot_scores.model_copy(update={"options": kept})
        if dropped:
            print(f"   {dropped} opciones de vídeos que no se pueden bajar en HD por el proxy, descartadas")

    bonus = cfg.get("source_bonus", {"youtube": 0.02})
    margin = float(cfg.get("margin", 0.02))
    min_score = float(cfg.get("min_score", 0.30))
    min_accept = float(cfg.get("min_accept", 0.22))
    shown = int(cfg.get("candidates", 3))
    sheets_dir = ctx.work_dir / "judge"
    sheets_dir.mkdir(parents=True, exist_ok=True)

    # 1. Which shots need the judge (decided on the un-deduplicated ranking, so calls can run in parallel).
    plans: dict[str, list[Option]] = {}
    doubtful: list[Shot] = []
    blocklist = ctx.section("content").get("title_blocklist")
    allowed = ctx.section("content").get("official_channels")
    hook_seconds = float(cfg.get("hook_seconds", 30))
    judge_all = bool(cfg.get("all", False))
    trusted = [tokens(str(t)) for t in (cfg.get("trusted_channels") or []) if tokens(str(t))]
    trusted_bonus = float(cfg.get("trusted_bonus", 0.03))

    def official(option: Option) -> float:
        """Whole words of a trusted name in the channel name ('Olympics' yes, 'Chris RD Gymnastics' no)."""
        channel = tokens(candidates[option.candidateId].channel or "")
        return trusted_bonus if channel and any(t <= channel for t in trusted) else 0.0

    elsewhere = used_elsewhere(ctx)
    # A story about one athlete: a confident CLIP score is not enough when the best clip's title does not name
    # them (pati2: Trusova's world records went on «Yuzuru Hanyu - Olympic record» unseen) → the judge, who
    # reads the titles and rejects another identifiable athlete.
    from .identity import ascii_upper, expected_people, surname

    protagonist = (subject or "").split("·")[0].strip()
    scope = str(ctx.section("fallback").get("identity_scope", "protagonist"))

    def unnamed(shot: Shot, option: Option) -> bool:
        if not protagonist or not cfg.get("judge_unnamed", True):
            return False
        who = expected_people(shot, [protagonist], protagonist, scope)
        c = candidates[option.candidateId]
        said = ascii_upper(f"{c.title} {c.channel}")
        return bool(who) and not any(surname(n) and surname(n) in said for n in who)

    # modo sin YouTube (sin_youtube.py): a YouTube clip already in media/ keeps its shot as it was; any other YouTube
    # option cannot be downloaded now, so the choice is among the rest
    from . import sin_youtube

    offline = sin_youtube.active()
    kept = sin_youtube.kept(ctx) if offline else {}
    if kept:
        print(f"   Sin YouTube: {len(kept)} planos conservan el clip de YouTube que ya estaba descargado")
    for shot in shots:
        if shot.id in kept:
            plans[shot.id] = []
            continue
        order = sorted((
            (s + official(o), o) for s, o in ranked(scores[shot.id].options, bonus)
            if not (offline and o.source == "youtube")
            and s >= min_accept and (chosen_material(candidates[o.candidateId]) or not blocked_by_title(
                candidates[o.candidateId].title, candidates[o.candidateId].channel, blocklist, allowed))
            and not seen_elsewhere(o, elsewhere)
        ), key=lambda pair: -pair[0])
        plans[shot.id] = [o for _, o in order]
        # material de partida (pipeline/material.py): what you gave is shown to the judge first — up to
        # `judge.material_first` (2) of its options on the first sheet with the best of the rest beside them — however
        # CLIP scored it (a GTA recording scores low against a sentence), and such a shot is always judged
        firsts = int(cfg.get("material_first", 2))
        mine = [o for o in plans[shot.id] if chosen_material(candidates[o.candidateId])]
        mine.sort(key=lambda o: o.hint != "indice")         # the scene the index matched by its description first
        if mine and firsts:
            rest = [o for o in plans[shot.id] if o not in mine[:firsts]]
            plans[shot.id] = mine[:firsts] + rest
        if order and (judge_all or bool(mine) or is_doubtful([s for s, _ in order], margin, min_score)
                      or shot.start < hook_seconds or unnamed(shot, order[0][1])):
            doubtful.append(shot)
    print(f"   {len(shots)} planos · {len(doubtful)} {'en total' if judge_all else 'con duda, en el gancho o sin el protagonista en el título'} → juez ({cfg.get('model', 'gpt-5-mini')})")

    verdicts: dict[str, tuple[dict[str, Any], list[Option]]] = {}

    # judge.portraits (true): the photo of the person a shot is about (people.json) goes with its sheet. Without
    # it the judge only had a name, and for anyone not world-famous it cannot tell one face from another
    # («hablamos de X y sale otra persona»).
    portrait_of: dict[str, bytes] = {}
    if cfg.get("portraits", True) and (ctx.work_dir / "people.json").is_file():
        for person in ctx.read_json("people.json").get("people") or []:
            image = ctx.work_dir / str(person.get("image") or "")
            if person.get("verified") is not True:            # only a face several photos agree on (people.consensus)
                continue
            data = portrait_bytes(image) if person.get("name") and image.is_file() else None
            if data:
                portrait_of[str(person["name"])] = data
    portrait_names = list(portrait_of)

    def portraits_for(shot: Shot) -> list[tuple[str, bytes]]:
        if not portrait_of:
            return []
        who = expected_people(shot, portrait_names, protagonist, scope)
        return [(name, portrait_of[name]) for name in who[:2] if name in portrait_of]

    def judge(shot: Shot) -> None:
        """Up to `rounds` sheets: the next options are shown only if everything so far was rejected."""

        seen: list[Option] = []
        accepted: list[Option] = []
        verdict: dict[str, Any] = {}
        hook = shot.start < hook_seconds
        # judge.rounds_rest: outside the hook, how many sheets at most (1: if the first three fail, straight to fallback);
        # judge.rounds_literal: the same for a literal idea (off: as rounds_rest)
        for round_number in range(rounds_for(shot, cfg, hook)):
            options = plans[shot.id][round_number * shown : (round_number + 1) * shown]
            if not options:
                break
            from .budget import guard

            guard(ctx)                       # the daily and per-video caps before each paid call, not only between stages
            sheet = contact_sheet(options, candidates, ctx.root, frames=int(cfg.get("frames_per_candidate", 3)),
                                  tile_width=int(cfg.get("tile_width", TILE[0])))
            suffix = "" if round_number == 0 else f"-{round_number + 1}"
            cv2.imwrite(str(sheets_dir / f"{shot.id}{suffix}.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 80])
            sources = source_lines(options, candidates)
            verdict = _judge_with_retry(lambda: call_judge(
                ctx, shot, sheet, LETTERS[: len(options)], topic, shot.start < hook_seconds, subject, sources,
                around=surrounding(shots_file.shots, shot.id), portraits=portraits_for(shot)), cfg)
            _save_sheet_context(sheets_dir / f"{shot.id}{suffix}.json", shot, options, sources, topic, subject,
                                shot.start < hook_seconds, verdict)
            by_letter = dict(zip(LETTERS, options))
            seen += options
            accepted = [by_letter[letter] for letter in verdict["ranking"] if letter in by_letter]
            if accepted:
                break
        verdicts[shot.id] = ({**verdict, "round": round_number + 1}, seen, accepted)

    errors: list[str] = []
    retired: list[str] = []                  # the judge's model no longer exists (gpt-5-mini, 11-12-2026)
    failed_shots: set[str] = set()
    over_budget: Exception | None = None

    def judge_all_of(batch: list[Shot]) -> None:
        nonlocal over_budget
        with ThreadPoolExecutor(max_workers=int(cfg.get("parallel", 4))) as pool:
            for shot, future in [(s, pool.submit(judge, s)) for s in batch]:
                try:
                    future.result()
                except Exception as error:  # a failed call falls back to the local ranking for that shot
                    from .budget import BudgetReached, VideoOverBudget

                    if isinstance(error, (BudgetReached, VideoOverBudget)):
                        over_budget = over_budget or error   # a cap is the run's problem, never one shot's
                        continue
                    from .budget import retired_text

                    if not retired and (model := retired_text(error)):   # read whole: the 160 chars below cut it
                        retired.append(model)
                    errors.append(f"{shot.id}: {str(error)[:160]}")
                    failed_shots.add(shot.id)

    # judge.per_idea (off): one decision per idea — its first shot is judged, the others take what the judge
    # accepted there (the same source, their own moment of it) and are judged on their own only when their
    # options have none of it. The hook is always judged shot by shot.
    leaders, followers = per_idea(doubtful, hook_seconds) if cfg.get("per_idea", False) else (doubtful, {})
    judge_all_of(leaders)
    alone: list[Shot] = []
    inherited = 0
    for shot in doubtful:
        leader = followers.get(shot.id)
        if leader is None:
            continue
        taken = verdicts.get(leader)
        follows = following(plans[shot.id], taken[2] if taken else [])
        if follows:
            info = {**taken[0], "reason": f"misma idea que {leader}: " + str(taken[0].get("reason", ""))[:300],
                    "ranking": taken[0].get("ranking", [])[:1], "inherited": leader}
            verdicts[shot.id] = (info, follows, follows)
            inherited += 1
        else:
            alone.append(shot)
    judge_all_of(alone)
    if followers:
        print(f"   Una decisión por idea: {inherited} planos siguen la fuente de su idea sin llamar al juez; "
              f"{len(alone)} se juzgan aparte")
    if over_budget is not None:
        raise over_budget
    from .budget import dead_key

    if any(dead_key(e) for e in errors):     # no key: the judge did nothing; the stage fails, the queue waits for a key
        raise RuntimeError(next(e for e in errors if dead_key(e)))
    if retired:                              # 13-12: every shot fell back to CLIP's order in silence, without a judge
        from .budget import ModelRetired, retired_message

        raise ModelRetired(retired_message(retired[0], "judge.model (o model_rest / model_hook / model_literal)"))

    # 2. Assign in shot order, never repeating a fragment.
    max_hamming = int(cfg.get("max_phash_distance", 6))
    per_source = source_cap(cfg, len(shots))           # avion8: one factory tour in 11 shots, one news aerial in 8
    # the scene search hands every shot of a scene the same few videos: spread them unless asked otherwise
    scenes = bool((ctx.section("sourcing").get("youtube") or {}).get("scene_search"))
    variety = float(cfg.get("variety_margin", 0.03 if scenes else 0) or 0)
    back_to_back = float(cfg.get("back_to_back_margin", 0.05 if scenes else 0.02) or 0)
    # judge.event_masters (true): each event's master video first, for every shot of the event the judge took it for
    masters = event_masters(shots, verdicts, candidates) if cfg.get("event_masters", True) else {}
    for event, cid in masters.items():
        print(f"   Vídeo maestro de «{event[:60]}»: {(candidates[cid].title or cid)[:70]}")
    selections: list[Selection] = []
    picked: dict[str, Option] = {}                       # shot → the option it took (its scores)
    for shot in shots:
        if shot.id in kept:
            selections.append(kept[shot.id])
            continue
        preference: list[Option] = plans[shot.id]
        judged: list[Option] = []
        verdict_info: dict[str, Any] | None = None
        if shot.id in verdicts:
            verdict_info, shown_options, judged = verdicts[shot.id]
            # Only what the judge accepted, in its order. If it rejected everything it saw, the shot
            # goes to fallback rather than to an option nobody looked at.
            preference = judged
        elif shot.id in failed_shots and str(cfg.get("on_error", "relleno")) == "relleno":
            # the judge could not answer (twice): the fallback (which judges its own options) rather than CLIP's
            # order nobody looked at; judge.on_error: puntuacion keeps the old way
            selections.append(Selection(shotId=shot.id, status="fallback", decidedBy="fallback"))
            continue
        master = masters.get(_event_key(shot))
        if (follow := continuation(shot, shots, selections, picked, judged, master, cfg, tope.seconds(ctx))) is not None:
            preference = [follow, *preference]           # the strong moment of the shot before runs on (≤ 5 s in all)
        # within an idea (planner.ideas) its own uses of a source do not count: its cuts are meant to share one
        same_idea = {s.id for s in shots if shot.idea is not None and s.idea is not None and s.idea.id == shot.idea.id}
        counted = [s for s in selections if s.shotId not in same_idea]
        usable = [o for o in preference if (o is follow or not is_repeat(o, selections, max_hamming))
                  and not overused(o.candidateId, counted,
                                   per_source * (3 if o.candidateId == master else
                                                 2 if own_event(candidates[o.candidateId].title, shot) else 1))]
        chosen = follow if follow is not None and follow in usable else None
        picked_by = "continuación" if chosen is not None else None
        if chosen is None and judged:            # material de partida the judge accepted wins over any master
            chosen = next((o for o in usable if chosen_material(candidates[o.candidateId])), None)
            picked_by = "material" if chosen is not None else None
        if chosen is None and judged:
            chosen = next((o for o in usable if o.candidateId == master), None)
            picked_by = "maestro" if chosen is not None else None
        if chosen is None and same_idea and selections and selections[-1].shotId in same_idea and usable:
            chosen = usable[0]                           # the idea's next cut: the judge's first choice, no variety push
        if chosen is None:
            chosen = prefer_variety(usable, selections, variety, back_to_back,
                                    lambda o, shot=shot: own_event(candidates[o.candidateId].title, shot))
            if chosen is not None:
                picked_by = ("variedad" if usable and chosen is not usable[0] else
                             "juez" if judged else
                             "puntuación-por-error-del-juez" if shot.id in failed_shots else "puntuación")
        if chosen is None:
            selections.append(Selection(shotId=shot.id, status="fallback", decidedBy="fallback",
                                        judge=_verdict(verdict_info, None, cfg)))
            continue
        picked[shot.id] = chosen
        decided_by = "judge" if (chosen is follow or any(chosen is o for o in judged)) else "score"
        candidate = candidates[chosen.candidateId]
        selections.append(Selection(
            shotId=shot.id,
            status="selected",
            decidedBy=decided_by,
            candidateId=chosen.candidateId,
            source=chosen.source,
            kind=chosen.kind,
            start=chosen.start,
            end=chosen.end,
            analysisPath=chosen.analysisPath,
            mediaUrl=candidate.mediaUrl,
            url=candidate.url,
            title=candidate.title,
            channel=candidate.channel,
            license=candidate.license,
            credit=candidate.credit,
            attribution=candidate.attribution,
            score=chosen.total,
            judge=_verdict(verdict_info, chosen, cfg),
            phash=chosen.phash,
            master=bool(master) and chosen.candidateId == master,
            judgeRank=next((n for n, o in enumerate(judged, start=1) if o is chosen), None),
            alternatives=[(o.candidateId, o.start, o.end) for o in judged if o is not chosen][:3],
            pickedBy=picked_by,
            thumbnailsOnly=bool(shot.id in verdicts and verdicts[shot.id][1]
                                and all(o.pass_ == "coarse" for o in verdicts[shot.id][1] if o.kind == "video")),
        ))

    stats: dict[str, int | float] = {
        "shots": len(selections),
        "judgeCalls": sum(1 for info, _, _ in verdicts.values() if "inherited" not in info),
        "byIdea": sum(1 for info, _, _ in verdicts.values() if "inherited" in info),
        "judgeErrors": len(errors),
        "byJudge": sum(s.decidedBy == "judge" for s in selections),
        "byScore": sum(s.decidedBy == "score" for s in selections),
        "fallback": sum(s.status == "fallback" for s in selections),
        "fromMaster": sum(1 for sh, s in zip(shots, selections) if s.candidateId and s.candidateId == masters.get(_event_key(sh))),
    }
    for selection in selections:
        if selection.source:
            stats[f"source:{selection.source}"] = stats.get(f"source:{selection.source}", 0) + 1
    from . import editor

    selections = editor.apply_footage(ctx, selections)     # footage the editor swapped by hand
    result = SelectionFile(slug=ctx.slug, selections=selections, stats=stats)
    ctx.write_json(OUTPUT, result.model_dump(exclude_none=True))
    spent = sum(e["usd"] for e in (ctx.read_json("costs.json").get("entries", []) if (ctx.work_dir / "costs.json").is_file() else [])
                if e.get("stage") == STAGE)
    print(f"   Elegidos: {stats['byScore']} por puntuación, {stats['byJudge']} por el juez, {stats['fallback']} a fallback")
    print("   Fuentes: " + ", ".join(f"{k.split(':')[1]} {v}" for k, v in stats.items() if k.startswith("source:")))
    print(f"   Juez: {len(verdicts)} llamadas · gasto acumulado del juez {spent:.3f} $ · {time.monotonic() - started:.0f} s")
    for error in errors[:5]:
        print(f"   AVISO juez: {error}")


def _judge_with_retry(call: Any, cfg: dict[str, Any]) -> dict[str, Any]:
    """One more try after a pause (judge.error_retries, 1): a passing API error used to send the shot straight to
    CLIP's order in silence. A dead key is not retried."""

    from .budget import dead_key, retired_text

    tries = int(cfg.get("error_retries", 1)) + 1
    for attempt in range(tries):
        try:
            return call()
        except Exception as error:
            if attempt + 1 >= tries or dead_key(str(error)) or retired_text(error):
                raise                        # a dead key or a retired model fails the same way every time
            time.sleep(float(cfg.get("error_pause_seconds", 5)) * (attempt + 1))
    raise AssertionError("inalcanzable")


def rounds_for(shot: Any, cfg: dict[str, Any], in_hook: bool) -> int:
    """How many sheets of options the judge may see for a shot: `rounds` (2) in the hook; outside it `rounds_rest`;
    for a literal idea outside the hook `rounds_literal` (off: the same as rounds_rest). 27-11: three candidates,
    judged once, decided whether «that very thing» had any footage at all."""

    rounds = int(cfg.get("rounds", 2))
    if in_hook:
        return rounds
    rest = int(cfg.get("rounds_rest", rounds))
    idea = getattr(shot, "idea", None)
    if idea is not None and getattr(idea, "kind", None) == "literal":
        return int(cfg.get("rounds_literal", rest))
    return rest


def _save_sheet_context(path: Path, shot: Shot, options: list[Option], sources: str, topic: str, subject: str,
                        hook: bool, verdict: dict[str, Any]) -> None:
    """Next to each saved sheet (work/<slug>/judge/<shot>.jpg) what the judge was asked and answered, so another model
    can judge the same sheets later (python -m pipeline.rejuzgar) and the verdicts be compared."""

    try:
        path.write_text(json.dumps({
            "shotId": shot.id, "letters": LETTERS[: len(options)], "sources": sources, "topic": topic,
            "subject": subject, "hook": hook,
            "options": [{"candidateId": o.candidateId, "start": o.start, "end": o.end, "pass": o.pass_} for o in options],
            "verdict": {k: verdict.get(k) for k in ("ranking", "reason", "confidence") if k in verdict},
        }, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _verdict(info: dict[str, Any] | None, chosen: Option | None, cfg: dict[str, Any]) -> JudgeVerdict | None:
    if info is None:
        return None
    return JudgeVerdict(
        choice=info["ranking"][0] if info.get("ranking") else "none",
        selectedStart=chosen.start if chosen else None,
        selectedEnd=chosen.end if chosen else None,
        score=float(info.get("score", 0)),
        reason=str(info.get("reason", ""))[:500],
        confidence=float(info.get("confidence", 0)),
        model=str(cfg.get("model", "claude-haiku-5-5")),
        round=int(info.get("round", 1)),
    )


def _unreachable(ctx: RunContext) -> set[str]:
    """«yt:<id>» of the videos whose clips cannot be downloaded now (sourcing.youtube.unreachable_videos)."""

    from .sourcing.youtube import unreachable_videos

    yt_cfg = ctx.section("sourcing").get("youtube", {})
    days = float(yt_cfg.get("refused_days", 7))
    return {f"yt:{video}" for video in unreachable_videos(ctx.cache_dir, days,
                                                          without_hls=not yt_cfg.get("byte_ranges", False))}


def validate(ctx: RunContext) -> bool:
    selections = SelectionFile.model_validate(ctx.read_json(OUTPUT)).selections
    gone = _unreachable(ctx)
    stuck = [s.shotId for s in selections if s.status == "selected" and s.candidateId in gone]
    if stuck:   # elcrimendepazos 13/11: the HD download refused them and every retry chose them again
        print(f"   judge: {len(stuck)} planos eligieron vídeos que no se pueden bajar en HD ({', '.join(stuck[:6])}…); "
              "se eligen otros")
        return False
    return True


def too_rejected(ctx: RunContext) -> str | None:
    """`judge.parar_si_rechaza` (off: 0): when the judge turned down that % of the footage shots or more, the video
    stops before the HD downloads and the fill-in's second searches — the part that spends the most proxy on a story
    nobody filmed. elasesinodelkickboxing: 254 of 343 rejected, then 7.9 GB of proxy and 6 h to end with 70 % of the
    shots empty. A message saying why, or None to go on."""

    limit = float(ctx.section("judge").get("parar_si_rechaza") or 0)
    if limit <= 0 or not (ctx.work_dir / OUTPUT).is_file():
        return None
    try:
        selections = SelectionFile.model_validate(ctx.read_json(OUTPUT)).selections
    except ValueError:
        return None
    if len(selections) < 20:                     # too few shots to judge a whole story by
        return None
    # the judge's own refusals (it saw the options and said none) against shots with no verdict at all (the judge
    # failed — 11-12: a retired model_literal — or there was nothing to show it): both are shots without footage and
    # stop the video at the same limit, but only the first is «this story has no images»; the second is a fault
    # (the breaker counts it, cortacircuitos.NOT_OURS does not match it)
    empty = [s for s in selections if s.status == "fallback"]
    refused = sum(1 for s in empty if s.judge is not None)
    unjudged = len(empty) - refused
    share = 100 * len(empty) / len(selections)
    if share < limit:
        return None
    how_on = f"para seguir igualmente, judge: {{parar_si_rechaza: 0}} en su config.yaml"
    if 100 * refused / len(selections) >= limit:
        return (f"el juez rechazó {refused} de {len(selections)} planos ({100 * refused / len(selections):.0f} %, límite "
                f"{limit:.0f} %): de esta historia casi no hay imágenes. Reescribe el guion sobre lo que sí se grabó, añade "
                f"material de partida o permite el stock (fallback: {{pexels_for_person: true}}); {how_on}")
    return (f"sin veredicto del juez en {unjudged} de {len(selections)} planos ({len(empty)} de {len(selections)} sin imagen, "
            f"{share:.0f} %, límite {limit:.0f} %; rechazados de verdad: {refused}): el juez falló o no hubo candidatos. Mira "
            f"los avisos «juez:» del log (modelo retirado, clave, proxy) antes de reintentar; {how_on}")

