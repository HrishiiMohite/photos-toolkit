"""Reading a photo ONCE and measuring every layer that is still needed."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ...core.imaging import load_image, register_heif
from ...core.aesthetic import AestheticBackend
from ...core.faces import FaceBackend
from . import composition, people, technical, utility

LAYERS = ("technical", "composition", "utility")


def measure_layers(path: Path, needed: set[str], backend: FaceBackend | None = None,
                   aesthetic: AestheticBackend | None = None) -> dict[str, dict]:
    """{layer: raw numbers} for the layers in `needed`. Raises ImageReadError when the photo cannot be read."""
    register_heif()
    loaded = load_image(path, max_side=technical.WORK_SIDE)
    rgb = np.asarray(loaded.image, dtype=np.uint8)
    out: dict[str, dict] = {}
    if "technical" in needed:
        out["technical"] = technical.measure_loaded(path, loaded, rgb)
    if rgb.shape[0] < 24 or rgb.shape[1] < 24:
        needed = needed & {"technical"}
    if "composition" in needed:
        out["composition"] = composition.measure_array(rgb)
    if "utility" in needed:
        out["utility"] = utility.measure(path, loaded.width, loaded.height, loaded.format, rgb)
    if "people" in needed and backend is not None:
        out["people"] = people.measure(rgb, backend)
    if "aesthetic" in needed and aesthetic is not None:
        out["aesthetic"] = {"raw": round(aesthetic.raw_score(loaded.image), 4), "key": aesthetic.key}
    return out
