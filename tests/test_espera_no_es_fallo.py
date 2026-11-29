"""29-11 server: three videos waited for the residential proxy (ProxyDown, exit 75) and the queue paused itself as if
the program had a bug. Each process printed «terminate called without an active exception» as it closed: a native
thread aborted the interpreter's teardown, so the exit code the queue saw was an abort, not 75, and three «ERROR»
in a row tripped the circuit breaker."""

from __future__ import annotations

import sys
import time

import pytest

import main


def _video(root, slug):
    (root / "materiales" / slug).mkdir(parents=True)
    (root / "materiales" / slug / "guion.txt").write_text("Hola.", encoding="utf-8")
    return root / "materiales" / slug


def test_a_wait_exits_with_its_code_without_the_interpreters_teardown(tmp_path, monkeypatch):
    from pipeline.budget import ProxyDown

    (tmp_path / "config.yaml").write_text("canal: ''\n", encoding="utf-8")
    folder = _video(tmp_path, "v1")
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["main.py", "--slug", "v1"])

    def proxy_down(*a, **k):
        raise ProxyDown("el proxy residencial no abre el túnel (502)")

    monkeypatch.setattr(main, "run_one", proxy_down)
    exits = []

    def fake_exit(code):
        exits.append(code)
        raise SystemExit(code)

    monkeypatch.setattr(main.os, "_exit", fake_exit)
    with pytest.raises(SystemExit):
        main.main()
    assert exits == [main.QUOTA_EXIT]                       # os._exit: no teardown that could turn it into an abort
    assert (folder / main.QUOTA_WAIT).is_file()


def test_a_process_that_aborts_after_writing_its_wait_is_a_wait_not_an_error(tmp_path):
    folder = _video(tmp_path, "v1")
    started = time.time()
    tail = ["⏸ el proxy residencial no abre el túnel (502) en varias sesiones seguidas",
            "terminate called without an active exception"]
    assert main.exit_status(tmp_path, "v1", -6, tail, None, started) == "ERROR"       # no wait written: a crash
    (folder / main.QUOTA_WAIT).write_text(f"{started + 900:.0f}\nel proxy no responde", encoding="utf-8")
    assert main.exit_status(tmp_path, "v1", -6, tail, None, started) == "espera cuota"
    assert main.exit_status(tmp_path, "v1", 134, tail, None, started) == "espera cuota"
    assert main.exit_status(tmp_path, "v1", 1, tail, None, started + 60) == "ERROR"   # a wait of an earlier attempt
    assert main.exit_status(tmp_path, "v1", 0, [], None, started) == "OK"
    assert main.exit_status(tmp_path, "v1", 0, [], "colgado 30 min", started) == "ERROR"
    assert main.exit_status(tmp_path, "v1", main.BUDGET_EXIT, [], None, started) == "en espera"
