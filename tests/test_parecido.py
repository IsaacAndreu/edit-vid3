"""«Se repiten frames muy seguidos» (21-12): the same take again within seconds, however it was dressed up."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from pipeline import imagen_ia, parecido, revisor
from pipeline.analysis.detectors import hamming, phash
from pipeline.schemas import TimelineShot
from pipeline.timeline import fill_empty_shots


def _scene(seed: int) -> np.ndarray:
    """A picture with plenty to hold on to, different for every seed."""

    rng = np.random.default_rng(seed)
    image = np.full((540, 960, 3), int(rng.integers(60, 180)), np.uint8)
    for _ in range(90):
        x, y, w, h = (int(rng.integers(0, m)) for m in (900, 500, 140, 110))
        cv2.rectangle(image, (x, y), (x + w + 8, y + h + 8), [int(c) for c in rng.integers(0, 255, 3)], int(rng.choice([-1, 3])))
    return cv2.GaussianBlur(image, (3, 3), 0)


def _crop(image, share):
    h, w = image.shape[:2]
    dy, dx = int(h * (1 - share) / 2), int(w * (1 - share) / 2)
    return cv2.resize(image[dy:h - dy, dx:w - dx], (w, h))


@pytest.mark.parametrize("disguise", [lambda i: _crop(i, 0.8), lambda i: cv2.flip(i, 1), lambda i: _crop(cv2.flip(i, 1), 0.85)],
                         ids=["recortada", "en espejo", "espejo y recorte"])
def test_the_same_take_is_known_in_disguise_where_the_hash_does_not_see_it(disguise):
    scenes = [_scene(n) for n in range(4)]
    assert all(parecido.same_take(parecido.signatures([s]), parecido.signatures([disguise(s)])) for s in scenes)
    assert sum(hamming(phash(s), phash(disguise(s))) <= 6 for s in scenes) == 0


def test_different_pictures_with_the_same_banner_are_not_the_same_take():
    banner = _scene(99)[:110]
    a, b = _scene(1), _scene(2)
    for image in (a, b):
        image[-110:] = banner
    assert not parecido.same_take(parecido.signatures([a]), parecido.signatures([b]))
    assert parecido.signatures([np.zeros((540, 960, 3), np.uint8)]) == [(None, None)]        # nothing to compare: never a match


def test_the_reviewer_reports_the_same_take_nearby_but_not_one_action_running_on():
    scene = _scene(5)
    item = lambda i, at, image, start: {"id": f"s{i:03d}", "at": at, "images": [image], "candidateId": "yt:a",  # noqa: E731
                                        "start": start, "end": start + 2.0, "source": "youtube"}
    apart = [item(1, 0, scene, 10), item(2, 2, _scene(6), 90), item(3, 4, _crop(scene, 0.85), 40)]
    assert list(revisor.near_takes(apart, 45, set())) == ["s003"]
    assert revisor.near_takes(apart, 3, set()) == {}                                          # farther than asked
    assert revisor.near_takes([item(1, 0, scene, 10), item(2, 2, _crop(scene, 0.95), 12)], 45, set()) == {}


def test_only_what_the_reviewer_is_sure_of_goes_back_without_ideas():
    row = lambda c, kind=None: {"id": "s001", "problem": "no_tiene_que_ver", "confidence": c, "by": "modelo", "kind": kind}  # noqa: E731
    on = {"min_confidence_no_tiene_que_ver": 0.9}
    assert revisor.to_fix({"flagged": [row(0.95)]}, {})[0] == {}                               # as before, when not asked for
    assert list(revisor.to_fix({"flagged": [row(0.95)]}, on)[0]) == ["s001"]
    assert revisor.to_fix({"flagged": [row(0.8, "ambiente")]}, on)[0] == {}
    assert revisor.to_fix({"flagged": [{**row(1.0), "problem": "toma_repetida", "by": "medida"}]}, on)[0] == {}


def _shot(i, src):
    media = {"src": src, "kind": "video", "source": "youtube", "credit": "Fuente: X"} if src else None
    return TimelineShot.model_validate({"id": f"s{i:03d}", "type": "broll", "from": i * 90, "durationInFrames": 90,
                                        "text": "x", "media": media})


def test_a_lent_clip_comes_from_farther_away_before_repeating_a_neighbour():
    """A, empty, B used to take a clip two shots away: A, B, A in six seconds."""

    shots = [_shot(i, None if i == 9 else f"m{i}.mp4") for i in range(12)]
    fill_empty_shots(shots, [], 30, words=False, apart_seconds=12)
    lent = int(shots[9].media.src[1:-4])
    assert abs(lent - 9) * 3 - 3 >= 12
    close = [_shot(0, "m0.mp4"), _shot(1, "m1.mp4"), _shot(2, None), _shot(3, "m3.mp4")]
    fill_empty_shots(close, [], 30, words=False, apart_seconds=12)
    assert close[2].media is None                                    # nobody far enough: left for the pass that lends as before
    fill_empty_shots(close, [], 30, words=False)
    assert close[2].media.src == "m0.mp4"


def test_a_drawing_never_carries_a_name_and_never_passes_for_a_photo():
    from types import SimpleNamespace as N

    shot = N(broll=N(visualIntent="Simone Biles as a child with Nellie Biles' suitcase at the door of a foster home"),
             idea=N(era="Ohio, 2000"))
    text = imagen_ia.prompt(shot, ["Simone Biles", "Nellie Biles"])
    assert not any(w in text for w in ("Simone", "Biles", "Nellie"))
    assert "foster home" in text and "Ohio, 2000" in text and "never a photograph" in text and "faces never visible" in text


def test_drawings_are_few_and_far_between():
    allowed = imagen_ia.Allowance({"activo": True, "max_por_video": 2, "separacion_segundos": 20}, [100.0])
    assert not allowed.take(110) and allowed.take(130) and not allowed.take(300)
    allowed.give_back(130)
    assert allowed.take(300)
    assert not imagen_ia.Allowance({}).take(0)                                                # off unless asked for


def test_a_video_with_ai_pictures_is_declared_on_upload(tmp_path):
    from pipeline.youtube_upload import generated_media

    out = tmp_path / "out" / "v"
    out.mkdir(parents=True)
    assert generated_media(tmp_path, "v") is False
    (out / "creditos.txt").write_text("3 imagen(es) generada(s) con IA.", encoding="utf-8")
    assert generated_media(tmp_path, "v") is True


def test_the_fill_in_sends_the_near_double_back_and_it_keeps_its_clip_if_nothing_is_better(tmp_path, monkeypatch):
    """The whole stage, with no key and no network: s003 is s001's take cropped (the hash misses it) 4 s later; s012
    is that take again a minute on (fine). Nothing better exists: s003 keeps its own clip, nothing unseen replaces it."""

    from pipeline import fallback
    from pipeline.context import RunContext

    (tmp_path / "materiales" / "v").mkdir(parents=True)
    for name in ("OPENAI_API_KEY", "PEXELS_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    ctx = RunContext.create("v", root=tmp_path, config={
        "repetidos": {"activo": True}, "imagen_ia": {"activo": True}, "qa": {"max_empty_share": 1.0},
        "fallback": {"research": False, "caption_check": False, "face_check": False, "text_check": False,
                     "talking_head_check": False}, "sourcing": {"youtube": {"enabled": False}, "images": {}}})
    monkeypatch.setattr(fallback, "web_photos", lambda *a, **k: {})
    monkeypatch.setattr(fallback, "library_photos", lambda *a, **k: {})
    monkeypatch.setattr(fallback.ContentCheck, "verdict", lambda *a, **k: None)
    starts = [0, 2, 4, 60]
    ends = [2, 4, 60, 62]
    ids = ["s001", "s002", "s003", "s012"]
    take = _scene(5)
    pictures = [take, _scene(6), _crop(take, 0.85), cv2.flip(_crop(take, 0.85), 1)]
    media, chosen, shots = [], [], []
    for sid, a, b, picture in zip(ids, starts, ends, pictures):
        path = ctx.work_dir / "media" / f"{sid}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(path), picture)
        media.append({"shotId": sid, "kind": "image", "path": str(path.relative_to(tmp_path)), "source": "wikimedia",
                      "candidateId": f"wm:{sid}", "width": 960, "height": 540, "credit": "Fuente: X", "specHash": "h"})
        chosen.append({"shotId": sid, "status": "selected", "decidedBy": "judge", "candidateId": f"wm:{sid}",
                       "source": "wikimedia", "kind": "image", "credit": "Fuente: X", "url": "u"})
        shots.append(SHOT(sid, a, b))
    ctx.write_json("shots.json", {"slug": "v", "title": "T", "durationSeconds": 62, "shots": shots, "chapters": []})
    ctx.write_json("selection.json", {"slug": "v", "selections": chosen})
    ctx.write_json("media/_ingest.json", {"slug": "v", "media": media})
    monkeypatch.setattr(fallback.ShotsFile, "model_validate", classmethod(lambda cls, data: LOOSE(data)))
    fallback.run(ctx)
    result = ctx.read_json("fallback.json")
    assert list(result["unresolved"]) == ["s003"] and result["keepOwn"] == ["s003"] and result["items"] == []


def SHOT(sid, start, end):
    return {"id": sid, "start": start, "end": end, "type": "broll", "text": "una frase",
            "broll": {"visualIntent": "a gymnast on the beam", "queries": ["gymnast beam"], "entities": []}}


def LOOSE(data):
    """The shots without the plan's own rules (2-4 s each, no gaps): here only their times matter."""

    from pipeline.schemas import BrollSpec, Shot, ShotsFile

    shots = [Shot.model_construct(id=s["id"], start=s["start"], end=s["end"], type="broll", text=s["text"],
                                  broll=BrollSpec.model_construct(**{**{k: f.get_default(call_default_factory=True)
                                                                    for k, f in BrollSpec.model_fields.items() if not f.is_required()},
                                                                 **s["broll"]})) for s in data["shots"]]
    return ShotsFile.model_construct(slug="v", title="T", durationSeconds=62, context="", subject="", events=[], roles={},
                                     chapters=[], shots=shots)
