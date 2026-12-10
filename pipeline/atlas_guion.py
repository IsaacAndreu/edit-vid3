"""Atlas escrito a partir de un guion y de la descripción exacta de sus escenas (fase 8 del plan Atlas).

    python main.py --atlas-guion <carpeta>        (materiales/<carpeta>/)

La carpeta lleva:
  guion.txt      el texto de la voz, tal cual se dice
  voz.mp3        la voz grabada (opcional: sin ella se hace un borrador mudo con tiempos estimados)
  escenas.md     qué debe salir en pantalla, escena a escena, en texto libre    ┐ una de las dos
  escenas.json   el storyboard ya escrito (remotion/atlas/schema.ts) + "data"   ┘
  (ninguna)      en un canal con visual.engine: storyboard la IA escribe antes escenas.md a partir del guion

Pasos: tiempos de la voz (Whisper, o estimados) → storyboard (la IA lo escribe a partir de escenas.md con el catálogo
docs/atlas-authoring.md, o escenas.json tal cual) → validación con el esquema zod y las anclas (los errores vuelven a la
IA, dos intentos) → datos geográficos (npm run atlas:data) → hoja de contactos (npm run atlas:stills) → render.

Nunca inventa datos: la IA sólo puede usar cifras, fechas y nombres del guion o de escenas.md, y las geografías salen de
datos públicos descargados por los scripts.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PUBLIC = PROJECT_ROOT / "public"
WORDS_PER_SECOND = 2.6          # borrador mudo: ritmo de una voz en off tranquila
SENTENCE_PAUSE = 0.35
PREINSTALLED_CHROME = Path("/opt/pw-browsers/chromium-1243/chrome-linux64/chrome")

SYSTEM = """
Eres el guionista visual del sistema Atlas (Remotion). Conviertes un guion y la descripción de sus escenas en un
storyboard JSON que cumple EXACTAMENTE el esquema del catálogo de abajo.

Reglas:
- Una escena por idea; nunca una pantalla quieta más de ~8 s sin un revelado nuevo.
- Cada momento ("start", "at") es un ancla a la voz: {"say": "frase literal del guion"} de 2-6 palabras que aparezcan
  tal cual en el guion; si se repite, añade "nth" (1, 2…). Usa {"t": segundos} sólo si no hay frase posible.
- Las escenas van en orden y cada "start" es posterior al anterior. La primera empieza en {"t": 0}.
- Textos en pantalla cortos (2-6 palabras), en el idioma del guion; titulares con la palabra clave entre *asteriscos*.
- SOLO cifras, fechas y nombres que estén en el guion o en la descripción de escenas. Si falta un dato, no lo inventes:
  deja fuera ese elemento.
- Coordenadas reales [lon, lat] de los lugares que se nombran.
- Toda geografía que uses (paquetes de región, contornos, perfiles, rejillas, bloques 3D, países) la declaras en "data"
  para que se genere; las rutas de archivo del storyboard deben coincidir con lo que genera "data".
- meta.brand: {"name": "ATLAS", "icon": "✦"} salvo que se pida otra marca. meta.slug: el que te doy.
- Vídeos de accidentes aéreos (hay un vuelo en "data"): el 3D de cerca (atlas-flight-cam) va SOLO en los momentos
  fuertes, 5-15 s cada uno y unos 60-90 s en total por cada 10 min de vídeo (es lento de renderizar):
    1) gancho, en los primeros 10 s: el avión en el momento crítico, cámara chase u orbit, sin explicar aún;
    2) el fallo (aves, motor, aviso): chase o side, con "pfd" en una esquina;
    3) la decisión en cabina: mode cockpit con cockpitPanel, mientras la voz cita el CVR;
    4) la aproximación final: ground (teleobjetivo, desde la orilla o un testigo) o side;
    5) el desenlace: el 3D puede llegar al impacto para informar, con "impact": {"clock": hora del contacto del
       informe, "label": "HH:MM:SS · IMPACTO"}: el avión se desvanece en el punto real y queda una marca. Nunca fuego,
       restos, víctimas ni repeticiones del choque; después, un mapa, un perfil o atlas-known.
  Lo demás (contexto, datos, causas, recomendaciones) con mapas, perfiles, cabina en texto y gráficos.
  El bloque 3D de cerca: {"kind": "terrain", ..., "cols": 800, "zoom": 14, "smooth": 1, "region": "<región del caso>"}.
  Pon "model" (el tipo del informe), "registration" (la del informe) y "livery" si el caso la trae; en los tramos a
  tiempo real (rate 1) añade "engineSound": {"file": "accidentes/<caso>/motores.mp3", "volume": 0.5}.

Devuelve SOLO JSON: {"storyboard": {...}, "data": [...]}

Formato de "data" (cada elemento):
  {"kind": "region", "id": "andes", "bbox": [[lonMin, latMin], [lonMax, latMax]],
   "projection": {"type": "conicConformal", "rotate": [-lon0, 0], "parallels": [lat1, lat2]}, "width": 5600, "zoom": 7}
     → atlas-data/regions/<id>/  (usa "region": "<id>" en atlas-relief-map)
  {"kind": "contour", "region": "<id>", "meters": 3000}  → atlas-data/regions/<id>/contour-3000.geojson
  {"kind": "country", "name": "Greenland", "id": "greenland"}  → atlas-data/shapes/<id>.geojson
  {"kind": "state", "country": "United States of America", "name": "Alaska", "id": "alaska"}
     → atlas-data/shapes/<id>.geojson (un estado, provincia o comunidad: Natural Earth admin-1)
  {"kind": "profile", "id": "lima-la-paz", "from": [lon, lat], "to": [lon, lat]}  → atlas-data/profiles/<id>.json
  {"kind": "cells", "id": "altiplano", "bbox": [lonMin, latMin, lonMax, latMax]}  → atlas-data/cells/<id>.json
  {"kind": "terrain", "id": "altiplano-3d", "bbox": [lonMin, latMin, lonMax, latMax], "cols": 400, "zoom": 8,
   "contourStep": 1000, "smooth": 2}  → atlas-data/terrain/<id>/  (usa "terrain": "<id>" en atlas-terrain-3d)
  {"kind": "flight", "case": "us1549", "table": "<URL de la tabla del FDR del expediente público, .zip o .csv>"}
     → accidentes/<case>/vuelo.json (necesita scripts/accidentes/casos/<case>.json escrito a mano, con sus fuentes)
