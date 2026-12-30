"""Stage 10 — render out/<slug>/video-final.mp4 from work/<slug>/timeline.json.

Chrome (Remotion) costs ~150 ms per 1080p frame on a small machine, but most shots are
plain footage with a static credit badge, which ffmpeg can compose far faster. So the render
is hybrid, with the same pixels:

- "fast" shots (video b-roll, no panel/stat/chapter on top) → ffmpeg: the normalised clip
  (already 1920x1080, 30 fps) + the credit badge, drawn once per credit by Remotion as a
  transparent PNG (composition "Badges");
- every other shot (panels, stats, chapters, stills with Ken Burns, split screens) → one
  Remotion pass over a condensed timeline that contains only those shots, back to back;
- audio → ffmpeg: narration + optional music ducked under the voice + optional SFX, mastered
  to -16 LUFS with two-pass loudnorm (the same mix AudioBed plays in Remotion Studio);
- all segments share the same x264 settings and are joined without re-encoding.

Segments are cached by content, so a re-render after a small change only redoes what changed.
`render.hybrid: false` renders the whole timeline with Remotion instead (slow, reference).
"""

from __future__ import annotations

import glob
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:                       # the return types of the audio curves; numpy is imported where it is used
    import numpy as np

from . import depth, etiquetas_color
from .context import RunContext
from .encoder import use_nvenc, video_args
from .postflight import enforce_postflight, inspect_render, write_postflight_report
from .schemas import Timeline


STAGE = "render"
OUTPUT = "video-final.mp4"
# The render works on this name and only renames it to OUTPUT once the doctor, the look, the subtitles and the
# postflight are through: a cut or a failure in between never leaves a half-made video under the name that tells the
# queue (housekeeping.is_done) and the studio «finished».
WORKING = ".video-final.render.mp4"
IN_PROGRESS = ".haciendo"     # out/<slug>/: from the render's start to the last stage's end (housekeeping.is_done)
VERSION = 1
RAMP_FRAMES = 8          # music fade around speech, as in remotion/components/AudioBed.tsx
MUSIC_LUFS = -20         # the bed before music_volume / ducking (the voice is ~-23 LUFS before mastering)
SFX_FRAMES = 90          # each SFX plays at most 3 s, as in AudioBed


@dataclass
class Segment:
    kind: str                         # "ffmpeg" (one fast shot) or "remotion" (a run of slow shots)
    start: int                        # frame in the final video
    frames: int
    shots: list[dict[str, Any]] = field(default_factory=list)
    condensed_start: int = 0          # where the run begins in the condensed Remotion render
    offset: int = 0                   # ffmpeg: frames of the shot before this piece (a shot split around a label)


# CSS sepia(0.22) as a colour matrix, as in remotion/components/ArchiveFootage.tsx
SEPIA = "colorchannelmixer=rr=0.866:rg=0.169:rb=0.042:gr=0.077:gg=0.931:gb=0.037:br=0.060:bg=0.117:bb=0.809"


def zoom_filter(zoom: list[float] | None, width: int, height: int, fps: int) -> str:
    """Scale up around the centre from frame zoom[0], over zoom[1] frames, to zoom[2] (ease-out, then hold)."""

    if not zoom:
        return ""
    start, frames, scale = float(zoom[0]), max(1.0, float(zoom[1])), float(zoom[2])
    z = f"(1+{scale - 1:.4f}*(1-pow(1-clip((t*{fps}-{start:.1f})/{frames:.1f},0,1),3)))"
    return (f",scale=w='2*trunc({width}*{z}/2)':h='2*trunc({height}*{z}/2)':eval=frame:flags=bicubic,"
            f"crop={width}:{height}:(iw-{width})/2:(ih-{height})/2")


def shot_filter(media: dict[str, Any], frames: int, fps: int) -> str:
    """ffmpeg chain for one fast shot: speed, zoom and, for archive footage, the film look between black bars."""

    rate = float(media.get("rate") or 1.0)
    chain = "setpts=PTS-STARTPTS" + (f",setpts=PTS/{rate:.4f},fps={fps}" if rate < 0.999 else "")
    width, height = int(media.get("width") or 1920), int(media.get("height") or 1080)
    chain += zoom_filter(media.get("zoom"), width, height, fps)
    if media.get("mono"):
        chain += ",hue=s=0,eq=contrast=1.08"
    if media.get("layout") == "archive":
        chain += (f",eq=contrast=1.06:saturation=0.88:brightness=-0.02,{SEPIA},noise=alls=12:allf=t,"
                  f"vignette=angle=PI/5,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:black")
    return chain + f",tpad=stop_mode=clone:stop={frames}"


MIN_FAST = 15             # a stretch of plain footage shorter than this stays in Remotion (not worth a segment)


def _covered(a: int, b: int, overlays: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """Frames of [a, b) with something drawn over or moving the footage, merged into ranges."""

    spans = sorted((max(a, o["from"]), min(b, o["from"] + o["durationInFrames"])) for o in overlays
                   if o["from"] < b and a < o["from"] + o["durationInFrames"])
    merged: list[list[int]] = []
    for x, y in spans:
        if merged and x <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], y)
        else:
            merged.append([x, y])
    return [(x, y) for x, y in merged]


def shot_pieces(shot: dict[str, Any], overlays: list[dict[str, Any]], hybrid: bool = True) -> list[tuple[str, int, int]]:
    """(kind, start, end) of a shot: plain footage goes to ffmpeg; only the frames with a label, transition,
    shake or graphic over them (or a shot that is not plain footage at all) go to Remotion."""

    a, b = shot["from"], shot["from"] + shot["durationInFrames"]
    media = shot.get("media") or {}
    # effects chosen in the editor (colour, blur, camera move…) and pieces of a split shot are drawn by Remotion
    edited = bool(shot.get("fx")) or bool(shot.get("offset"))
    plain = (shot["type"] == "broll" and media.get("kind") == "video" and media.get("layout", "full") in ("full", "archive")
             and not shot.get("groupId") and not edited)
    card = (shot["type"] == "broll" and media.get("kind") in ("video", "image") and media.get("layout") == "card"
            and not shot.get("groupId") and not edited)
    # a photo with the parallax move (ParallaxPhoto.tsx, without a cut-out) or full screen with its Ken Burns
    # (BRoll.tsx): ffmpeg draws them too, in pieces like footage
    plain = plain or is_parallax(shot) or is_kenburns(shot)
    if hybrid and card:            # a framed card is composed by ffmpeg too, but only whole (its pop-in and push)
        return [("remotion" if _covered(a, b, overlays) else "ffmpeg", a, b)]
    if not hybrid or not plain:
        return [("remotion", a, b)]
    pieces: list[tuple[str, int, int]] = []
    cursor = a
    for x, y in [*_covered(a, b, overlays), (b, b)]:
        if x > cursor:
            pieces.append(("ffmpeg" if x - cursor >= MIN_FAST else "remotion", cursor, x))
        if y > x:
            pieces.append(("remotion", x, y))
        cursor = max(cursor, y)
    out: list[tuple[str, int, int]] = []
    for kind, x, y in pieces:                     # neighbouring Remotion bits become one
        if out and out[-1][0] == kind == "remotion" and out[-1][2] == x:
            out[-1] = (kind, out[-1][1], y)
        else:
            out.append((kind, x, y))
    return out


def is_parallax(shot: dict[str, Any]) -> bool:
    """A full-screen photo with the parallax move that ffmpeg can draw (FramedParallax in ParallaxPhoto.tsx)."""

    media = shot.get("media") or {}
    return (shot["type"] == "broll" and media.get("kind") == "image" and media.get("layout") == "parallax"
            and not media.get("cutout") and not shot.get("groupId") and not shot.get("fx") and not shot.get("offset"))


def is_kenburns(shot: dict[str, Any]) -> bool:
    """A full-screen photo with its slow Ken Burns move that ffmpeg can draw (KenBurns in BRoll.tsx)."""

    media = shot.get("media") or {}
    return (shot["type"] == "broll" and media.get("kind") == "image" and media.get("layout", "full") == "full"
            and not shot.get("groupId") and not shot.get("fx") and not shot.get("offset"))


def _js_mod3(value: int) -> int:
    """(value % 3) as JavaScript says it: the sign of the dividend."""

    return int(math.fmod(value, 3))


def kenburns_move(seed: str) -> tuple[bool, int, int]:
    """(zoom in?, dx, dy) of KenBurns in BRoll.tsx for this shot: `h >> 3` there works on a signed 32-bit int."""

    h = _seed_hash(seed)
    signed = h - (1 << 32) if h >= (1 << 31) else h
    return h % 2 == 0, _js_mod3(signed >> 3) - 1, _js_mod3(signed >> 5) - 1


KENBURNS_PAD = 200        # black around the photo: a drift past its edge shows black, as the component does


def kenburns_graph(seed: str, frames: int, badge: bool, mono: bool = False) -> str:
    """ffmpeg graph for a full-screen photo: [0] the photo already covering 1920x1080, [1] the credit badge. As
    KenBurns: scale 1 → 1.08 (or back) around the centre, and a drift of dx·1.5 % and dy·1 % of the frame scaled
    with it. The black border goes on before scaling and the crop is placed with the scaled size worked out in
    the expression itself: pad, crop and overlay keep the size of the FIRST frame (iw goes stale), which put the
    drift at twice its size when this was written with them."""

    zoom_in, dx, dy = kenburns_move(seed)
    p = f"(n/{max(1, frames)})"
    scale = f"(1+0.08*{p})" if zoom_in else f"(1.08-0.08*{p})"
    w, h = 1920 + 2 * KENBURNS_PAD, 1080 + 2 * KENBURNS_PAD
    sw, sh = f"(2*trunc({w}*{scale}/2))", f"(2*trunc({h}*{scale}/2))"
    tx, ty = f"({dx * 0.015 * 1920:.3f}*{p})", f"({dy * 0.01 * 1080:.3f}*{p})"
    graph = (f"[0:v]pad={w}:{h}:{KENBURNS_PAD}:{KENBURNS_PAD}:black,"
             f"scale=w='{sw}':h='{sh}':eval=frame:flags=bicubic,"
             f"crop=1920:1080:x='({sw}-1920)/2-{scale}*{tx}':y='({sh}-1080)/2-{scale}*{ty}',setsar=1"
             + (",hue=s=0,eq=contrast=1.08" if mono else "") + ",format=yuv420p")
    graph += "[k];[k][1:v]overlay=0:0:format=auto,format=yuv420p[v]" if badge else "[v]"
    return graph


def _seed_hash(text: str) -> int:
    """hash() of the Remotion components: the same per-shot choice (which way the photo drifts)."""

    h = 7
    for char in text:
        h = (h * 31 + ord(char)) & 0xFFFFFFFF
    return h


PARALLAX_BOX = (1574.4, 842.4)    # ParallaxPhoto.tsx: the framed photo is 78 % high, at most 82 % wide (border box)
PARALLAX_BORDER = 4
PARALLAX_MARGIN = 110              # room around the frame for its shadow (0 22px 40px)


