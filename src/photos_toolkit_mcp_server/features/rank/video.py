"""Measuring a video: a few frames spread over the clip (judged like photos) plus camera shake. Needs ffmpeg.

Nothing is written next to the video. Frames are read through a pipe and thrown away after measuring.
"""
from __future__ import annotations

import io
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

from ...core import ffmpeg as ff
from . import composition, technical

MAX_FRAMES = 8
FRAME_SIDE = technical.WORK_SIDE
SHAKE_W, SHAKE_H, SHAKE_FPS, SHAKE_SECONDS = 160, 96, 12, 2.0
MAX_STEP = 40                      # a jump bigger than this many pixels is a cut or a pan start, not shake
MIN_TEXTURE = 3.0                  # flat pictures cannot be tracked


class VideoMeasureError(Exception):
    """The video could not be measured. The message says why."""


def sample_times(duration: float) -> list[float]:
    """Moments (seconds) to take pictures from: the middle of equal parts of the clip."""
    count = max(1, min(MAX_FRAMES, round(duration * 2)))
    return [round(duration * (i + 0.5) / count, 3) for i in range(count)]


def _run_bytes(args: list[str], timeout: float) -> bytes:
    try:
        done = subprocess.run(args, capture_output=True, timeout=timeout, **ff._NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        raise VideoMeasureError(f"ffmpeg could not run ({exc})") from exc
    if done.returncode != 0 or not done.stdout:
        last = (done.stderr.decode("utf-8", "replace").strip().splitlines() or ["no picture came out"])[-1][:120]
        raise VideoMeasureError(last)
    return done.stdout


def read_frame(tools: ff.Tools, path: Path, seconds: float, max_side: int = FRAME_SIDE) -> Image.Image:
    """One picture from the video at `seconds` (turned upright, at most max_side pixels)."""
    scale = f"scale='if(gt(iw,ih),min({max_side},iw),-2)':'if(gt(iw,ih),-2,min({max_side},ih))'"
    data = _run_bytes([tools.ffmpeg, "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(path), "-frames:v", "1",
                       "-vf", scale, "-f", "image2pipe", "-c:v", "png", "-"], 60)
    return Image.open(io.BytesIO(data)).convert("RGB")


def _shift(a: np.ndarray, b: np.ndarray, window: np.ndarray) -> tuple[float, float]:
    """How far picture b moved against a, in pixels (phase correlation)."""
    fa, fb = np.fft.rfft2((a - a.mean()) * window), np.fft.rfft2((b - b.mean()) * window)
    cross = fa * np.conj(fb)
    cross /= np.abs(cross) + 1e-9
    corr = np.fft.irfft2(cross, s=a.shape)
    y, x = np.unravel_index(int(np.argmax(corr)), corr.shape)
    dy = y - a.shape[0] if y > a.shape[0] // 2 else y
    dx = x - a.shape[1] if x > a.shape[1] // 2 else x
    return float(dx), float(dy)


def shake_from_frames(frames: np.ndarray) -> float | None:
    """Jitter in percent of the frame width per frame (about 0 = steady). None when it cannot be judged.

    A smooth pan or walk moves every frame the same way, so only the change from frame to frame counts.
    """
    if len(frames) < 6 or float(frames.std(axis=(1, 2)).mean()) < MIN_TEXTURE:
        return None
    window = np.outer(np.hanning(frames.shape[1]), np.hanning(frames.shape[2]))
    steps = np.array([_shift(frames[i], frames[i + 1], window) for i in range(len(frames) - 1)])
    steps = steps[np.abs(steps).max(axis=1) <= MAX_STEP]
    if len(steps) < 5:
        return None
    kernel = np.ones(5) / 5
    padded = np.pad(steps, ((2, 2), (0, 0)), mode="edge")
    smooth = np.stack([np.convolve(padded[:, k], kernel, mode="valid") for k in range(2)], axis=1)
    residual = steps - smooth
    return round(float(np.sqrt((residual ** 2).sum(axis=1).mean())) / frames.shape[2] * 100, 3)


def measure_shake(tools: ff.Tools, path: Path, duration: float) -> float | None:
    """Camera shake from a couple of short stretches of the video (the worse one counts)."""
    length = min(SHAKE_SECONDS, duration)
    if length < 0.6:
        return None
    starts = [0.0] if duration < 3 else [duration * 0.3 - length / 2, duration * 0.7 - length / 2]
    values = []
    for start in starts:
        try:
            raw = _run_bytes([tools.ffmpeg, "-v", "error", "-ss", f"{max(start, 0):.3f}", "-t", f"{length:.2f}", "-i", str(path),
                              "-vf", f"fps={SHAKE_FPS},scale={SHAKE_W}:{SHAKE_H},format=gray", "-f", "rawvideo", "-"], 60)
        except VideoMeasureError:
            continue
        size = SHAKE_W * SHAKE_H
        count = len(raw) // size
        if count >= 6:
            frames = np.frombuffer(raw[: count * size], dtype=np.uint8).reshape(count, SHAKE_H, SHAKE_W).astype(np.float32)
            value = shake_from_frames(frames)
            if value is not None:
                values.append(value)
    return max(values) if values else None


def measure_video(tools: ff.Tools, path: Path) -> dict:
    """Raw numbers for one video. Raises VideoMeasureError when it cannot be read."""
    try:
        info = ff.probe(tools, path)
    except ValueError as exc:
        raise VideoMeasureError(str(exc)) from exc
    duration = info.duration
    if duration <= 0:
        raise VideoMeasureError("its length is unknown")
    frames = []
    for seconds in sample_times(duration):
        try:
            image = read_frame(tools, path, seconds)
        except VideoMeasureError:
            continue
        rgb = np.asarray(image, dtype=np.uint8)
        if min(rgb.shape[:2]) < 24:
            continue
        frames.append({"t": seconds,
                       "technical": technical.measure_array(rgb, info.width, info.height),
                       "composition": composition.measure_array(rgb)})
    if not frames:
        raise VideoMeasureError("no picture could be read from it")
    return {"duration": round(duration, 2), "width": info.width, "height": info.height, "fps": info.fps,
            "frames": frames, "shake": measure_shake(tools, path, duration)}


def best_frame_image(tools: ff.Tools, path: Path, seconds: float, target: Path) -> None:
    """Write the full-size picture at `seconds` as a JPEG to `target` (a new file)."""
    data = _run_bytes([tools.ffmpeg, "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(path), "-frames:v", "1",
                       "-q:v", "2", "-f", "image2pipe", "-c:v", "mjpeg", "-"], 120)
    target.write_bytes(data)
