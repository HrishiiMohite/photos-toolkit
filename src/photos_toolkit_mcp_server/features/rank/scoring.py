"""Turning raw measurements into scores (0-100) and plain-words reasons.

Weights inside the technical layer (sum 100): sharpness 40, exposure 25, noise 15, resolution 10, contrast 10.
The numbers below are starting points. Stage R9 tunes them on real photos; the tests only fix the ORDER
(blurry < sharp, dark < well lit, noisy < clean ...), not exact values.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from .models import CompositionParts, TechnicalParts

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


# =====================================================================
# Layer 2: composition and colour
# =====================================================================

COMPOSITION_WEIGHTS = {"placement": 25, "balance": 10, "subject": 30, "horizon": 15, "colour": 15, "clutter": 5}
LAYER_VERSIONS = {"technical": ALGO_VERSION, "composition": 1, "utility": 1, "people": 1, "aesthetic": 1}
# Until goal presets arrive (stage R4) the layers are mixed with fixed shares, and utility pictures are capped.
LAYER_MIX = {"technical": 60, "composition": 40}
UTILITY_CAP = 25.0
WEAK_FOCUS = 0.15              # concentration at or below this: no clear subject, so placement/balance are not judged


def _scale(value: float, low: float, high: float) -> float:
    """0..1: 0 at `low`, 1 at `high`."""
    return _clamp((value - low) / (high - low), 0.0, 1.0)


def _placement(m: dict) -> float:
    x, y = m["focus_x"], m["focus_y"]
    powers = [(a, b) for a in (1 / 3, 2 / 3) for b in (1 / 3, 2 / 3)]
    near_power = 1 - min(math.hypot(x - a, y - b) for a, b in powers) / 0.22
    near_centre = 1 - math.hypot(x - 0.5, y - 0.5) / 0.18
    near_line = 0.85 * (1 - min(abs(x - 1 / 3), abs(x - 2 / 3)) / 0.12)
    fit = _clamp(max(near_power, near_centre, near_line, 0.0), 0.0, 1.0) * 100
    clear = _scale(m["concentration"], WEAK_FOCUS, 0.55)
    return 70 + (fit - 70) * clear                      # no clear subject: neutral 70


def _balance(m: dict, placement: float) -> float:
    part = 100 * (1 - _clamp(m["imbalance"] / 0.8, 0.0, 1.0))
    return max(part, 60.0) if placement >= 85 else part      # a subject on a third is off-centre on purpose


def _subject(m: dict) -> float:
    clear = _scale(m["concentration"], WEAK_FOCUS, 0.55)
    depth = _scale(math.log2(max(m["separation_ratio"], 1e-3)), 0.0, 2.0)
    contrast = _scale(m["luminance_contrast"], 0.0, 0.25)
    return 30 + 70 * (0.5 * clear + 0.3 * depth + 0.2 * contrast)


def _horizon(m: dict) -> float:
    tilt = m["tilt_degrees"]
    if tilt is None:
        return 100.0
    return 100 * (1 - _scale(abs(tilt), 0.6, 4.0))


def _is_black_and_white(m: dict) -> bool:
    return m["sat_mean"] < 0.06


def _colour(m: dict) -> float:
    if _is_black_and_white(m):
        return 60.0                                       # neutral: a black-and-white photo is a style, not a flaw
    vivid = 100 * _scale(m["colourfulness"], 10.0, 55.0)
    if m["sat_mean"] > 0.65:
        vivid -= 25 * _scale(m["sat_mean"], 0.65, 0.9)
    harmony = 60.0 if m["harmony"] is None else 100 * _scale(m["harmony"], 0.3, 0.85)
    penalty = 20 * _scale(m["cast"], 0.3, 0.6) if m["sat_mean"] < 0.3 else 0.0
    return _clamp(0.5 * harmony + 0.5 * vivid - penalty)


def _clutter(m: dict) -> float:
    return 100 * (1 - _scale(m["background_detail"], 8.0, 30.0))


def composition_parts(m: dict) -> CompositionParts:
    placement = _placement(m)
    return CompositionParts(placement=round(placement, 1), balance=round(_balance(m, placement), 1),
                            subject=round(_subject(m), 1), horizon=round(_horizon(m), 1),
                            colour=round(_colour(m), 1), clutter=round(_clutter(m), 1))


def composition_score(parts: CompositionParts) -> float:
    total = sum(getattr(parts, name) * weight for name, weight in COMPOSITION_WEIGHTS.items())
    return round(total / sum(COMPOSITION_WEIGHTS.values()), 1)


def describe_composition(m: dict, parts: CompositionParts) -> tuple[list[str], list[str]]:
    flags: list[str] = []
    reasons: list[str] = []
    clear = m["concentration"] > 0.30
    if clear and parts.placement >= 85:
        reasons.append("The subject is well placed in the frame.")
    elif clear and parts.placement < 40:
        flags.append("subject off to the edge")
        reasons.append("The main subject sits awkwardly near an edge or corner.")
    if parts.subject >= 70:
        reasons.append("The subject stands out from the background.")
    elif parts.subject < 40:
        reasons.append("No clear subject: nothing stands out from the rest.")
    if m["tilt_degrees"] is not None and abs(m["tilt_degrees"]) >= 1.5:
        flags.append("tilted")
        reasons.append(f"The horizon or main lines are tilted by about {abs(m['tilt_degrees']):.1f} degrees.")
    elif m["tilt_degrees"] is not None and parts.horizon >= 90:
        reasons.append("Lines are level.")
    if _is_black_and_white(m):
        reasons.append("Black and white (or nearly): colour is not judged.")
    else:
        if m["colourfulness"] < 15:
            flags.append("muted colours")
            reasons.append("Muted, low-colour picture.")
        elif parts.colour >= 70:
            reasons.append("Pleasing, harmonious colour.")
        if m["cast"] > 0.3 and m["sat_mean"] < 0.3:
            flags.append("colour cast")
            reasons.append("A strong colour tint (white balance may be off).")
        if m["sat_mean"] > 0.7:
            flags.append("oversaturated")
            reasons.append("Very strong, possibly oversaturated colour.")
    if parts.clutter < 35:
        flags.append("busy background")
        reasons.append("Busy, cluttered background.")
    return flags, reasons


CROP_SHAPES = (0.8, 1.0)       # 4:5 portrait and square: the shapes social apps show


def _window_share(box: list[float], picture_aspect: float, shape: float) -> float:
    """How much of the subject box stays inside the best crop of the given shape (0..1)."""
    if picture_aspect >= shape:
        win_w, win_h = shape / picture_aspect, 1.0
    else:
        win_w, win_h = 1.0, picture_aspect / shape
    x0, y0, x1, y1 = box
    left = _clamp((x0 + x1) / 2 - win_w / 2, 0.0, 1.0 - win_w)
    top = _clamp((y0 + y1) / 2 - win_h / 2, 0.0, 1.0 - win_h)
    inside_w = max(0.0, min(x1, left + win_w) - max(x0, left))
    inside_h = max(0.0, min(y1, top + win_h) - max(y0, top))
    area = max((x1 - x0) * (y1 - y0), 1e-9)
    return inside_w * inside_h / area


def crop_fit(m: dict, width: int, height: int) -> float:
    """0-100: does the subject survive a 4:5 or square crop (the better of the two). 70 when there is no clear subject."""
    if m["concentration"] <= WEAK_FOCUS or not m.get("subject_box"):
        return 70.0
    aspect = width / max(height, 1)
    return round(100 * max(_window_share(m["subject_box"], aspect, shape) for shape in CROP_SHAPES), 1)


AES_LOW, AES_HIGH = 4.0, 7.0          # raw head scores that map to 0 and 100 (to be calibrated on real photos, stage R9)
AES_RELATIVE_SHARE = 0.6              # with 20+ photos, how much of the score is "better than the rest of the folder"


def aesthetic_score(raw: float, population: Sequence[float] | None = None) -> float:
    """0-100 from the head's raw score (about 1-10). With enough photos it is mostly relative to the rest of the folder."""
    absolute = _clamp((raw - AES_LOW) / (AES_HIGH - AES_LOW) * 100)
    if population is not None and len(population) >= RELATIVE_MIN_PHOTOS:
        return round(AES_RELATIVE_SHARE * fraction_below(raw, population) + (1 - AES_RELATIVE_SHARE) * absolute, 1)
    return round(absolute, 1)