def parallax_box(media: dict[str, Any]) -> tuple[int, int]:
    """Size of the photo inside the frame: the frame is 78 % of the height with the photo's aspect, at most 82 % of
    the width, its 4 px border inside that size (border-box, as Chrome draws it)."""

    w, h = media.get("width") or 16, media.get("height") or 9
    outer_w, outer_h = min(PARALLAX_BOX[1] * w / h, PARALLAX_BOX[0]), PARALLAX_BOX[1]
    return round(outer_w) - 2 * PARALLAX_BORDER, round(outer_h) - 2 * PARALLAX_BORDER


def parallax_graph(seed: str, frames: int, badge: bool) -> str:
    """ffmpeg graph for a parallax photo: [0] the blurred backdrop at an eighth of the size (260x155), [1] the framed
    photo with its border and shadow (RGBA), [2] the credit badge. As FramedParallax: the backdrop grows from 1.1 to
    1.15 and drifts 60 px one way; the photo grows 6 % and drifts 40 px the other way, over the whole shot."""

    d = 1 if _seed_hash(seed) % 2 == 0 else -1
    p = f"(n/{max(1, frames)})"
    graph = (f"[0:v]scale=w='2*trunc(2080*(1.1+0.05*{p})/2)':h='2*trunc(1240*(1.1+0.05*{p})/2)':eval=frame:flags=bicubic,"
             f"crop=1920:1080:x='80+{60 * d}*{p}':y=80,setsar=1,format=yuv420p[bg];"
             f"[1:v]scale=w='2*trunc(iw*(1+0.06*{p})/2)':h='2*trunc(ih*(1+0.06*{p})/2)':eval=frame:flags=bicubic,"
             f"format=yuva420p[fg];"          # composed in YUV: 3x faster than RGBA, the same picture
             f"[bg][fg]overlay=x='960+{40 * d}*{p}-overlay_w/2':y='540-overlay_h/2':eval=frame:format=yuv420")
    graph += "[o];[o][2:v]overlay=0:0:format=auto,format=yuv420p[v]" if badge else ",format=yuv420p[v]"
    return graph


def is_fast(shot: dict[str, Any], groups: list[dict[str, Any]] = ()) -> bool:
    """The whole shot goes to ffmpeg."""

    return [p[0] for p in shot_pieces(shot, list(groups))] == ["ffmpeg"]


CARD_MAX = (1480, 830)     # as remotion/components/FramedCard.tsx
CARD_MARGIN = 200          # room around the card for its shadow (0 30px 90px)


def card_box(media: dict[str, Any]) -> tuple[int, int]:
    """Inner size of a framed card (FramedCard.tsx): the source's aspect inside 1480x830."""

    w, h = media.get("width"), media.get("height")
    aspect = w / h if w and h else 16 / 9
    if aspect >= CARD_MAX[0] / CARD_MAX[1]:
        return CARD_MAX[0], round(CARD_MAX[0] / aspect)
    return round(CARD_MAX[1] * aspect), CARD_MAX[1]


def card_graph(media: dict[str, Any], frames: int, fps: int, badge: bool) -> str:
    """ffmpeg graph for a framed card: [0] the clip or photo, [1] the card's border and shadow (PNG), [2] the
    channel background, [3] the credit badge. Pops in (8 frames) and pushes in to 1.035 over the shot."""

    w, h = card_box(media)
    w, h = w - 10, h - 10                               # border-box: the 5 px border is inside the card's size
    sw, sh = w, h                                       # object-fit: cover of the source into the card
    if media.get("width") and media.get("height"):
        k = max(w / media["width"], h / media["height"])
        sw, sh = max(w, math.ceil(media["width"] * k)), max(h, math.ceil(media["height"] * k))
    rate = float(media.get("rate") or 1.0)
    src = "setpts=PTS-STARTPTS" + (f",setpts=PTS/{rate:.4f},fps={fps}" if rate < 0.999 else "")
    aw, ah = w + 10 + 2 * CARD_MARGIN, h + 10 + 2 * CARD_MARGIN
    e = "(1-pow(1-min(1,n/8),3))"
    scale = f"((0.94+0.06*{e})*(1+0.035*n/{max(1, frames)}))"
    graph = (f"[0:v]{src},scale={sw}:{sh}:flags=bicubic,crop={w}:{h},setsar=1,format=rgba,"
             f"tpad=stop_mode=clone:stop={frames}[v];"
             f"[1:v]format=rgba[f];[f][v]overlay={CARD_MARGIN + 5}:{CARD_MARGIN + 5}:format=auto[c];"
             f"[c]scale=w='2*trunc({aw}*{scale}/2)':h='2*trunc({ah}*{scale}/2)':eval=frame:flags=bicubic,"
             f"fade=t=in:s=0:n=6:alpha=1[cs];"
             f"[2:v][cs]overlay=x='960-overlay_w/2':y='528-overlay_h/2':eval=frame:format=auto")
    graph += "[o];[o][3:v]overlay=0:0:format=auto,format=yuv420p[v2]" if badge else ",format=yuv420p[v2]"
    return graph


def plan_segments(timeline: dict[str, Any], hybrid: bool = True) -> list[Segment]:
    segments: list[Segment] = []
    condensed = 0
    overlays = [*(timeline.get("groups") or []), *(timeline.get("labels") or []),   # anything drawn over the footage
                *(timeline.get("transitions") or []), *(timeline.get("shakes") or [])]  # or moving it (zoom / whip / shake)
    for shot in timeline["shots"]:
        if hybrid and shot["type"] == "endscreen" and not _covered(shot["from"], shot["from"] + shot["durationInFrames"], overlays):
            # the same in every video of the channel: rendered once and cached (Renderer.endscreen)
            segments.append(Segment("endscreen", shot["from"], shot["durationInFrames"], [shot]))
            continue
        vertical_card = timeline.get("height", 0) > timeline.get("width", 1) and (
            (shot.get("media") or {}).get("layout") == "card" or is_parallax(shot))      # ffmpeg draws them only at 16:9
        pieces = ([("remotion", shot["from"], shot["from"] + shot["durationInFrames"])] if vertical_card   # drawn as
                  else shot_pieces(shot, overlays, hybrid))                                                 # plain b-roll
        for kind, x, y in pieces:
            offset = x - shot["from"]
            if kind == "ffmpeg":
                segments.append(Segment("ffmpeg", x, y - x, [shot], offset=offset))
                continue
            # a piece of a longer shot: Remotion draws only its frames, starting `offset` frames into the shot
            # (a shot already split in the editor carries its own offset into the clip: the two add up)
            piece = shot if len(pieces) == 1 else {**shot, "id": f"{shot['id']}~{offset}", "from": x,
                                                   "durationInFrames": y - x, "offset": int(shot.get("offset") or 0) + offset,
                                                   "fullDuration": shot.get("fullDuration") or shot["durationInFrames"]}
            if segments and segments[-1].kind == "remotion":
                segments[-1].shots.append(piece)
                segments[-1].frames += y - x
            else:
                segments.append(Segment("remotion", x, y - x, [piece], condensed))
            condensed += y - x
    return segments


def condensed_props(timeline: dict[str, Any], segments: list[Segment]) -> dict[str, Any]:
    """The slow shots back to back; groups keep their shape, shifted with their shots."""

    shift: dict[str, int] = {}
    shots = []
    for segment in segments:
        if segment.kind != "remotion":
            continue
        offset = segment.start - segment.condensed_start
        for shot in segment.shots:
            shift[shot["id"]] = offset
            shots.append({**shot, "from": shot["from"] - offset})
    def shifted(items: list[dict[str, Any]], what: str) -> list[dict[str, Any]]:
        # An overlay lies inside one run of slow shots (every shot it touches is slow): shift it with them.
        out = []
        for item in items:
            owner = next((s for s in shots if s["from"] + shift[s["id"]] <= item["from"]
                          < s["from"] + shift[s["id"]] + s["durationInFrames"]), None)
            if owner is None:
                raise RuntimeError(f"{what} en el fotograma {item['from']} no cae en un tramo de Remotion")
            out.append({**item, "from": item["from"] - shift[owner["id"]]})
        return out

    groups = shifted(timeline["groups"], "Un grupo")
    labels = shifted((timeline.get("labels") or []), "Un rótulo")
    transitions = shifted((timeline.get("transitions") or []), "Una transición")
    shakes = shifted((timeline.get("shakes") or []), "Un temblor")
    total = sum(s["durationInFrames"] for s in shots)
    audio = {**timeline["audio"], "music": None, "speech": [], "sfx": [], "clips": [], "voiceFrom": 0}
    return {**timeline, "durationInFrames": total, "shots": shots, "groups": groups, "labels": labels,
            "transitions": transitions, "shakes": shakes, "audio": audio}


def media_seconds(path: Path) -> float:
    result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                            capture_output=True, text=True)
    try:
        return float(result.stdout.strip())
    except ValueError:
        return 0.0


