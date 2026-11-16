# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Board art for the PIC24FJ256GA7 Curiosity (DM240016): no design files
(Gerbers) are published, so the picture is the product page render
(media.microchip.com, 1024 x 682, ".xl.png" of the DM240016 page image),
cut to the board and scaled.

    py tools/pp_web/boards/dm240016/make_art.py <render.xl.png> [out.png]

Scale, measured on the render: J4's 14 header columns (0.1 inch pitch) run
from x 362.5 to 558.75, 15.10 px a pitch, 5.94 px/mm. The board is render
pixels 143-884 x 86-491 (its red), 124.7 x 68.2 mm. The output is 10 px/mm
(board.json "px_per_mm"). to_mm() gives the part positions in board.json.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

PX_MM = (558.75 - 362.5) / 13 / 2.54
BOX = (143, 86, 884, 491)
OUT_PX_MM = 10


def to_mm(x: float, y: float) -> tuple[float, float]:
    """Render pixel to board mm (origin bottom-left, y up)."""
    return (round((x - BOX[0]) / PX_MM, 1), round((BOX[3] - y) / PX_MM, 1))


def size_mm() -> tuple[float, float]:
    return (round((BOX[2] - BOX[0]) / PX_MM, 1),
            round((BOX[3] - BOX[1]) / PX_MM, 1))


def main(argv: list[str]) -> int:
    src = Path(argv[1])
    out = Path(argv[2]) if len(argv) > 2 else Path(__file__).with_name(
        "top.png")
    w, h = size_mm()
    img = Image.open(src).convert("RGB").crop(BOX)
    img = img.resize((round(w * OUT_PX_MM), round(h * OUT_PX_MM)),
                     Image.LANCZOS)
    img.save(out)
    print(f"{out}: {img.size[0]} x {img.size[1]} px, {w} x {h} mm")
    # LED1 (RA8), S1 (RA11): measured on the render
    print("LED1", to_mm(681.2, 410.8), "S1", to_mm(721.0, 456.0))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
