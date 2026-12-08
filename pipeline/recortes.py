"""Tema «recortes» entre los clips (vídeos con metraje): el mapa que la IA ya elige cuando el guion nombra un sitio
(graphics.py, tipo "map") se dibuja como el mapa grabado del Atlas (remotion/atlas/scenes/engraved.tsx): papel
arrugado, la región en mostaza, cada sitio con su punto y su cinta mostaza, la ruta discontinua si es un viaje, la
tarjeta «FIG. NN» con el titular y la fecha dicha en letras recortadas.

Se enciende por canal: `graphics.map_style: recortes` (apagado por defecto: cambia lo que sale en pantalla). Nada
nuevo se inventa aquí: los sitios ya vienen geolocalizados y comprobados contra el guion por graphics.clean; los
países sólo se geolocalizan para centrar la cámara.
"""

from __future__ import annotations

import math
from typing import Any

MAX_DATE = 24          # una fecha más larga no cabe en letras recortadas («17 de noviembre de 2013» sí)


def active(ctx: Any) -> bool:
    return str(ctx.section("graphics").get("map_style") or "").lower() == "recortes"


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


def map_graphic(ctx: Any, graphic: dict[str, Any], seconds: float) -> dict[str, Any] | None:
    """El gráfico "map" convertido en uno "recortes" (remotion/components/graphics/Recortes.tsx), o None."""

    scene = map_scene(ctx, graphic, seconds)
    return {"type": "recortes", "scene": scene} if scene else None