def graphic_media(graphic: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Photos/clips a graphic shows (rank, specs, both sides of a comparison, a spotlight's frames…)."""

    found: list[dict[str, Any]] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            if value.get("src") and value.get("kind") in ("image", "video"):
                found.append(value)
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(graphic or {})
    return found


def voice_chains(index: int, voice_from: int, gaps: list, fps: int, stereo: str) -> list[str]:
    """The narration, delayed by the cold open and split at each moment so it pauses there."""

    delay = round(voice_from / fps * 1000)
    if not gaps:
        return [f"[{index}:a]{stereo}" + (f",adelay={delay}:all=1" if delay else "") + "[voice]"]
    cuts = [0, *[at for at, _ in gaps]]
    chains = [f"[{index}:a]{stereo},asplit={len(cuts)}" + "".join(f"[vs{k}]" for k in range(len(cuts)))]
    shift = 0
    for k, start in enumerate(cuts):
        if k:
            shift += gaps[k - 1][1]
        end = f":end={cuts[k + 1] / fps:.4f}" if k + 1 < len(cuts) else ""
        ms = round((voice_from + start + shift) / fps * 1000)
        chains.append(f"[vs{k}]atrim=start={start / fps:.4f}{end},asetpts=PTS-STARTPTS"
                      + (f",adelay={ms}:all=1" if ms else "") + f"[vp{k}]")
    chains.append("".join(f"[vp{k}]" for k in range(len(cuts))) + f"amix=inputs={len(cuts)}:normalize=0,asetpts=N/SR/TB[voice]")   # continuous timestamps, or apad never ends
    return chains


def music_volume_expr(speech: list[list[int]] | list[tuple[int, int]], fps: int, total: int,
                      music: float, ducked: float) -> str:
    """ffmpeg `volume` expression (t in seconds) for AudioBed's ducking curve."""

    ramp = RAMP_FRAMES / fps
    gaps, cursor = [], 0
    for a, b in speech:
        if a > cursor:
            gaps.append((cursor, a, cursor > 0))
        cursor = max(cursor, b)
    if cursor < total:
        gaps.append((cursor, total, True))
    if not speech:
        return f"{music:.5f}"
    terms = [f"{ducked:.5f}"]
    for a, b, after_speech in gaps:
        t0, t1 = a / fps, b / fps
        near = [f"(t-{t0:.4f})"] if after_speech else []
        if b < total:
            near.append(f"({t1:.4f}-t)")
        dist = near[0] if len(near) == 1 else f"min({near[0]},{near[1]})"
        level = f"min(1,{dist}/{ramp:.4f})" if near else "1"
        terms.append(f"{music - ducked:.5f}*between(t,{t0:.4f},{t1:.4f})*{level}")
    return "+".join(terms)


ENVELOPE_RATE = 1000      # samples per second of the music volume track


def music_volume_curve(speech: list[list[int]] | list[tuple[int, int]], fps: int, total: int,
                       music: float, ducked: float, rate: int = ENVELOPE_RATE) -> "np.ndarray":
    """The same ducking curve as music_volume_expr, sampled `rate` times a second. A long video makes the
    expression thousands of terms long, more than ffmpeg can build ("Cannot allocate memory")."""

    import numpy as np

    t = np.arange(int(math.ceil(total / fps * rate)) + 1, dtype=np.float64) / rate
    if not speech:
        return np.full_like(t, music)
    ramp = RAMP_FRAMES / fps
    gaps, cursor = [], 0
    for a, b in speech:
        if a > cursor:
            gaps.append((cursor, a, cursor > 0))
        cursor = max(cursor, b)
    if cursor < total:
        gaps.append((cursor, total, True))
    curve = np.full_like(t, ducked)
    for a, b, after_speech in gaps:
        t0, t1 = a / fps, b / fps
        inside = (t >= t0) & (t <= t1)
        level = np.ones_like(t)
        if after_speech:
            level = np.minimum(level, (t - t0) / ramp)
        if b < total:
            level = np.minimum(level, (t1 - t) / ramp)
        curve += np.where(inside, (music - ducked) * np.clip(level, None, 1), 0.0)
    return curve


REVEAL_HIT = "golpe-revelacion"     # the sound of a reveal (timeline.cue_sounds)
DROP_SECONDS, DROP_FADE, DROP_FLOOR = 1.4, 0.35, 0.05     # the music goes out this long before the hit…
LIFT, LIFT_SECONDS = 1.6, 3.0                             # …and comes back this much louder, settling in 3 s


def music_drops(sfx: list[dict[str, Any]], fps: int, total: int, rate: int = ENVELOPE_RATE) -> "np.ndarray | None":
    """What multiplies the music around each reveal: silence before it, a lift after it (None without reveals). It is read
    from the sounds themselves, so moving or deleting the hit in the editor moves or deletes its silence."""

    import numpy as np

    hits = [s["from"] / fps for s in sfx if REVEAL_HIT in Path(s["src"]).name]
    if not hits:
        return None
    t = np.arange(int(math.ceil(total / fps * rate)) + 1, dtype=np.float64) / rate
    gain = np.ones_like(t)
    for hit in hits:
        before = (t >= hit - DROP_SECONDS) & (t < hit)
        gain[before] = np.maximum(DROP_FLOOR, 1 - (t[before] - (hit - DROP_SECONDS)) / DROP_FADE)
        after = (t >= hit) & (t < hit + LIFT_SECONDS)
        gain[after] = 1 + (LIFT - 1) * (1 - (t[after] - hit) / LIFT_SECONDS)
    return gain


def write_envelope(curve: "np.ndarray", path: Path, rate: int = ENVELOPE_RATE) -> None:
    """A mono 16-bit WAV whose samples are the gain (1.0 = full scale), multiplied into the music by ffmpeg."""

    import wave

    import numpy as np

    data = (np.clip(curve, 0, 1) * 32767).astype("<i2").tobytes()
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(data)


def _hash(*parts: Any) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(json.dumps(part, sort_keys=True, default=str).encode())
    return digest.hexdigest()[:16]


def _file_sig(path: Path) -> list:
    stat = path.stat()
    return [path.name, stat.st_size, int(stat.st_mtime)]


_SIG_CACHE: dict[str, tuple[tuple[int, int], str]] = {}     # remotion/ file → (mtime, size), content hash
RUN_TIMEOUT = 4 * 3600      # one ffmpeg pass of the whole film at most: a hung ffmpeg never holds the render for ever


# Remotion's own progress (non-TTY with --log=info: «Rendered 120/8620, time remaining: …», then «Encoded …»)
REMOTION_PROGRESS = re.compile(r"\b(Rendered|Encoded)\s+(\d+)/(\d+)")


def _stop_tree(process: subprocess.Popen) -> None:
    """npx → node → Chrome: the whole group goes (a Chrome left behind keeps its cores)."""

    try:
        if hasattr(os, "killpg"):
            os.killpg(process.pid, 15)
        else:
            process.terminate()
        process.wait(timeout=30)
    except Exception:
        try:
            if hasattr(os, "killpg"):
                os.killpg(process.pid, 9)
            else:
                process.kill()
        except Exception:
            pass


REMOTION_FRAME = re.compile(r"An error occurred while rendering frame (\d+)")
REMOTION_CLIP = re.compile(r"/proxy\?src=([^&\s]+)(?:&time=([\d.]+))?")


def remotion_error(lines: list[str]) -> str:
    """What broke, in one line: «fotograma 4731 · clip s062.mp4 (segundo 1.2) · moov atom not found». Remotion says it
    BEFORE a long stack and a piece of its own source, so the last 1500 characters held only «throw new
    Error(cleanedUpErrorMessage)» (22-12: gym29 failed three times and nobody could tell why). '' = not recognised."""

    from urllib.parse import unquote

    start = next((i for i, line in enumerate(lines) if REMOTION_FRAME.search(line)), None)
    if start is None:
        return ""
    said = []
    for line in lines[start + 1:]:
        text = line.strip()
        if re.match(r"at (\S+ \(|async |\S+:\d+)", text) or re.match(r"\d+ │", text):
            break                                        # the stack: nothing about the cause from here on
        if text:
            said.append(re.sub(r"^(?:Error\s+)+", "", text))
    if len(said) > 1 and said[0].startswith("Command failed"):
        said = said[1:]                                  # the ffprobe command line itself: what ffprobe said comes after
    # the clip whose request was refused (the error may name only a temporary copy)
    refused = next((m for line in reversed(lines[:start]) if "status of 500" in line and (m := REMOTION_CLIP.search(line))), None)
    parts = [f"fotograma {REMOTION_FRAME.search(lines[start]).group(1)}"]
    if refused:
        parts.append(f"clip {unquote(refused.group(1)).split('/')[-1]}"
                     + (f" (segundo {float(refused.group(2)):.1f})" if refused.group(2) else ""))
    return " · ".join([*parts, " ".join(said)[:500] or "sin más detalle"])


def run_remotion(cmd: list[str], cwd: str, what: str, limit_seconds: float, stall_seconds: float,
                 every_seconds: float = 300, log: Any = print) -> None:
    """A Remotion render with its progress read as it goes (21-12: gym1.2 rendered 6 h, 8.620 frames, and its log
    said nothing after minute 9: --log=error printed no progress). Every `every_seconds` a line «Remotion …: N/M
    fotogramas (P %) · X min» goes to the log (the parallel queue's watchdog hears it too). Stopped, with what it
    reached, when it runs past `limit_seconds` or stays `stall_seconds` without one frame more (0: no such limit)."""

    process = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                               errors="replace", bufsize=1, start_new_session=hasattr(os, "killpg"))
    tail: deque[str] = deque(maxlen=400)
    state = {"phase": "", "frames": 0, "total": 0, "moved": time.monotonic()}

    def read() -> None:
        for line in process.stdout or []:
            tail.append(line.rstrip())
            found = REMOTION_PROGRESS.search(line)
            if found and (found.group(1), int(found.group(2))) != (state["phase"], state["frames"]):
                state.update(phase=found.group(1), frames=int(found.group(2)), total=int(found.group(3)),
                             moved=time.monotonic())

    reader = threading.Thread(target=read, name="remotion-progreso", daemon=True)
    reader.start()
    started = last_line = time.monotonic()

    def reached() -> str:
        if not state["total"]:
            return "sin empezar los fotogramas"
        verb = "codificados" if state["phase"] == "Encoded" else "fotogramas"
        return f"{state['frames']}/{state['total']} {verb} ({100 * state['frames'] / state['total']:.0f} %)"

    tick = min(2.0, max(0.2, every_seconds / 2)) if every_seconds else 2.0
    while True:
        try:
            process.wait(timeout=tick)
            break
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        if limit_seconds and now - started > limit_seconds:
            _stop_tree(process)
            raise RuntimeError(f"Falló el render de Remotion ({what}): más de {limit_seconds / 60:.0f} min sin terminar "
                               f"(iba por {reached()})")
        if stall_seconds and now - state["moved"] > stall_seconds:
            _stop_tree(process)
            raise RuntimeError(f"Falló el render de Remotion ({what}): {stall_seconds / 60:.0f} min sin avanzar "
                               f"(parado en {reached()})")
        if every_seconds and now - last_line >= every_seconds:
            last_line = now
            log(f"   Remotion {what}: {reached()} · {(now - started) / 60:.0f} min")
    reader.join(10)
    if process.returncode != 0:
        why = remotion_error(list(tail))
        if why:                                          # all it said, in the log; what failed, in the error itself
            log("\n".join(tail)[-6000:])
            raise RuntimeError(f"Falló el render de Remotion ({what}): {why}")
        raise RuntimeError(f"Falló el render de Remotion ({what}):\n" + "\n".join(tail)[-1500:])


def _run(cmd: list[str], what: str, timeout: float = RUN_TIMEOUT) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Falló {what}: más de {timeout / 3600:.1f} h sin terminar") from None
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "").strip()[-1500:]
        raise RuntimeError(f"Falló {what}:\n{tail}")
    return result


NPM_TIMEOUT = 600


def missing_node_packages(root: Path) -> list[str]:
    try:
        manifest = json.loads((root / "package.json").read_text("utf-8"))
    except (OSError, ValueError):
        return []
    wanted = {**manifest.get("dependencies", {}), **manifest.get("devDependencies", {})}
    return [name for name in wanted if not (root / "node_modules" / name / "package.json").is_file()]


def ensure_node_modules(root: Path) -> None:
    """`npm install` when package.json lists a package node_modules lacks (new fonts after a git pull)."""

    missing = missing_node_packages(root)
    if not missing:
        return
    print(f"   Instalando paquetes de Node que faltan ({', '.join(missing[:4])}…): npm install")
    npm = shutil.which("npm") or "npm"
    try:
        # normally done by the queue's preflight (preflight.prepare_assets) before any video starts: here only as the
        # last resort, and never without a time limit (behind a proxy a hung install was a lost night)
        result = subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=str(root), capture_output=True,
                                text=True, timeout=NPM_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"npm install no terminó en {NPM_TIMEOUT // 60} min (ejecútalo a mano: npm ci)") from None
    if result.returncode != 0:
        raise RuntimeError(f"Falló npm install (ejecútalo a mano):\n{(result.stderr or result.stdout)[-800:]}")


def _browser(cfg: dict[str, Any]) -> str | None:
    value = str(cfg.get("browser_executable", "auto") or "auto")
    if value != "auto":
        return value
    found = sorted([*glob.glob("/opt/pw-browsers/chromium_headless_shell-*/chrome-linux/headless_shell"),
                    *glob.glob("/opt/pw-browsers/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell")])
    return found[-1] if found else None


