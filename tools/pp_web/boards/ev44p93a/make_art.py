#
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
"""top.png of the PIC32CK and PIC32CZ Curiosity Ultra kits, from their user
guides: their design packages hold Altium sources and no Gerbers.

Figure 2-1 of the guide is a clean top view cut into strips (pdfimages -png -f
<page> -l <page> ug.pdf strips/s); the numbered callouts are drawn over it. The
figure is stretched by a little more in y than in x, so the scale comes from
parts whose positions are in the .PcbDoc, measured on the figure by hand:

    py make_art.py <strips folder> <out.png> W,H  x0,px0 x1,px1  y0,py0 y1,py1

W,H: the board in mm. x and y: part positions in mm from the bottom left, and
where those parts are on the stacked strips.
"""
import glob
import sys

from PIL import Image

PX_PER_MM = 20


def main() -> None:
    strips, out, size, x0, x1, y0, y1 = sys.argv[1:8]
    w, h = (float(v) for v in size.split(","))
    (xa, pa), (xb, pb) = (tuple(map(float, v.split(","))) for v in (x0, x1))
    (ya, qa), (yb, qb) = (tuple(map(float, v.split(","))) for v in (y0, y1))
    parts = [Image.open(f).convert("RGB")
             for f in sorted(glob.glob(strips + "/s-*.png"))]
    width = max(p.size[0] for p in parts)       # one strip may be 1 px less
    full = Image.new("RGB", (width, sum(p.size[1] for p in parts)), "white")
    y = 0
    for p in parts:
        full.paste(p, (0, y))
        y += p.size[1]
    sx = (pb - pa) / (xb - xa)
    sy = (qb - qa) / (yb - ya)
    box = (pa - xa * sx, qa + (h - ya) * sy,
           pa + (w - xa) * sx, qa - ya * sy)
    print(f"{sx:.3f} x {-sy:.3f} px/mm, box {[round(v, 1) for v in box]}")
    top = full.resize((round(w * PX_PER_MM), round(h * PX_PER_MM)),
                      Image.Resampling.LANCZOS, box=box)
    top.save(out, optimize=True)


if __name__ == "__main__":
    main()
