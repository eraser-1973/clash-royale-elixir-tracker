"""Regenerate ONLY the binary synthetic engineering fixture, never annotations.

Run with the repository venv Python. Requires the already installed NumPy/OpenCV.
The independently authored JSON manifest is edited separately and its NPZ and
template hashes must be reviewed after regeneration. No Vision algorithm runs.
"""

from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np


def main():
    root = Path(__file__).resolve().parent
    patches = [np.random.default_rng(81 + i).integers(40, 230, (12, 12), dtype=np.uint8)
               for i in range(8)]
    frames = np.zeros((14, 720, 1280, 3), dtype=np.uint8)
    frames[1:4, 180:192, 180:192] = patches[0][..., None]
    frames[7:, 380:392, 680:692] = patches[1][..., None]
    resources = {}
    for i, patch in enumerate(patches, 1):
        ok, png = cv2.imencode(".png", patch)
        if not ok:
            raise RuntimeError("PNG encoding failed")
        resources[f"template_card_{i:02}"] = png
        print(f"card_{i:02}.png {sha256(png.tobytes()).hexdigest()}")
    target = root / "short-sequence.npz"
    if target.is_symlink():
        raise ValueError("fixture must be a regular file")
    np.savez_compressed(target, frames=frames,
                        captures_ns=np.arange(14, dtype=np.int64) * 40_000_000,
                        source_sequences=np.arange(14, dtype=np.int64), **resources)
    print(f"npz {sha256(target.read_bytes()).hexdigest()}")
    print(f"OpenCV {cv2.__version__}; NumPy {np.__version__}")


if __name__ == "__main__":
    main()
