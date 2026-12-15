"""Layer 1, technical quality: measure a photo's pixel health with plain numpy (no model, no download).

`measure_file` reads a photo once (reduced to at most 1024 px on its long side, so numbers compare across
phones and cameras) and returns a dict of raw numbers. `scoring.py` turns those numbers into scores and words.

What is measured:
  sharp_top / sharp_median  edge detail (variance of the Laplacian) over a 4x4 grid of tiles. sharp_top is the
                            mean of the sharpest quarter of tiles, so a sharp subject on a soft background is fine.
  motion_ratio              how lopsided edge energy is between left-right and up-down (blur from movement is lopsided)
  mean, p1, p99, contrast   brightness of the picture, its darkest/brightest 1%, and the spread of brightness
  clipped_high, crushed_low share of pixels that are pure white / pure black
  noise_sigma               grain in the flattest quarter of the tiles (Immerkaer's method)
  blockiness                JPEG 8x8 block edges (1.0 = none) from a native-size crop; None when it cannot be measured
  width, height, megapixels, aspect
"""
from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np
from PIL import Image

from ...core.imaging import ImageReadError, load_image, register_heif
from ...core.logging import safe_text
from ...core.platform import to_long_path

WORK_SIDE = 1024
GRID = 4
BLOCK_CROP = 512
BLOCK_MAX_PIXELS = 24_000_000
MIN_BLOCK_DETAIL = 2.0                    # average step between neighbouring pixels needed to judge blockiness


def _tiles(a: np.ndarray, grid: int = GRID) -> np.ndarray:
    """Cut a 2-D array into grid x grid tiles: shape (grid, tile_h, grid, tile_w)."""
    h, w = (a.shape[0] // grid) * grid, (a.shape[1] // grid) * grid
    return a[:h, :w].reshape(grid, h // grid, grid, w // grid)


def _laplacian(g: np.ndarray) -> np.ndarray:
    return -4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:]


def sharpness(gray: np.ndarray) -> tuple[float, float, float]:
    """(sharp_top, sharp_median, motion_ratio) for a grey float32 picture."""
    tile_var = _tiles(_laplacian(gray)).var(axis=(1, 3)).ravel()
    ordered = np.sort(tile_var)[::-1]
    top = float(ordered[: max(1, len(ordered) // 4)].mean())
    ex = float(np.mean(np.diff(gray, axis=1) ** 2))
    ey = float(np.mean(np.diff(gray, axis=0) ** 2))
    motion = max(ex, ey) / max(min(ex, ey), 1e-6)
    return top, float(np.median(tile_var)), motion


def noise_sigma(gray: np.ndarray) -> float:
    """Grain estimate (Immerkaer): measured only in the flattest quarter of the tiles so texture is not mistaken for noise."""
    g = gray
    conv = (g[:-2, :-2] - 2 * g[:-2, 1:-1] + g[:-2, 2:] - 2 * g[1:-1, :-2] + 4 * g[1:-1, 1:-1]
            - 2 * g[1:-1, 2:] + g[2:, :-2] - 2 * g[2:, 1:-1] + g[2:, 2:])
    per_tile = np.abs(_tiles(conv)).mean(axis=(1, 3)).ravel()
    flat = np.sort(per_tile)[: max(1, len(per_tile) // 4)]
    return float(np.sqrt(np.pi / 2) * flat.mean() / 6)


def blockiness(gray: np.ndarray) -> float:
    """How much stronger the changes are across 8x8 block borders than inside blocks (1.0 = no block pattern)."""
    ratios = []
    for axis in (1, 0):
        d = np.abs(np.diff(gray, axis=axis))
        idx = np.arange(d.shape[axis])
        edge = (idx % 8) == 7
        along = np.compress(edge, d, axis=axis).mean()
        inside = np.compress(~edge, d, axis=axis).mean()
        if inside < MIN_BLOCK_DETAIL:              # smooth or blurry picture: block edges cannot be told from gentle gradients
            return 1.0
        ratios.append(along / inside)
    return float(np.mean(ratios))


def _native_blockiness(path: Path) -> float | None:
    """Blockiness from a native-size, grid-aligned crop of a JPEG (the reduced work copy would hide the blocks)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with Image.open(to_long_path(path)) as img:
                if (img.format or "").upper() not in ("JPEG", "MPO") or img.width * img.height > BLOCK_MAX_PIXELS:
                    return None
                img.load()
                side = min(BLOCK_CROP, (img.width // 8) * 8, (img.height // 8) * 8)
                if side < 64:
                    return None
                left, top = ((img.width - side) // 16) * 8, ((img.height - side) // 16) * 8
                crop = np.asarray(img.convert("L").crop((left, top, left + side, top + side)), dtype=np.float32)
        return blockiness(crop)
    except Exception:
        return None


def measure_array(rgb: np.ndarray, width: int, height: int) -> dict[str, float | None]:
    """Measure a picture already in memory (rgb uint8, at most WORK_SIDE px). width/height are the real size."""
    gray = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]).astype(np.float32)
    top, median, motion = sharpness(gray)
    p1, p99 = np.percentile(gray, (1, 99))
    return {
        "width": int(width), "height": int(height),
        "megapixels": round(width * height / 1_000_000, 3),
        "aspect": round(max(width, height) / max(min(width, height), 1), 3),
        "sharp_top": round(top, 3), "sharp_median": round(median, 3), "motion_ratio": round(motion, 3),
        "mean": round(float(gray.mean()), 2), "p1": round(float(p1), 1), "p99": round(float(p99), 1),
        "contrast": round(float(gray.std()), 2),
        "clipped_high": round(float((gray >= 250).mean()) * 100, 3),
        "crushed_low": round(float((gray <= 5).mean()) * 100, 3),
        "noise_sigma": round(noise_sigma(gray), 3),
        "blockiness": None,
    }


def measure_loaded(path: Path, loaded, rgb: np.ndarray) -> dict[str, float | None]:
    """Technical numbers for a photo already read (`loaded` from load_image, `rgb` its pixels as uint8)."""
    if min(rgb.shape[:2]) < 24:
        raise ImageReadError(f"'{safe_text(path.name)}' is too small to measure")
    metrics = measure_array(rgb, loaded.width, loaded.height)
    if loaded.format == "JPEG":
        block = _native_blockiness(path)
        metrics["blockiness"] = None if block is None else round(block, 3)
    return metrics


def measure_file(path: Path) -> dict[str, float | None]:
    """Read a photo and measure it. Raises ImageReadError when it cannot be read."""
    register_heif()
    loaded = load_image(path, max_side=WORK_SIDE)
    return measure_loaded(path, loaded, np.asarray(loaded.image, dtype=np.uint8))