El globo (atlas-data/globe) existe siempre.

CATÁLOGO
""".strip()


PLAN_SYSTEM = """
Eres el director visual del sistema Atlas (Remotion): vídeos explicativos de mapas en papel, relieve, globo, gráficos
sobrios y tarjetas. Te dan un guion de voz en off y escribes la LISTA DE ESCENAS: qué sale en pantalla, en orden.

Reglas:
- Una escena por idea; un revelado nuevo cada ~5-8 s (una etiqueta, un punto, una barra, una tarjeta).
- Cada escena empieza con la frase LITERAL del guion (2-6 palabras, copiadas tal cual) en la que entra, entre comillas.
- Lugares → mapas (atlas-relief-map con una región, o atlas-globe para distancias entre continentes) con las ciudades y
  lugares que se nombran; cifras comparables → atlas-bar-compare o atlas-dot-density; listas de pasos → atlas-checklist;
  2-4 datos sueltos → atlas-card-row; frases fuertes → atlas-statement; relieve → atlas-terrain-3d o
  atlas-elevation-profile; si el guion anuncia N motivos/partes: atlas-agenda, atlas-chapter-card al empezar cada parte
  y atlas-recap al final; la llamada a suscribirse o comentar → atlas-cta.
- Varía: no más de dos escenas seguidas del mismo tipo.
- atlas-statement es una frase sola en pantalla: sólo para 4-8 s de voz. Si la idea sigue, la escena siguiente la
  desarrolla con lo que se nombra (mapa, tarjetas, lista).
- SOLO cifras, fechas y nombres del guion. Nada inventado. Textos en pantalla en el idioma del guion, cortos.
- Di qué geografía hace falta (región y su recuadro aproximado, contornos de altura, país, perfil, bloque 3D) y
  reutiliza la que ya existe (te la doy abajo) siempre que sirva.

Devuelve SOLO JSON: {"escenas": "<la lista en markdown: una línea numerada por escena>"}

CATÁLOGO
""".strip()


THEMES = ("paper", "recortes")

RECORTES = """
TEMA DEL CANAL: «recortes» (mapa grabado en gris, una región en mostaza, letras recortadas, tarjeta «FIG.», rotulador).
- TODAS las escenas llevan "theme": "recortes".
- Los lugares van en atlas-engraved-map (nunca atlas-relief-map ni atlas-globe); escenas seguidas del mismo sitio con
  "enter": "continuous" para que la cámara viaje sin corte. Regiones en mostaza: un país ("country") o un estado o
  provincia generado con data {"kind": "state", ...} ("source": "atlas-data/shapes/<id>.geojson").
- Cada escena lleva UNA tarjeta "fig-card" (sin número: se numeran solas) con 1-3 líneas muy cortas que se escriben a
  máquina cuando la voz las dice («El sospechoso:», «Madrid,» / «3 de mayo de 2019.»).
- La cifra o la fecha clave del momento, en letras recortadas ("ransom"), como mucho una por escena.
- Horas → "sticker" icon clock con "time" y "tag"; un documento firmado → icon document; una persona del caso con su
  foto (si la carpeta del vídeo la trae) → icon photo con "src"; un titular de prensa CITADO en el guion → "clipping".
- Una palabra a rotulador ("scribble" text) o un círculo ("circles" del mapa) sólo en los giros, 1 cada ~30 s.
- Nada de atlas-statement, atlas-card-row ni gráficos de barras salvo que el guion compare cifras.
""".strip()


def channel_theme(slug: str) -> str:
    """El tema del canal (visual.theme en canales/<canal>.yaml): «paper» si no dice nada o dice algo que no existe."""

    try:
        from .context import RunContext

        theme = str(RunContext.create(slug, root=PROJECT_ROOT).section("visual").get("theme") or "paper").lower()
    except Exception:
        return "paper"
    return theme if theme in THEMES else "paper"


def theme_rules(theme: str) -> str:
    return f"\n\n{RECORTES}" if theme == "recortes" else ""


HILLSHADE = """
OPCIÓN DEL CANAL: relieve sombreado bajo los mapas grabados (visual.hillshade).
- En cada atlas-engraved-map de tierra con montañas que importen (cordilleras, valles, mesetas), pide el relieve de su
  recuadro con data {"kind": "hillshade", "id": "<id>", "bbox": [oeste, sur, este, norte]} y ponlo en la escena:
  "hillshade": {"source": "atlas-data/hillshade/<id>.json"}. Un recuadro algo mayor que lo que enseña la cámara; no
  más de ~60° de ancho. Sobre el océano o el mundo entero, no.
""".strip()


ARCHIVE_PHOTO = """
OPCIÓN DEL CANAL: fotos de archivo con frase (visual.archive_photos). Fotos disponibles (src → crédito):
{photos}
- Cuando el guion habla de lo que enseña una de estas fotos, una escena atlas-archive-photo (4-7 s): "photo" con su
  "src" y su "credit" TAL CUAL de la lista; "phrase" con una frase LITERAL del guion (≤ 16 palabras), "at" anclado a
  su comienzo y, si dice una cifra, "highlight" con la cifra escrita igual que en "text". Como mucho una cada ~40 s.
