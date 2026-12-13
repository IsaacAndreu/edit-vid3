"""13-12-2026: before moving the judge and the planner to Claude Haiku, the same sheets and the same planner requests
of finished videos are asked to it and compared. Without --si nothing is asked (only an estimate); with it, the
video's costs.json, its work files and the shared caches stay byte for byte as they were."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from pipeline import claude, comparar_modelos, judge
from pipeline.context import RunContext
from pipeline.schemas import Shot


def _video(tmp_path: Path) -> RunContext:
    (tmp_path / "config.yaml").write_text(
        "anthropic:\n  prices:\n    claude-haiku-5-5: {input: 0.10, output: 0.50}\n"
        "planner: {model: claude-haiku-5-5, thinking: false}\n", encoding="utf-8")
    (tmp_path / "materiales" / "gym").mkdir(parents=True)
    ctx = RunContext.create("gym", root=tmp_path)
    shots = [Shot.model_validate({"id": f"s{n:03d}", "type": "broll", "startWord": 2 * i, "endWord": 2 * i + 1,
                                  "start": 2.0 * i, "end": 2.0 * i + 2, "text": f"frase {n}", "chapter": 0,
                                  "broll": {"visualIntent": "a view", "queries": ["a", "b", "c"], "queriesLocal": ["d"]}})
             for i, n in enumerate((1, 2, 3))]
    ctx.write_json("shots.json", {"slug": "gym", "title": "Biles", "durationSeconds": 6, "chapters": [],
                                  "shots": [s.model_dump(exclude_none=True) for s in shots]})
    ctx.write_json("words.json", {"title": "Biles"})
    folder = ctx.work_dir / "judge"
    folder.mkdir(parents=True)
    for sid, ranking in (("s001", ["A"]), ("s002", []), ("s003", ["B", "A"])):
        cv2.imwrite(str(folder / f"{sid}.jpg"), np.full((40, 60, 3), 90, np.uint8))
        (folder / f"{sid}.json").write_text(json.dumps({"shotId": sid, "letters": "AB", "topic": "Biles",
                                                         "verdict": {"ranking": ranking, "reason": "antes"}}))
    (folder / "s009.json").write_text("{roto")                                 # a broken one: skipped
    ctx.write_json("costs.json", {"entries": [
        {"stage": "judge", "operation": "gpt-5-mini", "usd": 0.0008, "details": {"shot": "s001"}},
        {"stage": "judge", "operation": "gpt-5-mini", "usd": 0.0010, "details": {"shot": "s002"}},
        {"stage": "planner", "operation": "claude-haiku-5-5", "usd": 0.003}]})
    cache = ctx.cache_dir / "llm"
    cache.mkdir(parents=True)
    request = {"model": "claude-haiku-5-5", "thinking": False, "system": "S", "user": "TÍTULO: Biles\n\nFRASES: …",
               "max_tokens": 900}
    (cache / "a.json").write_text(json.dumps({"request": request, "parsed": {"shots": [
        {"id": "s001", "type": "broll"}, {"id": "s002", "type": "stat"}]}}))
    (cache / "otro.json").write_text(json.dumps({"request": {**request, "user": "TÍTULO: Otro"}, "parsed": {}}))
    return ctx


def _snapshot(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha1(p.read_bytes()).hexdigest()
            for folder in ("work", "cache", "materiales") for p in sorted((root / folder).rglob("*")) if p.is_file()}


def test_without_si_nothing_is_asked_only_estimated(tmp_path, monkeypatch):
    _video(tmp_path)
    monkeypatch.setattr(judge, "call_judge", lambda *a, **k: pytest.fail("asked without --si"))
    monkeypatch.setattr(claude, "ask_json", lambda *a, **k: pytest.fail("asked without --si"))
    report = comparar_modelos.run(tmp_path, "claude-haiku-5-5", ["gym"])
    assert report["pending"] == {"sheets": 3, "planner": 1, "priced": True} and 0 < report["estimate"] < 0.01
    assert "falta --si" in comparar_modelos.markdown(report)


def test_the_comparison_leaves_the_video_and_its_caches_as_they_were(tmp_path, monkeypatch):
    _video(tmp_path)
    before = _snapshot(tmp_path)
    answers = {"s001": {"ranking": ["A"], "reason": "igual"}, "s002": {"ranking": ["B"], "reason": "acepta B"},
               "s003": {"ranking": ["A"], "reason": "otra primera"}}

    def fake_judge(ctx, shot, sheet, letters, *a, **k):
        assert ctx.work_dir != RunContext.create("gym", root=tmp_path).work_dir         # never the video's own
        assert ctx.config["judge"]["_model_override"] == "claude-haiku-5-5"
        ctx.work_dir.mkdir(parents=True, exist_ok=True)
        from pipeline.costs import record_cost

        record_cost(ctx, stage="judge", provider="anthropic", operation="claude-haiku-5-5", usd=0.0002)
        return answers[shot.id]

    def fake_planner(ctx, **kw):
        assert kw["content"].startswith("TÍTULO: Biles") and kw["max_tokens"] == 4000
        from pipeline.costs import record_cost

        record_cost(ctx, stage="planner", provider="anthropic", operation="claude-haiku-5-5", usd=0.001)
        return {"shots": [{"id": "s001", "type": "broll"}, {"id": "s002", "type": "broll"}]}, 0.001

    monkeypatch.setattr(judge, "call_judge", fake_judge)
    monkeypatch.setattr(claude, "ask_json", fake_planner)
    report = comparar_modelos.run(tmp_path, "claude-haiku-5-5", ["gym"], go=True)
    assert _snapshot(tmp_path) == before
    vision = {r["sheet"]: r for r in report["vision"]}
    assert vision["s001"]["sameFirst"] and not vision["s002"]["sameAccept"] and not vision["s003"]["sameFirst"]
    assert report["planner"][0]["agreement"] == 0.5
    costs = report["costs"]
    assert costs["vision"]["old_per_call"] == pytest.approx(0.0009) and costs["vision"]["new_per_call"] == pytest.approx(0.0002)
    assert costs["vision"]["new_per_frame"] == pytest.approx(0.0006 / 18)              # 3 sheets × 2 letters × 3
    assert costs["planner"]["new_per_call"] == pytest.approx(0.001)
    text = comparar_modelos.markdown(report)
    assert "Misma primera elección: 33 %" in text and "coincidencia media: 50 %" in text
    page = comparar_modelos.disagreements_html(report)
    assert page.count('class="card"') == 3 and "data:image/jpeg;base64," in page and "acepta B" in page
    assert "gym/s001" not in page                                                       # they agreed


def test_planner_agreement_without_shots_goes_field_by_field():
    assert comparar_modelos.planner_agreement({"a": 1, "b": [1, 2]}, {"a": 1, "b": [1, 3]}) == pytest.approx(2 / 3)
    assert comparar_modelos.planner_agreement({}, {}) == 1.0
