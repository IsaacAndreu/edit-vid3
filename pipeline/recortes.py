"""Tema «recortes» entre los clips (vídeos con metraje): el mapa que la IA ya elige cuando el guion nombra un sitio
(graphics.py, tipo "map") se dibuja como el mapa grabado del Atlas (remotion/atlas/scenes/engraved.tsx): papel
arrugado, la región en mostaza, cada sitio con su punto y su cinta mostaza, la ruta discontinua si es un viaje, la
tarjeta «FIG. NN» con el titular y la fecha dicha en letras recortadas.

Se enciende por canal (apagado por defecto: cambia lo que sale en pantalla):
- `graphics.map_style: recortes`: sólo los mapas.
- `graphics.style: recortes`: los mapas y además las piezas sueltas del tema: la noticia, la prensa y el artículo
  («news», «press», «article») salen como recortes de periódico sobre el papel, con la foto de la persona en una
  pegatina; y dos gráficos que sólo existen en este tema: «hora» (un reloj con la hora dicha) y «documento» (el
  papel con pluma cuando el guion habla de un testamento, una carta, una confesión…).
Nada nuevo se inventa aquí: los sitios ya vienen geolocalizados y comprobados contra el guion por graphics.clean, los
titulares y fechas también; los países sólo se geolocalizan para centrar la cámara.
"""

from __future__ import annotations

import math
import re
from typing import Any

MAX_DATE = 24          # una fecha más larga no cabe en letras recortadas («17 de noviembre de 2013» sí)


# Los gráficos que sólo existen en este tema (graphics.TYPES los lista; graphics.plan sólo los ofrece con style: recortes).
PIECES = ("hora", "documento")
PIECES_HINT = """Gráficos del tema «recortes» (piezas de papel sobre fondo de papel):
- "hora": el guion dice la HORA de un momento clave («a las cuatro de la madrugada», «a las 23:40»): un reloj recortado
  con esa hora. data: {"time": "la hora en formato H:MM de 24 h, p. ej. '4:00'", "said": "cómo la dice el guion,
  LITERAL, máx. 6 palabras", "title": "qué pasó a esa hora en 2-6 palabras del guion, o null"}
- "documento": el guion habla de un papel concreto que pesa en la historia (un testamento, una carta, una confesión
  firmada, un contrato, una denuncia, un informe): el documento con su pluma. data: {"title": "el documento como se
  dice, 1-6 palabras", "date": "fecha dicha o null"}"""
PAPER_KINDS = ("news", "press", "article", *PIECES)


def _style(ctx: Any) -> str:
    return str(ctx.section("graphics").get("style") or "").lower()


def active(ctx: Any) -> bool:
    """Los mapas en grabado: graphics.map_style: recortes, o el tema entero (graphics.style: recortes)."""

    return str(ctx.section("graphics").get("map_style") or "").lower() == "recortes" or _style(ctx) == "recortes"


def pieces_active(ctx: Any) -> bool:
    """Las piezas de papel (recortes de periódico, pegatinas, «hora», «documento»): graphics.style: recortes."""

    return _style(ctx) == "recortes"


def _spoken(text: str) -> set[float]:
    from .planner import _numbers, _spelled_numbers

    return _numbers(text) | _spelled_numbers(text)


def piece(kind: str, data: dict[str, Any], text: str) -> dict[str, Any] | None:
    """Un gráfico «hora» o «documento» propuesto por la IA, con sólo lo que dice el guion (`text`), o None."""

    from .graphics import said, said_words

    if kind == "hora":
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", str(data.get("time") or "").strip())
        spoken_as = " ".join(str(data.get("said") or "").split())
        if not match or not spoken_as or len(spoken_as.split()) > 6 or not said_words(spoken_as, text, 0.85):
            return None
        hour, minute = int(match[1]), int(match[2])
        heard = _spoken(spoken_as)
        if hour > 23 or minute > 59 or not ({float(hour), float(hour % 12 or 12)} & heard):
            return None                                   # la hora del reloj tiene que estar en lo que se dice
        plain = spoken_as.lower()
        if minute and not (float(minute) in heard or (minute == 30 and "media" in plain)
                           or (minute in (15, 45) and "cuarto" in plain)):
            return None
        title = " ".join(str(data.get("title") or "").split())
        title = title if title and len(title.split()) <= 6 and said_words(title, text, 0.6) else None
        return {"type": "hora", "time": f"{hour}:{minute:02d}", "said": spoken_as, "title": title}
    if kind == "documento":
        title = " ".join(str(data.get("title") or "").split())
        if not title or len(title.split()) > 6 or not said_words(title, text, 0.7):
            return None
        date = str(data.get("date") or "").strip() or None
        if date and not (_spoken(date) and said(date, text) and said_words(date, text, 0.8)):
            date = None
        return {"type": "documento", "title": title, "date": date}
    return None


