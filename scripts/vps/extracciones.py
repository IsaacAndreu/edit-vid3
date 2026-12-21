"""Cuántas veces se extrae cada vídeo fuente por vídeo hecho, qué pesa una extracción por destino y si hay cookies de
reserva. Solo lee work/*/youtube_downloads.jsonl, config.yaml + config.local.yaml y los NOMBRES de los archivos de
cookies (nunca su contenido ni valores de variables). No llama a YouTube ni gasta proxy.

    cd /opt/video-app/edit-vid3 && .venv/bin/python scripts/vps/extracciones.py 2 > /tmp/extracciones.txt 2>&1

El número es cuántos días hacia atrás (2 por defecto).
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

CODE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CODE))
ROOT = Path(os.environ.get("EDITVID_ESTADO_RAIZ") or CODE)


def rows(root: Path, days: float):
    since = time.time() - days * 86400
    for path in sorted((root / "work").glob("*/youtube_downloads.jsonl")):
        if path.stat().st_mtime < since:
            continue
        slug = path.parent.name
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and float(row.get("ts") or 0) >= since:
                    yield slug, row


def mb(n: float) -> str:
    return f"{n / 1e6:,.1f} MB".replace(",", ".")


def pct(a: float, b: float) -> str:
    return f"{100 * a / b:.0f} %" if b else "-"


def extractions(data: list[tuple[str, dict]]) -> None:
    print("## 1. Extracciones (metadata) por vídeo fuente y vídeo hecho\n")
    per = defaultdict(list)                     # (slug, video) → metadata rows
    downloads = defaultdict(list)               # (slug, video) → download/archivo rows
    for slug, row in data:
        video = row.get("video")
        if not video:
            continue
        action = str(row.get("action") or "")
        if action == "metadata":
            per[(slug, video)].append(row)
        elif action.startswith("download") or action.startswith("archivo") or action == "captions":
            downloads[(slug, video)].append(row)
    if not per:
        print("Sin filas de metadata en esos días.\n")
        return
    times = Counter(len(v) for v in per.values())
    oks = Counter(sum(1 for r in v if r.get("ok")) for v in per.values())
    print(f"Vídeos fuente distintos (por vídeo hecho): {len(per)}; peticiones de metadata: "
          f"{sum(len(v) for v in per.values())}")
    print("Peticiones de metadata por vídeo fuente: " + ", ".join(f"{k}×: {n}" for k, n in sorted(times.items())))
    print("Extracciones BUENAS por vídeo fuente:    " + ", ".join(f"{k}×: {n}" for k, n in sorted(oks.items())))
    stages = Counter((r.get("stage") or "?", bool(r.get("ok"))) for v in per.values() for r in v)
    print("Por etapa (ok/fallidas): " + ", ".join(
        f"{s}: {stages[(s, True)]}/{stages[(s, False)]}" for s in sorted({s for s, _ in stages})))

    # a good extraction followed by another one of the same video in the same made video: why was it not reused?
    again = Counter()
    gaps: list[float] = []
    examples = []
    for (slug, video), metas in per.items():
        metas.sort(key=lambda r: r.get("ts") or 0)
        good = [r for r in metas if r.get("ok")]
        for first, second in zip(good, good[1:]):
            same = (first.get("session") or "") == (second.get("session") or "")
            proxy_change = (first.get("proxy") or "") != (second.get("proxy") or "")
            clients = first.get("clients") != second.get("clients")
            gap = float(second.get("ts") or 0) - float(first.get("ts") or 0)
            gaps.append(gap)
            key = ("misma sesión" if same else "otra sesión") + (", otra vía" if proxy_change else "") + \
                  (", otros clientes" if clients else "") + \
                  (f", {second.get('stage')} tras {first.get('stage')}" if first.get("stage") != second.get("stage") else "")
            again[key] += 1
            if len(examples) < 12:
                examples.append(f"   {slug} {video}: {first.get('stage')}→{second.get('stage')} a los {gap / 60:.0f} min, "
                                f"sesión {first.get('session') or '-'}→{second.get('session') or '-'}, "
                                f"vía {first.get('proxy') or '-'}→{second.get('proxy') or '-'}")
        # failed extractions after a good one: the reuse should have answered them
    if again:
        gaps.sort()
        print(f"\nRe-extracciones de un vídeo que ya tenía una buena (mismo vídeo hecho): {sum(again.values())}")
        for key, n in again.most_common():
            print(f"   {n:6d}  {key}")
        print(f"   minutos entre la buena y la siguiente: mediana {gaps[len(gaps) // 2] / 60:.0f}, "
              f"p10 {gaps[len(gaps) // 10] / 60:.0f}, p90 {gaps[9 * len(gaps) // 10] / 60:.0f}")
        print("   ejemplos:")
        print("\n".join(examples))
    failed_after_good = 0
    for metas in per.values():
        seen_good = False
        for r in metas:
            if r.get("ok"):
                seen_good = True
            elif seen_good:
                failed_after_good += 1
    print(f"\nFallidas DESPUÉS de una buena del mismo vídeo: {failed_after_good} "
          "(la buena guardada debería haberlas evitado mientras sus enlaces valían)")
    reused = Counter(r.get("info_reused") for v in downloads.values() for r in v if "info_reused" in r)
    print(f"Descargas que reutilizaron la extracción guardada: {reused[True]} sí / {reused[False]} no")
    total = Counter()
    for metas in per.values():
        for r in metas:
            total[(bool(r.get("ok")), str(r.get("cause") or ""))] += 1
    print("Causas de las fallidas: " + ", ".join(f"{c or '?'}: {n}" for (ok, c), n in total.most_common() if not ok))
    print()


def weight(data: list[tuple[str, dict]]) -> None:
    print("## 2. Qué pesa una extracción por el proxy (metadata), por destino\n")
    for label, wanted in (("todas", None), ("buenas", True), ("fallidas", False)):
        metas = [r for _, r in data if r.get("action") == "metadata" and wanted in (None, bool(r.get("ok")))
                 and r.get("proxy_bytes") is not None]
        if not metas:
            print(f"{label}: sin filas con proxy_bytes\n")
            continue
        total = sum(int(r.get("proxy_bytes") or 0) for r in metas)
        hosts = Counter()
        with_host = 0
        for r in metas:
            if r.get("hosts"):
                with_host += 1
                hosts.update({k: int(v) for k, v in r["hosts"].items()})
        sizes = sorted(int(r.get("proxy_bytes") or 0) for r in metas)
        print(f"{label}: {len(metas)} peticiones, {mb(total)} en total, media {mb(total / len(metas))}, "
              f"mediana {mb(sizes[len(sizes) // 2])}, p90 {mb(sizes[9 * len(sizes) // 10])}")
        if hosts:
            print(f"   por destino (de las {with_host} filas que lo apuntan; media por petición):")
            for host, n in hosts.most_common(10):
                print(f"   {mb(n):>12}  {pct(n, sum(hosts.values())):>5}  {mb(n / with_host):>10}/pet.  {host}")
        by_proxy = Counter()
        for r in metas:
            by_proxy[r.get("proxy") or "-"] += int(r.get("proxy_bytes") or 0)
        print("   por vía: " + ", ".join(f"{k}: {mb(v)}" for k, v in by_proxy.most_common()))
        print()
    player = ROOT / "cache" / "player_js"
    files = sorted(player.glob("*.js")) if player.is_dir() else []
    print(f"Reproductor en caché de disco (cache/player_js): {len(files)} archivos"
          + (f", el último {files[-1].name} ({mb(files[-1].stat().st_size)})" if files else "") + "\n")


def cookies(data: list[tuple[str, dict]]) -> None:
    print("## 4. Cookies de reserva\n")
    from pipeline.context import deep_merge, load_config

    cfg = load_config(CODE / "config.yaml")
    local = CODE / "config.local.yaml"
    if local.is_file():
        cfg = deep_merge(cfg, load_config(local))
    yt = (cfg.get("sourcing") or {}).get("youtube") or {}
    mode = yt.get("cookies", "rotate")
    mode = "fallback" if mode is False else "rotate" if mode is True else str(mode or "rotate").lower()
    print(f"cookies: {mode}; cookies_on_bot: {bool(yt.get('cookies_on_bot', False))}; proxy residencial: "
          f"{'sí' if yt.get('proxy') or os.environ.get('YOUTUBE_PROXY') else 'según .env'}")
    found = []
    if yt.get("cookies_file"):
        path = Path(str(yt["cookies_file"])).expanduser()
        found.append(f"cookies_file {path}: {'existe' if path.is_file() else 'NO existe'}")
    folders = [ROOT / "cookies"] + ([Path(str(yt["cookies_dir"])).expanduser()] if yt.get("cookies_dir") else [])
    for folder in folders:
        names = sorted(p.name for p in folder.glob("*") if p.suffix in (".txt", ".json")) if folder.is_dir() else []
        found.append(f"{folder}: " + (", ".join(names) if names else ("vacía" if folder.is_dir() else "no existe")))
    found.append(f"browser_accounts: {len(yt.get('browser_accounts') or [])}")
    env_names = set(os.environ)
    dotenv = ROOT / ".env"
    if dotenv.is_file():                     # names only, never a value
        for line in dotenv.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                env_names.add(line.split("=", 1)[0].strip().removeprefix("export ").strip())
    found.append(f"YOUTUBE_COOKIES_B64: {'definida' if 'YOUTUBE_COOKIES_B64' in env_names else 'no definida'}")
    print("\n".join("   " + line for line in found))
    metas = [r for _, r in data if r.get("action") != "search"]
    used = sum(1 for r in metas if r.get("cookies"))
    causes = Counter(str(r.get("cause") or "") for r in metas if not r.get("ok"))
    print(f"Peticiones con cuenta: {used} de {len(metas)}. Fallidas por «necesita cuenta» (auth, lo único que "
          f"dispara la reserva sin cookies_on_bot): {causes.get('auth', 0)}; por «no eres un bot»: {causes.get('bot', 0)}")
    print()


def main() -> None:
    days = float(sys.argv[1]) if len(sys.argv) > 1 else 2.0
    data = list(rows(ROOT, days))
    print(f"# Extracciones de YouTube, últimos {days:g} días ({len(data)} filas)\n")
    extractions(data)
    weight(data)
    cookies(data)


if __name__ == "__main__":
    main()
