"""Estado de la VPS, SOLO LECTURA: qué se ha hecho estos días y por qué no se hace más.

Uso (desde la carpeta del proyecto):  .venv/bin/python scripts/vps/estado.py > /tmp/estado.txt
No escribe nada, no llama a ninguna API de pago ni a YouTube, no imprime valores de .env (solo nombres).

Lee los archivos que deja el programa (el estudio pide contraseña, así que no se le pregunta):
- terminados: work/<v>/.stages/render.json → completedAt (sobrevive a la limpieza que borra el .mp4 tras subirlo);
- subidos: out/<v>/publicado.json → at (se escribe una vez, al marcarlo; no se usa la fecha del archivo);
- programados: out/_calendario.json (este proyecto no sube a YouTube: lo «programado» es su hueco del calendario);
- intentos: work/<v>/intentos.json (estado, etapa y error de cada intento), out/_cola.md (el detalle de la ronda),
  out/_vigilar.json (fallos y su próximo reintento), materiales/**/.espera-cuota (esperas con hora);
- pausas: out/_pausa, out/_pausa_youtube, cache/videos/*.cuarentena, cache/videos/.ultimo-bloqueo, cache/ytapi/;
- piloto automático: out/_piloto/estado.json; gasto: work/<v>/costs.json.
Cada sección va por separado: si una falla, lo dice y sigue con las demás.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import traceback
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import os

CODE = Path(__file__).resolve().parents[2]
ROOT = Path(os.environ.get("EDITVID_ESTADO_RAIZ") or CODE).resolve()     # another folder only in the tests
sys.path.insert(0, str(CODE))
NOW = time.time()
TODAY = date.today()


def read(path: Path):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def section(title: str):
    def wrap(fn):
        def run():
            print(f"\n==================== {title} ====================")
            try:
                fn()
            except Exception as error:                  # one section failing never hides the others
                print(f"(no se pudo: {type(error).__name__}: {error})")
                traceback.print_exc(limit=2, file=sys.stdout)
        return run
    return wrap


def local_day(value) -> date | None:
    """A date from an epoch, an ISO time with zone (UTC) or a local «%Y-%m-%dT%H:%M:%S»."""

    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value)).date()
        text = str(value)
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return moment.astimezone().date() if moment.tzinfo else moment.date()
    except (ValueError, OSError, OverflowError):
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            return None


def when(epoch: float) -> str:
    text = datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M")
    minutes = (epoch - NOW) / 60
    if minutes > 0:
        return f"{text} (dentro de {minutes / 60:.1f} h)" if minutes > 90 else f"{text} (dentro de {minutes:.0f} min)"
    return f"{text} (hace {-minutes / 60:.1f} h)"


def mask(text: str) -> str:
    return re.sub(r"//[^/@\s]+@", "//****@", str(text))


def normalise(reason: str) -> str:
    """One line per kind of reason: ids, ASIN, numbers, paths and hours out, so the same cause groups together."""

    text = mask(reason or "").replace("\n", " ")
    text = re.sub(r"\bB0[A-Z0-9]{8}\b", "<ASIN>", text)
    text = re.sub(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{11}(?![A-Za-z0-9_-])(?=[^A-Za-z]|$)",
                  lambda m: "<id>" if re.search(r"\d", m.group()) and re.search(r"[A-Za-z]", m.group()) else m.group(), text)
    text = re.sub(r"\d{4}-\d{2}-\d{2}[T ]?[\d:]*", "<fecha>", text)
    text = re.sub(r"\d+([.,]\d+)?", "N", text)
    text = re.sub(r"(/[\w.-]+){2,}", "<ruta>", text)
    return re.sub(r"\s+", " ", text).strip()[:180]


def slugs() -> list[str]:
    work = ROOT / "work"
    return sorted(p.name for p in work.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))) if work.is_dir() else []


def materials() -> dict[str, Path]:
    try:
        from pipeline.context import video_folders

        return {p.name: p for p in video_folders(ROOT)}
    except Exception:
        base = ROOT / "materiales"
        return {p.name: p for p in base.glob("*") if p.is_dir()} if base.is_dir() else {}


def config() -> dict:
    """config.yaml with config.local.yaml on top (as the queue reads it), without a channel profile."""

    from pipeline.context import deep_merge, load_config

    base = load_config(ROOT / "config.yaml")
    local = ROOT / "config.local.yaml"
    return deep_merge(base, load_config(local)) if local.is_file() else base


# ---------------------------------------------------------------------------------------------------------------

@section("Servicio y despliegue")
def service():
    head = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%h %ci %s"], capture_output=True, text=True)
    print("commit:", head.stdout.strip() or head.stderr.strip())
    for unit in ("edit-vid3", "edit-vid3-web", "edit-vid3-bot"):
        state = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True).stdout.strip() or "?"
        print(f"systemd {unit}: {state}")
    beat = ROOT / "out" / "_vigilar.latido"
    if beat.is_file():
        age = (NOW - beat.stat().st_mtime) / 60
        print(f"latido del vigilante: hace {age:.0f} min" + ("  ← más de 15 min: el vigilante no está vivo" if age > 15 else ""))
    else:
        print("latido del vigilante: no existe (out/_vigilar.latido)")
    lock = ROOT / "work" / ".cola.lock"
    print("cola en marcha (work/.cola.lock):", "sí" if lock.exists() else "no")
    print("estudio: no se consulta (pide contraseña); todo sale de los archivos")


@section("Por día, últimos 8 días: terminados, subidos y programados")
def per_day():
    days = [TODAY - timedelta(days=n) for n in range(7, -1, -1)]
    done, uploaded, attempts, failed = Counter(), Counter(), Counter(), Counter()
    for slug in slugs():
        stage = read(ROOT / "work" / slug / ".stages" / "render.json") or {}
        if (d := local_day(stage.get("completedAt"))):
            done[d] += 1
        for row in read(ROOT / "work" / slug / "intentos.json") or []:
            if (d := local_day(row.get("start"))):
                attempts[d] += 1
                if row.get("status") == "ERROR":
                    failed[d] += 1
    for folder in (ROOT / "out").glob("*/publicado.json"):
        if (d := local_day((read(folder) or {}).get("at"))):
            uploaded[d] += 1
    calendar = read(ROOT / "out" / "_calendario.json") or {}
    assigned = Counter(local_day(v) for v in (calendar.get("assigned") or {}).values())
    print(f"{'día':12} {'terminados':>10} {'subidos':>8} {'en calendario':>13} {'intentos':>9} {'con error':>9}")
    for d in days:
        print(f"{d.isoformat():12} {done[d]:>10} {uploaded[d]:>8} {assigned[d]:>13} {attempts[d]:>9} {failed[d]:>9}")
    ahead = sorted((d, s) for s, v in (calendar.get("assigned") or {}).items() if (d := local_day(v)) and d > TODAY)
    print(f"programados por delante (calendario, fijados a mano): {len(ahead)}"
          + (" · " + ", ".join(f"{d} {s}" for d, s in ahead[:12]) if ahead else ""))
    try:
        from pipeline import agenda

        slots = agenda.plan(ROOT, days=14)
        future = [s for s in slots if not s.get("past")]
        filled = [s for s in future if s.get("video") and s.get("ok")]
        print(f"huecos del calendario en 14 días: {len(future)} · con un vídeo listo: {len(filled)} · "
              f"sin vídeo o sin llegar: {len(future) - len(filled)}")
    except Exception as error:
        print(f"(plan del calendario no disponible: {type(error).__name__})")
    print("Nota: este proyecto no sube a YouTube; «subido» es la marca «Ya está subido» (o encontrada por título).")


@section("Último intento de cada vídeo y motivos agrupados")
def last_jobs():
    by_status, reasons, waits = Counter(), Counter(), Counter()
    rows = []
    for slug in slugs():
        tries = read(ROOT / "work" / slug / "intentos.json") or []
        if not tries:
            continue
        last = tries[-1]
        status = str(last.get("status") or "?")
        by_status[status] += 1
        rows.append((str(last.get("start") or ""), slug, status, str(last.get("stage") or ""), str(last.get("error") or "")))
        if status != "OK" and last.get("error"):
            (waits if status in ("en espera", "interrumpido") else reasons)[normalise(last["error"])] += 1
    # the round's own detail (out/_cola.md): the text of waits and errors in the parallel queue
    table = ROOT / "out" / "_cola.md"
    detail = Counter()
    if table.is_file():
        for line in table.read_text("utf-8", "ignore").splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 5 and cells[0] not in ("Vídeo", "") and not set(cells[0]) <= set("-: "):
                if cells[1] != "OK":
                    detail[f"{cells[1]} · {normalise(cells[4])}"] += 1
    sin_youtube = Counter()
    for slug in slugs():
        state = read(ROOT / "work" / slug / "sin_youtube.json") or {}
        if state.get("status"):
            sin_youtube[str(state["status"])] += 1
    print("estado del último intento:", ", ".join(f"{k} {v}" for k, v in by_status.most_common()) or "ninguno")
    print("-- motivos de ERROR (último intento, normalizados):")
    for k, v in reasons.most_common(25):
        print(f"{v:5d}  {k}")
    print("-- motivos de espera (último intento):")
    for k, v in waits.most_common(15):
        print(f"{v:5d}  {k}")
    if table.is_file():
        print(f"-- detalle de la última ronda (out/_cola.md, {when(table.stat().st_mtime)}):")
        for k, v in detail.most_common(20):
            print(f"{v:5d}  {k}")
    if sin_youtube:
        print("-- modo sin YouTube (work/*/sin_youtube.json):", dict(sin_youtube))
    print("-- los 15 intentos más recientes:")
    for start, slug, status, stage, error in sorted(rows, reverse=True)[:15]:
        print(f"  {start[:16]:16} {slug[:34]:34} {status:12} {stage:10} {mask(error)[:110]}")


@section("Pendientes: con reintento programado y aparcados sin hora")
def pending():
    from pipeline import reintentos

    watch = config().get("watch") or {}
    state = read(ROOT / "out" / "_vigilar.json") or {}
    scheduled, parked, capped = [], [], []
    for slug, info in state.items():
        if not isinstance(info, dict):
            continue
        if info.get("final"):
            parked.append((slug, info.get("status")))
            continue
        if info.get("day") == reintentos._today(NOW) and int(info.get("dayFails") or 0) >= reintentos.day_cap(watch):
            capped.append((slug, info.get("status")))
            continue
        scheduled.append((reintentos.retry_at(watch, info), slug, info.get("status"), info.get("tries")))
    waiting = []
    for slug, folder in materials().items():
        flag = folder / ".espera-cuota"
        if flag.is_file():
            lines = flag.read_text("utf-8", "ignore").splitlines() + ["", ""]
            try:
                waiting.append((float(lines[0]), slug, lines[1]))
            except ValueError:
                waiting.append((0.0, slug, lines[1] or lines[0]))
    held = [s for s, f in materials().items() if (f / ".en-espera").is_file()]
    try:
        import main as queue

        ready = queue.pending_slugs(ROOT)
    except Exception as error:
        ready = None
        print(f"(lista de pendientes no disponible: {type(error).__name__})")
    if ready is not None:
        print(f"vídeos pendientes (guion y voz, sin vídeo final): {len(ready)}")
    print(f"fallos con reintento programado (out/_vigilar.json): {len(scheduled)}")
    for at, slug, status, tries in sorted(scheduled)[:20]:
        print(f"  {slug[:40]:40} {status:16} intentos seguidos {tries} · reintento {when(at)}")
    print(f"con el tope de fallos de hoy (esperan a mañana o «Reintentar»): {len(capped)} "
          + ", ".join(s for s, _ in capped[:10]))
    print(f"aparcados sin hora (final: solo «Reintentar» o un cambio los suelta): {len(parked)} "
          + ", ".join(f"{s} ({st})" for s, st in parked[:10]))
    print(f"esperas con hora (.espera-cuota: cuota de la API, proxy que no responde, tope de GB): {len(waiting)}")
    for at, slug, why in sorted(waiting)[:20]:
        print(f"  {slug[:40]:40} hasta {when(at) if at else '?'} · {mask(why)[:100]}")
    print(f"quitados de la cola a mano (.en-espera): {len(held)} " + ", ".join(held[:10]))


@section("Fuentes en pausa y hasta cuándo")
def paused():
    for name in ("_pausa", "_pausa_youtube"):
        path = ROOT / "out" / name
        if not path.is_file():
            print(f"out/{name}: no")
            continue
        text = path.read_text("utf-8", "ignore").strip()
        data = read(path)
        if isinstance(data, dict):
            print(f"out/{name}: desde {when(float(data.get('at') or path.stat().st_mtime))} · última prueba "
                  f"{when(float(data.get('checked') or 0)) if data.get('checked') else '?'} · {mask(data.get('reason'))[:200]}")
        else:
            print(f"out/{name}: desde {when(path.stat().st_mtime)} · SIN hora de fin (solo se quita a mano) · {mask(text)[:200]}")
    videos = ROOT / "cache" / "videos"
    quarantines = sorted(videos.glob("*.cuarentena")) if videos.is_dir() else []
    for path in quarantines:
        try:
            until = float(path.read_text().strip() or 0)
            print(f"cuarentena {path.name}: {'HASTA ' + when(until) if until > NOW else 'terminó ' + when(until)}")
        except ValueError:
            print(f"cuarentena {path.name}: ilegible")
    if not quarantines:
        print("cuarentenas de rutas: ninguna")
    last = videos / ".ultimo-bloqueo"
    if last.is_file():
        try:
            at = float(last.read_text().strip())
            print(f"último «no eres un bot»: {when(at)} · búsquedas solo por la API hasta {when(at + 72 * 3600)} "
                  "(bot_recovery_hours, 72 por defecto)")
        except ValueError:
            pass
    refused = read(videos / ".rechazados.json")
    if isinstance(refused, dict):
        why = Counter((v.get("why") if isinstance(v, dict) else "bot") or "bot" for v in refused.values())
        print(f"vídeos de YouTube descartados (cache/videos/.rechazados.json): {len(refused)} · {dict(why)}")
    quota = read(ROOT / "cache" / "ytapi" / "quota.json")
    if isinstance(quota, dict):
        used = sum((quota.get("used") or {}).values()) if isinstance(quota.get("used"), dict) else quota.get("used")
        print(f"cuota de la API de YouTube ({quota.get('day')}): {used} unidades usadas · claves agotadas: "
              f"{len(quota.get('exhausted') or [])} · búsquedas: {sum((quota.get('searches') or {}).values()) if isinstance(quota.get('searches'), dict) else '?'}")
    balance = read(ROOT / "out" / "_proxy_saldo.json")
    if balance:
        print("saldo del proxy (out/_proxy_saldo.json):", mask(json.dumps(balance, ensure_ascii=False))[:300])


@section("Piloto automático por canal y bloqueos")
def autopilot():
    state = read(ROOT / "out" / "_piloto" / "estado.json")
    if not isinstance(state, dict) or not state:
        print("sin out/_piloto/estado.json (el piloto automático no se ha usado)")
    else:
        for channel, info in sorted(state.items()):
            if not isinstance(info, dict):
                continue
            made = info.get("made") or []
            last = made[-1] if made else {}
            print(f"{channel}: {'encendido' if info.get('on') else 'apagado'} · {info.get('perDay', '?')}/día · "
                  f"último: {last.get('date', '-')} {str(last.get('title') or last.get('slug') or '')[:60]}")
            if info.get("error"):
                day = local_day(info.get("errorDate"))
                age = "de HOY" if day == TODAY else f"ANTIGUO ({day})" if day else "sin fecha"
                print(f"    bloqueo/error {age}: {mask(info['error'])[:160]}")
            elif info.get("errorDate"):
                print(f"    (último error resuelto; fecha {info['errorDate']})")
    # this project has no per-channel block files; the closest are the pauses above and the queue's notes
    for path in sorted((ROOT / "out").glob("_bloque*")) + sorted((ROOT / "out").glob("*/bloqueado*")):
        day = datetime.fromtimestamp(path.stat().st_mtime).date()
        print(f"{path.relative_to(ROOT)}: {'de HOY' if day == TODAY else f'ANTIGUO ({day})'}")


@section("Gasto por proveedor y día, últimos 5 días (work/*/costs.json)")
def spending():
    days = [TODAY - timedelta(days=n) for n in range(4, -1, -1)]
    table: dict[str, Counter] = defaultdict(Counter)
    unpriced = Counter()
    for path in (ROOT / "work").glob("*/costs.json"):
        for entry in (read(path) or {}).get("entries") or []:
            d = local_day(entry.get("at"))
            if d not in days:
                continue
            provider = str(entry.get("provider") or "?")
            table[provider][d] += float(entry.get("usd") or 0)
            if (entry.get("details") or {}).get("sinPrecio"):
                unpriced[provider] += 1
    if not table:
        print("sin gasto apuntado en estos días")
        return
    print(f"{'proveedor':14}" + "".join(f"{d.strftime('%m-%d'):>9}" for d in days) + f"{'total':>9}")
    for provider, row in sorted(table.items(), key=lambda kv: -sum(kv[1].values())):
        print(f"{provider[:14]:14}" + "".join(f"{row[d]:>9.2f}" for d in days) + f"{sum(row.values()):>9.2f}")
    print(f"{'TOTAL':14}" + "".join(f"{sum(r[d] for r in table.values()):>9.2f}" for d in days))
    if unpriced:
        print("llamadas «sin precio» (apuntadas a 0 $):", dict(unpriced))


if __name__ == "__main__":
    print(f"Estado de edit-vid3 · {datetime.now():%Y-%m-%d %H:%M} · {ROOT}")
    for part in (service, per_day, last_jobs, pending, paused, autopilot, spending):
        part()
    print("\nFin. Bájalo con: scp \"root@IP:/tmp/estado.txt\" .")