def _camera(spots: list[tuple[float, float]]) -> tuple[tuple[float, float], float]:
    """Centro y zoom (Mercator: zoom 1 = el mundo a lo ancho) para que quepan todos los sitios con margen."""

    if len(spots) == 1:
        return spots[0], 14.0                      # un sitio: su región alrededor (provincia, estado)
    lons = [p[0] for p in spots]
    lats = [p[1] for p in spots]
    if max(lons) - min(lons) > 180:                # cruza el antimeridiano: medir por el otro lado
        lons = [lon + 360 if lon < 0 else lon for lon in lons]
    center_lon = (max(lons) + min(lons)) / 2
    center_lon = center_lon - 360 if center_lon > 180 else center_lon

    def merc(lat: float) -> float:
        lat = max(-80.0, min(84.0, lat))
        return math.degrees(math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))

    y0, y1 = merc(min(lats)), merc(max(lats))
    center_lat = math.degrees(2 * math.atan(math.exp(math.radians((y0 + y1) / 2))) - math.pi / 2)
    span = max(max(lons) - min(lons), (y1 - y0) * 16 / 9, 0.05)
    zoom = 360 / (span * 3.2)                      # el recuadro de los sitios ocupa un tercio del cuadro
    return (round(center_lon, 4), round(center_lat, 4)), round(max(1.6, min(40.0, zoom)), 2)


def map_scene(ctx: Any, graphic: dict[str, Any], seconds: float) -> dict[str, Any] | None:
    """La escena atlas-engraved-map (tiempos en segundos desde el inicio del gráfico) de un gráfico "map";
    None si no hay ningún sitio que enseñar."""

    from .graphics import geocode

    points = [p for p in graphic.get("points") or [] if isinstance(p.get("lon"), (int, float))]
    countries = [str(c) for c in graphic.get("countries") or []]
    spots = [(float(p["lon"]), float(p["lat"])) for p in points]
    if not spots:
        spots = [s for s in (geocode(ctx, c) for c in countries) if s]
    if not spots:
        return None
    center, zoom = _camera(spots)
    if not points and countries:
        zoom = min(zoom, 4.5)                      # un país entero, no su capital
    elif countries:
        zoom = min(zoom, 9.0)                      # con su país resaltado: que se vea el país, no sólo mostaza
    t = lambda s: {"t": round(max(0.0, min(seconds - 0.2, s)), 2)}   # noqa: E731
    step = min(0.7, max(0.3, (seconds * 0.5) / max(1, len(points))))
    camera = [{"at": t(0), "center": list(center), "zoom": zoom}]
    focus = graphic.get("zoom")
    if isinstance(focus, int) and 0 <= focus < len(points) and seconds >= 5:
        target = points[focus]
        camera.append({"at": t(seconds * 0.45), "center": [target["lon"], target["lat"]], "zoom": round(min(60.0, zoom * 2.2), 2)})
    scene: dict[str, Any] = {
        "id": "mapa", "type": "atlas-engraved-map", "theme": "recortes", "enter": "fade", "start": {"t": 0},
        "camera": camera,
        "points": [{"name": str(p["name"]).upper()[:28], "pos": [p["lon"], p["lat"]], "at": t(0.6 + i * step)}
                   for i, p in enumerate(points[:6])],
    }
    if countries:
        fill = (not points or len(countries) == 1) and zoom <= 9.0     # más cerca, el relleno taparía la pantalla
        scene["regions"] = [{"id": f"pais{i}", "country": c, "at": t(0.3), "style": "fill" if fill else "outline",
                             **({"label": graphic["regionLabel"]} if i == 0 and graphic.get("regionLabel") else {})}
                            for i, c in enumerate(countries[:4])]
    if graphic.get("route") and len(points) > 1:
        drawn = 0.6 + len(points[:6]) * step
        scene["routes"] = [{"id": "ruta", "path": [[p["lon"], p["lat"]] for p in points[:6]], "at": t(drawn),
                            "drawSeconds": round(max(0.8, min(2.5, seconds - drawn - 1)), 2), "style": "dashed", "accent": "ink"}]
    title = str(graphic.get("title") or "").strip()[:40]
    lines = [title or (f"{points[0]['name']}," if points else "")]
    note = next((str(p["note"]) for p in points if p.get("note")), "")
    if note:
        lines.append(note[:40])
    overlays: list[dict[str, Any]] = []
    if lines[0]:
        overlays.append({"kind": "fig-card", "at": t(0.1),
                         "lines": [{"text": line, **({"at": t(1.2 + i * 1.0)} if i else {})} for i, line in enumerate(lines) if line]})
    date = str(graphic.get("date") or "").strip()
    if date and len(date) <= MAX_DATE and seconds >= 4:
        overlays.append({"kind": "ransom", "text": date, "at": t(min(seconds * 0.4, 2.2)), "x": 0.5, "y": 0.84,
                         "size": 70 if len(date) <= 10 else 52, "underline": len(date) <= 10})
    if overlays:
        scene["overlays"] = overlays
    return scene


