"""Layer 2, composition and colour, measured with plain numpy (no model, no download).

Everything is measured on the reduced work copy (at most 1024 px). What is measured:

  saliency       a "where does the eye go" map (spectral residual: the parts of the picture that break its
                 usual pattern). It gives the focal point (focus_x, focus_y), how concentrated the attention is
                 (concentration), and a box around the main subject (subject_box, as shares of the width/height).
  placement      is the focal point on a rule-of-thirds power point, on a thirds line, or centred?
  balance        is the visual weight spread left and right, or piled on one side?
  separation     is the subject sharper than the background (natural depth of field)?
  tilt           how far the strongest nearly-horizontal or nearly-vertical lines are from level (degrees)
  colours        saturation, colourfulness, hue harmony and colour cast
  clutter        how much fine detail the background has

These are heuristics for "looks balanced and clean", not taste. scoring.py turns them into scores and words.
"""
from __future__ import annotations

import numpy as np
from PIL import Image

SAL_SIDE = 128
SUBJECT_SHARE = 0.15          # the most salient 15% of the picture counts as "the subject"
TILT_WINDOW = 10.0            # lines within this many degrees of level count as "meant to be level"
MIN_LINE_SHARE = 0.20         # that share of the strong edges must be level-ish before a horizon is trusted


def _shrink(rgb: np.ndarray, side: int) -> np.ndarray:
    img = Image.fromarray(rgb)
    img.thumbnail((side, side), Image.BILINEAR)
    return np.asarray(img)


def _box3(a: np.ndarray) -> np.ndarray:
    p = np.pad(a, 1, mode="edge")
    h, w = a.shape
    return sum(p[i:i + h, j:j + w] for i in range(3) for j in range(3)) / 9.0


def _blur(a: np.ndarray, sigma: float) -> np.ndarray:
    radius = max(1, int(3 * sigma))
    taps = np.exp(-(np.arange(-radius, radius + 1) ** 2) / (2 * sigma * sigma))
    taps /= taps.sum()
    out = a
    for axis in (0, 1):
        padded = np.pad(out, [(radius, radius) if i == axis else (0, 0) for i in range(2)], mode="edge")
        n = out.shape[axis]
        out = sum(t * np.take(padded, np.arange(i, i + n), axis=axis) for i, t in enumerate(taps))
    return out


def saliency_map(small_rgb: np.ndarray) -> np.ndarray:
    """Spectral-residual saliency on a small picture; returns a map that sums to 1."""
    r, g, b = (small_rgb[..., i].astype(np.float64) for i in range(3))
    total = np.zeros(r.shape)
    for channel in (0.299 * r + 0.587 * g + 0.114 * b, r - g, b - (r + g) / 2):
        spectrum = np.fft.fft2(channel)
        log_amp = np.log(np.abs(spectrum) + 1e-8)
        residual = log_amp - _box3(log_amp)
        total += np.abs(np.fft.ifft2(np.exp(residual + 1j * np.angle(spectrum)))) ** 2
    sal = _blur(total, 2.0)
    sal -= sal.min()
    return sal / sal.sum() if sal.sum() > 0 else np.full(sal.shape, 1.0 / sal.size)


