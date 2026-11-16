#
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
"""top.png of the PIC32CK and PIC32CZ Curiosity Ultra kits, from their user
guides: their design packages hold Altium sources and no Gerbers.

Figure 2-1 of the guide is a clean top view cut into strips (pdfimages -png -f
<page> -l <page> ug.pdf strips/s); on the PIC32CK guide the numbered callouts
are drawn over it, on the PIC32CZ guide they are in the picture: --callouts
fills them from the board around them, which leaves those spots blurred. The
PIC32CK's figure is stretched by a little more in y than in x, so the scale
comes from the board edges (the outline in the .PcbDoc), measured on the figure:

    py make_art.py <strips folder> <out.png> W,H  x0,px0 x1,px1  y0,py0 y1,py1
                   [--callouts]

W,H: the board in mm. x and y: positions in mm from the bottom left, and where
they are on the stacked strips.
"""
import glob
import sys

import numpy as np
from PIL import Image
from scipy import ndimage

PX_PER_MM = 20


def fill_callouts(full: Image.Image) -> Image.Image:
    """Paint out white boxes 40 px tall with a black frame: nearest board
    pixel, smoothed. The GFX connector's white parts are taller and stay."""
    a = np.array(full)
    labels, _ = ndimage.label(a.min(axis=2) > 235)
    mask = np.zeros(a.shape[:2], bool)
    for i, s in enumerate(ndimage.find_objects(labels), 1):
        h, w = s[0].stop - s[0].start, s[1].stop - s[1].start
        if (38 <= h <= 42 and 40 <= w <= 63 and
                (labels[s] == i).sum() > 0.75 * h * w):
            mask[s] = True
    mask = ndimage.binary_dilation(mask, iterations=7)
    near = ndimage.distance_transform_edt(mask, return_distances=False,
                                          return_indices=True)
    filled = a[tuple(near)]
    soft = ndimage.gaussian_filter(filled.astype(float), (3, 3, 0))
    a[mask] = soft[mask].astype(np.uint8)
    return Image.fromarray(a)


def main() -> None:
    callouts = "--callouts" in sys.argv
    args = [a for a in sys.argv if a != "--callouts"]
    strips, out, size, x0, x1, y0, y1 = args[1:8]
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
    if callouts:
        full = fill_callouts(full)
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
