"""Textura de papel arrugado del tema «recortes» (remotion/data/papel-recortes.jpg): manchas suaves a varias escalas y
unos pliegues tenues. Determinista (semilla fija); se genera una vez y va en git (≈ 300 KB).

    python3 scripts/atlas/papel_recortes.py
"""

from __future__ import annotations

import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

W, H = 1920, 1080
OUT = Path(__file__).resolve().parents[2] / "remotion" / "data" / "papel-recortes.jpg"


def blotches(rng: random.Random, cell: int, blur: float, amount: int) -> Image.Image:
    small = Image.new("L", (W // cell + 2, H // cell + 2))
    small.putdata([128 + rng.randint(-amount, amount) for _ in range(small.width * small.height)])
    return small.resize((W + 2 * cell, H + 2 * cell), Image.BICUBIC).crop((cell, cell, W + cell, H + cell)).filter(
        ImageFilter.GaussianBlur(blur))


def main() -> None:
    rng = random.Random(1867)
    base = Image.new("L", (W, H), 128)
    for cell, blur, amount in ((240, 60, 26), (80, 18, 14), (16, 3, 8), (3, 0.6, 10)):
        base = ImageChops.add(base, blotches(rng, cell, blur, amount), scale=1, offset=-128)
    creases = Image.new("L", (W, H), 128)
    draw = ImageDraw.Draw(creases)
    for _ in range(9):                                   # pliegues: una línea clara junto a una oscura
        x0, y0 = rng.randint(-200, W), rng.randint(-200, H)
        x1, y1 = x0 + rng.randint(-900, 900), y0 + rng.randint(300, 1100)
        draw.line((x0, y0, x1, y1), fill=150, width=3)
        draw.line((x0 + 3, y0, x1 + 3, y1), fill=108, width=2)
    base = ImageChops.add(base, creases.filter(ImageFilter.GaussianBlur(2.2)), scale=1, offset=-128)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    base.save(OUT, quality=82)
    print(OUT, OUT.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
