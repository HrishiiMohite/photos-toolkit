"""Turning raw measurements into scores (0-100) and plain-words reasons.

Weights inside the technical layer (sum 100): sharpness 40, exposure 25, noise 15, resolution 10, contrast 10.
The numbers below are starting points. Stage R9 tunes them on real photos; the tests only fix the ORDER
(blurry < sharp, dark < well lit, noisy < clean ...), not exact values.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from .models import TechnicalParts

ALGO_VERSION = 1
WEIGHTS = {"sharpness": 40, "exposure": 25, "noise": 15, "resolution": 10, "contrast": 10}
RELATIVE_MIN_PHOTOS = 20          # compare sharpness with the rest of the folder only when there are enough photos
RELATIVE_SHARE = 0.4              # how much of the sharpness part comes from that comparison


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def fraction_below(value: float, population: Sequence[float]) -> float:
    """Where `value` stands among `population`, 0-100 (50 = in the middle)."""
    if not len(population):
        return 50.0
    arr = np.asarray(population, dtype=float)
    return float(((arr < value).sum() + 0.5 * (arr == value).sum()) / len(arr) * 100)


def motion_factor(motion_ratio: float) -> float:
    """1.0 for ordinary pictures; falls to 0 as edges become very lopsided (blur from movement keeps edges
    across the movement sharp, so plain edge detail alone would call such a photo sharp)."""
    return _clamp(1 - (math.log2(max(motion_ratio, 1.0)) - 2) / 3, 0.0, 1.0)


def absolute_sharpness(metrics: dict) -> float:
    detail = _clamp((math.log10(max(metrics["sharp_top"], 0.0) + 1) - 0.7) / (2.6 - 0.7) * 100)
    return detail * motion_factor(metrics["motion_ratio"])


def sharpness_part(metrics: dict, population: Sequence[float] | None = None) -> float:
    absolute = absolute_sharpness(metrics)
    if population is not None and len(population) >= RELATIVE_MIN_PHOTOS:
        return (1 - RELATIVE_SHARE) * absolute + RELATIVE_SHARE * fraction_below(metrics["sharp_top"], population)
    return absolute


def exposure_part(metrics: dict) -> float:
    penalty = min(metrics["clipped_high"], 20) * 2.5 + min(metrics["crushed_low"], 25) * 1.6
    penalty += _clamp(abs(metrics["mean"] - 118) - 45, 0, 60) * 0.5             # far too dark or too bright overall
    penalty += _clamp(130 - (metrics["p99"] - metrics["p1"]), 0, 130) * 0.2     # flat, washed-out tones
    return _clamp(100 - penalty)


def noise_part(metrics: dict) -> float:
    grain = _clamp((8.0 - metrics["noise_sigma"]) / (8.0 - 1.5) * 100)
    block = metrics.get("blockiness")
    blocks = 100.0 if block is None else _clamp((1.6 - block) / (1.6 - 1.08) * 100)
    return min(grain, blocks)


def resolution_part(metrics: dict) -> float:
    mp = max(metrics["megapixels"], 0.001)
    return _clamp(math.log2(mp / 0.3) / math.log2(20 / 0.3) * 100)


def contrast_part(metrics: dict) -> float:
    return _clamp((metrics["contrast"] - 20) / (60 - 20) * 100)


def technical_parts(metrics: dict, population: Sequence[float] | None = None) -> TechnicalParts:
    return TechnicalParts(
        sharpness=round(sharpness_part(metrics, population), 1), exposure=round(exposure_part(metrics), 1),
        noise=round(noise_part(metrics), 1), resolution=round(resolution_part(metrics), 1),
        contrast=round(contrast_part(metrics), 1),
    )


def technical_score(parts: TechnicalParts) -> float:
    total = sum(getattr(parts, name) * weight for name, weight in WEIGHTS.items())
    return round(total / sum(WEIGHTS.values()), 1)


def describe(metrics: dict, parts: TechnicalParts) -> tuple[list[str], list[str]]:
    """(flags, reasons): short problem labels, and sentences about both the good and the bad."""
    flags: list[str] = []
    reasons: list[str] = []
    absolute = absolute_sharpness(metrics)
    moving = metrics["motion_ratio"] > 4
    if absolute < 30:
        flags.append("blurry (looks like motion blur)" if moving else "blurry")
        reasons.append("Blurry: " + ("detail is smeared in one direction, which looks like movement." if moving
                                     else "the picture has very little fine detail."))
    elif absolute < 50:
        flags.append("soft (looks like motion blur)" if moving else "soft")
        reasons.append("A little soft: " + ("detail is smeared in one direction." if moving else "fine detail is weak."))
    elif parts.sharpness >= 70:
        reasons.append("Sharp, with crisp detail.")
    if metrics["mean"] < 60:
        flags.append("too dark")
        reasons.append("Too dark overall.")
    elif metrics["mean"] > 200:
        flags.append("too bright")
        reasons.append("Too bright overall.")
    if metrics["clipped_high"] > 5:
        flags.append("highlights blown out")
        reasons.append(f"Highlights are blown out ({metrics['clipped_high']:.0f}% pure white).")
    if metrics["crushed_low"] > 20 and metrics["mean"] >= 60:
        flags.append("shadows crushed")
        reasons.append(f"Shadows are crushed ({metrics['crushed_low']:.0f}% pure black).")
    if parts.exposure >= 80 and "too dark" not in flags and "too bright" not in flags:
        reasons.append("Well exposed.")
    if metrics["noise_sigma"] > 5:
        flags.append("grainy")
        reasons.append("Grainy: visible sensor noise.")
    if metrics.get("blockiness") is not None and metrics["blockiness"] > 1.25:
        flags.append("compression blocks")
        reasons.append("Shows blocky JPEG compression.")
    if metrics["megapixels"] < 0.3:
        flags.append("very small")
        reasons.append("Very small picture (under 0.3 megapixels).")
    elif metrics["megapixels"] < 1:
        flags.append("low resolution")
        reasons.append("Low resolution (under 1 megapixel).")
    elif metrics["megapixels"] >= 8:
        reasons.append("High resolution.")
    if parts.contrast < 25:
        flags.append("flat")
        reasons.append("Flat, low contrast.")
    return flags, reasons
