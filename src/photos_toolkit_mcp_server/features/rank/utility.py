"""Is this picture a utility capture (screenshot, document, receipt, sign page) rather than a photo?

Utility pictures are listed but ranked last, so clutter does not win by accident. Nothing is deleted.

  screenshot  the same clues the screenshot cropper uses (file name, phone-screen shape and width, PNG, no camera data)
  document    a mostly light, colourless page whose dark pixels form evenly spaced rows (lines of text)
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from ..edit import identify

DOCUMENT_LIGHT_SHARE = 0.5
DOCUMENT_MAX_SAT = 0.12
DOCUMENT_INK = (0.01, 0.30)
DOCUMENT_BANDING = 0.30


def _banding(ink_rows: np.ndarray) -> float:
    """How regular the rows of dark pixels are (0 = not at all): the best self-similarity at a text-line distance."""
    profile = ink_rows - ink_rows.mean()
    if profile.std() < 1e-6:
        return 0.0
    auto = np.correlate(profile, profile, mode="full")[profile.size - 1:]
    auto = auto / auto[0]
    lo, hi = 5, min(80, profile.size // 3)
    return float(auto[lo:hi].max()) if hi > lo else 0.0


def document_look(rgb: np.ndarray) -> dict[str, float]:
    small = Image.fromarray(rgb)
    small.thumbnail((512, 512), Image.BILINEAR)
    hsv = np.asarray(small.convert("HSV"), dtype=np.float64) / 255.0
    gray = np.asarray(small.convert("L"), dtype=np.float64)
    light = float(((gray > 185) & (hsv[..., 1] < 0.15)).mean())
    ink = float((gray < 110).mean())
    return {"light_share": round(light, 3), "ink_share": round(ink, 3), "sat_mean": round(float(hsv[..., 1].mean()), 3),
            "banding": round(_banding((gray < 120).mean(axis=1)), 3)}


def measure(path: Path, width: int, height: int, fmt: str, rgb: np.ndarray) -> dict:
    """{'kind': 'screenshot' | 'document' | None, 'why': str | None, plus the document numbers}."""
    names = [path.name]
    verdict = identify.shape_clues(names, width, height, fmt)
    says_name = any(identify.NAME_SAYS_SCREENSHOT.search(n) for n in names)
    if identify.is_worth_opening(names, width, height):
        flags = identify.read_exif_flags(path)
        if flags is not None:
            verdict = identify.add_exif_clues(verdict, flags) or identify.Verdict(0.0)
    metrics: dict = document_look(rgb)
    kind, why = None, None
    if says_name or verdict.score >= identify.DEFAULT_MIN_SCORE:
        kind, why = "screenshot", "; ".join(verdict.reasons) or "the file name says screenshot"
    elif (metrics["light_share"] >= DOCUMENT_LIGHT_SHARE and metrics["sat_mean"] <= DOCUMENT_MAX_SAT
          and DOCUMENT_INK[0] <= metrics["ink_share"] <= DOCUMENT_INK[1] and metrics["banding"] >= DOCUMENT_BANDING):
        kind, why = "document", "a light, colourless page with evenly spaced lines of dark marks, like text"
    return {"kind": kind, "why": why, **metrics}