class Renderer:
    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx
        self.cfg = ctx.section("render")
        self.fps = ctx.fps
        self.dir = ctx.work_dir / "render"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.set_encoder(use_nvenc(self.cfg))

    def set_encoder(self, nvenc: bool) -> None:
        """Every segment with the same settings (they are joined without re-encoding): the graphics card's
        encoder when it works (render.encoder: auto), else x264."""

        self.nvenc = nvenc
        self.encode = [
            *video_args(self.cfg, self.cfg.get("crf", 18), str(self.cfg.get("preset", "veryfast")), nvenc=nvenc),
            "-r", str(self.fps), "-g", str(self.fps * 2), "-video_track_timescale", str(self.fps * 512), "-an",
        ]
        self.enc_key = _hash(self.encode, VERSION)

    # --- Remotion -------------------------------------------------------------------------

    def _job_bundle(self, public: set[str], name: str) -> Path:
        """The code bundled once per code signature (cache/render/bundles/<sig>/, built under a lock by whichever
        process needs it first), and for this job a folder of hard links to it with its own public/ (hard links to
        just the files it uses). Before, every call bundled the whole code again (6-10 times a video, ~15 s each)
        and shared one bundle/ folder, so two renders could not overlap. The picture is the same: same code."""

        bundle = self._shared_bundle()
        job = self.dir / f"bundle-{name}-{os.getpid()}-{threading.get_ident()}"
        shutil.rmtree(job, ignore_errors=True)
        for source in bundle.rglob("*"):
            relative = source.relative_to(bundle)
            if relative.parts and relative.parts[0] == "public":
                continue
            target = job / relative
            if source.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(source, target)
            except OSError:
                shutil.copy2(source, target)

        def give(rel: str) -> None:
            source, target = self.ctx.work_dir / rel, job / "public" / rel
            if not rel or not source.is_file():
                return
            target.parent.mkdir(parents=True, exist_ok=True)
            if etiquetas_color.for_remotion(source, target):     # colour tags that would stop the whole render
                return
            try:
                os.link(source, target)
            except OSError:
                shutil.copy2(source, target)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(give, sorted(public)))
        (job / "public").mkdir(parents=True, exist_ok=True)
        return job

    def _shared_bundle(self) -> Path:
        from .fileio import file_lock

        folder = self.ctx.cache_dir / "render" / "bundles"
        ready = folder / _hash(self._remotion_sig())[:16]
        if (ready / "index.html").is_file():
            return ready
        ensure_node_modules(self.ctx.root)
        with file_lock(folder / ".lock"):
            if (ready / "index.html").is_file():
                return ready
            empty = folder / f".public-{os.getpid()}"
            building = folder / f".part{os.getpid()}-{ready.name}"
            shutil.rmtree(building, ignore_errors=True)
            empty.mkdir(parents=True, exist_ok=True)
            npx = shutil.which("npx") or "npx"
            try:
                subprocess.run([npx, "remotion", "bundle", "remotion/index.ts", f"--public-dir={empty}",
                                f"--out-dir={building}", "--log=error"], cwd=str(self.ctx.root), check=True,
                               capture_output=True, text=True, timeout=1800)
            except subprocess.TimeoutExpired:
                raise RuntimeError("Falló el bundle de Remotion: más de 30 min sin terminar") from None
            except subprocess.CalledProcessError as error:
                raise RuntimeError(f"Falló el bundle de Remotion:\n{(error.stderr or error.stdout or '')[-1500:]}") from error
            finally:
                shutil.rmtree(empty, ignore_errors=True)
            building.replace(ready)
            for old in folder.iterdir():                 # older code's bundles: a few stay, the rest go
                if old.is_dir() and old != ready and not old.name.startswith(".") \
                        and time.time() - old.stat().st_mtime > 7 * 86400:
                    shutil.rmtree(old, ignore_errors=True)
        return ready

    def remotion(self, composition: str, props: dict[str, Any], output: Path, extra: list[str], public: set[str]) -> None:
        """Render once from the shared bundle with this job's own public files (_job_bundle)."""

        props_file = self.dir / f"{composition}.{os.getpid()}-{threading.get_ident()}.props.json"
        self.dir.mkdir(parents=True, exist_ok=True)
        props_file.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
        npx = shutil.which("npx") or "npx"
        root = str(self.ctx.root)
        bundle_dir = self._job_bundle(public, composition)
        try:
            cmd = [npx, "remotion", "render", str(bundle_dir), composition, str(output), f"--props={props_file}",
                   "--log=info", *self.video_cache(), *extra]          # info: its «Rendered N/M» lines (run_remotion)
            text = props_file.read_text("utf-8")
            if '"earth": {' in text or '"three": true' in text:   # the globe and 3D bars are WebGL: a GL that works headless
                cmd.append(f"--gl={self.cfg.get('gl', 'swangle')}")
            browser = _browser(self.cfg)
            if browser:
                cmd.append(f"--browser-executable={browser}")
            # render.remotion_timeout_minutes (360): a Chrome that hangs never holds the render (and its CPU turn);
            # render.remotion_stall_minutes (20): nor one that stays that long without one frame more;
            # render.remotion_progress_minutes (5): a line with the frames done that often
            run_remotion(cmd, root, composition, 60 * float(self.cfg.get("remotion_timeout_minutes", 360)),
                         60 * float(self.cfg.get("remotion_stall_minutes", 20)),
                         60 * float(self.cfg.get("remotion_progress_minutes", 5)))
        finally:
            shutil.rmtree(bundle_dir, ignore_errors=True)
            props_file.unlink(missing_ok=True)

    def stills(self, composition: str, props: dict[str, Any], frames: list[int], public: set[str]) -> list[Path]:
        """A few frames of a composition as JPEGs (the shared bundle, one still each): the scenes' preview."""

        props_file = self.dir / f"{composition}.stills.props.json"
        self.dir.mkdir(parents=True, exist_ok=True)
        props_file.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
        npx = shutil.which("npx") or "npx"
        root = str(self.ctx.root)
        out: list[Path] = []
        bundle_dir = self._job_bundle(public, f"{composition}-stills")
        try:
            browser = _browser(self.cfg)
            for n, frame in enumerate(frames):
                target = self.dir / f"still-{n:02d}.jpg"
                cmd = [npx, "remotion", "still", str(bundle_dir), composition, str(target), f"--props={props_file}", f"--frame={frame}",
                       "--image-format=jpeg", "--jpeg-quality=70", "--log=error", *([f"--browser-executable={browser}"] if browser else [])]
                try:
                    done = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=300)
                except subprocess.TimeoutExpired:
                    continue                     # a preview frame: never worth a hung Chrome
                if done.returncode == 0 and target.is_file():
                    out.append(target)
        finally:
            shutil.rmtree(bundle_dir, ignore_errors=True)
        return out

    def sequence_dir(self, name: str) -> Path:
        """Folder for a PNG sequence. Remotion takes anything after a dot in the path for an extension and refuses
        it ('video1.ice' → '.ice\\render\\badges'), so never under the video's own folder."""

        folder = self.ctx.cache_dir / "render" / f"seq-{name}-{_hash(str(self.dir))[:8]}"
        if "." in str(folder.relative_to(self.ctx.root)):
            import tempfile

            folder = Path(tempfile.gettempdir()) / f"evseq-{name}-{_hash(str(self.dir))[:8]}"
        return folder

    def concurrency(self) -> str:
        """Chrome tabs for Remotion: render.concurrency, else the cores — shared among the CPU places of the queue
        (queue.slots.cpu), so two renders at once do not each take every core and twice the memory."""

        from .locks import ENV, slots

        share = slots(self.ctx.root, "cpu") if os.environ.get(ENV) else 1
        value = int(self.cfg.get("concurrency", 0) or 0)
        # render.concurrency is the machine's total: two renders at once share it (6 each on 8 cores was 12 Chromes
        # fighting for the cores and the memory, both slower)
        return str(max(2, (value if value > 0 else (os.cpu_count() or 2)) // share))

    def video_cache(self) -> list[str]:
        """Remotion's cache of decoded video frames has no limit by default: a long video with many clips filled the
        memory until Chrome died («Target closed»). render.video_cache_mb per render (2048), shared like the cores."""

        from .locks import ENV, slots

        share = slots(self.ctx.root, "cpu") if os.environ.get(ENV) else 1
        mb = int(self.cfg.get("video_cache_mb", 2048) or 0)
        return [f"--offthreadvideo-cache-size-in-bytes={max(512, mb // share) * 1024 * 1024}"] if mb > 0 else []

    def badges(self, credits: list[str]) -> dict[str, Path]:
        """One transparent 1920x1080 PNG per distinct credit text, cached by text."""

        folder = self.ctx.cache_dir / "render" / "badges" / _hash(sorted(self._remotion_sig()), self.ctx.section("brand"))
        paths = {c: folder / f"{_hash(c)}.png" for c in credits}
        missing = [c for c in credits if not paths[c].is_file()]
        if missing:
            folder.mkdir(parents=True, exist_ok=True)
            tmp = self.sequence_dir("badges")
            shutil.rmtree(tmp, ignore_errors=True)
            self.remotion("Badges", {"credits": missing, "brand": self.ctx.section("brand")}, tmp,
                          ["--sequence", "--image-format=png", f"--concurrency={self.concurrency()}"], set())
            frames = sorted(tmp.iterdir(), key=lambda p: int(re.findall(r"\d+", p.stem)[-1]))
            if len(frames) != len(missing):
                raise RuntimeError(f"Remotion devolvió {len(frames)} créditos, se esperaban {len(missing)}")
            for credit, frame in zip(missing, frames):
                shutil.move(str(frame), paths[credit])
            shutil.rmtree(tmp, ignore_errors=True)
        return paths

    def backdrop(self) -> Path:
        """The channel background (GridBackground) as a PNG, cached by brand and Remotion code."""

        path = self.ctx.cache_dir / "render" / "backdrop" / f"{_hash(self._remotion_sig(), self.ctx.section('brand'))}.png"
        if not path.is_file():
            tmp = self.sequence_dir("backdrop")
            shutil.rmtree(tmp, ignore_errors=True)
            self.remotion("Backdrop", {"brand": self.ctx.section("brand")}, tmp,
                          ["--sequence", "--image-format=png"], set())
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(next(tmp.iterdir())), path)
            shutil.rmtree(tmp, ignore_errors=True)
        return path

    def card_frame(self, w: int, h: int) -> Path:
        """Transparent PNG of a card's white border and soft shadow (FramedCard.tsx), with a hole for the footage."""

        path = self.ctx.cache_dir / "render" / "cards" / f"{w}x{h}-v2.png"
        if path.is_file():
            return path
        from PIL import Image, ImageDraw, ImageFilter

        m = CARD_MARGIN
        size = (w + 10 + 2 * m, h + 10 + 2 * m)
        shadow = Image.new("L", size, 0)
        ImageDraw.Draw(shadow).rectangle([m, m + 30, m + w + 9, m + h + 39], fill=round(0.75 * 255))
        shadow = shadow.filter(ImageFilter.GaussianBlur(45))
        box = Image.new("L", size, 0)
        ImageDraw.Draw(box).rectangle([m, m, m + w + 9, m + h + 9], fill=255)
        alpha = Image.composite(Image.new("L", size, 0), shadow, box)      # no shadow under the card itself
        ImageDraw.Draw(alpha).rectangle([m, m, m + w + 9, m + h + 9], fill=round(0.92 * 255))
        ImageDraw.Draw(alpha).rectangle([m + 5, m + 5, m + w + 4, m + h + 4], fill=0)
        colour = Image.new("RGB", size, (0, 0, 0))
        ImageDraw.Draw(colour).rectangle([m, m, m + w + 9, m + h + 9], fill=(255, 255, 255))
        colour.putalpha(alpha)
        path.parent.mkdir(parents=True, exist_ok=True)
        colour.save(path)
        return path

    def parallax_layers(self, media: dict[str, Any]) -> tuple[Path, Path]:
        """The two still layers of a parallax photo, cached by photo, size and accent colour: the backdrop (the photo
        covering 260x155, blur 3.5 px, brightness 0.45, saturation 1.2, as the eighth-size div of FramedParallax) and
        the framed photo (cover into its box, 4 px accent border, 14 px corners, shadow 0 22px 40px rgba(0,0,0,.6))."""

        from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

        source = self.ctx.work_dir / media["src"]
        accent = str((self.ctx.section("brand") or {}).get("accent") or "#ffd400")
        cw, ch = parallax_box(media)
        key = _hash(_file_sig(source), cw, ch, accent, "parallax-v2")
        folder = self.dir / "parallax"
        back, front = folder / f"{key}-back.png", folder / f"{key}-front.png"
        if back.is_file() and front.is_file():
            return back, front
        folder.mkdir(parents=True, exist_ok=True)
        photo = ImageOps.exif_transpose(Image.open(source)).convert("RGB")
        small = ImageOps.fit(photo, (260, 155), Image.LANCZOS).filter(ImageFilter.GaussianBlur(3.5))
        small = ImageEnhance.Color(ImageEnhance.Brightness(small).enhance(0.45)).enhance(1.2)
        small.save(back)
        # the framed photo, drawn at twice the size for smooth corners
        k, b, m, r = 2, PARALLAX_BORDER, PARALLAX_MARGIN, 14
        ow, oh = cw + 2 * b, ch + 2 * b
        size = ((ow + 2 * m) * k, (oh + 2 * m) * k)
        outer = [m * k, m * k, (m + ow) * k - 1, (m + oh) * k - 1]
        shadow = Image.new("L", size, 0)
        ImageDraw.Draw(shadow).rounded_rectangle([outer[0], outer[1] + 22 * k, outer[2], outer[3] + 22 * k], r * k,
                                                 fill=round(0.6 * 255))
        shadow = shadow.filter(ImageFilter.GaussianBlur(20 * k))
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        layer.putalpha(shadow)
        card = Image.new("RGBA", size, (0, 0, 0, 0))
        ImageDraw.Draw(card).rounded_rectangle(outer, r * k, fill=accent)
        inner = [outer[0] + b * k, outer[1] + b * k, outer[2] - b * k, outer[3] - b * k]
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(inner, (r - b) * k, fill=255)
        fitted = ImageOps.fit(photo, (cw * k, ch * k), Image.LANCZOS)
        card.paste(fitted, (inner[0], inner[1]), mask.crop((inner[0], inner[1], inner[0] + cw * k, inner[1] + ch * k)))
        layer.alpha_composite(card)
        layer.resize((size[0] // k, size[1] // k), Image.LANCZOS).save(front)
        return back, front

    def kenburns_segment(self, segment: Segment, badge: Path | None) -> Path:
        """A full-screen photo with its Ken Burns move (or a piece of it, from `segment.offset`), by ffmpeg."""

        from PIL import Image, ImageOps

        shot = segment.shots[0]
        source = self.ctx.work_dir / shot["media"]["src"]
        folder = self.dir / "kenburns"
        cover = folder / f"{_hash(_file_sig(source), 'cover-v2')}.png"
        if not cover.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            photo = ImageOps.exif_transpose(Image.open(source)).convert("RGB")
            ImageOps.fit(photo, (1920, 1080), Image.LANCZOS).save(cover)    # object-fit: cover, centred
        graph = kenburns_graph(shot["id"], shot["durationInFrames"], badge is not None, bool(shot["media"].get("mono")))
        if segment.offset:
            graph = graph.replace("format=yuv420p[v]" if badge else "format=yuv420p[v]",
                                  f"format=yuv420p,trim=start_frame={segment.offset},setpts=PTS-STARTPTS[v]")
        key = _hash(self.enc_key, _file_sig(cover), _file_sig(badge) if badge else None, graph, segment.frames)
        out = self.dir / "segments" / f"{shot['id']}-{segment.offset}-kb-{key}.mp4"
        if out.is_file():
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        still = ["-loop", "1", "-framerate", str(self.fps)]
        inputs = [*still, "-i", str(cover), *([*still, "-i", str(badge)] if badge else [])]
        tmp = out.with_suffix(".tmp.mp4")
        _run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[v]",
              "-frames:v", str(segment.frames), *self.encode, str(tmp)], f"la foto {shot['id']}")
        tmp.replace(out)
        return out

    def parallax_segment(self, segment: Segment, badge: Path | None) -> Path:
        """A parallax photo (or a piece of it, from `segment.offset`) drawn by ffmpeg instead of Chrome."""

        shot = segment.shots[0]
        back, front = self.parallax_layers(shot["media"])
        graph = parallax_graph(shot["id"], shot["durationInFrames"], badge is not None)
        if segment.offset:     # a later piece of the shot (a label over the middle went to Remotion)
            graph = graph.replace("format=yuv420p[v]", f"trim=start_frame={segment.offset},setpts=PTS-STARTPTS,format=yuv420p[v]")
        key = _hash(self.enc_key, _file_sig(back), _file_sig(front), _file_sig(badge) if badge else None, graph,
                    segment.frames)
        out = self.dir / "segments" / f"{shot['id']}-{segment.offset}-px-{key}.mp4"
        if out.is_file():
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        still = ["-loop", "1", "-framerate", str(self.fps)]
        inputs = [*still, "-i", str(back), *still, "-i", str(front), *([*still, "-i", str(badge)] if badge else [])]
        tmp = out.with_suffix(".tmp.mp4")
        _run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[v]",
              "-frames:v", str(segment.frames), *self.encode, str(tmp)], f"la foto {shot['id']}")
        tmp.replace(out)
        return out

    def card_segment(self, segment: Segment, badge: Path | None) -> Path:
        shot = segment.shots[0]
        media = shot["media"]
        source = self.ctx.work_dir / media["src"]
        w, h = card_box(media)
        frame, back = self.card_frame(w - 10, h - 10), self.backdrop()
        graph = card_graph(media, segment.frames, self.fps, badge is not None)
        key = _hash(self.enc_key, _file_sig(source), _file_sig(frame), _file_sig(back),
                    _file_sig(badge) if badge else None, graph)
        out = self.dir / "segments" / f"{shot['id']}-card-{key}.mp4"
        if out.is_file():
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        still = ["-loop", "1", "-framerate", str(self.fps)]
        inputs = [*(still if media["kind"] == "image" else []), "-i", str(source), *still, "-i", str(frame),
                  *still, "-i", str(back), *([*still, "-i", str(badge)] if badge else [])]
        tmp = out.with_suffix(".tmp.mp4")
        _run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[v2]",
              "-frames:v", str(segment.frames), *self.encode, str(tmp)], f"la tarjeta {shot['id']}")
        tmp.replace(out)
        return out

    def endscreen(self, timeline: dict[str, Any], segment: Segment) -> Path:
        """The end screen as a finished segment, cached across videos (same brand, words, length and code)."""

        props = {**{k: timeline[k] for k in ("fps", "width", "height") if k in timeline},
                 "slug": "endscreen", "title": "", "durationInFrames": segment.frames,
                 "shots": [{**segment.shots[0], "from": 0, "text": ""}], "groups": [], "labels": [], "transitions": [],
                 "shakes": [], "captions": [], "brand": timeline.get("brand"), "locale": timeline.get("locale"),
                 "audio": {"voice": timeline["audio"]["voice"], "musicVolume": 0, "duckedVolume": 0, "speech": [],
                           "sfx": [], "clips": [], "music": None, "voiceFrom": 0}}
        key = _hash(VERSION, props, self._remotion_sig(), self.enc_key)
        out = self.ctx.cache_dir / "render" / "endscreen" / f"{key}.mp4"
        if not out.is_file():
            raw = self.dir / "endscreen.tmp.mp4"
            self.remotion("Documentary", props, raw, ["--muted", f"--concurrency={self.concurrency()}", "--codec=h264",
                                                      "--crf=12", f"--x264-preset={self.cfg.get('preset', 'veryfast')}"],
                          {props["audio"]["voice"]})
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".tmp.mp4")
            _run(["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-frames:v", str(segment.frames), *self.encode, str(tmp)],
                 "la pantalla final")
            tmp.replace(out)
            raw.unlink(missing_ok=True)
        return out

    def _remotion_sig(self) -> list:
        """[path, content hash] of every file under remotion/ — each file read again only when its size or mtime
        changed (it was 177 files read on every call, several times per render)."""

        out = []
        for p in sorted(p for p in (self.ctx.root / "remotion").rglob("*") if p.is_file()):
            stat = p.stat()
            hit = _SIG_CACHE.get(str(p))
            if hit is None or hit[0] != (stat.st_mtime_ns, stat.st_size):
                hit = ((stat.st_mtime_ns, stat.st_size), hashlib.sha256(p.read_bytes()).hexdigest()[:12])
                _SIG_CACHE[str(p)] = hit
            out.append([str(p.relative_to(self.ctx.root)), hit[1]])
        return out

    # --- ffmpeg segments ------------------------------------------------------------------

    def fast_segment(self, segment: Segment, badge: Path | None, stretch: float | None = None) -> Path:
        shot = segment.shots[0]
        clip = self.ctx.work_dir / shot["media"]["src"]
        pad = shot_filter(shot["media"], segment.offset + segment.frames, self.fps)
        if stretch:            # render doctor: the clip slowed down to fill the shot, not held on its last frame
            pad = pad.replace("setpts=PTS-STARTPTS", f"setpts=PTS-STARTPTS,setpts=PTS*{stretch:.4f},fps={self.fps}", 1)
        if segment.offset:     # a later piece of a split shot: the same chain (speed, zoom…), from that frame
            pad += f",trim=start_frame={segment.offset},setpts=PTS-STARTPTS"
        key = _hash(self.enc_key, _file_sig(clip), segment.frames, _file_sig(badge) if badge else None, pad)
        out = self.dir / "segments" / f"{shot['id']}-{segment.offset}-{key}.mp4"
        if out.is_file():
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        if badge:
            graph = f"[0:v]{pad}[b];[b][1:v]overlay=0:0:format=auto,format=yuv420p[v]"
            inputs = ["-i", str(clip), "-loop", "1", "-framerate", str(self.fps), "-i", str(badge)]
        else:
            graph = f"[0:v]{pad},format=yuv420p[v]"
            inputs = ["-i", str(clip)]
        tmp = out.with_suffix(".tmp.mp4")
        _run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[v]",
              "-frames:v", str(segment.frames), *self.encode, str(tmp)], f"el segmento {shot['id']}")
        tmp.replace(out)
        return out

    def cut_segment(self, segment: Segment, condensed: Path, key: str) -> Path:
        out = self.dir / "segments" / f"r{segment.start:06d}-{key}.mp4"
        if out.is_file():
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        a, b = segment.condensed_start, segment.condensed_start + segment.frames
        seek = max(0.0, (a - self.fps) / self.fps)
        trim = f"trim=start={(a - 0.5) / self.fps:.5f}:end={(b - 0.5) / self.fps:.5f},setpts=PTS-STARTPTS"
        tmp = out.with_suffix(".tmp.mp4")
        _run(["ffmpeg", "-y", "-v", "error", "-copyts", "-ss", f"{seek:.5f}", "-i", str(condensed), "-vf", trim,
              "-frames:v", str(segment.frames), *self.encode, str(tmp)], f"el tramo {segment.start}")
        tmp.replace(out)
        return out

    # --- audio ------------------------------------------------------------------------------

    def chapter_bed(self, parts: list[dict[str, Any]], seconds: float) -> Path:
        """One bed from the chapter parts: each track looped to its part, cross-faded into the next
        (the fade ends where the next chapter starts)."""

        fade = float(self.cfg.get("music_crossfade", 4.0))
        beds, lengths = [], []
        for i, part in enumerate(parts):
            length = part["durationInFrames"] / self.fps + (fade if i + 1 < len(parts) else 0.0)
            if i + 1 == len(parts):
                length = max(length, seconds - part["from"] / self.fps)
            beds.append(self.music_bed(self.ctx.work_dir / part["src"], length))
            lengths.append(length)
        out = self.dir / f"music-parts-{_hash([_file_sig(b) for b in beds], lengths, fade)}.wav"
        if out.is_file():
            return out
        chain = ";".join(f"[{i}:a]atrim=end={length:.3f},asetpts=PTS-STARTPTS[p{i}]" for i, length in enumerate(lengths))
        chain += ";[p0]anull[x0]" + "".join(
            f";[x{i - 1}][p{i}]acrossfade=d={fade}:c1=tri:c2=tri[x{i}]" for i in range(1, len(beds)))
        _run(["ffmpeg", "-y", "-v", "error", *[a for b in beds for a in ("-i", str(b))], "-filter_complex", chain,
              "-map", f"[x{len(beds) - 1}]", "-ar", "48000", "-ac", "2", str(out)], "la música por capítulos")
        return out

    def music_bed(self, track: Path, seconds: float) -> Path:
        """The track levelled to MUSIC_LUFS (any track sits the same under the voice) and repeated
        until the video ends, each repetition cross-faded into the next."""

        fade = float(self.cfg.get("music_crossfade", 4.0))
        length = media_seconds(track)
        copies = 1 if length <= 0 or length >= seconds else max(1, math.ceil((seconds - fade) / max(1.0, length - fade)) + 1)
        room = float(self.cfg.get("music_voice_room", 5))       # dB taken from the music where the voice is understood
        out = self.dir / f"music-{_hash(_file_sig(track), copies, fade, MUSIC_LUFS, room)}.wav"
        if out.is_file():
            return out
        chain = "[0:a]anull[m0]" + "".join(
            f";[m{i - 1}][{i}:a]acrossfade=d={fade}:c1=tri:c2=tri[m{i}]" for i in range(1, copies))
        chain += f";[m{copies - 1}]loudnorm=I={MUSIC_LUFS}:TP=-2:LRA=11"
        chain += (f",equalizer=f=2200:t=o:w=1.8:g=-{room:g}" if room > 0 else "") + "[bed]"
        _run(["ffmpeg", "-y", "-v", "error", *[a for _ in range(copies) for a in ("-i", str(track))],
              "-filter_complex", chain, "-map", "[bed]", "-ar", "48000", "-ac", "2", str(out)],
             "el bucle de la música")
        return out

    def audio(self, timeline: dict[str, Any], only: str | None = None) -> Path | None:
        """The mastered mix; with `only` ("voice", "music" or "effects": the original sound and the SFX) that part
        alone, unmastered, for an editor's audio tracks (export.py). None when the video has no such part."""

        audio = timeline["audio"]
        total = timeline["durationInFrames"]
        seconds = total / self.fps
        work = self.ctx.work_dir
        inputs: list[str] = []
        files: list[Path] = []

        def add(path: Path, *pre: str) -> int:
            inputs.extend([*pre, "-i", str(path)])
            files.append(path)
            return len(files) - 1

        stereo = "aresample=48000,aformat=channel_layouts=stereo"
        chains: list[str] = []
        mix: list[str] = []
        if only in (None, "voice"):
            chains += voice_chains(add(work / audio["voice"]), audio.get("voiceFrom", 0), (audio.get("voiceGaps") or []),
                                   self.fps, stereo)
            mix.append("[voice]")
        if audio.get("music") and only in (None, "music"):
            parts = audio.get("musicParts") or []
            index = add(self.chapter_bed(parts, seconds) if len(parts) > 1 else
                        self.music_bed(work / (parts[0]["src"] if parts else audio["music"]), seconds))
            # ducked under the voice AND under the original sound of the cold open / moments
            busy = sorted([*[tuple(s) for s in (audio.get("speech") or [])],
                           *[(c["from"], c["from"] + c["durationInFrames"]) for c in (audio.get("clips") or [])]])
            curve = music_volume_curve(busy, self.fps, total, audio["musicVolume"], audio["duckedVolume"])
            drops = music_drops(audio.get("sfx") or [], self.fps, total)
            marks = []
            if drops is not None:
                curve = (curve * drops).clip(max=1.0)
                marks = [hashlib.sha1(drops.tobytes()).hexdigest()]
            envelope = self.dir / f"envelope-{_hash(busy, total, audio['musicVolume'], audio['duckedVolume'], *marks)}.wav"
            if not envelope.is_file():
                write_envelope(curve, envelope)
            gain = add(envelope)
            fade = min(3.0, seconds / 4)          # the music fades out with the end screen
            flat = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
            chains.append(f"[{index}:a]{stereo},{flat},atrim=end={seconds:.4f}[bed]")
            chains.append(f"[{gain}:a]aresample=48000,{flat},atrim=end={seconds:.4f}[gain]")
            chains.append(f"[bed][gain]amultiply,afade=t=out:st={seconds - fade:.3f}:d={fade:.3f}[music]")
            mix.append("[music]")
        # Original sound of the cold-open clips (the only clip audio ever used), then SFX.
        for n, clip in enumerate((audio.get("clips") or []) if only in (None, "effects") else []):
            index = add(work / clip["src"])
            delay = round(clip["from"] / self.fps * 1000)
            length = clip["durationInFrames"] / self.fps
            fades = (f"afade=t=in:d={min(0.12, length / 4):.3f},afade=t=out:st={max(0.0, length - 0.3):.3f}:d={min(0.3, length / 2):.3f},"
                     if clip.get("fade") else "")                     # sound bites: no clicks at the edges
            chains.append(f"[{index}:a]{stereo},atrim=end={length:.3f},{fades}"
                          f"volume={clip.get('volume', 1.0)},adelay={delay}:all=1[c{n}]")
            mix.append(f"[c{n}]")
        if audio.get("simTrack") and only in (None, "effects"):
            index = add(work / audio["simTrack"])
            chains.append(f"[{index}:a]{stereo},atrim=end={seconds:.4f}[sim]")
            mix.append("[sim]")
        for n, sfx in enumerate((audio.get("sfx") or []) if only in (None, "effects") else []):
            index = add(work / sfx["src"])
            delay = round(sfx["from"] / self.fps * 1000)
            chains.append(f"[{index}:a]{stereo},atrim=end={SFX_FRAMES / self.fps:.3f},"
                          f"volume={sfx['volume']},adelay={delay}:all=1[s{n}]")
            mix.append(f"[s{n}]")
        if not mix:
            return None
        mixed = (f"{''.join(mix)}amix=inputs={len(mix)}:duration=longest:normalize=0," if len(mix) > 1 else f"{mix[0]}anull,")
        base = ";".join(chains) + f";{mixed}apad,atrim=end={seconds:.4f}"
        if only:
            out = self.dir / f"stem-{only}-{_hash(VERSION, base, [_file_sig(f) for f in files])}.wav"
            if not out.is_file():
                tmp = out.with_suffix(".tmp.wav")
                _run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", f"{base},aresample=48000",
                      "-c:a", "pcm_s16le", str(tmp)], f"la pista de {only}")
                tmp.replace(out)
            return out
        target, peak = float(self.cfg.get("loudness", -16)), float(self.cfg.get("true_peak", -1.5))
        key = _hash(VERSION, base, [_file_sig(f) for f in files], target, peak)
        out = self.dir / f"audio-{key}.wav"
        if out.is_file():
            return out
        # fase 4.6: the mix is made once. The measuring pass also writes it, losslessly (32-bit float, the mixer's own
        # samples), and the second pass only applies the measured gain to that file: byte-identical to mixing twice
        mixed_once = out.with_suffix(".mezcla.wav")
        try:
            measure = _run(["ffmpeg", "-hide_banner", "-nostats", "-y", *inputs, "-filter_complex",
                            f"{base},asplit[keep][probe];[probe]loudnorm=I={target}:TP={peak}:LRA=11:print_format=json[gone]",
                            "-map", "[keep]", "-c:a", "pcm_f32le", str(mixed_once), "-map", "[gone]", "-f", "null", "-"],
                           "la medición de sonoridad")
            stats = json.loads(re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", measure.stderr)[-1])
            norm = (f"loudnorm=I={target}:TP={peak}:LRA=11:measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
                    f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:offset={stats['target_offset']}:"
                    f"linear=true")
            tmp = out.with_suffix(".tmp.wav")
            _run(["ffmpeg", "-y", "-v", "error", "-i", str(mixed_once), "-filter_complex", f"[0:a]{norm},aresample=48000",
                  "-c:a", "pcm_s16le", str(tmp)], "la mezcla de audio")
            tmp.replace(out)
        finally:
            mixed_once.unlink(missing_ok=True)
        print(f"   Audio: {stats['input_i']} LUFS → {target} LUFS (pico {peak} dBTP)")
        return out


def sim_track(r: "Renderer", timeline: dict[str, Any]) -> str | None:
    """A simulation video's own sounds (SimScene's SimSounds) rendered alone by Remotion into a WAV next to the render,
    relative to the work folder; None when the video has no simulation shots with sounds. Cached by its props."""

    groups = [{"from": g["from"], "durationInFrames": g["durationInFrames"], "graphic": g["graphic"]}
              for g in timeline["groups"] if (g.get("graphic") or {}).get("type") == "sim" and g["graphic"].get("sounds")]
    if not groups:
        return None
    props = {"groups": groups, "durationInFrames": timeline["durationInFrames"], "fps": timeline["fps"]}
    files = {f for g in groups for f in g["graphic"]["sounds"].values()}
    out = r.dir / f"sim-audio-{_hash(VERSION, props, r._remotion_sig(), sorted(_file_sig(r.ctx.work_dir / f) for f in files))}.wav"
    if not out.is_file():
        t = time.monotonic()
        tmp = r.dir / "sim-audio.tmp.wav"
        r.remotion("SimAudio", props, tmp, ["--codec=wav", f"--concurrency={r.concurrency()}"], files)
        tmp.replace(out)
        print(f"   Sonido de la simulación: {time.monotonic() - t:.0f} s")
    return str(out.relative_to(r.ctx.work_dir)).replace("\\", "/")


def inputs(ctx: RunContext) -> list:
    return [ctx.work_dir / "timeline.json", ctx.root / "remotion", ctx.root / "pipeline" / "render.py"]


PREVIEW = "vista-previa.jpg"


def scenes_preview(r: "Renderer", timeline: dict[str, Any]) -> Path | None:
    """Before the long render of a simulation video: one frame of each scene (up to 12, late in each, the opening
    first), tiled into out/<slug>/vista-previa.jpg and sent to Telegram / email — if something looks wrong, stop it in
    the studio instead of waiting for the whole render. Done once per montage."""

    from . import atlas, simulacion

    if atlas.active(r.ctx):
        return _sheet(r, timeline, atlas_frames(timeline), "atlas")
    if not simulacion.active(r.ctx):
        return None
    fps = int(timeline["fps"])
    sims = sorted([g for g in timeline["groups"] if (g.get("graphic") or {}).get("type") == "sim"], key=lambda g: g["from"])
    if not sims:
        return None
    runs: list[list[dict[str, Any]]] = []
    for g in sims:
        key = (g["graphic"]["world"], (g["graphic"].get("params") or {}).get("scene"))
        if runs and (runs[-1][-1]["graphic"]["world"], (runs[-1][-1]["graphic"].get("params") or {}).get("scene")) == key:
            runs[-1].append(g)
        else:
            runs.append([g])
    if len(runs) > 12:                                   # spread over the video
        step = len(runs) / 12
        runs = [runs[int(k * step)] for k in range(12)]
    frames = [min(timeline["durationInFrames"] - 1, run[0]["from"] + int((run[-1]["from"] + run[-1]["durationInFrames"] - run[0]["from"]) * 0.6))
              for run in runs]
    return _sheet(r, timeline, frames, "sim")


ATLAS_SHEET = 30          # frames of an atlas video in its preview sheet


def atlas_frames(timeline: dict[str, Any]) -> list[int]:
    """One frame late in each atlas scene (everything it draws is in by then), up to ATLAS_SHEET spread over the video:
    a globe with nothing on it or a scene that changes oddly shows at a glance, before the hour of render."""

    scenes = sorted([g for g in timeline["groups"] if (g.get("graphic") or {}).get("type") == "atlas"
                     and g["graphic"].get("view") != "title"], key=lambda g: g["from"])
    if len(scenes) > ATLAS_SHEET:
        step = len(scenes) / ATLAS_SHEET
        scenes = [scenes[int(k * step)] for k in range(ATLAS_SHEET)]
    return [min(timeline["durationInFrames"] - 1, g["from"] + int(g["durationInFrames"] * 0.85)) for g in scenes]


def _sheet(r: "Renderer", timeline: dict[str, Any], frames: list[int], kind: str) -> Path | None:
    if not frames:
        return None
    key = _hash(VERSION, kind, frames, [g.get("graphic") for g in timeline["groups"]])
    out = r.ctx.out_dir / PREVIEW
    stamp = r.dir / "vista-previa.key"
    if out.is_file() and stamp.is_file() and stamp.read_text() == key:
        return out
    started = time.monotonic()
    public = {s["media"]["src"] for s in timeline["shots"] if s.get("media")} | {timeline["audio"]["voice"]}
    public |= {m["src"] for g in timeline["groups"] for m in graphic_media(g.get("graphic"))}
    shots = r.stills("Documentary", timeline, frames, public)
    if not shots:
        return None
    cols = 6 if len(shots) > 16 else 4 if len(shots) > 6 else 3 if len(shots) > 4 else 2
    rows = (len(shots) + cols - 1) // cols
    wide = int(timeline["width"]) >= int(timeline["height"])
    w, h = (640, 360) if wide else (360, 640)
    inputs = [x for p in shots for x in ("-i", str(p))]
    cells = "".join(f"[{i}]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1[v{i}];" for i in range(len(shots)))
    joined = "".join(f"[v{i}]" for i in range(len(shots))) + f"concat=n={len(shots)}:v=1:a=0,tile={cols}x{rows}:padding=6:color=0x0b1020[out]"
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs, "-filter_complex", cells + joined,
                    "-map", "[out]", "-frames:v", "1", str(out)], check=True)
    for p in shots:
        p.unlink(missing_ok=True)
    stamp.write_text(key)
    print(f"   Vista previa de {len(shots)} escenas en {time.monotonic() - started:.0f} s → {out}")
    try:
        from .notify import send

        send(r.ctx, f"👀 Vista previa · {r.ctx.slug}",
             f"Una imagen de cada escena, antes del render ({len(shots)}). Si algo pinta mal, páralo en el estudio; si no, no hagas nada.", [out])
    except Exception as error:                      # noqa: BLE001 — the preview is there anyway
        print(f"   Vista previa sin enviar ({type(error).__name__})")
    return out