- Sólo fotos de la lista: nunca inventes una ruta ni un crédito.
""".strip()

CLIMAX = """
OPCIÓN DEL CANAL: cifra final (visual.climax).
- La cifra más fuerte del guion, cuando la voz la dice cerca del final, va en UNA escena atlas-climax (3-5 s):
  "value" la cifra corta tal como se dice («3,4 M», «1.200 km»), "at" anclado a esas palabras, "sub" 2-5 palabras de
  qué es, "backdrop": "previous" justo después de un mapa y "ring": {"pos": [x, y]} en el sitio del mapa del que habla
  (0-1 de la pantalla). Sólo cifras dichas en el guion; si no hay ninguna clara, no la pongas.
""".strip()


TILT_SHIFT = """
OPCIÓN DEL CANAL: efecto maqueta (visual.tilt_shift).
- En las escenas atlas-terrain-3d con la cámara inclinada (tilt entre 20 y 60) añade "tiltShift": {} para que el
  bloque parezca una maqueta (desenfoque arriba y abajo). En vistas cenitales o de perfil no hace falta.
""".strip()


TRUE_SIZE = """
OPCIÓN DEL CANAL: comparar tamaños de verdad (visual.true_size).
- Cuando el guion compara el tamaño de dos sitios, en atlas-engraved-map pon los dos como regiones y a la que se
  compara añádele "beside": {"id": "<id de la otra>", "side": "west" | "east"}: viaja por la esfera hasta su lado, a
  su MISMA latitud y con su tamaño real (en Mercator, comparar a latitudes distintas engaña). La cámara, que encuadre
  las dos al final. Nunca compares tamaños sólo con las siluetas en su sitio.
""".strip()


PACING = """
OPCIÓN DEL CANAL: ritmo (visual.pacing).
- Algo nuevo en pantalla cada 2,5-5,5 s de voz: una escena nueva, un movimiento de cámara (otra clave en "camera"),
  un punto, una etiqueta, una región, una tarjeta o una línea de texto, anclado a la palabra que lo dice.
- Nunca más de 8 s con la misma imagen quieta: en un mapa largo, mueve la cámara o revela algo; si no hay nada más
  que enseñar, cambia de escena.
