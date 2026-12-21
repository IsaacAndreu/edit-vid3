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