FILM_LOOK = ("colorbalance=rs=0.04:bs=-0.05:rm=0.07:gm=0.01:bm=-0.06:rh=0.03:bh=-0.04,"
             "eq=contrast=1.04:saturation=0.95:brightness='0.01*sin(n*2.3)':eval=frame,"
             "vignette=angle=PI/6,noise=c0s=7:c0f=t")


def film_look(ctx: RunContext, final: Path, r: "Renderer", timeline: dict[str, Any]) -> bool:
    """brand.look: film — a warm grade, a vignette, moving grain and a breath of flicker over the WHOLE video, in one
    ffmpeg pass after the join (the footage cut by ffmpeg never goes through Remotion, so FilmFinish cannot do it
    there). The subtitles go on after it, clean."""

    if str((timeline.get("brand") or {}).get("look") or "") != "film":
        return False
    started = time.monotonic()
    tmp = final.with_suffix(".film.mp4")
    encode = [a for a in r.encode if a != "-an"]
    _run(["ffmpeg", "-y", "-v", "error", "-i", str(final), "-vf", FILM_LOOK, "-map", "0:v", "-map", "0:a?",
          *encode, "-c:a", "copy", "-movflags", "+faststart", str(tmp)], "el acabado de película")
    tmp.replace(final)
    print(f"   Acabado de película (cálido, grano, viñeta) en {time.monotonic() - started:.0f} s")
    return True


