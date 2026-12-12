"""Making ONE video smaller with ffmpeg. The original is only read.

Choices that protect the video:
 - keeps the video's own codec family (H.264 stays H.264, HEVC stays HEVC) unless told otherwise;
 - keeps 10-bit and HLG HDR pictures as 10-bit HEVC; PQ (HDR10) and Dolby Vision profile 5 are skipped, because
   saving them again without their HDR data would change the colours;
 - keeps the creation date, location and other tags, chapters, and the audio (copied when the container allows it);
 - turns the picture upright if it was stored sideways with a rotation note, so no program turns it twice;
 - Live Photo clips (a short .MOV next to a photo with the same name) are left alone.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ...core.ffmpeg import Tools, VideoInfo, probe
from .media import PHOTO_SUFFIXES
from .presets import PRESETS

KEEP_SUFFIXES = {".mp4", ".mov", ".m4v"}
COPY_AUDIO = {"aac", "mp3", "ac3", "eac3", "alac"}
X265_COLOUR = {"colorprim": {"bt709", "bt2020", "smpte170m", "bt470bg"},
               "transfer": {"bt709", "smpte170m", "arib-std-b67", "smpte2084"},
               "colormatrix": {"bt709", "bt2020nc", "smpte170m", "bt470bg"}}
SAMPLE_SECONDS = 10
LIVE_PHOTO_MAX_SECONDS = 6.0


class VideoSkip(Exception):
    """This video should be left alone. The message is shown to the person."""


class VideoError(Exception):
    """ffmpeg failed. The message is the plain reason."""


class Cancelled(Exception):
    """The person pressed Stop."""


@dataclass(frozen=True)
class VideoPlan:
    codec: str            # "h264" or "h265"
    crf: int
    pix_fmt: str
    max_height: int | None

    @property
    def label(self) -> str:
        return "H.265" if self.codec == "h265" else "H.264"


def target_suffix(path: Path) -> str:
    return path.suffix.lower() if path.suffix.lower() in KEEP_SUFFIXES else ".mp4"


def skip_reason(path: Path, info: VideoInfo) -> str | None:
    if info.duration <= 0:
        return "its length could not be read"
    if info.is_hdr_pq:
        return "HDR10 (PQ) video: saving it again could change its colours, so it is left alone"
    if info.dolby_vision_profile == 5:
        return "Dolby Vision profile 5 video: saving it again would give wrong colours, so it is left alone"
    if info.duration <= LIVE_PHOTO_MAX_SECONDS and path.suffix.lower() == ".mov":
        for suffix in PHOTO_SUFFIXES:
            for variant in (suffix, suffix.upper()):
                if path.with_suffix(variant).is_file():
                    return "it looks like the short clip of a Live Photo, so it is left alone"
    return None


def choose(info: VideoInfo, preset: str, codec: str = "same", crf: int | None = None, max_height: int | None = None) -> VideoPlan:
    wanted = codec
    if wanted == "same":
        wanted = "h265" if info.codec in ("hevc", "h265") else "h264"
    if (info.is_10bit or info.is_hlg) and wanted == "h264":
        wanted = "h265"                                    # H.264 at 10-bit is not widely playable
    p = PRESETS[preset]
    value = crf if crf is not None else (p.video_crf_h265 if wanted == "h265" else p.video_crf_h264)
    pix = "yuv420p10le" if (info.is_10bit or info.is_hlg) else "yuv420p"
    height = max_height if max_height and info.height > max_height else None
    return VideoPlan(wanted, value, pix, height)


def _command(tools: Tools, src: Path, dst: Path, info: VideoInfo, plan: VideoPlan, suffix: str,
             start: float | None = None, seconds: float | None = None) -> list[str]:
    cmd = [tools.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-n", "-progress", "pipe:1", "-nostats"]
    if start is not None:
        cmd += ["-ss", f"{start:.2f}"]
    cmd += ["-i", str(src)]
    if seconds is not None:
        cmd += ["-t", f"{seconds:.2f}"]
    cmd += ["-map", "0:v:0", "-map", "0:a?", "-map_metadata", "0", "-map_chapters", "0"]
    if plan.max_height:
        cmd += ["-vf", f"scale=-2:{plan.max_height}"]
    if plan.codec == "h265":
        # The colour tags are also given to x265 itself: some ffmpeg builds do not pass the plain options on to it.
        params = ["log-level=error"]
        for key, value in (("colorprim", info.color_primaries), ("transfer", info.color_transfer), ("colormatrix", info.color_space)):
            if value in X265_COLOUR[key]:
                params.append(f"{key}={value}")
        cmd += ["-c:v", "libx265", "-crf", str(plan.crf), "-preset", "medium", "-tag:v", "hvc1", "-x265-params", ":".join(params)]
    else:
        cmd += ["-c:v", "libx264", "-crf", str(plan.crf), "-preset", "medium"]
    cmd += ["-pix_fmt", plan.pix_fmt]
    for flag, value in (("-color_primaries", info.color_primaries), ("-color_trc", info.color_transfer), ("-colorspace", info.color_space)):
        if value and value != "unknown":
            cmd += [flag, value]
    if info.audio_codec:
        cmd += ["-c:a", "copy"] if info.audio_codec in COPY_AUDIO else ["-c:a", "aac", "-b:a", "160k"]
    cmd += ["-movflags", "+faststart+use_metadata_tags", str(dst)]
    return cmd


def _encode(cmd: list[str], total_seconds: float, progress: Callable[[float], None] | None, cancel: threading.Event | None) -> None:
    with tempfile.TemporaryFile() as err:
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True, errors="replace",
                                   **({"creationflags": 0x08000000} if os.name == "nt" else {}))
        try:
            assert process.stdout is not None
            for line in process.stdout:
                if cancel is not None and cancel.is_set():
                    process.kill()
                    raise Cancelled()
                key, _, value = line.strip().partition("=")
                if key in ("out_time_us", "out_time_ms") and progress and total_seconds > 0:
                    try:
                        progress(min(max(int(value) / 1_000_000 / total_seconds, 0.0), 1.0))
                    except ValueError:
                        pass
            code = process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        if code != 0:
            err.seek(0)
            text = err.read().decode("utf-8", "replace").strip().splitlines()
            raise VideoError((text[-1] if text else f"ffmpeg stopped with code {code}")[:200])


def compress_video(tools: Tools, src: Path, dst: Path, info: VideoInfo, plan: VideoPlan,
                   progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None) -> VideoInfo:
    """Write the smaller video to `dst` (a new name ending in .mp4/.mov/.m4v) and check it. Removes `dst` on any failure."""
    try:
        _encode(_command(tools, src, dst, info, plan, dst.suffix), info.duration, progress, cancel)
        new = probe(tools, dst)
        if new.duration <= 0 or abs(new.duration - info.duration) > max(1.0, info.duration * 0.02):
            raise VideoError(f"the new video's length ({new.duration:.1f}s) does not match the original ({info.duration:.1f}s)")
        return new
    except BaseException:
        try:
            dst.unlink()
        except OSError:
            pass
        raise


def sample_ratio(tools: Tools, src: Path, info: VideoInfo, plan: VideoPlan) -> tuple[float, float]:
    """Compress a short piece from the middle. Returns (new size / old size for that piece, encoding speed in seconds of video per second)."""
    seconds = min(SAMPLE_SECONDS, info.duration)
    start = max((info.duration - seconds) / 2, 0.0)
    with tempfile.TemporaryDirectory() as folder:
        dst = Path(folder) / ("sample" + target_suffix(src))
        began = time.monotonic()
        _encode(_command(tools, src, dst, info, plan, dst.suffix, start, seconds), seconds, None, None)
        took = max(time.monotonic() - began, 0.05)
        piece_old = info.size * seconds / info.duration if info.duration else info.size
        return min(dst.stat().st_size / max(piece_old, 1), 1.5), seconds / took
