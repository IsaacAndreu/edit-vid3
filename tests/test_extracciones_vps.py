"""scripts/vps/extracciones.py: re-extractions of the same source video, the MB of an extraction by destination, and
cookie files listed by name only (never their contents)."""

from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path

CODE = Path(__file__).resolve().parents[1]


def _script():
    spec = importlib.util.spec_from_file_location("extracciones", CODE / "scripts" / "vps" / "extracciones.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_it_counts_reextractions_bytes_by_host_and_cookie_names(tmp_path, monkeypatch, capsys):
    now = time.time()
    work = tmp_path / "work" / "pati1_4"
    work.mkdir(parents=True)
    rows = [
        {"ts": now - 3000, "stage": "analysis", "action": "metadata", "video": "AAAAAAAAAAA", "ok": True,
         "session": "s1", "proxy": "resi", "clients": ["default", "web_safari"], "proxy_bytes": 1_100_000,
         "hosts": {"youtube.com/watch": 700_000, "youtube.com/youtubei": 300_000, "youtube.com/s/player": 100_000}},
        {"ts": now - 1200, "stage": "ingest", "action": "metadata", "video": "AAAAAAAAAAA", "ok": True,
         "session": "s2", "proxy": "resi", "clients": ["default", "web_safari"], "proxy_bytes": 900_000},
        {"ts": now - 1100, "stage": "ingest", "action": "metadata", "video": "AAAAAAAAAAA", "ok": False,
         "cause": "bot", "session": "s2", "proxy": "resi", "proxy_bytes": 800_000,
         "hosts": {"youtube.com/watch": 800_000}},
        {"ts": now - 900, "stage": "ingest", "action": "archivo hd", "video": "AAAAAAAAAAA", "ok": True, "info_reused": False},
        {"ts": now - 800, "stage": "analysis", "action": "metadata", "video": "BBBBBBBBBBB", "ok": False, "cause": "bot"},
        {"ts": now - 10 * 86400, "action": "metadata", "video": "OLD", "ok": True},       # outside the window
    ]
    (work / "youtube_downloads.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n{broken line\n")
    cookies = tmp_path / "cookies"
    cookies.mkdir()
    (cookies / "cuenta1.txt").write_text("SECRETVALUE youtube.com")
    module = _script()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.delenv("YOUTUBE_COOKIES_B64", raising=False)
    monkeypatch.setattr("sys.argv", ["extracciones.py", "2"])
    module.main()
    out = capsys.readouterr().out
    assert "Vídeos fuente distintos (por vídeo hecho): 2; peticiones de metadata: 4" in out
    assert "Re-extracciones de un vídeo que ya tenía una buena (mismo vídeo hecho): 1" in out
    assert "otra sesión, ingest tras analysis" in out
    assert "Fallidas DESPUÉS de una buena del mismo vídeo: 1" in out
    assert "0 sí / 1 no" in out
    assert "youtube.com/watch" in out and "1.5 MB" in out                 # 700 kB + 800 kB from the page
    assert "cuenta1.txt" in out and "SECRETVALUE" not in out
    assert "YOUTUBE_COOKIES_B64: no definida" in out
