"""The light 720p copy of a finished video (out/<slug>/preview.mp4), made by the queue's watcher, not by the studio.

21-12: the studio made it the first time a video's page was opened, and it competed with the queue. `nice 19` is
worth nothing there: it only orders processes inside their own service, and the studio's service weighs 800 against
the queue's 60 (CPUWeight), so an ffmpeg started by the studio beat the renders. Now:

- the watcher (the queue's service) makes it once, when a video finishes (a final video of the last `recent_days`
  days without its copy), one at a time, at the lowest CPU and disk priority, in a thread of its own;
- opening a video in the studio only asks for it (out/<slug>/.previa-pedida) when the watcher is running; the page
  plays the 1080p original meanwhile. Without a watcher (the home PC, the queue paused) the studio still makes it
  as before, so it is never missing for good.

`preview.recent_days` (3) in the watcher's config: older finished videos get theirs only when opened.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from pathlib import Path

PREVIEW = "preview.mp4"
REQUEST = ".previa-pedida"
_RUNNING = {"on": False}
_LOCK = threading.Lock()


def ready(out: Path) -> bool:
    final, preview = out / "video-final.mp4", out / PREVIEW
    return preview.is_file() and final.is_file() and preview.stat().st_mtime >= final.stat().st_mtime


def low_priority() -> list[str]:
    """nice 19 and, where there is one, ionice idle: below everything else of its own service."""

    out = ["nice", "-n", "19"] if shutil.which("nice") else []          # Windows (the home PC): neither
    if shutil.which("ionice"):
        out = ["ionice", "-c", "3", *out]
    return out


def make(root: Path, slug: str, timeout: float = 3 * 3600) -> bool:
    out = root / "out" / slug
    final = out / "video-final.mp4"
    if not final.is_file():
        return False
    tmp = out / ".preview.tmp.mp4"
    try:
        subprocess.run([*low_priority(), "ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(final), "-vf", "scale=-2:720",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-maxrate", "2500k", "-bufsize", "5000k",
                        "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", "-threads", "2", str(tmp)],
                       check=True, timeout=timeout, capture_output=True)
        tmp.replace(out / PREVIEW)
        return True
    except Exception:
        tmp.unlink(missing_ok=True)
        return False


def request(root: Path, slug: str) -> None:
    out = root / "out" / slug
    if (out / "video-final.mp4").is_file() and not ready(out):
        (out / REQUEST).write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")


def due(root: Path, recent_days: float = 3, now: float | None = None) -> list[str]:
    """What the watcher makes next: the ones asked for from the studio first, then the videos finished in the last
    `recent_days` days. Never one whose render is still going (out/<slug>/.haciendo)."""

    now = now or time.time()
    asked, recent = [], []
    base = root / "out"
    for out in sorted(base.iterdir()) if base.is_dir() else []:
        final = out / "video-final.mp4"
        if out.name.startswith("_") or not final.is_file() or (out / ".haciendo").is_file():
            continue
        if ready(out):
            (out / REQUEST).unlink(missing_ok=True)
            continue
        if (out / REQUEST).is_file():
            asked.append(out.name)
        elif recent_days and now - final.stat().st_mtime < recent_days * 86400:
            recent.append(out.name)
    return asked + recent


def in_background(root: Path, recent_days: float = 3) -> bool:
    """One thread making the due copies one after another; False when one is already at it."""

    with _LOCK:
        if _RUNNING["on"]:
            return False
        _RUNNING["on"] = True

    def run() -> None:
        try:
            tried: set[str] = set()
            while True:
                left = [s for s in due(root, recent_days) if s not in tried]
                if not left:
                    return
                slug = left[0]
                tried.add(slug)                     # a video that fails is not tried again in this pass
                if make(root, slug):
                    (root / "out" / slug / REQUEST).unlink(missing_ok=True)
                    print(f"Copia ligera en 720p: {slug}")
        except Exception as error:                  # never stops the watcher
            print(f"(Copias ligeras: {type(error).__name__}: {str(error)[:120]})")
        finally:
            with _LOCK:
                _RUNNING["on"] = False

    threading.Thread(target=run, name="copias-ligeras", daemon=True).start()
    return True
