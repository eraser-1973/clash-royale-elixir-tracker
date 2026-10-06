"""Generate synthetic engineering fixtures with OpenCV 4.14.0.

Run from the repository root with the project's pinned environment. The
expected image uses explicit reference operations, never preprocess_roi.
"""

from pathlib import Path

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parent
height, width = 24, 32
y, x = np.indices((height, width))
source = np.empty((height, width, 3), dtype=np.uint8)
source[:, :, 0] = (x * 11 + y * 3) % 256
source[:, :, 1] = (x * 5 + y * 17) % 256
source[:, :, 2] = (x * 19 + y * 7) % 256
source[5:13, 7:21] = (30, 180, 240)
source[15:21, 23:29] = (220, 25, 30)

gray = cv2.cvtColor(source, cv2.COLOR_BGR2GRAY)
blurred = cv2.GaussianBlur(gray, (3, 3), 0)
expected = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(blurred)

for name, image in (("preprocess-input.png", source), ("preprocess-expected.png", expected)):
    encoded, payload = cv2.imencode(".png", image)
    assert encoded
    (ROOT / name).write_bytes(payload.tobytes())
