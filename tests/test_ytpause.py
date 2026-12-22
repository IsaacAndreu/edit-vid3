"""The queue pauses itself while YouTube blocks the connection and resumes when a probe works."""

from __future__ import annotations

import json
import time
from pathlib import Path

from pipeline import ytpause


def test_pause_is_written_once_and_resume_clears_it(tmp_path: Path, monkeypatch) -> None:
    sent = []
    monkeypatch.setattr(ytpause, "_tell", lambda root, text: sent.append(text))
    assert ytpause.paused(tmp_path) is None
    ytpause.pause(tmp_path, "YouTube ha bloqueado las búsquedas")
    ytpause.pause(tmp_path, "otra vez")                       # a second blocked video: no second message
    assert ytpause.paused(tmp_path)["reason"].startswith("YouTube ha bloqueado")
    assert len(sent) == 1
    assert not ytpause.due(tmp_path, 60) and ytpause.due(tmp_path, 0)
    ytpause.resume(tmp_path)
    assert ytpause.paused(tmp_path) is None and len(sent) == 2


def test_blocked_is_a_runtime_error() -> None:
    assert issubclass(ytpause.YouTubeBlocked, RuntimeError)


def test_a_video_over_its_budget_stops_and_leaves_the_queue(tmp_path: Path) -> None:
    import pytest

    from pipeline import budget

    work, folder = tmp_path / "work" / "v", tmp_path / "materiales" / "v"
    work.mkdir(parents=True)
    folder.mkdir(parents=True)
    (work / "costs.json").write_text(json.dumps({"totalUsd": 3.0}))
    budget.check_video(tmp_path, {}, work, folder, started_at=2.0)          # this attempt: 1.0 $ ≤ 1.5 $
    with pytest.raises(budget.VideoOverBudget):
        budget.check_video(tmp_path, {}, work, folder, started_at=1.0)      # 2.0 $ > 1.5 $
    assert (folder / ".en-espera").is_file()


def test_speed_knobs_do_not_change_a_stage_fingerprint(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from pipeline import runner

    def ctx(cfg):
        return SimpleNamespace(section=lambda name: cfg.get(name, {}))

    stage = SimpleNamespace(inputs=lambda c: [], config_sections=("sourcing",))
    base = {"sourcing": {"parallel": 4, "youtube": {"concurrency": 6, "results_per_query": 8, "player_client": ["default"]}}}
    faster = {"sourcing": {"parallel": 8, "youtube": {"concurrency": 2, "results_per_query": 8, "player_client": ["mweb"]}}}
    other = {"sourcing": {"parallel": 4, "youtube": {"concurrency": 6, "results_per_query": 5}}}
    assert runner.fingerprint(ctx(base), stage) == runner.fingerprint(ctx(faster), stage)
    assert runner.fingerprint(ctx(base), stage) != runner.fingerprint(ctx(other), stage)
    assert runner.fingerprint(ctx(base), stage, legacy=True) != runner.fingerprint(ctx(faster), stage, legacy=True)


# --- 22-12: the test was made only between rounds of the queue; one long video left the pause 6 h without it ---------

def _blocked(root, checked=0.0):
    path = root / ytpause.FLAG
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"at": 5.0, "reason": "bot", "checked": checked}), encoding="utf-8")


def test_the_test_lifts_the_pause_only_when_it_passes(tmp_path, monkeypatch):
    monkeypatch.setattr(ytpause, "_tell", lambda *a: None)
    monkeypatch.setattr(ytpause, "probe", lambda root: False)
    assert ytpause.probe_if_due(tmp_path, 60) is None                 # not paused
    _blocked(tmp_path, time.time())
    assert ytpause.probe_if_due(tmp_path, 60) is None                 # not time yet
    _blocked(tmp_path)
    assert ytpause.probe_if_due(tmp_path, 60) is False and ytpause.paused(tmp_path)
    monkeypatch.setattr(ytpause, "probe", lambda root: True)
    assert ytpause.probe_if_due(tmp_path, 60) is True and not ytpause.paused(tmp_path)


def test_a_pause_lifted_by_hand_during_the_test_is_left_alone(tmp_path, monkeypatch):
    told = []
    monkeypatch.setattr(ytpause, "_tell", lambda *a: told.append(a))

    def probe(root):                      # «Reintentar YouTube ahora», and YouTube blocks again at once
        (root / ytpause.FLAG).write_text(json.dumps({"at": 9.0, "reason": "otra"}), encoding="utf-8")
        return True

    monkeypatch.setattr(ytpause, "probe", probe)
    _blocked(tmp_path)
    assert ytpause.probe_if_due(tmp_path, 60) is None
    assert ytpause.paused(tmp_path)["at"] == 9.0 and not told


def test_youtube_is_tested_while_a_long_round_runs(tmp_path, monkeypatch):
    """The real watcher, inside a round that does not end until YouTube comes back."""

    import threading

    import main

    monkeypatch.setattr(ytpause, "_tell", lambda *a: None)
    tested = threading.Event()
    monkeypatch.setattr(ytpause, "probe", lambda root: tested.set() or True)
    (tmp_path / "materiales").mkdir()
    (tmp_path / "out").mkdir()
    monkeypatch.setattr(main, "pending_slugs", lambda root, *a, **k: ["v1"])
    monkeypatch.setattr(main, "waits_for_youtube", lambda root, slug: False)      # e.g. rendering: goes on
    monkeypatch.setattr(main, "while_updating", lambda root, waiting: waiting)
    lifted = []

    def round_(**_):
        _blocked(tmp_path)
        lifted.append(tested.wait(15) or False)
        for _ in range(100):
            if not ytpause.paused(tmp_path):
                break
            threading.Event().wait(0.05)
        lifted.append(ytpause.paused(tmp_path) is None)
        raise KeyboardInterrupt

    monkeypatch.setattr(main, "run_queue", round_)
    real = time.sleep
    monkeypatch.setattr(main.time, "sleep", lambda s: real(0.05))
    try:
        main.watch(0.01, root=tmp_path)
    except KeyboardInterrupt:
        pass
    assert lifted == [True, True]