def combined_score(technical: float, composition: float | None, utility: str | None,
                   mix: dict[str, float] | None = None, cropfit: float | None = None, people: float | None = None,
                   aesthetic: float | None = None) -> float:
    """Mix the groups with the goal's shares (default: technical 60, composition 40); utility pictures are capped."""
    mix = dict(mix or LAYER_MIX)
    if aesthetic is None and mix.get("aesthetic"):             # no learned score: its share goes to composition
        mix["composition"] = mix.get("composition", 0) + mix.pop("aesthetic")
    values = {"technical": technical, "composition": composition, "cropfit": cropfit, "people": people, "aesthetic": aesthetic}
    used = {k: w for k, w in mix.items() if w > 0 and values.get(k) is not None}
    score = sum(values[k] * w for k, w in used.items()) / sum(used.values()) if used else technical
    if utility:
        score = min(score, UTILITY_CAP)
    return round(score, 1)


MIN_FACE_SHARE = 0.01          # faces smaller than this share of the picture are bystanders and are not judged
MAIN_FACE_RELATIVE = 0.25      # ... as are faces much smaller than the biggest one
EYES_OPEN_BLINK, EYES_CLOSED_BLINK = 0.3, 0.7
EDGE_MARGIN = 0.005
PEOPLE_WEIGHTS = {"eyes": 50, "smile": 25, "framing": 25}


