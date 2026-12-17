"""Turning a video's measurements into one score (0-100), the best moment, and plain-words reasons.

A video is judged on its better half of frames (one blurry moment should not sink a good clip), then points are
taken off for camera shake, a very short clip and dark or black stretches. Like the photo numbers, these are starting
points that stage R9 calibrates; the tests only fix the ORDER (steady > shaky, sharp > soft ...).
"""
from __future__ import annotations

import math

from . import scoring

VIDEO_ALGO_VERSION = 1
SHAKE_FREE, SHAKE_BAD, SHAKE_MAX_PENALTY = 0.5, 2.0, 30.0        # percent of frame width of jitter per frame
BLACK_MEAN = 12                                                  # a frame this dark counts as black
DARK_MEAN = 45


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def frame_scores(frame: dict, mix: dict[str, float], width: int, height: int) -> tuple[float, float, float, float]:
    """(combined, technical, composition, crop fit) for one measured frame."""
    t = scoring.technical_score(scoring.technical_parts(frame["technical"]))
    c = scoring.composition_score(scoring.composition_parts(frame["composition"]))
    fit = scoring.crop_fit(frame["composition"], width, height)
    return scoring.combined_score(t, c, None, mix, fit), t, c, fit


def shake_penalty(shake: float | None) -> float:
    if shake is None:
        return 0.0
    return _clamp((shake - SHAKE_FREE) / (SHAKE_BAD - SHAKE_FREE), 0, 1) * SHAKE_MAX_PENALTY


def short_penalty(duration: float) -> float:
    return 0.0 if duration >= 2 else 12.0 if duration >= 1 else 20.0


def black_share(metrics: dict) -> float:
    frames = metrics["frames"]
    return sum(1 for f in frames if f["technical"]["mean"] < BLACK_MEAN) / len(frames)


def score_video(metrics: dict, mix: dict[str, float]) -> dict:
    """{score, technical_score, composition_score, crop_fit, best_frame_seconds, flags, reasons}."""
    width, height = int(metrics["width"]), int(metrics["height"])
    rows = [frame_scores(f, mix, width, height) + (f["t"], f) for f in metrics["frames"]]
    rows.sort(key=lambda r: -r[0])
    half = rows[: max(1, math.ceil(len(rows) / 2))]
    mean = lambda i: sum(r[i] for r in half) / len(half)                       # noqa: E731
    base = mean(0)
    flags: list[str] = []
    reasons: list[str] = []
    shake = metrics.get("shake")
    penalty = shake_penalty(shake)
    if shake is not None:
        if penalty >= SHAKE_MAX_PENALTY * 0.5:
            flags.append("shaky")
            reasons.append("The camera shakes a lot.")
        elif penalty > 0:
            flags.append("a little shaky")
            reasons.append("Slight camera shake.")
        else:
            reasons.append("Steady camera.")
    short = short_penalty(metrics["duration"])
    if short:
        flags.append("very short")
        reasons.append(f"Only {metrics['duration']:g} seconds long.")
    black = black_share(metrics)
    black_penalty = min(black * 40, 30.0)
    if black >= 0.25:
        flags.append("black stretches")
        reasons.append(f"About {round(black * 100)}% of the clip is black.")
    elif sum(1 for f in metrics["frames"] if f["technical"]["mean"] < DARK_MEAN) / len(metrics["frames"]) >= 0.5:
        flags.append("dark")
        reasons.append("Mostly dark.")
    sharp = [scoring.technical_parts(f["technical"]).sharpness for f in metrics["frames"]]
    if sum(1 for v in sharp if v < 35) / len(sharp) > 0.5:
        flags.append("soft")
        reasons.append("Most frames are soft or out of focus.")
    elif max(sharp) >= 60:
        reasons.append("Sharp, with crisp frames.")
    best = rows[0]
    reasons.append(f"Best moment at {best[4]:.1f} seconds.")
    score = _clamp(base - penalty - short - black_penalty)
    return {"score": round(score, 1), "technical_score": round(mean(1), 1), "composition_score": round(mean(2), 1),
            "crop_fit": round(mean(3), 1), "best_frame_seconds": best[4], "shake": shake, "flags": flags, "reasons": reasons}
