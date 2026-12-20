"""out/_pausa has no end: a reminder every day while it holds (12-12: 8 days paused and nobody knew)."""

from __future__ import annotations

import inspect
import os

import main
from pipeline import pausa

DAY = 24 * 3600


def _pause(root, text, age):
    flag = root / "out" / "_pausa"
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_bytes(text)
    os.utime(flag, (1_000_000 - age, 1_000_000 - age))
    return flag


def test_eight_days_paused_by_the_breaker_sends_one_reminder_a_day(tmp_path):
    _pause(tmp_path, "\n  \nerror de código en le-vendieron, gym1.2: 5 de 6 intentos fallaron ".encode() + b"\xff\n",
           8 * DAY)                                   # blank lines first and a stray byte from a cut write
    got = []
    assert pausa.remind(tmp_path, got.append, 24, now=1_000_000)
    assert "desde hace 8 días" in got[0] and "error de código en le-vendieron, gym1.2" in got[0]
    assert not pausa.remind(tmp_path, got.append, 24, now=1_000_000 + 3600)          # a restart an hour later
    assert pausa.remind(tmp_path, got.append, 24, now=1_000_000 + DAY + 1)
    assert len(got) == 2


def test_a_new_pause_counts_from_its_start_not_from_an_old_reminder(tmp_path):
    (tmp_path / "out").mkdir()
    old = tmp_path / "out" / "_pausa.aviso"
    old.write_text("roto", encoding="utf-8")
    os.utime(old, (1_000_000 - 30 * DAY, 1_000_000 - 30 * DAY))
    _pause(tmp_path, b"", 2 * 3600)                                            # empty pause file, written 2 h ago
    got = []
    assert not pausa.remind(tmp_path, got.append, 24, now=1_000_000)
    assert pausa.remind(tmp_path, got.append, 24, now=1_000_000 + DAY)
    assert "sin motivo escrito" in got[0] and "desde hace 26 h" in got[0]


def test_off_with_zero_and_quiet_without_a_pause_or_telegram(tmp_path):
    assert not pausa.remind(tmp_path, lambda t: 1 / 0, 24, now=1_000_000)          # no pause
    _pause(tmp_path, b"a mano", 3 * DAY)
    assert not pausa.remind(tmp_path, lambda t: 1 / 0, 0, now=1_000_000)
    def broken(text):
        raise ConnectionError("telegram caído")
    assert pausa.remind(tmp_path, broken, 24, now=1_000_000)                        # never raises…
    assert not pausa.remind(tmp_path, broken, 24, now=1_000_000 + 60)              # …and not once a minute


def test_the_watcher_reminds_while_paused():
    source = inspect.getsource(main.watch)
    paused = source.index('if (root / "out" / "_pausa").is_file():')
    assert paused < source.index("pausa.remind(", paused) < source.index("time.sleep(60)", paused)
