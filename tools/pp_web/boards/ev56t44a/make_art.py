"""The PIC32CZ CA70 Curiosity Ultra's board image from its user guide figure
(no Gerbers are published): crop to the board, remove the callout circles,
scale to 20 px/mm."""
import cv2
import numpy as np
from PIL import Image

src = np.array(Image.open('C:/pp/wt/m7-scratch/ca/p-001.png').convert('RGB'))[:, :, ::-1].copy()
circles = [(262, 265), (303, 388), (535, 323), (437, 427), (365, 560), (283, 598),
           (173, 680), (265, 865), (362, 885), (530, 950), (502, 648), (604, 648)]
mask = np.zeros(src.shape[:2], np.uint8)
for x, y in circles:
    cv2.circle(mask, (x, y), 33, 255, -1)
out = cv2.inpaint(src, mask, 3, cv2.INPAINT_NS)
cv2.circle(out, (437, 427), 36, (24, 24, 24), -1)
x0, y0, x1, y1 = 111, 97, 714, 1000
crop = out[y0:y1, x0:x1]
big = cv2.resize(crop, (1800, 2700), interpolation=cv2.INTER_CUBIC)
cv2.imwrite('C:/pp/wt/m7-repo/tools/pp_web/boards/ev56t44a/top.png', big)
small = cv2.resize(crop, (600, 900))
cv2.imwrite('C:/pp/wt/m7-scratch/ca/art-small.png', small)
