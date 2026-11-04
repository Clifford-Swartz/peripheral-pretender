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
    ap.add_argument("--unit", default="mm")
    ap.add_argument("--crop", help="x,y,w,h of the board in Gerber mm (y up, "
                                   "x,y its lower left corner): a release "
                                   "whose layers all carry a drawing frame")
    ap.add_argument("--no-outline", action="store_true",
                    help="leave the mechanical layer out: board edges with "
                         "cut-outs clip wedges out of the render; pass --edge")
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
        from PIL import Image

        x, y, w, h = (float(v) for v in args.crop.split(","))
        left, low, _, high = (float(v) / k for v in edge.split(","))
        left, top = left, low + high    # the SVG's y runs up from its origin
        im = Image.open(args.out)
        px = im.size[0] / mm
        box = (round((x - left) * px), round((top - y - h) * px))
        im.crop((*box, box[0] + round(w * 20), box[1] + round(h * 20))).save(
            args.out)
        mm = w
    print(f"{args.out}: {mm:g} mm wide")


if __name__ == "__main__":
    main()
