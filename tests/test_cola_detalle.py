"""out/_cola.md says why a video failed, not an earlier warning of its log. 12-12: rows «modelo retirado» showed a
subtitles warning, because «✗ El modelo gpt-5-mini está retirado…» has no «Error» in it."""

from __future__ import annotations

import main

RETIRED = ("✗ El modelo gpt-5-mini está retirado (la API responde model_not_found): no se reintenta. Cambia judge.model "
           "(o model_rest / model_hook / model_literal) en config.yaml…")


def test_the_processs_last_word_beats_an_earlier_warning():
    tail = ["  AVISO s012: subtítulos no disponibles (error: HTTP Error 429: Too Many Requests)",
            "[h264 @ 0x55d] mmco: unref short failure", "", RETIRED,
            "frame=  120 fps=0.0 q=-1.0 size=N/A", "terminate called without an active exception"]
    assert main._error_line(tail, main.RETIRED_EXIT) == RETIRED
    wait = "⏸ YouTube ha bloqueado las búsquedas a mitad (31 de 64 planos sin candidatos)."
    assert main._error_line(["  AVISO juez: s3: error: timeout", wait], main.YOUTUBE_EXIT) == wait


def test_a_later_exception_still_wins_and_nothing_left_says_the_code():
    tail = ["⏸ el proxy tarda: espero 30 s", "Traceback (most recent call last):",
            '  File "/opt/video-app/edit-vid3/pipeline/render.py", line 88, in run', "KeyError: 'fps'"]
    assert main._error_line(tail, 1) == "KeyError: 'fps'"
    assert main._error_line(["", "   ", "[ WARN:0] x"], 134) == "código 134"


def test_the_report_carries_it(tmp_path, monkeypatch):
    from pipeline import tiempos

    monkeypatch.setattr(tiempos, "write", lambda root: None)
    detail = main._error_line(["  AVISO s1: subtítulos no disponibles (error: 410)", RETIRED], main.RETIRED_EXIT)
    main._write_report(tmp_path, [("gym31", "modelo retirado", 61.0, detail), ("a|b", "OK", 600.0, "")])
    report = (tmp_path / main.QUEUE_REPORT).read_text("utf-8")
    assert "El modelo gpt-5-mini está retirado" in report and "subtítulos" not in report