def _resize_mean(a: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    return np.asarray(Image.fromarray(a.astype(np.float32), mode="F").resize((shape[1], shape[0]), Image.BOX))


def _weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    order = np.argsort(values)
    cumulative = np.cumsum(weights[order])
    return float(values[order][np.searchsorted(cumulative, cumulative[-1] / 2)])


def _tilt(gray: np.ndarray) -> tuple[float | None, float]:
    """(degrees off level of the dominant nearly-level line direction, share of strong edges that are nearly level)."""
    gy, gx = np.gradient(_blur(gray, 2.0))                                         # smooth so stair-stepped edges give true angles
    mag = np.hypot(gx, gy)
    strong = mag >= np.percentile(mag, 93)
    if strong.sum() < 50:
        return None, 0.0
    weight = mag[strong]
    edge_angle = np.degrees(np.arctan2(gy[strong], gx[strong])) - 90.0           # direction ALONG the edge
    best: tuple[float, float] | None = None
    for turn in (0.0, 90.0):                                                       # level lines, then upright lines
        offset = (edge_angle - turn + 90.0) % 180.0 - 90.0
        near = np.abs(offset) < TILT_WINDOW
        share = float(weight[near].sum() / weight.sum())
        if share >= MIN_LINE_SHARE and (best is None or share > best[1]):
            best = (_weighted_median(offset[near], weight[near]), share)
    return (best[0], best[1]) if best else (None, float(0.0))


def _hue_stats(small_rgb: np.ndarray) -> dict[str, float | None]:
    hsv = np.asarray(Image.fromarray(small_rgb).convert("HSV"), dtype=np.float64) / 255.0
    hue, sat, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    rgb = small_rgb.astype(np.float64)
    rg = rgb[..., 0] - rgb[..., 1]
    yb = 0.5 * (rgb[..., 0] + rgb[..., 1]) - rgb[..., 2]
    colourfulness = float(np.hypot(rg.std(), yb.std()) + 0.3 * np.hypot(rg.mean(), yb.mean()))
    means = rgb.reshape(-1, 3).mean(axis=0)
    cast = float((means.max() - means.min()) / max(means.max(), 1.0))
    weight = (sat * val) * (sat > 0.2) * (val > 0.2)
    harmony: float | None = None
    if weight.sum() / weight.size > 0.02:
        hist = np.bincount((hue * 36).astype(int).reshape(-1) % 36, weights=weight.reshape(-1), minlength=36)
        hist = hist / hist.sum()
        arc = max(float(sum(hist[(i + k) % 36] for k in range(6))) for i in range(36))                   # 60 degree arc
        pair = max(float(sum(hist[(i + k) % 36] + hist[(i + 18 + k) % 36] for k in range(-1, 3))) for i in range(36))
        harmony = max(arc, min(pair, 1.0))
    return {"sat_mean": float(sat.mean()), "colourfulness": colourfulness, "cast": cast, "harmony": harmony}


def measure_array(rgb: np.ndarray) -> dict[str, float | list | None]:
    """Composition and colour numbers for a picture already in memory (uint8 RGB, at most 1024 px)."""
    small = _shrink(rgb, SAL_SIDE)
    sal = saliency_map(small)
    sh, sw = sal.shape
    ys, xs = np.mgrid[0:sh, 0:sw]
    flat = np.sort(sal.ravel())[::-1]
    concentration = float(flat[: max(1, int(flat.size * 0.10))].sum())
    mask = sal >= np.percentile(sal, 100 * (1 - SUBJECT_SHARE))
    top = sal * mask                                           # the centre of the subject, not of the whole map
    fx, fy = float((top * (xs + 0.5)).sum() / top.sum() / sw), float((top * (ys + 0.5)).sum() / top.sum() / sh)
    px, py = xs[mask] / sw, ys[mask] / sh
    box = [round(float(np.percentile(px, 3)), 3), round(float(np.percentile(py, 3)), 3),
           round(float(np.percentile(px, 97)) + 1 / sw, 3), round(float(np.percentile(py, 97)) + 1 / sh, 3)]

    gray = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]).astype(np.float32)
    gy, gx = np.gradient(gray)
    mag = _resize_mean(np.hypot(gx, gy), sal.shape)
    lap = _resize_mean(np.abs(-4 * gray[1:-1, 1:-1] + gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:]), sal.shape)
    grey_small = _resize_mean(gray, sal.shape)
    background = ~mask
    ratio = float((lap[mask].mean() + 0.5) / (lap[background].mean() + 0.5))
    contrast = float(abs(grey_small[mask].mean() - grey_small[background].mean()) / 255.0)

    weight = sal + np.abs(grey_small - np.median(grey_small)) / max(np.abs(grey_small - np.median(grey_small)).sum(), 1e-9)
    left, right = float(weight[:, : sw // 2].sum()), float(weight[:, sw - sw // 2:].sum())
    imbalance = abs(left - right) / max(left + right, 1e-9)

    tilt, line_share = _tilt(_resize_mean(gray, (max(2, gray.shape[0] // 2), max(2, gray.shape[1] // 2))))
    stats = _hue_stats(small)
    return {
        "focus_x": round(fx, 3), "focus_y": round(fy, 3), "concentration": round(concentration, 3), "subject_box": box,
        "separation_ratio": round(ratio, 3), "luminance_contrast": round(contrast, 3), "imbalance": round(imbalance, 3),
        "tilt_degrees": None if tilt is None else round(tilt, 2), "line_share": round(line_share, 3),
        "sat_mean": round(stats["sat_mean"], 3), "colourfulness": round(stats["colourfulness"], 2),
        "cast": round(stats["cast"], 3), "harmony": None if stats["harmony"] is None else round(stats["harmony"], 3),
        "background_detail": round(float(mag[background].mean()), 3),
    }
