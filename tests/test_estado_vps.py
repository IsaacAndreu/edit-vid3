"""scripts/vps/estado.py: the VPS's status, read-only. Imperfect data: a final mp4 already deleted (borrado.json),
a publicado.json rewritten later (its mtime must not count), a broken intentos.json, an ASIN and a YouTube id in two
errors of the same kind, a manual pause with no end, a quarantine still on, an old autopilot error. Nothing written."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _tree_hash(base: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(base.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(base)).encode() + p.read_bytes() + str(p.stat().st_mtime_ns).encode())
    return h.hexdigest()


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def test_the_status_reads_what_survives_and_writes_nothing(tmp_path):
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    today = date.today()
    yesterday = today - timedelta(days=1)
    now = time.time()
    # finished yesterday, its mp4 deleted after the upload: render.json still says when
    _write(tmp_path / "work" / "a" / ".stages" / "render.json",
           {"stage": "render", "completedAt": datetime.combine(yesterday, datetime.min.time()).replace(
               hour=12, tzinfo=timezone.utc).isoformat()})
    _write(tmp_path / "out" / "a" / "borrado.json", {"at": now, "gb": 1.2, "why": "subido"})
    _write(tmp_path / "out" / "a" / "publicado.json", {"at": f"{yesterday}T18:00:00", "url": "https://youtu.be/x"})
    os.utime(tmp_path / "out" / "a" / "publicado.json", (now, now))      # rewritten today: the mtime lies
    # two errors of the same kind, an ASIN and a YouTube id apart; a broken intentos.json
    _write(tmp_path / "work" / "b" / "intentos.json", [
        {"start": f"{today}T03:00:00", "status": "ERROR", "stage": "sourcing",
         "error": "YouTubeBlocked: producto B0ABCDEFGH sin vídeo: dQw4w9WgXcQ pide «no eres un bot»"}])
    _write(tmp_path / "work" / "c" / "intentos.json", [
        {"start": f"{today}T04:00:00", "status": "ERROR", "stage": "sourcing",
         "error": "YouTubeBlocked: producto B0ZZZZZZZZ sin vídeo: aB3dE5gH7jK pide «no eres un bot»"}])
    _write(tmp_path / "work" / "d" / "intentos.json", "{roto")
    _write(tmp_path / "out" / "_vigilar.json", {
        "b": {"sig": "s", "at": now, "status": "ERROR", "tries": 3, "day": str(today), "dayFails": 1},
        "c": {"sig": "s", "at": now, "status": "modelo retirado", "tries": 1, "day": str(today), "dayFails": 1,
              "final": True}})
    _write(tmp_path / "out" / "_pausa", "error de código en b, c: YouTubeBlocked\n")
    _write(tmp_path / "cache" / "videos" / ".ritmo-abc.cuarentena", f"{now + 3600:.0f}")
    _write(tmp_path / "cache" / "videos" / ".ultimo-bloqueo", f"{now - 3600:.0f}")
    _write(tmp_path / "out" / "_piloto" / "estado.json",
           {"canal1": {"on": True, "perDay": 2, "made": [], "error": "sin ideas", "errorDate": "2026-01-02"}})
    _write(tmp_path / "work" / "b" / "costs.json", {"entries": [
        {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "provider": "anthropic", "usd": 0.25},
        {"at": "no es una fecha", "provider": "openai", "usd": 1}]})
    before = _tree_hash(tmp_path)
    done = subprocess.run([sys.executable, str(ROOT / "scripts" / "vps" / "estado.py")], capture_output=True,
                          text=True, timeout=120, env={**os.environ, "EDITVID_ESTADO_RAIZ": str(tmp_path)})
    out = done.stdout
    assert done.returncode == 0, done.stderr
    assert _tree_hash(tmp_path) == before                       # read-only
    row = next(line for line in out.splitlines() if line.startswith(str(yesterday)))
    assert row.split()[1:3] == ["1", "1"]                      # finished and uploaded yesterday, not today
    today_row = next(line for line in out.splitlines() if line.startswith(str(today)))
    assert today_row.split()[1:3] == ["0", "0"]
    # the two errors group as one reason
    assert "    2  YouTubeBlocked: producto <ASIN> sin vídeo: <id> pide «no eres un bot»" in out
    assert "aparcados sin hora (final: solo «Reintentar» o un cambio los suelta): 1 c" in out
    assert "out/_pausa: desde" in out and "SIN hora de fin" in out
    assert "cuarentena .ritmo-abc.cuarentena: HASTA" in out
    assert "ANTIGUO (2026-01-02)" in out
    assert "anthropic" in out and "0.25" in out
    assert "(no se pudo" not in out


def test_the_youtube_diagnosis_is_valid_bash_and_masks_proxies():
    script = ROOT / "scripts" / "vps" / "yt_diag.sh"
    assert subprocess.run(["bash", "-n", str(script)], capture_output=True).returncode == 0
    text = script.read_text("utf-8")
    assert "mask()" in text and "//****@" in text            # proxy passwords never reach /tmp/yt.txt
    import re

    # .env is never read whole or printed (cat/grep/source of it); ctx.env() only resolves YOUTUBE_PROXY, masked
    assert not re.search(r"(cat|grep|source|less|head|tail)\s+[^\n]*\.env\b", text)


def test_the_youtube_diagnosis_says_how_many_requests_went_well(tmp_path):
    """20-12: the proxy line read «848 peticiones, None bien»: proxy_summary gives ok_share, not ok."""

    import json as _json
    import re as _re
    import subprocess as _sp
    import sys as _sys
    import time as _time
    from pathlib import Path as _Path

    repo = _Path(__file__).resolve().parents[1]
    script = (repo / "scripts" / "vps" / "yt_diag.sh").read_text("utf-8")
    start = script.index('section "Uso del proxy')
    code = _re.search(r"<<'EOF'.*?\n(.*?)\nEOF\n", script[start:], _re.S).group(1)
    work = tmp_path / "work" / "le-vendieron"
    work.mkdir(parents=True)
    now = _time.time()
    proxy = "http://user:secreto@resi-bridge-eu.rainproxy.io:1111"
    rows = [{"ts": now - 60, "proxy": proxy, "ok": True, "proxy_bytes": 2_000_000, "session": "s1"}] * 3 + [
        {"ts": now - 50, "proxy": proxy, "ok": False, "error": "429", "detail": "yt-dlp abc: ERROR: HTTP Error 429"},
        {"ts": now - 40, "proxy": proxy, "ok": False, "error": "bot", "detail": "Sign in to confirm you're not a bot"},
        {"ts": now - 30 * 86400, "proxy": proxy, "ok": False, "error": "other"}]          # older than 7 days
    lines = [_json.dumps(r) for r in rows] + ["{cortado", ""]
    (work / "youtube_downloads.jsonl").write_text("\n".join(lines), encoding="utf-8")
    out = _sp.run([_sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True,
                  env={"PYTHONPATH": str(repo), "PATH": "/usr/bin:/bin"}, timeout=120).stdout
    line = next(l for l in out.splitlines() if l.startswith("- "))
    assert "5 peticiones, 60.0 % bien" in line and "None" not in line and "errores: 429 1, bot 1" in line
    assert "HTTP Error 429" in out
