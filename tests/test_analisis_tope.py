"""pati1_4 (21-12) spent 8 h in the analysis stage: YouTube refused the whole video at 360p («no eres un bot»), every
window went alone, 350 of 635 with «0 planos guardados», and the watchdog's limit for that video was higher still.
Now the fine pass gives up after `give_up_windows` windows without one download (as YouTubeBlocked when YouTube is
refusing: the queue waits, it is no failure) and stops asking for windows after `fine_max_minutes`. Imperfect
data: mixed error messages, a success among failures, an empty error."""

from __future__ import annotations

import pytest

from pipeline.analysis import WindowWatch, _Skipped
from pipeline.ytpause import YouTubeBlocked

BOT = Exception("ERROR: [youtube] abc: Sign in to confirm you're not a bot")


def test_gives_up_as_youtube_blocked_when_youtube_refuses():
    watch = WindowWatch(give_up=6, max_minutes=0, started=0)
    for _ in range(4):
        watch.arrived(BOT)
    watch.arrived(Exception(""))                    # one odd, empty error among them
    with pytest.raises(YouTubeBlocked, match="ninguna se pudo bajar"):
        watch.arrived(BOT)


def test_gives_up_as_an_error_when_it_is_not_youtube():
    watch = WindowWatch(give_up=3, max_minutes=0, started=0)
    watch.arrived(Exception("ffmpeg: Invalid data found"))
    watch.arrived(Exception("ffmpeg: Invalid data found"))
    with pytest.raises(RuntimeError, match="Invalid data") as error:
        watch.arrived(Exception("ffmpeg: Invalid data found"))
    assert not isinstance(error.value, YouTubeBlocked)


def test_one_window_in_and_it_never_gives_up():
    watch = WindowWatch(give_up=3, max_minutes=0, started=0)
    watch.arrived(BOT)
    watch.arrived("/cache/w.mp4")
    for _ in range(20):
        watch.arrived(BOT)
    assert watch.line() == "1 bajadas, 21 fallidas"


def test_skipped_windows_do_not_count_as_failures():
    watch = WindowWatch(give_up=2, max_minutes=0, started=0)
    for _ in range(10):
        watch.arrived(_Skipped("sin tiempo"))
    assert watch.failed == 0


def test_zero_turns_both_off():
    watch = WindowWatch(give_up=0, max_minutes=0, started=0)
    for _ in range(500):
        watch.arrived(BOT)
    assert not watch.out_of_time(now=10 ** 9)


def test_out_of_time_after_the_limit(capsys):
    watch = WindowWatch(give_up=0, max_minutes=120, started=1000.0)
    assert not watch.out_of_time(now=1000.0 + 119 * 60)
    assert watch.out_of_time(now=1000.0 + 121 * 60)
    assert watch.out_of_time(now=1000.0 + 122 * 60)        # stays over, said once
    assert capsys.readouterr().out.count("fine_max_minutes") == 1


def test_the_stage_reads_both_settings():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "pipeline" / "analysis" / "__init__.py").read_text("utf-8")
    assert 'cfg.get("give_up_windows", 100)' in source and 'cfg.get("fine_max_minutes", 120)' in source
    assert "watch.arrived(result)" in source and "watch.out_of_time()" in source


# --- the limits are not what an analysis depends on ------------------------------------------------------------------
# Added to config.yaml on 21-12, they made every analysis done before out of date: gym29 and gym1.2, already in the
# render, went back to asking YouTube for hundreds of windows.

LIMITS = {"give_up_windows": 100, "fine_max_minutes": 120}


def _marked(tmp_path, monkeypatch, made_with: dict, now: dict) -> bool:
    """Is an analysis whose marker was written with `made_with` (as the code hashed it then) up to date with `now`?"""

    import hashlib
    import json

    from pipeline import runner
    from pipeline.context import RunContext

    ctx = RunContext.create("v", root=tmp_path, config={"analysis": now})
    stage = next(s for s in runner.STAGES if s.name == "analysis")
    ctx.write_json("shots.json", {"a": 1})
    ctx.write_json("candidates/s001.json", {"b": 1})
    ctx.write_json("scores/s001.json", {})
    digest = hashlib.sha256()
    for path in stage.inputs(ctx):
        runner._hash_path(digest, path)
    digest.update(json.dumps(runner._without_speed({**ctx.section("analysis"), **made_with}
                                                   if made_with else {k: v for k, v in ctx.section("analysis").items()
                                                                      if k not in LIMITS}), sort_keys=True).encode())
    marker = ctx.work_dir / ".stages" / "analysis.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"stage": "analysis", "inputsHash": digest.hexdigest()}))
    return runner.is_up_to_date(ctx, runner.Stage("analysis", stage.outputs, stage.inputs, stage.run, None, ("analysis",)))


def test_an_analysis_done_before_the_limits_is_not_done_again(tmp_path, monkeypatch):
    assert _marked(tmp_path, monkeypatch, {}, {"fine_windows": 2, **LIMITS})


def test_nor_one_done_with_them_before_this_fix(tmp_path, monkeypatch):
    assert _marked(tmp_path, monkeypatch, LIMITS, {"fine_windows": 2, **LIMITS})


def test_a_real_change_still_does_it_again(tmp_path, monkeypatch):
    assert not _marked(tmp_path, monkeypatch, {"fine_windows": 3}, {"fine_windows": 2, **LIMITS})


@pytest.mark.parametrize("before,again", [({"fine_windows": 2}, 0), ({"fine_windows": 2, **LIMITS}, 0), ({"fine_windows": 1}, 1)])
def test_the_shots_already_analysed_are_kept(tmp_path, monkeypatch, before, again):
    from pipeline import analysis
    from pipeline.analysis import key
    from pipeline.context import RunContext
    from pipeline.schemas import ShotCandidates, ShotsFile
    from test_analysis_adaptive import _candidate, _shot

    ctx = RunContext.create("v", root=tmp_path, config={"analysis": {"fine_windows": 2, **LIMITS}})
    shot = _shot(1)
    ctx.write_json("shots.json", ShotsFile.model_validate({
        "slug": "v", "title": "v", "durationSeconds": 4.0, "chapters": [{"title": "c", "startWord": 0, "fromScript": False}],
        "shots": [shot.model_dump()]}).model_dump(by_alias=True))
    pool = ShotCandidates(shotId="s001", specHash="h", queries={}, candidates=[_candidate(1)])
    ctx.write_json("candidates/s001.json", pool.model_dump())
    # hashed as the code did before: with the whole section
    shot = ShotsFile.model_validate(ctx.read_json("shots.json")).shots[0]
    pool = ShotCandidates.model_validate(ctx.read_json("candidates/s001.json"))
    done = key(shot.model_dump(), pool.model_dump(), key(before, analysis.VERSION))
    ctx.write_json("scores/s001.json", {"shotId": "s001", "inputsHash": done, "needed": 4.0, "prompts": [], "options": [], "notes": []})
    asked = []

    def models(ctx):
        asked.append(1)
        raise SystemExit("would analyse again")

    monkeypatch.setattr(analysis, "make_models", models)
    monkeypatch.setattr(analysis, "_write_summary", lambda ctx, shots: None)
    if again:
        with pytest.raises(SystemExit):
            analysis.analyse(ctx)
    else:
        analysis.analyse(ctx)
    assert len(asked) == again
