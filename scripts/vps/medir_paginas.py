"""Cuánto tarda cada parte de las páginas lentas del estudio («Canales», «Calendario», «Inicio», las fechas de
«Para subir»), con los archivos reales del servidor. Solo lee: no escribe nada, no llama a YouTube (las cifras de
YouTube salen de su copia en out/_estadisticas.json) y no toca la cola.

    cd /opt/video-app/edit-vid3 && .venv/bin/python scripts/vps/medir_paginas.py > /tmp/medir.txt 2>&1

EDITVID_ESTADO_RAIZ=<carpeta> mide otra copia de los datos.
"""

from __future__ import annotations

import cProfile
import io
import os
import pstats
import sys
import time
from pathlib import Path

CODE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CODE))
ROOT = Path(os.environ.get("EDITVID_ESTADO_RAIZ") or CODE)

from pipeline import agenda, estadisticas, feedback, gasto, organizar, web  # noqa: E402


def _cached_youtube(root, ids, refresh):           # never the API from here: its copy, as it is
    cache = estadisticas._read(root / estadisticas.CACHE) or {}
    return cache.get("videos", {})


estadisticas._youtube = _cached_youtube
web.cached = lambda key, seconds, make: make()     # every number measured, not a copy of the last request


def timed(name, fn, *args, **kw):
    t0 = time.perf_counter()
    try:
        value = fn(*args, **kw)
        ok = ""
    except Exception as error:                    # one part that fails never hides the others
        value, ok = None, f"  ✗ {type(error).__name__}: {str(error)[:150]}"
    print(f"{time.perf_counter() - t0:8.2f} s  {name}{ok}", flush=True)
    return value


def profile(name, fn, top=25):
    prof = cProfile.Profile()
    t0 = time.perf_counter()
    try:
        prof.runcall(fn)
    except Exception as error:
        print(f"  ✗ {type(error).__name__}: {error}")
    print(f"\n== {name}: {time.perf_counter() - t0:.2f} s · lo que más tiempo se lleva (acumulado, con lo que llama)")
    out = io.StringIO()
    pstats.Stats(prof, stream=out).sort_stats("cumulative").print_stats(top)
    lines = [l for l in out.getvalue().splitlines() if l.strip() and not l.startswith(("   Ordered", "         "))]
    print("\n".join(l.replace(str(CODE) + "/", "") for l in lines[:top + 6]))


def size(path: Path) -> str:
    files = [p for p in path.rglob("*") if p.is_file()] if path.is_dir() else [path] if path.is_file() else []
    return f"{len(files)} archivos, {sum(p.stat().st_size for p in files) / 1e6:.1f} MB"


print(f"raíz: {ROOT} · {time.strftime('%Y-%m-%d %H:%M')} · carga: {os.getloadavg()[0]:.1f} con {os.cpu_count()} núcleos")
from pipeline.context import video_folders  # noqa: E402

folders = timed("context.video_folders (recorrer materiales/)", video_folders, ROOT)
print(f"          {len(folders or [])} carpetas de vídeo · registro de la API {size(ROOT / 'cache' / 'ytapi')} · "
      f"etiquetas {size(ROOT / feedback.LABELS)} · copia de YouTube {size(ROOT / estadisticas.CACHE)}")
cache = estadisticas._read(ROOT / estadisticas.CACHE) or {}
age = time.time() - float(cache.get("at") or 0)
print(f"          la copia de YouTube tiene {age / 3600:.1f} h" + (" (más de 1 h: la página pediría a YouTube dentro de "
      "la petición)" if age > estadisticas.CACHE_SECONDS else ""))

print("\n== Las cuatro de channels_health, por separado")
listed = timed("agenda.videos", agenda.videos, ROOT) or []
print(f"          {len(listed)} vídeos")
timed("agenda.settings", agenda.settings, ROOT)
timed("agenda.plan (14 días, con la lista ya hecha)", agenda.plan, ROOT, days=14, listed=listed)
timed("agenda.reserve (con la lista ya hecha)", agenda.reserve, ROOT, listed)
timed("estadisticas.report (sin pedir a YouTube)", estadisticas.report, ROOT)
print("   dentro de estadisticas.report:")
timed("   agenda.videos otra vez", agenda.videos, ROOT)
timed("   gasto.youtube_quota (registro de la API entero)", gasto.youtube_quota, ROOT)
done = [v["slug"] for v in listed if v["status"] in ("hecho", "subido")]
timed(f"   estadisticas.production × {len(done)} vídeos hechos", lambda: [estadisticas.production(ROOT, s) for s in done])
timed("   feedback.labels (una lectura; production la repite por vídeo)", feedback.labels, ROOT)
timed("web.channel_kinds", web.channel_kinds, ROOT)
timed("web.channels_health (todo junto)", web.channels_health, ROOT)

print("\n== Las otras páginas")
timed("/api/agenda (videos + plan de 28 días + reserva)", lambda: agenda.plan(ROOT, days=28, listed=agenda.videos(ROOT)))
timed("/api/overview (web.overview)", web.overview, ROOT)
timed("/api/upload/dates (organizar.upload_dates)", organizar.upload_dates, ROOT)

profile("web.channels_health", lambda: web.channels_health(ROOT))
profile("web.overview", lambda: web.overview(ROOT), top=20)
profile("agenda.videos", lambda: agenda.videos(ROOT), top=20)
