#!/usr/bin/env bash
# Diagnóstico de YouTube en la VPS, SOLO LECTURA: no descarga nada, no pide nada a YouTube, no cambia archivos.
# Uso (desde la carpeta del proyecto):  bash scripts/vps/yt_diag.sh > /tmp/yt.txt 2>&1
# Las contraseñas de los proxies salen como //****@ y no se imprime ningún valor de .env.
cd "$(dirname "$0")/../.." || exit 1
ROOT="$(pwd)"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3)"
mask() { sed -E 's#//[^/@[:space:]]+@#//****@#g'; }
section() { printf '\n==================== %s ====================\n' "$1"; }

section "Fecha y commit desplegado"
date -Is
git -C "$ROOT" log -1 --format='%h %ci %s' 2>&1
git -C "$ROOT" status -sb 2>&1 | head -3

section "yt-dlp: instalada frente a la última de PyPI"
echo "instalada: $("$PY" -m yt_dlp --version 2>&1 | head -1)"
"$PY" - <<'EOF' 2>&1
import json, urllib.request
try:
    with urllib.request.urlopen("https://pypi.org/pypi/yt-dlp/json", timeout=15) as r:
        data = json.load(r)
    print("última en PyPI:", data["info"]["version"])
except Exception as e:
    print("PyPI no responde:", type(e).__name__, str(e)[:120])
EOF
echo "plugins/extras: $("$PY" -m pip list 2>/dev/null | grep -iE 'yt-dlp|bgutil|ejs|deno' | tr -s ' ' | paste -sd ';')"
echo "-- actualización: la cola actualiza yt-dlp antes de cada ronda (pipeline/ytupdate.py, out/_ytdlp.json):"
cat "$ROOT/out/_ytdlp.json" 2>/dev/null | head -c 1500; echo
echo "-- timers de systemd relacionados (puede no haber ninguno: no es lo que usa este proyecto):"
systemctl list-timers --all 2>/dev/null | grep -iE 'yt|edit-vid' || echo "(ninguno)"
echo "-- cron:"; crontab -l 2>/dev/null | grep -E 'edit-vid3|main.py' | mask || echo "(nada)"

section "Runtimes JS para yt-dlp"
for b in deno "$HOME/.deno/bin/deno" node; do
  if command -v "$b" >/dev/null 2>&1; then echo "$b: $("$b" --version 2>&1 | head -1)"; else echo "$b: no está"; fi
done
echo "PATH del servicio edit-vid3: $(systemctl show edit-vid3 -p Environment 2>/dev/null | grep -o 'PATH=[^ ]*' || echo '(sin PATH propio)')"

section "Pausas y cuarentenas del proxy (ahora: $(date '+%F %T'))"
"$PY" - <<'EOF' 2>&1 | mask
import json, os, sys, time
from pathlib import Path
root = Path(".")
sys.path.insert(0, str(root))
now = time.time()
def when(t):
    t = float(t or 0)
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) + (f" (dentro de {(t-now)/60:.0f} min)" if t > now else " (ya pasó)")
for name in ("_pausa", "_pausa_youtube"):
    p = root / "out" / name
    if p.is_file():
        txt = p.read_text("utf-8", "ignore").strip()
        print(f"out/{name}: desde {when(p.stat().st_mtime)} · {txt[:400]}")
    else:
        print(f"out/{name}: no existe")
vids = root / "cache" / "videos"
found = False
for f in sorted(vids.glob("*.cuarentena")) if vids.is_dir() else []:
    found = True
    try:
        print(f"cuarentena {f.stem}: hasta {when(f.read_text().strip())}")
    except Exception as e:
        print(f"cuarentena {f.stem}: ilegible ({e})")
if not found:
    print("ninguna ruta en cuarentena (cache/videos/*.cuarentena)")
last = vids / ".ultimo-bloqueo"
if last.is_file():
    t = float(last.read_text().strip() or 0)
    print(f"último «no eres un bot»: {when(t)} · hace {(now-t)/3600:.1f} h "
          f"(durante 72 h las búsquedas van solo por la API: bot_recovery_hours)")
