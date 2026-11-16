# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Board art from a product page render, for kits without design files
(Gerbers): cut the board out of the render and scale it by a header whose
pitch is 0.1 inch.

    py tools/pp_web/boards/render_art.py <render.png> <out.png> \\
        --box X0,Y0,X1,Y1 --header XFIRST,XLAST,PINS [--px-mm 10] \\
        [--part NAME:X,Y ...]

--box: the board in render pixels; --header: the centres of the first and
last pin of one header row and its pin count. Prints the board's size in
mm and each --part's position in board mm (origin bottom-left, y up), for
board.json. Microchip's product pages serve their images at ".xl.png"
(1024 px wide) beside the ".m.png" they show.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image

PITCH_MM = 2.54


def render_art(src: Path, out: Path, box: tuple[int, int, int, int],
               header: tuple[float, float, int], px_mm_out: int = 10,
               parts: dict[str, tuple[float, float]] | None = None) -> dict:
    first, last, pins = header
    px_mm = (last - first) / (pins - 1) / PITCH_MM
    w = round((box[2] - box[0]) / px_mm, 1)
    h = round((box[3] - box[1]) / px_mm, 1)
    # Keep transparency: product renders are cut out (holes, corners)
    img = Image.open(src).convert("RGBA").crop(box)
    img = img.resize((round(w * px_mm_out), round(h * px_mm_out)),
                     Image.LANCZOS)
    img.save(out)
    at = {name: (round((x - box[0]) / px_mm, 1),
                 round((box[3] - y) / px_mm, 1))
          for name, (x, y) in (parts or {}).items()}
    return {"size_mm": [w, h], "px": list(img.size), "parts": at}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("render")
    ap.add_argument("out")
    ap.add_argument("--box", required=True)
    ap.add_argument("--header", required=True)
    ap.add_argument("--px-mm", type=int, default=10)
    ap.add_argument("--part", action="append", default=[])
    args = ap.parse_args(argv)
    box = tuple(int(v) for v in args.box.split(","))
    a, b, n = args.header.split(",")
    parts = {}
    for p in args.part:
        name, _, xy = p.partition(":")
        x, y = xy.split(",")
        parts[name] = (float(x), float(y))
    res = render_art(Path(args.render), Path(args.out), box,
                     (float(a), float(b), int(n)), args.px_mm, parts)
    print(f"{args.out}: {res['px'][0]} x {res['px'][1]} px, "
          f"{res['size_mm'][0]} x {res['size_mm'][1]} mm")
    for name, xy in res["parts"].items():
        print(f"{name}: at_mm {list(xy)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
