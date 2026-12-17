"""The people layer: faces in a picture, are their eyes open, are they smiling, are they cut off by the frame."""
from __future__ import annotations

import numpy as np

from ...core.faces import FaceBackend


def measure(rgb: np.ndarray, backend: FaceBackend) -> dict:
    """{faces: [{box, area, blink, smile, jaw}]}. `area` is the share of the picture the face covers (0-1)."""
    faces = []
    for f in backend.detect(rgb):
        x0, y0, x1, y1 = f.box
        inside = max(0.0, min(x1, 1.0) - max(x0, 0.0)) * max(0.0, min(y1, 1.0) - max(y0, 0.0))
        faces.append({"box": [round(v, 4) for v in f.box], "area": round(inside, 5), "blink": round(f.blink, 3),
                      "smile": round(f.smile, 3), "jaw": round(f.jaw_open, 3)})
    return {"faces": faces}
