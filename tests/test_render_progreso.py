"""gym1.2 (21-12) rendered 6 h (8.620 Remotion frames) and its log said nothing after minute 9: Remotion ran with
--log=error, which prints no progress. Now its «Rendered N/M» lines are read as they come: a line with the frames
done goes to the log every few minutes, and a render that stays too long without one frame more is stopped (with
the frame it was at), as is one past its time limit. A fake Remotion here, with imperfect output: other lines in
between, a repeated frame count, a broken line."""

from __future__ import annotations

import sys
import time

import pytest

from pipeline import render


def _fake(body: str) -> list[str]:
    return [sys.executable, "-u", "-c", body]


def test_progress_lines_go_to_the_log():
    said: list[str] = []
    render.run_remotion(_fake(
        "import time\n"
        "print('Getting composition')\n"
        "for i in range(0, 101, 10):\n"
        "    print(f'Rendered {i}/100, time remaining: 1m'); print('[info] chrome dijo algo'); time.sleep(0.15)\n"
        "print('Encoded 100/100')\n"), ".", "Documentary", limit_seconds=60, stall_seconds=30, every_seconds=0.5,
        log=said.append)
    assert said and all(line.startswith("   Remotion Documentary: ") for line in said)
    assert any("/100 fotogramas (" in line for line in said)


def test_a_render_that_stops_moving_is_cut_with_where_it_stopped():
    started = time.monotonic()
    with pytest.raises(RuntimeError, match=r"sin avanzar \(parado en 40/8620 fotogramas \(0 %\)\)"):
        render.run_remotion(_fake(
            "import time\n"
            "for i in (10, 20, 20, 40):\n"
            "    print(f'Rendered {i}/8620'); time.sleep(0.1)\n"
            "print('Rendered 4'); print('\\xff roto')\n"
            "time.sleep(60)\n"), ".", "Documentary", limit_seconds=120, stall_seconds=3, every_seconds=0, log=print)
    assert time.monotonic() - started < 20


def test_a_render_past_its_time_is_cut_even_while_moving():
    with pytest.raises(RuntimeError, match=r"más de 0 min sin terminar \(iba por \d+/100000 fotogramas"):
        render.run_remotion(_fake(
            "import time\n"
            "for i in range(100000):\n"
            "    print(f'Rendered {i}/100000'); time.sleep(0.05)\n"), ".", "X", limit_seconds=3, stall_seconds=30,
            every_seconds=0, log=print)


def test_a_failure_brings_the_end_of_its_output():
    with pytest.raises(RuntimeError, match="delayRender"):
        render.run_remotion(_fake("import sys\nprint('Rendered 1/10')\nprint('Error: A delayRender() was called')\nsys.exit(1)\n"),
                            ".", "X", limit_seconds=60, stall_seconds=30, every_seconds=0, log=print)


def test_the_render_asks_remotion_for_its_progress():
    source = render.Renderer.remotion.__code__.co_consts
    assert "--log=info" in source and "--log=error" not in source
