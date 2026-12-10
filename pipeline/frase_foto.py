"""Foto de archivo con la frase del guion entre los clips (10-12): con `graphics.photo_phrase: true` (apagado por
defecto) el grafista puede elegir «frase»: una frase LITERAL del guion que entra palabra a palabra sobre una foto de
lo que nombra (Wikipedia, con su crédito), con la cifra dicha resaltada. Se monta con la escena atlas-archive-photo
del Atlas (remotion/atlas/scenes/vox.tsx) dentro del gráfico «recortes» (EmbeddedAtlasScene). Sin foto, no sale."""

from __future__ import annotations

from typing import Any

KINDS = ("frase",)
HINT = """Gráfico «frase» (foto de archivo con la frase):
- "frase": una frase FUERTE del guion sobre algo que se puede fotografiar (un lugar, un edificio, un objeto, un
  suceso conocido): su foto de archivo con la frase escribiéndose encima. data: {"text": "la frase LITERAL del guion,
  6-16 palabras", "highlight": "la cifra de la frase tal cual está escrita en text, o null", "query": "lo que sale en
  la foto, 1-6 palabras, como título de Wikipedia"}. Como mucho uno cada ~2 minutos."""


def active(ctx: Any) -> bool:
    return bool(ctx.section("graphics").get("photo_phrase"))


def clean(data: dict[str, Any], text: str) -> dict[str, Any] | None:
    """La «frase» propuesta por la IA con sólo lo que dice el guion (`text`), o None."""

    from .graphics import said_words
    from .planner import _numbers

    phrase = " ".join(str(data.get("text") or "").split()).strip("«»\"“” ")
    query = " ".join(str(data.get("query") or "").split())
    if not 4 <= len(phrase.split()) <= 18 or len(phrase) > 140 or not said_words(phrase, text, 0.85):
        return None
    if not query or len(query.split()) > 6:
        return None
    mark = " ".join(str(data.get("highlight") or "").split())
    if not (mark and len(mark) <= 40 and _numbers(mark) and mark.lower() in phrase.lower()):
        mark = None                                        # sólo una cifra que esté escrita en la frase
    return {"type": "frase", "text": phrase, "highlight": mark, "query": query}


def scene(graphic: dict[str, Any], photo: dict[str, Any], seconds: float, theme: str) -> dict[str, Any]:
    """La escena atlas-archive-photo (tiempos en segundos desde el inicio del gráfico)."""

    words = len(graphic["text"].split())
    step = round(max(0.08, min(0.22, (seconds * 0.55) / max(1, words))), 3)
    return {"id": "frase", "type": "atlas-archive-photo", "theme": theme, "enter": "fade", "start": {"t": 0},
            "photo": {"src": photo["src"], "credit": str(photo.get("credit") or "Foto: Wikipedia")[:80]},
            "phrase": {"text": graphic["text"], "at": {"t": 0.35}, "wordSeconds": step,
                       **({"highlight": graphic["highlight"]} if graphic.get("highlight") else {}),
                       **({"size": 64} if len(graphic["text"]) > 90 else {})}}


def make(ctx: Any, graphic: dict[str, Any], seconds: float) -> dict[str, Any] | None:
    """El gráfico «recortes» con la foto y la frase, o None si no hay foto (el gráfico no sale)."""

    from .places import photo
    from .recortes import active as recortes_active

    found = photo(ctx, graphic["query"])
    if not found:
        return None
    theme = "recortes" if recortes_active(ctx) else "paper"
    return {"type": "recortes", "scene": scene(graphic, found, seconds, theme),
            "files": [{"src": found["src"], "kind": "image"}]}
