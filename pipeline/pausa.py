"""A reminder while the queue is paused by hand or by the breaker (out/_pausa): that pause has no end, and the only
message was the one sent when it started. 12-12: the breaker paused the queue and nobody noticed for 8 days.

`remind()` sends «la cola sigue en pausa desde hace N días: <motivo>» every `watch.pause_reminder_hours` (24; 0: off)
while out/_pausa exists. When it was last sent is kept in out/_pausa.aviso, so a restart of the watcher does not send
it again; it goes with the pause. Nothing else changes: no spend, no request to YouTube.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

FLAG = Path("out") / "_pausa"
SENT = Path("out") / "_pausa.aviso"


def _since(seconds: float) -> str:
    hours = seconds / 3600
    return f"{hours / 24:.0f} días" if hours >= 36 else f"{hours:.0f} h"


def remind(root: Path, send: Callable[[str], None], every_hours: float = 24, now: float | None = None) -> bool:
    """Send the reminder when it is due; True when it was sent. Never raises: the pause holds without Telegram."""

    now = time.time() if now is None else now
    flag, sent = root / FLAG, root / SENT
    try:
        if not flag.is_file():
            sent.unlink(missing_ok=True)                 # resumed: the next pause counts from its own start
            return False
        if not every_hours or float(every_hours) <= 0:
            return False
        started = flag.stat().st_mtime
        last = max(started, sent.stat().st_mtime) if sent.is_file() else started
        if now - last < float(every_hours) * 3600:
            return False
        reason = next((l.strip() for l in flag.read_text("utf-8", errors="replace").splitlines() if l.strip()),
                      "sin motivo escrito")
    except (OSError, ValueError) as error:
        print(f"(aviso de pausa no comprobado: {type(error).__name__})")
        return False
    message = (f"⏸ La cola sigue en pausa desde hace {_since(now - started)} (out/_pausa).\n\n{reason[:400]}\n\n"
               "No se hace ningún vídeo hasta que la reanudes en el estudio («Reanudar») o borres out/_pausa.")
    try:
        send(message)
    except Exception as error:                           # mark it anyway: not once a minute when Telegram fails
        print(f"(aviso de pausa no enviado: {type(error).__name__}: {str(error)[:120]})")
    try:
        sent.write_text(time.strftime("%Y-%m-%d %H:%M", time.localtime(now)), encoding="utf-8")
        import os

        os.utime(sent, (now, now))
    except OSError:
        pass
    return True
