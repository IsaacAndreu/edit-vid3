"""Revisión 27-11, E5: «material primero» was three loose jobs started from the studio with their state in memory: a
failure left the page in «investigando…» for ever, with no notice, no deadline and no lock against the queue. Now
each step is asked for on disk, the queue does it (its turn, its deadline, its notice) and a restart takes it back."""

from __future__ import annotations

import json

import pytest

from pipeline import material_cola as mc


def _video(root, slug="top3", material=True):
    folder = root / "materiales" / slug
    folder.mkdir(parents=True)
    (folder / "titulo.txt").write_text("Top 3 persecuciones\n", encoding="utf-8")
    (folder / "config.yaml").write_text("modo: material\nmaterial_first: {kind: top}\n" if material else "{}\n",
                                        encoding="utf-8")
    return folder


def _runner(codes, seen):
    """A step that ends with the next code of `codes`; «timeout» ends past its deadline."""

    def run(root, slug, step, log, seconds):
        seen.append((slug, step, seconds))
        code = codes.pop(0)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("Bajando 9 tramos\nValueError: El canal no tiene voz del narrador (Voces)\n\n", encoding="utf-8")
        return (None, True) if code == "timeout" else (code, False)

    return run


def test_a_step_is_asked_on_disk_and_done_by_the_queue_in_order(tmp_path):
    _video(tmp_path)
    with pytest.raises(ValueError, match="expediente"):
        mc.request(tmp_path, "top3", "bloques")                     # no case file yet: nothing to write blocks from
    with pytest.raises(ValueError):
        mc.request(tmp_path, "top3", "--montar")                    # never an option of its own
    with pytest.raises(FileNotFoundError):
        mc.request(tmp_path, "no-existe", "expediente")
    mc.request(tmp_path, "top3", "expediente")
    assert mc.status(tmp_path, "top3")["status"] == "pendiente" and mc.pending(tmp_path) == ["top3"]
    with pytest.raises(ValueError, match="ya"):
        mc.request(tmp_path, "top3", "montar")                      # one step at a time
    seen, told = [], []
    assert mc.run_next(tmp_path, runner=_runner([0], seen), tell=told.append) == "top3"
    state = mc.status(tmp_path, "top3")
    assert state["status"] == "hecho" and state["step"] == "expediente" and seen[0][2] == 90 * 60
    assert mc.run_next(tmp_path, runner=_runner([], seen)) is None and told == []


def test_a_failure_is_written_with_its_reason_and_told(tmp_path):
    _video(tmp_path)
    (tmp_path / "work" / "top3").mkdir(parents=True)
    (tmp_path / "work" / "top3" / "bloques.json").write_text("{}")
    (tmp_path / "work" / "top3" / "expediente.json").write_text("{}")
    mc.request(tmp_path, "top3", "montar")
    told = []
    mc.run_next(tmp_path, runner=_runner([1], []), tell=told.append)
    state = mc.status(tmp_path, "top3")
    assert state["status"] == "error" and "voz del narrador" in state["error"]
    assert told and "top3" in told[0] and "montar" in told[0].lower()
    mc.request(tmp_path, "top3", "bloques")                         # after a failure it can be asked again
    mc.run_next(tmp_path, runner=_runner(["timeout"], []), tell=told.append)
    assert "plazo" in mc.status(tmp_path, "top3")["error"]


def test_a_step_cut_by_a_restart_is_taken_back_and_a_broken_state_file_is_no_state(tmp_path):
    _video(tmp_path)
    path = tmp_path / "work" / "top3" / mc.STATE
    path.parent.mkdir(parents=True)
    dead = {"step": "expediente", "status": "haciendo", "owner": "999999:1", "attempt": 1,
            "requested": "2026-12-01T10:00:00"}
    path.write_text(json.dumps(dead))
    assert mc.status(tmp_path, "top3")["status"] == "interrumpido" and mc.pending(tmp_path) == ["top3"]
    seen = []
    mc.run_next(tmp_path, runner=_runner([0], seen))
    assert seen and mc.status(tmp_path, "top3")["status"] == "hecho"
    path.write_text(json.dumps({**dead, "attempt": mc.MAX_ATTEMPTS}))
    assert mc.pending(tmp_path) == []                              # cut again and again: it stops, as an error
    assert mc.status(tmp_path, "top3")["status"] == "error"
    path.write_text("{roto")
    assert mc.status(tmp_path, "top3") == {} and mc.pending(tmp_path) == []
    mc.request(tmp_path, "top3", "expediente")                      # and can be asked again