def _cut_off(box: list[float]) -> bool:
    x0, y0, x1, y1 = box
    return x0 < EDGE_MARGIN or y0 < EDGE_MARGIN or x1 > 1 - EDGE_MARGIN or y1 > 1 - EDGE_MARGIN


def main_faces(metrics: dict) -> list[dict]:
    faces = metrics.get("faces", [])
    biggest = max((f["area"] for f in faces), default=0.0)
    return [f for f in faces if f["area"] >= MIN_FACE_SHARE and f["area"] >= MAIN_FACE_RELATIVE * biggest]


def face_parts(face: dict) -> dict[str, float]:
    eyes = _clamp((EYES_CLOSED_BLINK - face["blink"]) / (EYES_CLOSED_BLINK - EYES_OPEN_BLINK) * 100)
    smile = 55 + 45 * _clamp(face["smile"] / 0.5, 0, 1)
    if face["jaw"] > 0.5:
        smile -= 15                                      # mouth wide open, usually mid-word
    return {"eyes": round(eyes, 1), "smile": round(_clamp(smile), 1), "framing": 0.0 if _cut_off(face["box"]) else 100.0}


def people_result(metrics: dict) -> tuple[float | None, list[str], list[str], int]:
    """(score or None when no one to judge, flags, reasons, how many people were judged).

    Everyone counts, but the worst face counts as much as the average, so one person with closed eyes shows.
    """
    main = main_faces(metrics)
    if not main:
        return None, [], [], 0
    scores, parts = [], [face_parts(f) for f in main]
    for p in parts:
        scores.append(sum(p[k] * w for k, w in PEOPLE_WEIGHTS.items()) / sum(PEOPLE_WEIGHTS.values()))
    score = round(0.5 * sum(scores) / len(scores) + 0.5 * min(scores), 1)
    flags, reasons = [], []
    closed = sum(1 for p in parts if p["eyes"] < 20)
    cut = sum(1 for p in parts if p["framing"] == 0)
    who = "1 person" if len(main) == 1 else f"{len(main)} people"
    if closed:
        flags.append("eyes closed")
        reasons.append("Eyes are closed." if len(main) == 1 else f"{closed} of {len(main)} people have their eyes closed.")
    if cut:
        flags.append("face cut off")
        reasons.append("A face is cut off by the edge of the picture.")
    if not closed:
        reasons.append(f"{who}, eyes open.")
    if sum(f["smile"] for f in main) / len(main) >= 0.35:
        reasons.append("Smiling.")
    return score, flags, reasons, len(main)


def describe_utility(utility: dict) -> tuple[list[str], list[str]]:
    kind = utility.get("kind")
    if kind == "screenshot":
        return ["screenshot"], ["A screenshot, not a photo, so it is ranked last."]
    if kind == "document":
        return ["document or text"], ["Looks like a document or page of text, not a photo, so it is ranked last."]
    return [], []