try:
    from pipeline.context import RunContext
    from pipeline.sourcing.youtube import proxy_list
    from pipeline.sourcing.proxy_sessions import mask_proxy
    ctx = RunContext.create("_diag", root=root)
    yt = ctx.section("sourcing").get("youtube", {})
    ways = proxy_list(os.environ.get("YOUTUBE_PROXY") or ctx.env("YOUTUBE_PROXY", required=False), yt.get("proxies"), yt.get("proxy"))
    print(f"rutas configuradas: {len(ways)} · " + ", ".join(mask_proxy(w) for w in ways))
    for k in ("bot_quarantine_minutes", "bot_recovery_hours", "proxy_rest_minutes", "api_overflow", "cookies"):
        print(f"  sourcing.youtube.{k} = {yt.get(k, '(por defecto)')}")
    print(f"  watch.youtube_probe_minutes = {ctx.section('watch').get('youtube_probe_minutes', '(por defecto 60)')}")
    print(f"  watch.continue_without_youtube = {ctx.section('watch').get('continue_without_youtube', False)}")
    from pipeline.ytapi import YouTubeAPI
    q = YouTubeAPI(ctx).quota()
    print(f"cuota de la API hoy: {q.get('searches')}/{q.get('searchesPerDay')} búsquedas, {q.get('used')}/{q.get('total')} unidades")
except Exception as e:
    print("no pude leer la config de YouTube:", type(e).__name__, str(e)[:200])
EOF

section "Uso del proxy, últimos 7 días (work/*/youtube_downloads.jsonl)"
"$PY" - <<'EOF' 2>&1 | mask
import json, sys
from pathlib import Path
sys.path.insert(0, ".")
try:
    from pipeline.web import proxy_report
    r = proxy_report(Path("."), 7)
    print(f"vídeos con peticiones: {r['videos']} · terminados: {r['finished']} · GB: {r['totalGb']} · ${r['usd']} "
          f"(a {r['usdPerGb']} $/GB) · GB por terminado: {r['gbPerFinished']}")
    for p in r["proxies"]:
        errs = ", ".join(f"{k} {v}" for k, v in sorted((p.get("errors") or {}).items(), key=lambda kv: -kv[1])[:8])
        # ytstats.proxy_summary gives ok_share (%), not «ok»: «None bien» on the server (20-12)
        print(f"- {p.get('proxy') or 'directo'}: {p.get('requests')} peticiones, {p.get('ok_share')} % bien · "
              f"{p.get('gb')} GB · errores: {errs or '-'}")
        for text, times in p.get("details") or []:
            print(f"    {times}× {text}")
    for d in r["perDay"][-8:]:
        print(f"  {d['day']}: {d['gb']} GB")
except Exception as e:
    print("sin informe:", type(e).__name__, str(e)[:200])
EOF

section "Causas de los fallos de YouTube, últimas 24 h (por día y causa)"
"$PY" - <<'EOF' 2>&1 | mask
import json, time, re
from collections import Counter
from pathlib import Path
since = time.time() - 86400
causes, details = Counter(), Counter()
ok = bad = 0
for f in Path("work").glob("*/youtube_downloads.jsonl"):
    try:
        for line in f.read_text("utf-8", "ignore").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if float(row.get("ts") or 0) < since:
                continue
            if row.get("ok"):
                ok += 1
                continue
            bad += 1
            causes[f"{row.get('action','?')} · {row.get('cause') or row.get('error') or '?'}"] += 1
            d = re.sub(r"[A-Za-z0-9_-]{11}", "<id>", str(row.get("detail") or ""))
            details[re.sub(r"\d+", "N", d)[:160]] += 1
    except OSError:
        pass
print(f"peticiones bien: {ok} · mal: {bad}")
for k, v in causes.most_common(20):
    print(f"{v:6d}  {k}")
print("-- textos de error más repetidos:")
for k, v in details.most_common(15):
    print(f"{v:6d}  {k}")
EOF

section "Errores más repetidos del log, últimas 24 h (deduplicados)"
norm() { sed -E 's/[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9:.+-]+//g; s/\b[0-9a-f]{8,}\b/<hex>/g; s/[0-9]+/N/g' | cut -c1-200 | sort | uniq -c | sort -rn | head -40; }
PAT='error|fall|bloque|not a bot|429|403|cuarentena|descansa|pausa|espera|Traceback|Exception|tope|no responde|sin metraje'
echo "-- journalctl -u edit-vid3 (el servicio web y el vigilante):"
journalctl -u edit-vid3 --since "24 hours ago" --no-pager -o cat 2>/dev/null | grep -iE "$PAT" | mask | norm
echo "-- out/cola.log (cola por cron) y logs de vídeos tocados en 24 h:"
find "$ROOT/out" "$ROOT/work" -maxdepth 3 -name '*.log' -mmin -1440 2>/dev/null | head -50 | while read -r f; do echo "  $f"; done
find "$ROOT/out" "$ROOT/work" -maxdepth 3 -name '*.log' -mmin -1440 -print0 2>/dev/null | xargs -0 -r cat 2>/dev/null | grep -iE "$PAT" | mask | norm
echo
echo "Fin. Bájalo con: scp \"root@IP:/tmp/yt.txt\" ."