def run(ctx: RunContext) -> None:
    """The render, hybrid (ffmpeg for plain footage, Remotion for the rest); if the fast path fails in ffmpeg, the whole
    timeline again with Remotion (slower, the reference) — an optimisation must never cost the video."""

    try:
        _render(ctx)
    except Exception as error:
        message = str(error)
        hybrid = bool(Renderer(ctx).cfg.get("hybrid", True))
        if not hybrid or "Remotion" in message or isinstance(error, (KeyboardInterrupt, SystemExit)):
            raise
        print(f"   El render rápido falló ({message.splitlines()[-1][:160] if message else type(error).__name__}): "
              "lo repito todo con Remotion")
        log = ctx.out_dir / "qa" / "render-plan-b.txt"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(f"{time.strftime('%Y-%m-%d %H:%M')} · {type(error).__name__}: {message[-3000:]}\n", encoding="utf-8")
        _render(ctx, hybrid=False)


def _render(ctx: RunContext, hybrid: bool | None = None) -> None:
    started = time.monotonic()
    timeline = ctx.read_json("timeline.json")
    Timeline.model_validate(timeline)
    ctx.out_dir.mkdir(parents=True, exist_ok=True)
    (ctx.out_dir / IN_PROGRESS).write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
    r = Renderer(ctx)
    hybrid = bool(r.cfg.get("hybrid", True)) if hybrid is None else hybrid
    segments = plan_segments(timeline, hybrid)
    fast = [s for s in segments if s.kind == "ffmpeg"]
    slow = [s for s in segments if s.kind == "remotion"]
    fast_frames, slow_frames = sum(s.frames for s in fast), sum(s.frames for s in slow)
    print(f"   {len(timeline['shots'])} planos · ffmpeg {fast_frames} fotogramas ({len(fast)} planos) · "
          f"Remotion {slow_frames} fotogramas ({len(slow)} tramos)"
          + (" · pantalla final aparte (en caché)" if any(s.kind == "endscreen" for s in segments) else ""))

    try:                                        # a simulation or an atlas video: a frame of each scene first, to look at
        scenes_preview(r, timeline)
    except Exception as error:                  # the video does not depend on it
        print(f"   Vista previa no disponible ({type(error).__name__}: {str(error)[:120]})")
    track = sim_track(r, timeline)              # a simulation video: its street, clicks and ticks, under the voice
    if track:
        timeline["audio"]["simTrack"] = track
    # The sound does not depend on the picture: mixed and mastered meanwhile (mostly one core), not after it.
    audio_pool = ThreadPoolExecutor(max_workers=1)
    audio_job = audio_pool.submit(r.audio, timeline)

    # 1. Remotion: the condensed timeline of slow shots, one pass — in the background: the plain footage does not need
    # it, and before it waited for the whole pass (each Remotion job has its own folder now: they can overlap)
    condensed_path = None
    if slow:
        props = condensed_props(timeline, segments)
        key = _hash(VERSION, props, r._remotion_sig(),
                    sorted(_file_sig(ctx.work_dir / s["media"]["src"]) for s in props["shots"] if s.get("media")))
        condensed_path = r.dir / f"remotion-{key}.mp4"

    def condensed() -> None:
        if condensed_path is None or condensed_path.is_file():
            return
        t = time.monotonic()
        public = {s["media"]["src"] for s in props["shots"] if s.get("media")} | {props["audio"]["voice"]}
        public |= {f for s in props["shots"] if s.get("media") for f in depth.files(s["media"])}
        public |= {m["src"] for g in props["groups"] for m in graphic_media(g.get("graphic"))}
        tmp = r.dir / "remotion.tmp.mp4"
        # an intermediate: every piece is cut from it and encoded again, so the cheapest preset (same crf 12)
        r.remotion("Documentary", props, tmp,
                   ["--muted", f"--concurrency={r.concurrency()}", "--codec=h264", "--crf=12",
                    "--x264-preset=ultrafast"], public)
        tmp.replace(condensed_path)
        spent = time.monotonic() - t
        print(f"   Remotion: {slow_frames} fotogramas en {spent:.0f} s ({slow_frames / max(spent, 0.1):.1f} fps)")

    remotion_pool = ThreadPoolExecutor(max_workers=1)
    remotion_job = remotion_pool.submit(condensed)

    # 2. ffmpeg: fast shots with their credit badge (meanwhile), and the slow runs cut from the condensed render.
    t = time.monotonic()
    source_word = (timeline.get("locale") or {}).get("source")

    def shown(credit: str) -> str:   # dubbed versions: "Fuente: X" → "Source: X"
        return f"{source_word}: {credit[len('Fuente: '):]}" if source_word and credit.startswith("Fuente: ") else credit

    try:
        credits = sorted({shown(s.shots[0]["media"]["credit"]) for s in fast if s.shots[0]["media"].get("credit")})
        badges = r.badges(credits) if credits else {}
        if any(s.kind == "ffmpeg" and s.shots[0]["media"].get("layout") == "card" for s in segments):
            r.backdrop()
    except BaseException:
        remotion_job.cancel()
        remotion_pool.shutdown(wait=True)
        raise
    ends: dict[int, Path] = {}

    def build(segment: Segment, stretch: float | None = None) -> Path:
        if segment.kind == "endscreen":
            return ends[segment.start]
        if segment.kind == "ffmpeg":
            credit = segment.shots[0]["media"].get("credit")
            badge = badges.get(shown(credit)) if credit else None
            if segment.shots[0]["media"].get("layout") == "card":
                return r.card_segment(segment, badge)
            if is_parallax(segment.shots[0]):
                return r.parallax_segment(segment, badge)
            if is_kenburns(segment.shots[0]):
                return r.kenburns_segment(segment, badge)
            return r.fast_segment(segment, badge, stretch)
        return r.cut_segment(segment, condensed_path, _hash(condensed_path.stem, r.enc_key))

    def build_all() -> list[Path]:
        ends.clear()
        ends.update({s.start: r.endscreen(timeline, s) for s in segments if s.kind == "endscreen"})
        files: list[Path | None] = [None] * len(segments)
        workers = max(1, int(r.cfg.get("parallel", 3)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            # what needs no condensed render first (while Chrome works), then the pieces cut from it
            for i, path in zip([i for i, s in enumerate(segments) if s.kind != "remotion"],
                               pool.map(build, [s for s in segments if s.kind != "remotion"])):
                files[i] = path
            remotion_job.result()
            for i, path in zip([i for i, s in enumerate(segments) if s.kind == "remotion"],
                               pool.map(build, [s for s in segments if s.kind == "remotion"])):
                files[i] = path
        return [f for f in files if f is not None]

    try:
        try:
            files = build_all()
        except RuntimeError as error:
            if not r.nvenc or (remotion_job.done() and remotion_job.exception() is not None):
                raise
            print(f"   La gráfica falló al codificar ({str(error).splitlines()[-1][:100]}); repito con x264")
            r.set_encoder(False)
            files = build_all()
    finally:
        remotion_pool.shutdown(wait=True)
    print(f"   ffmpeg: {len(files)} segmentos en {time.monotonic() - t:.0f} s"
          + (" (codificados con la gráfica)" if r.nvenc else ""))

    # 3. Audio mix + master (started at the beginning), then join everything without re-encoding the video.
    audio = audio_job.result()
    audio_pool.shutdown()
    listing = r.dir / "segments.txt"
    ctx.out_dir.mkdir(parents=True, exist_ok=True)
    final = ctx.out_dir / WORKING
    final.unlink(missing_ok=True)

    def join(files: list[Path]) -> None:
        listing.write_text("".join(f"file '{f.resolve()}'\n" for f in files), encoding="utf-8")
        tmp = final.with_suffix(".tmp.mp4")
        _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(audio),
              "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", str(r.cfg.get("audio_bitrate", "192k")),
              "-movflags", "+faststart", str(tmp)], "el montaje final")
        tmp.replace(final)

    join(files)
    if ctx.section("doctor").get("enabled", True):
        try:
            files = heal(ctx, timeline, segments, files, build, join, r.fps, final)
        except Exception as error:      # a check: never costs the video
            print(f"   Render doctor no disponible: {str(error)[:120]}")
    try:                                 # brand.look: film — the warm, grainy finish of true-crime channels
        film_look(ctx, final, r, timeline)
    except Exception as error:          # never costs the video: it goes out without the look
        print(f"   Acabado de película no aplicado: {str(error)[:120]}")
    from . import subtitulos

    try:                                 # timeline.subtitles: burned in last; the clean cut stays as video-limpio.mp4
        # with the render's encoder: NVENC when the render uses it (it always went through libx264 before); without a
        # graphics card the arguments are exactly the ones burn() used, so the picture does not change
        from .encoder import video_args

        subtitulos.burn(ctx, final, timeline, encoder=video_args(r.cfg, 18, "veryfast", nvenc=True) if r.nvenc else None)
    except Exception as error:          # never costs the video: it goes out without them
        print(f"   Subtítulos no quemados: {str(error)[:120]}")
    from . import simulacion

    if simulacion.active(ctx):           # quiet stretches, worlds that flash by, words on top of each other
        try:
            warnings = simulacion.qa(ctx, timeline, final)
            print("   Control de la simulación: " + ("sin avisos" if not warnings else
                  f"{len(warnings)} avisos (out/{ctx.slug}/qa/simulacion.md) · " + " · ".join(warnings[:4])))
        except Exception as error:      # a check: never costs the video
            print(f"   Control de la simulación no disponible: {str(error)[:120]}")
    try:                                 # stretches with nothing new on screen, pauses in the voice
        from . import ritmo

        found = ritmo.run(ctx, final)
        if found is not None:
            print("   Ritmo: " + ritmo.summary(found))
    except Exception as error:          # a check: never costs the video
        print(f"   Control de ritmo no disponible: {str(error)[:120]}")
    _prune(r.dir / "segments", {f.name for f in files})
    for old in r.dir.glob("remotion-*.mp4"):
        if old != condensed_path:
            old.unlink()
    for old in r.dir.glob("envelope-*.wav"):
        if old.name not in str(audio) and old.stat().st_mtime < time.time() - 3600:
            old.unlink(missing_ok=True)
    for old in r.dir.glob("audio-*.wav"):
        if old != audio:
            old.unlink()

    # 4. Postflight: streams, resolution, A/V durations.
    video = ctx.section("video")
    issues = inspect_render(final, timeline["durationInFrames"] / r.fps,
                            (int(video.get("width", 1920)), int(video.get("height", 1080))))
    (ctx.out_dir / "qa").mkdir(parents=True, exist_ok=True)
    write_postflight_report(ctx.out_dir / "qa" / "postflight.json", issues)
    enforce_postflight(issues)
    final.replace(ctx.out_dir / OUTPUT)  # only now: every check is through
    final = ctx.out_dir / OUTPUT
    try:
        graphics_sheet(ctx, final, timeline)
    except Exception as error:  # a review aid: never costs the video
        print(f"   graficos.md no disponible: {str(error)[:120]}")
    size = final.stat().st_size / 1e6
    print(f"   {final.relative_to(ctx.root)} · {timeline['durationInFrames'] / r.fps:.1f} s · {size:.0f} MB · "
          f"render total {time.monotonic() - started:.0f} s")


