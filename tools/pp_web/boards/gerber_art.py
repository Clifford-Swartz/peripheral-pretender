# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A kit's board image from its Gerbers, at 20 px/mm:

    py tools/pp_web/boards/gerber_art.py <folder with Gerbers> top.png \\
        --mask "#0a3f9c" --palette blue

Copies the layers tracespace needs under short names (it dislikes spaces),
renders, recolours with recolor_board.py and rasterizes with resvg-js. The
board edge is the render's viewBox unless --edge says otherwise. PP_RENDER is
a folder with tracespace and resvg-js in node_modules, and rast.js.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
RENDER = Path(os.environ.get("PP_RENDER", "C:/pp/trial-avr/work/render"))
LAYERS = ("GTL", "GBL", "GTS", "GBS", "GTO", "GBO", "GTP", "GBP", "GM1", "GKO")


def gather(src: Path, out: Path) -> list[Path]:
    """The board's layers, and its drill files, under short names."""
    files = []
    for path in sorted(src.rglob("*")):
        ext = path.suffix.upper().lstrip(".")
        drill = re.search(r"(RoundHoles|SlotHoles)", path.name)
        if ext in LAYERS or (drill and ext == "TXT") or ext in ("DRL", "DRR"):
            dst = out / f"b{'_' + drill[1] if drill else ''}.{path.suffix[1:]}"
            shutil.copy(path, dst)
            files.append(dst)
    if not any(f.suffix.upper() == ".GTL" for f in files):
        raise SystemExit(f"no top copper under {src}")
    return files


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("src", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--mask", default="#a8101a")
    ap.add_argument("--palette", default="red")
    ap.add_argument("--edge", help="x,y,w,h of the board in SVG units")
    ap.add_argument("--origin", default="0,0",
                    help="with --crop: the board's lower left corner in mm")
    ap.add_argument("--unit", default="mm")
    ap.add_argument("--no-outline", action="store_true",
                    help="leave the mechanical layer out: board edges with "
                         "cut-outs clip wedges out of the render; pass --edge")
    ap.add_argument("--crop", help="W,H of the board in mm from (0,0), or "
                    "x,y,w,h with x,y its lower left corner in Gerber mm (y "
                    "up): newer Microchip releases draw a sheet frame in "
                    "every layer, and resvg panics on a viewBox inside it; "
                    "render the sheet and cut the board out")
    args = ap.parse_args()

    tool = RENDER / "node_modules" / ".bin" / (
        "tracespace.cmd" if os.name == "nt" else "tracespace")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "in").mkdir()
        files = gather(args.src, tmp / "in")
        if args.no_outline:
            files = [f for f in files
                     if f.suffix.upper() not in (".GM1", ".GKO")]
        subprocess.run([str(tool), "-q", "-L", *map(str, files), "-o",
                        str(tmp / "svg")], check=True, shell=os.name == "nt")
        top = next((tmp / "svg").glob("*.top.svg"))
        box = re.search(r'viewBox="([-\d. ]+)"', top.read_text(encoding="utf-8"))
        edge = args.edge or ",".join(box[1].split())
        out_svg = tmp / "out.svg"
        subprocess.run([sys.executable, str(HERE / "recolor_board.py"),
                        str(top), str(out_svg), "--mask", args.mask,
                        "--palette", args.palette, f"--edge={edge}",
                        "--unit", args.unit], check=True)
        k = 1000.0 if args.unit == "mm" else 1000.0 / 25.4
        mm = float(edge.split(",")[2]) / k
        subprocess.run(["node", "rast.js", str(out_svg), str(args.out.resolve()),
                        str(mm)], check=True, cwd=RENDER)
        if args.crop:
            board = [float(v) for v in args.crop.split(",")]
            if len(board) == 2:
                board = [float(v) for v in args.origin.split(",")] + board
            crop(args.out, top.read_text(encoding="utf-8"), edge.split(","),
                 board, k)
            mm = board[-2]
    print(f"{args.out}: {mm:g} mm wide")


def crop(png: Path, svg: str, box: list[str], board: list[float],
         k: float) -> None:
    """Cut the board out of a render of the whole sheet, at 20 px/mm. @board
    is x, y, w, h, with x, y its lower left corner in Gerber mm (--origin):
    the SAM L1x's are all negative."""
    from PIL import Image

    flip = float(re.search(r"translate\(0,([-\d.]+)\)", svg)[1])
    x0, y0 = float(box[0]) / k, float(box[1]) / k
    x, y, w, h = board
    left, upper = (x - x0) * 20, (flip / k - y - h - y0) * 20
    with Image.open(png) as im:
        cut = im.crop((round(left), round(upper), round(left + w * 20),
                       round(upper + h * 20)))
    # A crop that misses the board is the right size and fully transparent
    if cut.mode == "RGBA" and not cut.getchannel("A").getbbox():
        raise SystemExit(f"{png}: nothing at {x},{y}: see --origin")
    cut.save(png)


if __name__ == "__main__":
    main()
