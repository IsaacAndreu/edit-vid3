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