def heal(ctx: RunContext, timeline: dict[str, Any], segments: list[Segment], files: list[Path], build: Any, join: Any,
         fps: int, final: Path | None = None) -> list[Path]:
    """Render doctor (pipeline/doctor.py): black or frozen frames in the joined video, fixed at their segment."""

    from . import doctor

    cfg = ctx.section("doctor")
    final = final or ctx.out_dir / OUTPUT
    found = doctor.problems(timeline, doctor.detect(final, cfg), fps)
    left, fixed = found, []
    if found:
        files = list(files)
        touched: set[int] = set()
        for problem in found:
            for i in doctor.segments_hit(segments, problem):
                if i in touched:
                    continue
                touched.add(i)
                segment = segments[i]
                if segment.kind == "endscreen":
                    continue
                stretch = None
                media = segment.shots[0].get("media") or {}
                if problem["kind"] == "frozen" and segment.kind == "ffmpeg" and media.get("kind") == "video":
                    stretch = doctor.stretch_factor(media_seconds(ctx.work_dir / media["src"]), segment.frames,
                                                    segment.offset, fps, float(media.get("rate") or 1.0))
                    if stretch and stretch > float(cfg.get("max_stretch", 1.6)):
                        continue                          # too short to slow down: left for the report
                if not stretch:
                    files[i].unlink(missing_ok=True)      # cut again from its source
                files[i] = build(segment, stretch) if segment.kind == "ffmpeg" else build(segment)
                fixed.append(f"{segment.shots[0]['id']}: {'cámara lenta x' + format(stretch, '.2f') if stretch else 'rehecho'}")
        if fixed:
            join(files)
            left = doctor.problems(timeline, doctor.detect(final, cfg), fps)
    doctor.report(ctx.out_dir / "qa" / "doctor.json", found, fixed, left)
    print(f"   {doctor.summary(found, fixed, left, fps)}")
    return files