def test_the_classic_queue_never_takes_a_material_video_and_the_page_reads_the_disk(tmp_path, monkeypatch):
    import main
    from pipeline import web

    folder = _video(tmp_path)
    (folder / "guion.txt").write_text("Un guion.", encoding="utf-8")
    (folder / "voz.mp3").write_bytes(b"x")
    _video(tmp_path, "normal", material=False)
    (tmp_path / "materiales" / "normal" / "guion.txt").write_text("Otro.", encoding="utf-8")
    (tmp_path / "materiales" / "normal" / "voz.mp3").write_bytes(b"x")
    assert main.pending_slugs(tmp_path) == ["normal"]
    mc.request(tmp_path, "top3", "expediente")
    jobs = mc.jobs(tmp_path, "top3")
    assert jobs["expediente"]["running"] and jobs["expediente"]["queued"] and not jobs["montar"]["running"]



def test_the_studio_only_asks_and_without_the_watcher_starts_the_material_queue(tmp_path, monkeypatch):
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    from pipeline import web

    (tmp_path / "config.yaml").write_text("{}\n")
    _video(tmp_path)
    started = []
    monkeypatch.setattr(web, "background", lambda root, name, args: started.append((name, args)) or {"ok": True})
    server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(tmp_path, ""))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(path, body=None):
        request = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Content-Type": "application/json", "X-Estudio": "1"})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")

    try:
        code, body = call("/api/material-primero/top3/investigar", {})
        assert code == 200 and mc.status(tmp_path, "top3")["status"] == "pendiente"
        assert started == [("material-cola", ["--material-cola"])]            # no watcher: the queue in the background
        assert call("/api/material-primero/top3/montar", {"confirm": True})[0] == 400   # one step at a time
        code, page = call("/api/material-primero/top3")
        assert code == 200 and page["jobs"]["expediente"]["queued"] and page["state"]["status"] == "pendiente"
        (tmp_path / "out").mkdir(exist_ok=True)
        (tmp_path / "out" / "_vigilar.latido").write_text("ahora")                 # with the watcher: it takes it
        mc._write(tmp_path, "top3", {**mc.read(tmp_path, "top3"), "status": "error", "error": "x"})
        assert call("/api/material-primero/top3/investigar", {})[0] == 200 and len(started) == 1
    finally:
        server.shutdown()
        server.server_close()


def test_the_step_itself_writes_how_it_ended_even_if_the_watcher_restarted_meanwhile(tmp_path):
    """The watcher restarts itself with new code (same PID after exec): the step's process outlives it. The state's
    owner is the step's own process, and that process writes «hecho» or its error when it ends."""
    _video(tmp_path)
    mc.request(tmp_path, "top3", "expediente")
    mc._write(tmp_path, "top3", {**mc.read(tmp_path, "top3"), "status": "haciendo", "owner": "1:1"})
    mc.finish(tmp_path, "top3", "expediente", error="ValueError: sin fuentes")
    assert mc.status(tmp_path, "top3")["status"] == "error" and "sin fuentes" in mc.status(tmp_path, "top3")["error"]
    mc.finish(tmp_path, "top3", "bloques")                         # another step (a run by hand): nothing changes
    assert mc.status(tmp_path, "top3")["status"] == "error"
    mc.request(tmp_path, "top3", "expediente")
    owners = []

    def runner(root, slug, step, log, seconds, on_start=None):
        on_start(4242)
        owners.append(mc.read(root, slug)["owner"])
        return 0, False

    mc.run_next(tmp_path, runner=runner)
    assert owners and owners[0].split(":")[0] == "4242"           # the step's process, not the watcher
