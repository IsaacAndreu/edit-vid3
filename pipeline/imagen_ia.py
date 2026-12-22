"""Drawn scenes for what nobody filmed (`imagen_ia`): the last resort before a clip of the video is shown again.

In a video about real people the fill-in never generated anything, so a shot with nothing of its own borrowed the clip
of a shot nearby — the same picture twice within seconds. Here such a shot gets an ILLUSTRATION: plainly drawn, nobody
recognisable (names never reach the prompt), nothing that passes for a photo or for proof, with the «Imagen generada
(IA)» badge the edit puts on every generated picture. A few per video, never close together, and never for a concrete
sports or public moment (`broll.moment`): that happened in front of cameras, and a drawing of it would be made up."""

from __future__ import annotations

import re
import threading
from typing import Any

STYLE = ("Hand-drawn pencil and watercolor illustration, documentary storyboard style, loose ink lines, muted warm "
         "palette on textured paper")


def without_names(text: str, names: list[str]) -> str:
    """`text` with every name (whole or any part of it) as «a person»: an image model given a name draws a likeness."""

    parts = {p for name in names for p in (name, *name.split()) if len(p) > 2}
    for part in sorted(parts, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(part)}(?:'s|’s)?(?!\w)", "a person", text, flags=re.IGNORECASE)
    return re.sub(r"\ba person(?:[\s,]+(?:and\s+)?a person)+", "a person", text)


def prompt(shot: Any, names: list[str], style: str = "") -> str:
    era = getattr(getattr(shot, "idea", None), "era", None)
    scene = without_names(str(shot.broll.visualIntent), names)
    when = f" Time and place: {without_names(str(era), names)}." if era else ""
    return (f"{style.strip() or STYLE}, 16:9 landscape. Scene: {scene}.{when} "
            "Tell it through the place, the light and the objects; any people are anonymous figures seen from behind, "
            "from afar or in silhouette, their faces never visible, and nobody resembles a real person. Clearly a "
            "drawing, never a photograph. No violence, no injuries, no text, no letters, no numbers, no flags with "
            "writing, no logos, no watermarks.")


class Allowance:
    """How many drawings this video still gets, and where: `max_por_video` (12), `separacion_segundos` (20) between
    two. The fill-in works on several shots at once: a place is taken before drawing and given back if it fails."""

    def __init__(self, cfg: dict[str, Any], taken: list[float] | None = None) -> None:
        self.active = bool(cfg.get("activo", False))
        self.most = int(cfg.get("max_por_video", 12))
        self.apart = float(cfg.get("separacion_segundos", 20))
        self._at: list[float] = list(taken or [])
        self._lock = threading.Lock()

    def take(self, at: float) -> bool:
        with self._lock:
            if not self.active or len(self._at) >= self.most or any(abs(at - x) < self.apart for x in self._at):
                return False
            self._at.append(at)
            return True

    def give_back(self, at: float) -> None:
        with self._lock:
            if at in self._at:
                self._at.remove(at)