def _scene(overlays: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": "papel", "type": "atlas-blank", "theme": "recortes", "enter": "fade", "start": {"t": 0}, "overlays": overlays}


def _date(text: str | None, at: dict[str, float], y: float = 0.86) -> list[dict[str, Any]]:
    date = str(text or "").strip()
    if not date or len(date) > MAX_DATE:
        return []
    return [{"kind": "ransom", "text": date, "at": at, "x": 0.5, "y": y, "size": 64 if len(date) <= 10 else 48,
             "underline": len(date) <= 10}]


def _sub(*parts: Any) -> str | None:
    text = " · ".join(str(p).strip() for p in parts if p and str(p).strip())
    return text[:90] or None


def paper_scene(graphic: dict[str, Any], seconds: float, photo: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """La escena de papel (atlas-blank con piezas) de un gráfico «news», «press», «article», «hora» o «documento»;
    `photo` = el recorte de la persona de la noticia (graphics.portrait), que va en una pegatina."""

    t = lambda s: {"t": round(max(0.0, min(seconds - 0.2, s)), 2)}   # noqa: E731
    kind = graphic.get("type")
    late = seconds >= 4                                   # en un gráfico corto, sólo la pieza principal
    overlays: list[dict[str, Any]] = []
    if kind == "news":
        side = bool(photo and photo.get("src"))
        overlays.append({"kind": "clipping", "at": t(0.15), "headline": str(graphic["headline"])[:60],
                         **({"sub": _sub(graphic.get("outlet"))} if graphic.get("outlet") else {}),
                         **({"body": str(graphic["body"])[:600]} if graphic.get("body") else {}),
                         "x": 0.36 if side else 0.5, "y": 0.45, "width": 760, "rotate": -3})
        if side and late:
            overlays.append({"kind": "sticker", "icon": "photo", "src": photo["src"], "at": t(0.9), "x": 0.77, "y": 0.42,
                             "size": 380, "rotate": 4, **({"tag": str(graphic["person"]).upper()[:30]} if graphic.get("person") else {})})
        if late:
            overlays += _date(graphic.get("date"), t(min(seconds * 0.45, 2.2)))
    elif kind == "press":
        items = [i for i in graphic.get("items") or [] if i.get("headline")][:3]
        if not items:
            return None
        spots = [(0.5, 0.47, -2, 760)] if len(items) == 1 else \
            [(0.31, 0.4, -4, 560), (0.69, 0.47, 3, 560), (0.47, 0.72, -1, 560)]
        step = min(1.0, max(0.4, seconds * 0.5 / len(items)))
        for i, (item, (x, y, rot, width)) in enumerate(zip(items, spots)):
            overlays.append({"kind": "clipping", "at": t(0.15 + i * step), "headline": str(item["headline"])[:60],
                             **({"sub": _sub(item.get("outlet"), item.get("date"))} if item.get("outlet") or item.get("date") else {}),
                             "x": x, "y": y, "width": width, "rotate": rot})
    elif kind == "article":
        overlays.append({"kind": "clipping", "at": t(0.15), "headline": str(graphic["headline"])[:60],
                         **({"sub": _sub(graphic.get("outlet"), graphic.get("author"))} if graphic.get("outlet") or graphic.get("author") else {}),
                         **({"body": str(graphic["body"])[:600]} if graphic.get("body") else {}),
                         "x": 0.5, "y": 0.5, "width": 780, "rotate": -2})
    elif kind == "hora":
        if graphic.get("title"):
            overlays.append({"kind": "fig-card", "at": t(0.1), "lines": [{"text": str(graphic["title"])[:40]}]})
        overlays.append({"kind": "sticker", "icon": "clock", "time": graphic["time"], "at": t(0.35), "x": 0.5,
                         "y": 0.52, "size": 400, "rotate": -3, "tag": str(graphic["said"]).upper()[:30]})
    elif kind == "documento":
        overlays.append({"kind": "fig-card", "at": t(0.1), "lines": [{"text": str(graphic["title"])[:40]}]})
        overlays.append({"kind": "sticker", "icon": "document", "at": t(0.45), "x": 0.5, "y": 0.55, "size": 330, "rotate": 3})
        if late:
            overlays += _date(graphic.get("date"), t(min(seconds * 0.45, 2.2)), 0.88)
    else:
        return None
    return _scene(overlays)


def paper_graphic(ctx: Any, graphic: dict[str, Any], seconds: float, people: list[dict[str, Any]]) -> dict[str, Any] | None:
    """El gráfico de prensa o de pieza convertido en uno «recortes», o None (entonces queda el de siempre, salvo
    «hora» y «documento», que sin este tema no se dibujan)."""

    photo = None
    if graphic.get("type") == "news" and graphic.get("person"):
        from .graphics import portrait

        photo = graphic.get("media") or portrait(ctx, graphic["person"], people)
    scene = paper_scene(graphic, seconds, photo)
    if not scene:
        return None
    used = photo if photo and any(o.get("src") == photo.get("src") for o in scene.get("overlays") or []) else None
    # los archivos que la escena enseña, con su `kind`: render.graphic_media los copia a la carpeta del render
    return {"type": "recortes", "scene": scene, **({"files": [{"src": used["src"], "kind": "image"}]} if used else {})}


def view_bbox(camera: list[dict[str, Any]], margin: float = 1.3) -> list[float] | None:
    """[oeste, sur, este, norte] de lo que enseñan las cámaras (zoom 1 = 360° a lo ancho del cuadro 16:9), con
    margen; None si cruza el antimeridiano o es casi el mundo entero (ahí el relieve no se ve)."""

    boxes = []
    for key in camera:
        (lon, lat), zoom = key["center"], float(key["zoom"])
        half_w = 360 / zoom / 2 * margin
        merc = math.log(math.tan(math.pi / 4 + math.radians(max(-80.0, min(84.0, lat))) / 2))
        half_h = math.radians(half_w) * 9 / 16
        unmerc = lambda y: math.degrees(2 * math.atan(math.exp(y)) - math.pi / 2)   # noqa: E731
        boxes.append([lon - half_w, unmerc(merc - half_h), lon + half_w, unmerc(merc + half_h)])
    west, south = min(b[0] for b in boxes), max(-84.0, min(b[1] for b in boxes))
    east, north = max(b[2] for b in boxes), min(84.0, max(b[3] for b in boxes))
    if west < -180 or east > 180 or east - west > 120:
        return None
    return [round(west, 3), round(south, 3), round(east, 3), round(north, 3)]


def hillshade(ctx: Any, scene: dict[str, Any]) -> dict[str, Any] | None:
    """graphics.map_hillshade: true → el relieve sombreado de lo que enseña el mapa (npm run atlas:data -- hillshade,
    teselas de elevación Terrarium, en caché), copiado junto a la línea de tiempo. None si no toca o si falla: el mapa
    está completo sin él."""

    import hashlib
    import json
    import shutil
    import subprocess

    if not ctx.section("graphics").get("map_hillshade"):
        return None
    bbox = view_bbox(scene.get("camera") or [])
    if not bbox:
        return None
    box = ",".join(f"{v:g}" for v in bbox)
    name = "clip-" + hashlib.sha1(box.encode()).hexdigest()[:10]
    meta_path = ctx.root / "public" / "atlas-data" / "hillshade" / f"{name}.json"
    try:
        if not meta_path.is_file():
            done = subprocess.run(["npm", "run", "-s", "atlas:data", "--", "hillshade", name, box], cwd=ctx.root,
                                  capture_output=True, text=True, timeout=600)
            if done.returncode != 0:
                raise RuntimeError((done.stderr or done.stdout).strip()[-300:])
        meta = json.loads(meta_path.read_text("utf-8"))
        target = ctx.work_dir / "graphics" / "hillshade" / f"{name}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ctx.root / "public" / meta["src"], target)
    except Exception as error:
        print(f"   Mapa sin relieve: {str(error)[:200]}")
        return None
    return {"src": f"graphics/hillshade/{name}.png", "bounds": meta["bounds"]}


def map_graphic(ctx: Any, graphic: dict[str, Any], seconds: float) -> dict[str, Any] | None:
    """El gráfico "map" convertido en uno "recortes" (remotion/components/graphics/Recortes.tsx), o None."""

    scene = map_scene(ctx, graphic, seconds)
    if not scene:
        return None
    shade = hillshade(ctx, scene)
    if shade:
        scene["hillshade"] = shade
    return {"type": "recortes", "scene": scene, **({"files": [{"src": shade["src"], "kind": "image"}]} if shade else {})}