""".strip()
PACING_STILL = 8.0        # con visual.pacing, el máximo de segundos sin nada nuevo que se le devuelve a la IA


def archive_photos(folder: Path, work: Path, clean: str) -> list[dict[str, str]]:
    """Las fotos de materiales/<vídeo>/fotos/ que tienen crédito en fotos/creditos.yaml ({archivo: crédito}),
    copiadas a public/atlas-work/<vídeo>/fotos/. Una foto sin crédito no se ofrece: el crédito no se inventa."""

    import yaml

    source = folder / "fotos"
    try:
        credits = yaml.safe_load((source / "creditos.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return []
    out = []
    for photo in sorted(source.iterdir()) if isinstance(credits, dict) else []:
        credit = " ".join(str(credits.get(photo.name) or "").split())[:80]
        if photo.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp") or not credit:
            continue
        target = work / "fotos" / photo.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(photo, target)
        out.append({"src": f"atlas-work/{clean}/fotos/{photo.name}", "credit": credit})
    return out


def channel_visual(slug: str) -> dict[str, Any]:
    try:
        from .context import RunContext

        return dict(RunContext.create(slug, root=PROJECT_ROOT).section("visual") or {})
    except Exception:
        return {}


def option_rules(slug: str, photos: list[dict[str, str]] | None = None) -> str:
    """Reglas para la IA que dependen de opciones del canal (canales/<canal>.yaml → visual), todas apagadas por defecto."""

    visual = channel_visual(slug)
    rules = [HILLSHADE] if visual.get("hillshade") else []
    if visual.get("archive_photos") and photos:
        rules.append(ARCHIVE_PHOTO.format(photos="\n".join(f"  {p['src']} → {p['credit']}" for p in photos)))
    if visual.get("climax"):
        rules.append(CLIMAX)
    if visual.get("tilt_shift"):
        rules.append(TILT_SHIFT)
    if visual.get("true_size"):
        rules.append(TRUE_SIZE)
    if visual.get("pacing"):
        rules.append(PACING)
    return "".join(f"\n\n{rule}" for rule in rules)


def apply_theme(board: dict[str, Any], theme: str) -> dict[str, Any]:
    """El tema del canal manda sobre lo que escriba la IA: con «recortes», todas las escenas en «recortes»."""

    if theme != "recortes":
        return board
    for scene in board.get("scenes") or []:
        if isinstance(scene, dict):
            scene["theme"] = "recortes"
    return board


def _slug(name: str) -> str:
    import unicodedata

    plain = unicodedata.normalize("NFD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")


def existing_data() -> str:
    """Lo que ya está generado en public/atlas-data: la IA lo reutiliza en vez de pedirlo otra vez."""

    base = PUBLIC / "atlas-data"
    lines = []
    for region in sorted((base / "regions").glob("*/meta.json")):
        meta = json.loads(region.read_text(encoding="utf-8"))
        contours = sorted(p.stem for p in region.parent.glob("contour-*.geojson"))
        lines.append(f"- región {region.parent.name}: bbox {meta.get('bbox')}; {', '.join(contours) or 'sin contornos'}")
    for kind, pattern in (("país", "shapes/*.geojson"), ("perfil", "profiles/*.json"), ("bloque 3D", "terrain/*/meta.json")):
        names = sorted((p.parent.name if p.name == "meta.json" else p.stem) for p in base.glob(pattern))
        if names:
            lines.append(f"- {kind}: {', '.join(names)}")
    return "\n".join(lines) or "(nada todavía)"


def plan(ask: Callable[[str, str], dict[str, Any]], script: str, theme: str = "paper", rules: str = "") -> str:
    """La lista de escenas escrita por la IA a partir del guion solo (cuando el vídeo no trae escenas.md ni .json)."""

    answer = ask(f"{PLAN_SYSTEM}{theme_rules(theme)}{rules}\n\n{catalog()}", f"GUION:\n{script}\n\nGEOGRAFÍA YA GENERADA:\n{existing_data()}")
    scenes = answer.get("escenas") if isinstance(answer, dict) else None
    if not isinstance(scenes, str) or not scenes.strip():
        raise RuntimeError("La IA no devolvió {\"escenas\": …}")
    return scenes.strip()


def _npm(*args: str, check: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["npm", "run", "-s", *args], cwd=PROJECT_ROOT, text=True, capture_output=True, check=check,
                          env={**os.environ, **(env or {})})


def estimated_transcript(script: str) -> dict[str, Any]:
    """Tiempos por palabra estimados del guion (borrador sin voz): mismo formato que pipeline/transcribe.py."""

    words: list[dict[str, Any]] = []
    t = 0.4
    for token in script.split():
        dur = max(0.18, len(token) / (WORDS_PER_SECOND * 5.2))
        words.append({"word": token, "start": round(t, 3), "end": round(t + dur, 3)})
        t += 1 / WORDS_PER_SECOND
        if re.search(r"[.!?…:;]$", token):
            t += SENTENCE_PAUSE
    return {"text": script, "words": words, "duration_seconds": round(t + 1.5, 2), "estimated": True}


def spoken_script(text: str) -> str:
    """El guion tal como se dice: sin las líneas de capítulo («## LA MANCHA SOBRE EL MAPA», pipeline/capitulos.py)."""

    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#")).strip()


def voice_timings(voice: Path) -> dict[str, Any] | None:
    """Los tiempos por palabra que ya dejó la voz sintética (voz.palabras.json de GenAIPro, pipeline/tts.py), si son
    de este voz.mp3: así no hace falta Whisper."""

    try:
        from pipeline import tts
    except Exception:          # sin las dependencias del pipeline de voz: se transcribe
        return None
    found = tts.timings(voice)
    if not found:
        return None
    return {"words": found["words"], "duration_seconds": found["duration"], "source": "genaipro"}


def data_commands(spec: dict[str, Any], slug: str) -> list[list[str]]:
    """Las órdenes de npm run atlas:data para un elemento de "data". Lanza ValueError si está incompleto."""

    kind = spec.get("kind")
    if kind == "region":
        region = {k: spec[k] for k in ("id", "bbox", "projection")}
        region["width"] = int(spec.get("width", 5600))
        region["zoom"] = int(spec.get("zoom", 7))
        region.update({k: spec[k] for k in ("margin", "water") if k in spec})      # mapas de ciudad (accidentes)
        path = PROJECT_ROOT / "scripts" / "atlas-data" / "regions" / f"{spec['id']}.json"
        path.write_text(json.dumps(region, indent=2) + "\n", encoding="utf-8")
        return [["atlas:data", "--", "region", spec["id"]]]
    if kind == "contour":
        return [["atlas:data", "--", "contour", spec["region"], str(int(spec["meters"]))]]
    if kind == "country":
        return [["atlas:data", "--", "country", spec["name"], spec.get("id", spec["name"].lower())]]
    if kind == "state":
        return [["atlas:data", "--", "state", spec["country"], spec["name"], spec.get("id", _slug(spec["name"]))]]
    if kind == "profile":
        a, b = spec["from"], spec["to"]
        return [["atlas:data", "--", "profile", spec["id"], f"{a[0]},{a[1]}", f"{b[0]},{b[1]}"]]
    if kind == "cells":
        cmd = ["atlas:data", "--", "cells", spec["id"], ",".join(str(v) for v in spec["bbox"]), str(int(spec.get("zoom", 9)))]
        if spec.get("peaks"):
            cmd += ["--peaks", str(spec["peaks"])]
        return [cmd]
    if kind == "terrain":
        return [["atlas:data", "--", "terrain", spec["id"], ",".join(str(v) for v in spec["bbox"]), str(int(spec.get("cols", 400))),
                 str(int(spec.get("zoom", 8))), str(int(spec.get("contourStep", 1000))), str(int(spec.get("smooth", 1))),
                 *([spec["region"]] if spec.get("region") else [])]]
    if kind == "flight-ground":
        return [["atlas:data", "--", "flight-ground", f"public/accidentes/{spec['case']}/vuelo.json"]]
    if kind == "hillshade":                   # relieve sombreado bajo un mapa grabado (scene.hillshade.source)
        bbox = [float(v) for v in spec["bbox"]]
        if len(bbox) != 4:
            raise ValueError(f"data hillshade: bbox de 4 números [oeste, sur, este, norte] en {spec}")
        return [["atlas:data", "--", "hillshade", spec["id"], ",".join(f"{v:g}" for v in bbox),
                 *([str(int(spec["zoom"]))] if spec.get("zoom") else [])]]
    raise ValueError(f"data: tipo desconocido {kind!r} en {spec}")


def data_output(spec: dict[str, Any]) -> Path:
    """Archivo que demuestra que un elemento de "data" ya está generado (para no repetirlo)."""

    base = PUBLIC / "atlas-data"
    kind = spec["kind"]
    return {
        "region": lambda: base / "regions" / spec["id"] / "meta.json",
        "contour": lambda: base / "regions" / spec["region"] / f"contour-{int(spec['meters'])}.geojson",
        "country": lambda: base / "shapes" / f"{spec.get('id', spec['name'].lower())}.geojson",
        "state": lambda: base / "shapes" / f"{spec.get('id', _slug(spec['name']))}.geojson",
        "profile": lambda: base / "profiles" / f"{spec['id']}.json",
        "cells": lambda: base / "cells" / f"{spec['id']}.json",
        "terrain": lambda: base / "terrain" / spec["id"] / "meta.json",
        "flight": lambda: PUBLIC / "accidentes" / spec["case"] / "vuelo.json",
        "hillshade": lambda: base / "hillshade" / f"{spec['id']}.json",
    }[kind]()


def build_flight(spec: dict[str, Any], log: Callable[[str], None] = print) -> None:
    """Un vuelo real: la tabla del FDR (URL del expediente público o ruta local, .csv o .zip) → vuelo.py con el caso
    scripts/accidentes/casos/<case>.json → el terreno bajo la trayectoria (atlas:data flight-ground)."""

    import urllib.request
    import zipfile

    case = spec["case"]
    table = str(spec["table"])
    cache = PROJECT_ROOT / ".cache" / "accidentes" / case
    cache.mkdir(parents=True, exist_ok=True)
    if table.startswith("http"):
        local = cache / ("tabla.zip" if "zip" in table.lower() else "tabla.csv")
        if not local.exists():
            log(f"   descargando la tabla del FDR: {table}")
            urllib.request.urlretrieve(table, local)
    else:
        local = PROJECT_ROOT / table
    if local.suffix == ".zip" or zipfile.is_zipfile(local):
        with zipfile.ZipFile(local) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            z.extract(name, cache)
            local = cache / name
    log(f"   python scripts/accidentes/vuelo.py {local.relative_to(PROJECT_ROOT)} scripts/accidentes/casos/{case}.json")
    done = subprocess.run(["python3", "scripts/accidentes/vuelo.py", str(local), f"scripts/accidentes/casos/{case}.json"],
                          cwd=PROJECT_ROOT, text=True, capture_output=True)
    if done.returncode != 0:
        raise RuntimeError(f"vuelo.py falló ({case}): {(done.stderr or done.stdout).strip()[-600:]}")
    for cmd in data_commands({"kind": "flight-ground", "case": case}, case):
        log(f"   npm run {' '.join(cmd)}")
        ground = _npm(*cmd, check=False)
        if ground.returncode != 0:
            raise RuntimeError(f"flight-ground falló ({case}): {(ground.stderr or ground.stdout).strip()[-600:]}")
    log(f"   python scripts/accidentes/sonido.py public/accidentes/{case}/vuelo.json")
    sound = subprocess.run(["python3", "scripts/accidentes/sonido.py", f"public/accidentes/{case}/vuelo.json"],
                           cwd=PROJECT_ROOT, text=True, capture_output=True)
    if sound.returncode != 0:                 # sin sonido el vídeo se hace igual
        log(f"   (sin sonido de motores: {(sound.stderr or sound.stdout).strip()[-200:]})")


def build_data(specs: list[dict[str, Any]], slug: str, log: Callable[[str], None] = print) -> None:
    # las regiones antes que sus contornos
    # las regiones antes que sus contornos y que los bloques 3D que toman su textura
    order = {"region": 0, "flight": 0, "country": 1, "profile": 1, "cells": 1, "terrain": 2, "contour": 2}
    for spec in sorted(specs, key=lambda s: order.get(str(s.get("kind")), 9)):
        if data_output(spec).exists():
            log(f"   datos ya generados: {data_output(spec).relative_to(PROJECT_ROOT)}")
            continue
        if spec.get("kind") == "flight":
            build_flight(spec, log)
            continue
        for cmd in data_commands(spec, slug):
            log(f"   npm run {' '.join(cmd)}")
            done = _npm(*cmd, check=False)
            if done.returncode != 0:
                raise RuntimeError(f"atlas:data falló ({spec}): {(done.stderr or done.stdout).strip()[-600:]}")
    if not (PUBLIC / "atlas-data" / "globe" / "meta.json").exists():
        _npm("atlas:data", "--", "globe")


def validate(storyboard_path: Path) -> str | None:
    """None si el storyboard es válido (esquema + anclas + duraciones); si no, el mensaje de error legible."""

    done = _npm("atlas:validate", str(storyboard_path), check=False)
    return None if done.returncode == 0 else (done.stderr or done.stdout).strip()


def catalog() -> str:
    """El catálogo de escenas para la IA: docs/atlas-authoring.md sin las imágenes."""

    text = (PROJECT_ROOT / "docs" / "atlas-authoring.md").read_text(encoding="utf-8")
    return re.sub(r"!\[[^\]]*\]\([^)]*\)\n?", "", text)


def _tokens(text: str) -> list[str]:
    """Como tokenize de remotion/atlas/time.ts: minúsculas, sin acentos ni signos, partiendo por espacios y guiones."""

    import unicodedata

    out = []
    for part in re.split(r"[\s—–-]+", text):
        part = unicodedata.normalize("NFD", part.lower())
        part = "".join(c for c in part if not unicodedata.combining(c)).replace("’", "").replace("'", "")
        part = "".join(c for c in part if c.isalnum())
        if part:
            out.append(part)
    return out


def _occurrences(words: list[dict[str, Any]], phrase: str) -> list[float]:
    hay = [(tok, w["start"]) for w in words for tok in _tokens(str(w.get("word", "")))]
    needle = _tokens(phrase)
    if not needle:
        return []
    return [hay[i][1] for i in range(len(hay) - len(needle) + 1) if [t for t, _ in hay[i:i + len(needle)]] == needle]


def fix_repeats(board: dict[str, Any], words: list[dict[str, Any]]) -> dict[str, Any]:
    """Una frase de ancla que se repite en el guion y no trae "nth": la primera vez que suena desde que empieza su
    escena (o, para el inicio de una escena, desde que empezó la anterior). Lo que el orden ya decide no se le pregunta
    a la IA: es el error que más le cuesta corregir."""

    def is_say(v: Any) -> bool:
        return isinstance(v, dict) and isinstance(v.get("say"), str) and set(v) <= {"say", "nth", "offset"}

    def settle(anchor: dict[str, Any], after: float) -> float:
        hits = _occurrences(words, anchor["say"])
        if not hits:
            return after
        if "nth" in anchor:
            return hits[min(int(anchor["nth"]), len(hits)) - 1]
        if len(hits) > 1:
            pick = next((i for i, h in enumerate(hits) if h >= after - 0.05), len(hits) - 1)
            anchor["nth"] = pick + 1
            return hits[pick]
        return hits[0]

    def walk(value: Any, after: float) -> None:
        if is_say(value):
            settle(value, after)
        elif isinstance(value, dict):
            for v in value.values():
                walk(v, after)
        elif isinstance(value, list):
            for v in value:
                walk(v, after)

    previous = 0.0
    for scene in board.get("scenes") or []:
        start = scene.get("start")
        here = settle(start, previous) if is_say(start) else float(start.get("t", previous)) if isinstance(start, dict) else previous
        for key, v in scene.items():
            if key != "start":
                walk(v, here)
        previous = here
    return board


MAX_STILL = 12.0          # segundos sin nada nuevo en pantalla que se le devuelven a la IA


def still_gaps(board: dict[str, Any], words: list[dict[str, Any]], total: float, limit: float = MAX_STILL) -> list[str]:
    """Las escenas que se quedan quietas más de `limit` s (de un revelado al siguiente, o al final de la escena):
    con la voz real un atlas-statement de 30 s es una pantalla vacía (BoliviaNoAlto, primer render)."""

    def at(v: dict[str, Any]) -> float | None:
        if "t" in v:
            return float(v["t"])
        hits = _occurrences(words, v["say"])
        return hits[min(int(v.get("nth", 1)), len(hits)) - 1] + float(v.get("offset", 0)) if hits else None

    def times(value: Any, out: list[float]) -> None:
        if isinstance(value, dict):
            if set(value) <= {"say", "nth", "offset", "t"} and ("say" in value or "t" in value):
                t = at(value)
                if t is not None:
                    out.append(t)
                return
            for v in value.values():
                times(v, out)
        elif isinstance(value, list):
            for v in value:
                times(v, out)

    scenes = board.get("scenes") or []
    starts = [at(s["start"]) if isinstance(s.get("start"), dict) else None for s in scenes]
    problems = []
    for i, scene in enumerate(scenes):
        start = starts[i]
        if start is None:
            continue
        end = next((t for t in starts[i + 1:] if t is not None), total)
        found: list[float] = []
        for key, v in scene.items():
            if key != "start":
                times(v, found)
        marks = sorted({start, end, *[t for t in found if start < t < end]})
        gap = max((b - a for a, b in zip(marks, marks[1:])), default=0.0)
        if gap > limit:
            problems.append(f"scenes[{i}] ({scene.get('id')}, {scene.get('type')}): {gap:.0f} s sin nada nuevo en pantalla")
    return problems


def pacing(board: dict[str, Any], words: list[dict[str, Any]], total: float) -> dict[str, float] | None:
    """El ritmo de un storyboard: los momentos en que algo cambia (inicio de escena, clave de cámara, revelado) y los
    segundos entre uno y el siguiente → mediana, % entre 2,5 y 5,5 s, y el tramo más largo. None si no hay tiempos."""

    def at(v: dict[str, Any]) -> float | None:
        if "t" in v:
            return float(v["t"])
        hits = _occurrences(words, v["say"])
        return hits[min(int(v.get("nth", 1)), len(hits)) - 1] + float(v.get("offset", 0)) if hits else None

    found: list[float] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            if set(value) <= {"say", "nth", "offset", "t"} and ("say" in value or "t" in value):
                t = at(value)
                if t is not None:
                    found.append(t)
                return
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    walk(board.get("scenes") or [])
    beats = sorted({round(t, 2) for t in found if 0 <= t < total} | {0.0, round(total, 2)})
    # dos cambios a menos de 0,8 s se ven como uno solo
    merged = [beats[0]]
    for t in beats[1:]:
        if t - merged[-1] >= 0.8:
            merged.append(t)
    gaps = [b - a for a, b in zip(merged, merged[1:])]
    if not gaps:
        return None
    ordered = sorted(gaps)
    return {"median": round(ordered[len(ordered) // 2], 1),
            "in_range": round(100 * sum(2.5 <= g <= 5.5 for g in gaps) / len(gaps)),
            "longest": round(max(gaps), 1)}


def draft(ask: Callable[[str, str], dict[str, Any]], slug: str, script: str, scenes: str, duration: float | None,
          storyboard_path: Path, transcript_rel: str, voice_rel: str | None, tries: int = 2,
          theme: str = "paper", rules: str = "", still: float = MAX_STILL) -> dict[str, Any]:
    """Storyboard escrito por la IA; los errores de validación se le devuelven para que los corrija. `still`: los
    segundos sin nada nuevo en pantalla a partir de los cuales se le devuelve (12; 8 con visual.pacing)."""

    system = f"{SYSTEM}{theme_rules(theme)}{rules}\n\n{catalog()}"
    user = (f"slug: {slug}\n\nGUION:\n{script}\n\nESCENAS (qué debe salir):\n{scenes}\n\n"
            f"GEOGRAFÍA YA GENERADA (reutilízala; en \"data\" sólo lo que falte):\n{existing_data()}")
    for attempt in range(tries + 1):
        answer = ask(system, user)
        board = answer.get("storyboard") if isinstance(answer, dict) else None
        if not isinstance(board, dict):
            raise RuntimeError("La IA no devolvió {\"storyboard\": …}")
        board = apply_theme(with_audio(board, slug, transcript_rel, voice_rel, duration), theme)
        try:
            words = json.loads((PUBLIC / transcript_rel).read_text(encoding="utf-8")).get("words") or []
        except (OSError, ValueError):
            words = []
        board = fix_repeats(board, words)
        storyboard_path.write_text(json.dumps(board, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        error = validate(storyboard_path)
        if error is None and words and attempt < tries:
            total = float(duration or (words[-1].get("end") or words[-1]["start"]))
            gaps = still_gaps(board, words, total, still)
            if gaps:              # válido pero con pantallas quietas: una vuelta más para repartirlas
                error = (f"Pantallas quietas (máximo ~{min(8.0, still):.0f} s sin un revelado nuevo). Parte esas escenas en dos o añade "
                         "revelados anclados a lo que dice la voz en ese tramo (etiquetas, puntos, tarjetas, una escena "
                         "nueva):\n- " + "\n- ".join(gaps))
        if error is None:
            rhythm = pacing(board, words, float(duration or (words[-1].get("end") or words[-1]["start"]))) if words else None
            if rhythm:
                print(f"   Ritmo: un cambio cada {rhythm['median']} s (mediana), {rhythm['in_range']} % entre 2,5 y 5,5 s, "
                      f"el tramo más largo {rhythm['longest']} s")
            return {"storyboard": board, "data": answer.get("data") or []}
        if attempt == tries:
            raise RuntimeError(f"El storyboard sigue sin validar tras {tries} correcciones:\n{error}")
        user = (f"{user}\n\nTu storyboard anterior:\n{json.dumps(answer, ensure_ascii=False)}\n\n"
                f"No valida. Corrige SOLO esto y devuélvelo entero:\n{error}")
    raise AssertionError("inalcanzable")


def with_audio(board: dict[str, Any], slug: str, transcript_rel: str, voice_rel: str | None, duration: float | None) -> dict[str, Any]:
    """La voz, la transcripción y la duración las pone el pipeline, no la IA."""

    board = json.loads(json.dumps(board))
    board.setdefault("meta", {})["slug"] = re.sub(r"[^a-z0-9-]+", "-", slug.lower()).strip("-")
    audio = {"transcript": transcript_rel}
    if voice_rel:
        audio["voice"] = voice_rel
        board["meta"].pop("duration", None)
    elif duration:
        board["meta"]["duration"] = duration
    sfx = event_sounds(board["meta"]["slug"], channel_visual(slug).get("sfx"))
    if sfx:
        audio["sfx"] = sfx
    board["audio"] = audio
    return board


SFX_FILES = {"tick": "tick", "paper": "paper", "boom": "impact"}      # nombre en el storyboard → pipeline/sfx_synth


def event_sounds(clean: str, option: Any) -> dict[str, Any] | None:
    """visual.sfx (apagado): true o un volumen 0-1 → los sonidos de pipeline/sfx_synth copiados a
    public/atlas-work/<vídeo>/sfx/ y {"dir", "volume"} para audio.sfx. Si no se pueden hacer, el vídeo sale sin ellos."""

    if option in (None, False) or isinstance(option, str):
        return None
    try:
        volume = 0.5 if option is True else max(0.0, min(1.0, float(option)))
        from . import sfx_synth

        folder = PUBLIC / "atlas-work" / clean / "sfx"
        folder.mkdir(parents=True, exist_ok=True)
        for name, source in SFX_FILES.items():
            shutil.copy2(sfx_synth.path(PROJECT_ROOT, source), folder / f"{name}.wav")
    except Exception as error:
        print(f"   Atlas sin sonidos de eventos: {str(error)[:160]}")
        return None
    return {"dir": f"atlas-work/{clean}/sfx", "volume": round(volume, 2)}


def run(slug: str, *, ask: Callable[[str, str], dict[str, Any]] | None = None, transcribe: Callable[[Path], dict[str, Any]] | None = None,
        until: str | None = None, log: Callable[[str], None] = print) -> Path:
    """Todo el camino de guion + escenas a vídeo. Devuelve el storyboard (o el vídeo si se renderiza)."""

    from .context import find_video

    folder = find_video(PROJECT_ROOT, slug)          # materiales/<slug>/ o materiales/<canal>/<slug>/
    if not (folder / "guion.txt").is_file():
        raise SystemExit(f"Falta {folder.relative_to(PROJECT_ROOT)}/guion.txt")
    script = spoken_script((folder / "guion.txt").read_text(encoding="utf-8"))
    clean = re.sub(r"[^a-z0-9-]+", "-", slug.lower()).strip("-")
    work = PUBLIC / "atlas-work" / clean
    work.mkdir(parents=True, exist_ok=True)
    storyboard_path = PROJECT_ROOT / "storyboards" / f"{clean}.json"
    theme = channel_theme(slug)                      # canales/<canal>.yaml → visual.theme (recortes)
    photos = archive_photos(folder, work, clean) if channel_visual(slug).get("archive_photos") else []
    rules = option_rules(slug, photos)               # visual.hillshade, archive_photos, climax…: apagadas por defecto

    # 1. tiempos de la voz
    voice = next((p for p in folder.iterdir() if p.stem == "voz" and p.suffix.lower() in (".mp3", ".wav", ".m4a")), None)
    if voice is not None:
        shutil.copy2(voice, work / f"voz{voice.suffix.lower()}")
        known = voice_timings(voice)
        if known:
            log(f"1. Tiempos de la voz de voz.palabras.json ({len(known['words'])} palabras, sin Whisper)")
            transcript = known
        else:
            if transcribe is None:
                raise SystemExit("Hay voz pero no hay transcriptor (OPENAI_API_KEY para Whisper)")
            log("1. Transcribiendo la voz…")
            transcript = transcribe(voice)
        voice_rel: str | None = f"atlas-work/{clean}/voz{voice.suffix.lower()}"
        duration = None
    else:
        log("1. Sin voz: borrador mudo con tiempos estimados del guion")
        transcript = estimated_transcript(script)
        voice_rel = None
        duration = float(transcript["duration_seconds"])
    (work / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False), encoding="utf-8")
    transcript_rel = f"atlas-work/{clean}/transcript.json"

    # 2-3. storyboard
    if (folder / "escenas.json").is_file():
        log("2. Storyboard: escenas.json tal cual")
        given = json.loads((folder / "escenas.json").read_text(encoding="utf-8"))
        board = apply_theme(with_audio(given.get("storyboard", given), slug, transcript_rel, voice_rel, duration), theme)
        data = given.get("data", [])
        storyboard_path.write_text(json.dumps(board, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        log("4. Datos geográficos")
        build_data(data, clean, log)
        error = validate(storyboard_path)
        if error:
            raise SystemExit(error)
    elif (folder / "escenas.md").is_file() or ask is not None:
        if ask is None:
            raise SystemExit("escenas.md necesita la IA (LLM_API_KEY); o escribe escenas.json")
        if not (folder / "escenas.md").is_file():
            log("2. Escenas: la IA las elige a partir del guion → escenas.md (edítalo y «Rehacer» si quieres cambiar algo)")
            (folder / "escenas.md").write_text(plan(ask, script, theme, rules) + "\n", encoding="utf-8")
        log("2. Storyboard: la IA lo escribe a partir de escenas.md")
        result = draft(ask, slug, script, (folder / "escenas.md").read_text(encoding="utf-8"), duration,
                       storyboard_path, transcript_rel, voice_rel, theme=theme, rules=rules,
                       still=PACING_STILL if channel_visual(slug).get("pacing") else MAX_STILL)
        data = result["data"]
        (work / "data.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        log("4. Datos geográficos")
        build_data(data, clean, log)
    else:
        raise SystemExit(f"Falta {folder.relative_to(PROJECT_ROOT)}/escenas.md (o escenas.json)")
    log(f"3. Storyboard válido → {storyboard_path.relative_to(PROJECT_ROOT)}")
    if until == "storyboard":
        return storyboard_path

    # 5. hoja de contactos
    log("5. Hoja de contactos…")
    stills = _npm("atlas:stills", "--", str(storyboard_path), check=False)
    if stills.returncode != 0:
        raise RuntimeError(f"atlas:stills falló: {(stills.stderr or stills.stdout).strip()[-800:]}")
    log(f"   out/stills/{clean}/contact-sheet.jpg")
    if until == "stills":
        return PROJECT_ROOT / "out" / "stills" / clean / "contact-sheet.jpg"

    # 6. render (vertical, composición AtlasShort, si escenas.json lo pide con "vertical": true)
    vertical = bool((folder / "escenas.json").is_file() and json.loads((folder / "escenas.json").read_text(encoding="utf-8")).get("vertical"))
    out = PROJECT_ROOT / "out" / clean / "atlas.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["npx", "remotion", "render", "remotion/index.ts", "AtlasShort" if vertical else "AtlasVideo", str(out),
           f"--props={storyboard_path}", "--gl=swangle"]
    browser = os.environ.get("REMOTION_BROWSER") or (str(PREINSTALLED_CHROME) if PREINSTALLED_CHROME.exists() else "")
    if browser:
        cmd.append(f"--browser-executable={browser}")
    log("6. Render…")
    subprocess.run(cmd, cwd=PROJECT_ROOT, check=True)
    log(f"   {out.relative_to(PROJECT_ROOT)}")
    return out


def is_atlas_folder(folder: Path, config: dict[str, Any] | None = None) -> bool:
    """Un vídeo de --atlas-guion: la cola lo hace con este camino, no con el de metraje. Lo es si trae escenas, o si
    su canal tiene visual.engine: storyboard (entonces basta el guion: la IA escribe las escenas)."""

    if not (folder / "guion.txt").is_file():
        return False
    if (folder / "escenas.json").is_file() or (folder / "escenas.md").is_file():
        return True
    config = config or {}
    if config.get("dub"):              # el doblaje de un vídeo del Atlas de globo (pipeline/dub.py) se hace como su original
        return False
    return (config.get("visual") or {}).get("engine") == "storyboard"


def queue_transcriber(ctx: Any) -> Callable[[Path], dict[str, Any]] | None:
    """Whisper (API de OpenAI) con la clave del .env, como `--atlas-guion`; None si no hay clave."""

    key = ctx.env("OPENAI_API_KEY", required=False)
    if not key:
        return None

    def transcribe(audio: Path) -> dict[str, Any]:
        from types import SimpleNamespace

        from .transcribe import transcribe_audio

        return dict(transcribe_audio(audio, SimpleNamespace(openai_api_key=key)))   # solo usa la clave

    return transcribe


def make_in_queue(root: Path, slug: str, ask: Callable[[str, str], dict[str, Any]] | None, log: Callable[[str], None] = print) -> Path:
    """Desde la cola: la voz del canal (GenAIPro) si falta, el vídeo y out/<slug>/video-final.mp4, que es lo que el
    estudio y «Para subir» esperan de cualquier vídeo terminado."""

    from . import tts
    from .context import RunContext

    ctx = RunContext.create(slug, root=root)
    tts.ensure(ctx)                      # sin voz configurada sigue sin ella (borrador mudo)
    try:
        # la cola no pasaba transcriptor: «Hay voz pero no hay transcriptor» con la clave puesta (2 vídeos el 17-11)
        out = run(slug, ask=ask, transcribe=queue_transcriber(ctx), log=log)
    except SystemExit as error:          # un fallo del vídeo no para la cola entera
        raise RuntimeError(str(error)) from None
    final = root / "out" / slug / "video-final.mp4"
    final.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(out, final)
    log(f"   {final.relative_to(root)}")
    return final
