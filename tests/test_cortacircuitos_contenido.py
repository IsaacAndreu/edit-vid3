"""A story with little footage is not a bug of the program: the judge's stop (judge.parar_si_rechaza) never trips the
breaker. 12-12: le-vendieron, gym1.2, patinaje1_0 and gym27 stopped at 60-81 % «rechazados» and the breaker wrote
out/_pausa («5 de 6 intentos fallaron»), which held the whole queue 8 days."""

from __future__ import annotations

from pipeline import cortacircuitos
from tests.test_cortacircuitos import _stage

STOP = ("Error: No sigo descargando: el juez rechazó {n} de 107 planos ({p} %, límite 60 %): de esta historia casi no "
        "hay imágenes. Reescribe el guion sobre lo que sí se grabó…")
TAIL = ['Traceback (most recent call last):',
        '  File "/opt/video-app/edit-vid3/pipeline/runner.py", line 414, in run_stages',
        '    raise RuntimeError("No sigo descargando: " + rejected)',
        "RuntimeError: No sigo descargando: el juez rechazó 87 de 107 planos (81 %, límite 60 %)"]


def test_six_content_stops_in_a_row_never_pause_the_queue(tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "_cortacircuitos.json").write_text("{roto", encoding="utf-8")     # a half-written record
    slugs = ["le-vendieron-las-cenizas-de-su-hijo-y-er", "gym1.2", "patinaje1_0", "gym27", "gym1.2", "pati1_5"]
    for n, slug in enumerate(slugs):
        _stage(tmp_path, slug, "ingest")
        breaker = cortacircuitos.Breaker(tmp_path)                    # a new round each time, as the watcher does
        assert breaker.failed(slug, STOP.format(n=60 + n, p=62 + n), TAIL) is None
        try:                                                        # the sequential queue passes the exception itself
            raise RuntimeError(STOP.format(n=70, p=65).removeprefix("Error: "))
        except RuntimeError as error:
            assert breaker.failed(slug, str(error), error=error) is None


def test_they_do_not_hide_a_real_bug_after_them(tmp_path):
    for slug in ("a", "b", "c"):
        _stage(tmp_path, slug, "ingest")
        cortacircuitos.Breaker(tmp_path).failed(slug, STOP.format(n=80, p=75), TAIL)
    bug = ['  File "/srv/edit-vid3/pipeline/coldopen.py", line 212, in run', "KeyError: 'x'"]
    _stage(tmp_path, "d", "coldopen")
    assert cortacircuitos.Breaker(tmp_path).failed("d", "KeyError: 'x'", bug) is None
    _stage(tmp_path, "e", "coldopen")
    why, videos = cortacircuitos.Breaker(tmp_path).failed("e", "KeyError: 'x'", bug)
    assert why.startswith("KeyError en pipeline/coldopen.py:212") and videos == ["d", "e"]


def test_a_judge_that_gave_no_verdict_still_counts(tmp_path):
    """Only the judge's own refusals are the story's; shots it never answered for are a fault to stop on."""

    detail = "Error: No sigo descargando: sin veredicto del juez en 80 de 107 planos"
    tail = [*TAIL[:3], "RuntimeError: " + detail.removeprefix("Error: ")]
    got = None
    for slug in ("a", "b", "c"):
        _stage(tmp_path, slug, "ingest")
        got = got or cortacircuitos.Breaker(tmp_path).failed(slug, detail, tail)
    assert got is not None and "RuntimeError en pipeline/runner.py:414" in got[0]