def _summary(graphic: dict[str, Any]) -> str:
    """A short line of what a graphic says: its title or name and the first figures."""

    head = graphic.get("title") or graphic.get("name") or " / ".join(graphic.get("lines") or [])
    if not head and isinstance(graphic.get("left"), dict):
        head = f"{graphic['left'].get('name')} vs {graphic.get('right', {}).get('name')}"
    figures: list[str] = []

    def walk(value: Any) -> None:
        if len(figures) >= 4:
            return
        if isinstance(value, dict):
            for k, v in value.items():
                if k in ("value", "score", "year", "total", "d", "e", "place") and not isinstance(v, (dict, list)):
                    figures.append(str(v))
                elif k not in ("media", "focus"):
                    walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    walk(graphic)
    return (str(head or "")[:60] + (f" · {', '.join(figures)}" if figures else "")).replace("|", "/")


def graphics_sheet(ctx: RunContext, final: Path, timeline: dict[str, Any]) -> None:
    """out/<slug>/graficos.md: one frame of every animated graphic of the final video, with its moment and what
    it says, to review them at a glance (and drop one in the editor if it does not convince)."""

    groups = [g for g in (timeline.get("groups") or []) if g.get("kind") == "graphic" and g.get("graphic")]
    folder = ctx.out_dir / "graficos"
    if folder.is_dir():
        for old in folder.glob("*.jpg"):
            old.unlink()
    if not groups:
        return
    folder.mkdir(parents=True, exist_ok=True)
    fps = int(timeline.get("fps", 30))
    lines = [f"# Gráficos · {ctx.slug}", "", f"{len(groups)} gráficos animados. Para quitar uno: el editor "
             "(`python main.py --slug <vídeo> --review`) antes de renderizar.", "",
             "| Momento | Tipo | Qué dice | Imagen |", "|---|---|---|---|"]
    for n, g in enumerate(groups, 1):
        at = (g["from"] + max(1, int(g["durationInFrames"] * 0.7))) / fps      # once it has finished coming in
        image = folder / f"{n:02d}-{g['graphic']['type']}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(final), "-frames:v", "1",
                        "-vf", "scale=640:-2", "-q:v", "4", str(image)], capture_output=True, timeout=60)
        clock = f"{int(g['from'] / fps // 60)}:{int(g['from'] / fps % 60):02d}"
        picture = f"![{g['graphic']['type']}](graficos/{image.name})" if image.is_file() else "—"
        lines.append(f"| {clock} | {g['graphic']['type']} | {_summary(g['graphic'])} | {picture} |")
    (ctx.out_dir / "graficos.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"   Revisión de gráficos: {ctx.out_dir.relative_to(ctx.root) / 'graficos.md'}")


def _prune(folder: Path, keep: set[str]) -> None:
    if folder.is_dir():
        for path in folder.iterdir():
            if path.name not in keep:
                path.unlink()


def validate(ctx: RunContext) -> bool:
    report = ctx.out_dir / "qa" / "postflight.json"
    final = ctx.out_dir / OUTPUT
    return final.is_file() and report.is_file() and json.loads(report.read_text("utf-8")).get("status") == "ok"
