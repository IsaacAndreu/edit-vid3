"""The judge's stop tells its refusals from shots it never answered for. 11-12: a retired model_literal (gpt-5-mini)
left 4-29 shots a video without a verdict, and they were counted as «el juez rechazó» — a story with no images —
when the fault was the model. Same limit, same stop; only the reason (and whether the breaker counts it) changes."""

from __future__ import annotations

import json
from types import SimpleNamespace

from pipeline import cortacircuitos, judge
from tests.test_cortacircuitos import _stage


def _verdict(choice="none"):
    return {"choice": choice, "score": 0.0 if choice == "none" else 0.71, "reason": "Miami real, no el juego",
            "confidence": 0.8, "model": "claude-haiku-5-5"}


def _ctx(tmp_path, picked, refused, unjudged, limit=60):
    rows = []
    for i in range(picked):                    # some chosen by the judge, some by score, one with odd fields
        rows.append({"shotId": f"s{len(rows):03d}", "status": "selected", "decidedBy": "judge" if i % 2 else "score",
                     "candidateId": f"yt:{i:011d}", "source": "youtube", "kind": "video", "start": 1.5, "end": 4.0,
                     "url": "https://youtu.be/x", "credit": "Fuente: canal", **({"judge": _verdict("A")} if i % 2 else {})})
    for _ in range(refused):                   # the judge saw them and said none
        rows.append({"shotId": f"s{len(rows):03d}", "status": "fallback", "decidedBy": "judge", "judge": _verdict()})
    for i in range(unjudged):                  # the judge failed (decidedBy fallback) or nothing was found
        rows.append({"shotId": f"s{len(rows):03d}", "status": "fallback", "decidedBy": "fallback" if i % 3 else "score"})
    work = tmp_path / "w"
    work.mkdir(parents=True)
    (work / judge.OUTPUT).write_text(json.dumps({"slug": "le-vendieron", "selections": rows}), encoding="utf-8")
    return SimpleNamespace(section=lambda name: {"parar_si_rechaza": limit} if name == "judge" else {}, work_dir=work,
                           read_json=lambda name: json.loads((work / name).read_text("utf-8")))


def test_le_vendieron_16_12_is_a_story_with_no_images(tmp_path):
    message = judge.too_rejected(_ctx(tmp_path, 20, 68, 19))
    assert message.startswith("el juez rechazó 68 de 107 planos (64 %")


def test_shots_without_a_verdict_stop_it_with_their_own_reason(tmp_path):
    message = judge.too_rejected(_ctx(tmp_path, 30, 40, 37))      # 72 % empty, 37 % refused
    assert message.startswith("sin veredicto del juez en 37 de 107 planos")
    assert "77 de 107 sin imagen" in message and "rechazados de verdad: 40" in message and "parar_si_rechaza: 0" in message


def test_gym31_below_the_limit_goes_on(tmp_path):
    assert judge.too_rejected(_ctx(tmp_path, 74, 84, 22)) is None       # 59 % in all: under 60


def test_the_breaker_counts_the_fault_not_the_story(tmp_path):
    fault = "No sigo descargando: " + judge.too_rejected(_ctx(tmp_path / "f", 30, 40, 37))
    story = "No sigo descargando: " + judge.too_rejected(_ctx(tmp_path / "s", 20, 68, 19))
    tail = ['  File "/opt/video-app/edit-vid3/pipeline/runner.py", line 414, in run_stages']
    tripped = None
    for slug in ("gym1.2", "gym27", "patinaje1_0"):
        _stage(tmp_path, slug, "ingest")
        assert cortacircuitos.Breaker(tmp_path).failed(slug, "Error: " + story, [*tail, "RuntimeError: " + story]) is None
        tripped = tripped or cortacircuitos.Breaker(tmp_path).failed(slug, "Error: " + fault, [*tail, "RuntimeError: " + fault])
    assert tripped is not None


def test_an_unreadable_selection_never_stops_it(tmp_path):
    ctx = _ctx(tmp_path, 1, 30, 0)
    (ctx.work_dir / judge.OUTPUT).write_text('{"slug": "v", "selections": [{"shotId": 3}]}', encoding="utf-8")
    assert judge.too_rejected(ctx) is None
