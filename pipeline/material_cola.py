"""«Material primero» in the queue, with its state on disk (revisión 27-11, E5).

Before, the studio started three loose jobs (`--expediente`, `--bloques`, `--montar`) and kept their state in memory:
a failure left the page in «investigando…» for ever, with no notice, no deadline and no lock against the queue.

Now the studio only asks for a step: work/<vídeo>/material_primero.json says which step, its status (pendiente,
haciendo, hecho, error), when it was asked, who did it and why it failed. The watcher takes the oldest step asked
(one at a time, in its own thread) and runs it as `main.py --<paso>=<vídeo>`:

- with the download turn (locks.py, group «red») for the steps that go to YouTube;
- with a deadline per step (`material_first.limit_minutes`: expediente 90, bloques 30, montar 240);
- a failure or a deadline is written with its reason and told (Telegram/email);
- a step cut by a restart (its owner's process is gone) goes back to the queue, up to MAX_ATTEMPTS times.

The classic queue never takes a «material primero» video (main.pending_slugs). Without the watcher running, the studio
runs the same queue in the background (`main.py --material-cola`).
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

STATE = "material_primero.json"
STEPS = ("expediente", "bloques", "montar")
NEEDS = {"bloques": ("expediente.json", "expediente"), "montar": ("bloques.json", "guion por bloques")}
LIMIT_MINUTES = {"expediente": 90, "bloques": 30, "montar": 240}
TURN = {"expediente": "sourcing", "montar": "sourcing"}    # the steps that go to YouTube take the download turn
MAX_ATTEMPTS = 3
ACTIVE = ("pendiente", "haciendo", "interrumpido")

Runner = Callable[[Path, str, str, Path, float], "tuple[int | None, bool]"]


def is_material(folder: Path) -> bool:
    """A «material primero» video (its config.yaml says `modo: material` or has `material_first:`)."""

    try:
        import yaml

        cfg = yaml.safe_load((folder / "config.yaml").read_text("utf-8")) or {}
    except (OSError, ValueError, ImportError):
        return False
    except Exception:                                   # a broken config.yaml is no reason to stop the queue
        return False
    return isinstance(cfg, dict) and (cfg.get("modo") == "material" or isinstance(cfg.get("material_first"), dict))


def _path(root: Path, slug: str) -> Path:
    from .context import safe_name

    return root / "work" / safe_name(slug) / STATE


def read(root: Path, slug: str) -> dict[str, Any]:
    try:
        data = json.loads(_path(root, slug).read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("step") in STEPS else {}


def _write(root: Path, slug: str, data: dict[str, Any]) -> None:
    from .fileio import atomic_write_text

    atomic_write_text(_path(root, slug), json.dumps(data, ensure_ascii=False, indent=1))


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def status(root: Path, slug: str) -> dict[str, Any]:
    """The state on disk as it is now: a step «haciendo» whose process is gone is «interrumpido» (taken back by the
    queue), or «error» when it was cut MAX_ATTEMPTS times."""

    from .locks import owner_alive

    data = read(root, slug)
    if data.get("status") == "haciendo" and not owner_alive(str(data.get("owner") or "")):
        if int(data.get("attempt") or 0) >= MAX_ATTEMPTS:
            return {**data, "status": "error",
                    "error": f"se cortó {MAX_ATTEMPTS} veces sin acabar (reinicios o el servidor se quedó sin memoria)"}
        return {**data, "status": "interrumpido"}
    return data


def request(root: Path, slug: str, step: str, by: str = "") -> dict[str, Any]:
    """The studio asks for a step: written on disk for the queue. ValueError when it cannot be done now."""

    from .context import find_video

    if step not in STEPS:
        raise ValueError(f"Paso desconocido: {step}")
    folder = find_video(root, slug)
    if not folder.is_dir():
        raise FileNotFoundError(f"No existe el vídeo {slug}")
    current = status(root, slug)
    if current.get("status") in ACTIVE:
        if current.get("step") == step and current.get("status") == "pendiente":
            return current                              # asked twice: once
        raise ValueError(f"Este vídeo ya tiene un paso en marcha ({current.get('step')}, {current.get('status')})")
    need = NEEDS.get(step)
    if need and not (root / "work" / slug / need[0]).is_file():
        raise ValueError(f"Primero hace falta el {need[1]}")
    data = {"step": step, "status": "pendiente", "requested": _now(), "by": by, "attempt": 0}
    _write(root, slug, data)
    return data


def pending(root: Path) -> list[str]:
    """Videos with a step to do (asked, or cut by a restart), the oldest asked first."""

    work = root / "work"
    found = []
    for path in work.glob(f"*/{STATE}") if work.is_dir() else []:
        slug = path.parent.name
        state = status(root, slug)
        if state.get("status") in ("pendiente", "interrumpido"):
            found.append((str(state.get("requested") or ""), slug))
    return [slug for _, slug in sorted(found)]


def _log(root: Path, slug: str, step: str) -> Path:
    return root / "out" / "_tareas" / f"{step}-{slug}.log"       # the same log the studio already shows


def default_runner(root: Path, slug: str, step: str, log: Path, seconds: float,
                   on_start: Callable[[int], None] | None = None) -> tuple[int | None, bool]:
    """`main.py --<step>=<slug>`, its output in `log`; (exit code, ran past its deadline). `on_start(pid)` as soon as
    the process exists: the state's owner is that process, which outlives a watcher that restarts itself."""

    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8") as out:
        process = subprocess.Popen([sys.executable, str(root / "main.py"), f"--{step}={slug}"], cwd=root, stdout=out,
                                   stderr=subprocess.STDOUT, start_new_session=True,
                                   env={**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"})
        if on_start is not None:
            on_start(process.pid)
        try:
            return process.wait(timeout=seconds), False
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
            return None, True


def _reason(log: Path) -> str:
    """The last lines of a step's log that say something (the error is usually the last one)."""

    try:
        lines = [line.strip() for line in log.read_text("utf-8", errors="replace").splitlines() if line.strip()]
    except OSError:
        return "falló (sin registro)"
    return (lines[-1] if lines else "falló sin decir por qué")[:400]


def _tell(root: Path, text: str) -> None:
    try:
        from .context import RunContext
        from .notify import send

        send(RunContext.create("_material", root=root, config={}), text.splitlines()[0], text)
    except Exception:                                    # a notice never stops the queue
        pass


def run_next(root: Path, runner: Runner | None = None, tell: Callable[[str], None] | None = None) -> str | None:
    """The oldest step asked, done now; the video's slug, or None when nothing waits."""

    from contextlib import nullcontext

    from .locks import stamp, turn

    slugs = pending(root)
    if not slugs:
        return None
    slug = slugs[0]
    state = status(root, slug)
    step = str(state["step"])
    try:
        from .context import RunContext

        limits = RunContext.create(slug, root=root).section("material_first").get("limit_minutes") or {}
    except Exception:
        limits = {}
    minutes = float((limits if isinstance(limits, dict) else {}).get(step, LIMIT_MINUTES[step]))
    attempt = int(state.get("attempt") or 0) + 1
    _write(root, slug, {**state, "status": "haciendo", "owner": stamp(), "started": _now(), "attempt": attempt,
                        "error": None})
    log = _log(root, slug, step)
    print(f"Material primero · {slug}: {step} (intento {attempt}, plazo {minutes:g} min)")
    began = time.monotonic()
    def owned_by(pid: int) -> None:
        _write(root, slug, {**read(root, slug), "owner": stamp(pid)})

    with turn(root, TURN[step], f"{slug} ({step})") if step in TURN else nullcontext():
        run = runner or default_runner
        try:
            code, late = run(root, slug, step, log, minutes * 60, on_start=owned_by)
        except TypeError:                                 # a runner without on_start (tests)
            code, late = run(root, slug, step, log, minutes * 60)
    done = {**read(root, slug), "finished": _now(), "seconds": round(time.monotonic() - began)}
    if code == 0 and not late:
        _write(root, slug, {**done, "status": "hecho", "error": None})
        print(f"Material primero · {slug}: {step} hecho")
        return slug
    why = f"superó su plazo de {minutes:g} min (material_first.limit_minutes.{step})" if late else _reason(log)
    _write(root, slug, {**done, "status": "error", "error": why})
    print(f"Material primero · {slug}: {step} falló: {why}")
    (tell or (lambda text: _tell(root, text)))(f"❌ Material primero · {slug}: {step} falló\n{why}")
    return slug


def finish(root: Path, slug: str, step: str, error: str | None = None) -> None:
    """Called by the step's own process (`main.py --expediente/--bloques/--montar`) when it ends: «hecho» or «error»,
    only when the state on disk says this step is being done (a run by hand changes nothing)."""

    data = read(root, slug)
    if data.get("step") != step or data.get("status") != "haciendo":
        return
    _write(root, slug, {**data, "status": "error" if error else "hecho", "error": (error or None) and error[:400],
                        "finished": _now()})


def run_pending(root: Path, runner: Runner | None = None) -> int:
    """Every step waiting, one after another (`main.py --material-cola`, when the watcher is not running)."""

    done = 0
    while run_next(root, runner) is not None:
        done += 1
    return done


def jobs(root: Path, slug: str) -> dict[str, dict[str, Any]]:
    """What the studio's page shows for each step: running (asked or being done), queued, failed, and its log."""

    state = status(root, slug)
    out = {}
    for step in STEPS:
        mine = state.get("step") == step
        log = _log(root, slug, step)
        tail = log.read_text("utf-8", errors="replace")[-3000:] if log.is_file() else ""
        failed = mine and state.get("status") == "error"
        out[step] = {"running": mine and state.get("status") in ACTIVE,
                     "queued": mine and state.get("status") in ("pendiente", "interrumpido"),
                     "failed": failed, "error": state.get("error") if failed else None,
                     "log": (tail + (f"\n{state.get('error')}" if failed and state.get("error") else "")).strip(),
                     "requested": state.get("requested") if mine else None}
    return out
