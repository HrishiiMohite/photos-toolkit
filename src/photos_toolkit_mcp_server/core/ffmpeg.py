"""Finding ffmpeg and ffprobe (installed by the person) and reading what is in a video file.

Nothing is downloaded or installed by the toolkit. If ffmpeg is missing, video features explain how to install it.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

INSTALL_HELP = ("Install ffmpeg yourself, then restart the toolkit: macOS `brew install ffmpeg`, Windows "
                "`winget install ffmpeg`, Linux `sudo apt install ffmpeg`. If it is installed somewhere unusual, "
                "set PHOTOS_TOOLKIT_FFMPEG to its full path.")
_NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}


@dataclass(frozen=True)
class Tools:
    ffmpeg: str
    ffprobe: str


def _exists(path: Path | None) -> str | None:
    return str(path) if path is not None and path.is_file() else None


def find_tools(configured: Path | None = None) -> Tools | None:
    """ffmpeg and ffprobe, or None when either is missing."""
    ffmpeg = _exists(configured) or shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    suffix = ".exe" if os.name == "nt" else ""
    sibling = Path(ffmpeg).with_name("ffprobe" + suffix)
    ffprobe = str(sibling) if sibling.is_file() else shutil.which("ffprobe")
    return Tools(ffmpeg, ffprobe) if ffprobe else None


def _run(args: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, errors="replace", **_NO_WINDOW)


def ffmpeg_status(configured: Path | None = None) -> tuple[bool, str]:
    """(found and working, one line for the setup check)."""
    tools = find_tools(configured)
    if tools is None:
        return False, "Not found. Only needed to compress videos. " + INSTALL_HELP
    try:
        first = _run([tools.ffmpeg, "-version"], 15).stdout.splitlines()[0]
        encoders = _run([tools.ffmpeg, "-hide_banner", "-encoders"], 15).stdout
    except (OSError, subprocess.SubprocessError, IndexError) as exc:
        return False, f"Found at {tools.ffmpeg} but it does not run: {exc}"
    missing = [name for name in ("libx264", "libx265") if name not in encoders]
    if missing:
        return False, f"{first}. This build lacks the {', '.join(missing)} encoder(s). {INSTALL_HELP}"
    return True, f"{first} (at {tools.ffmpeg})"


@dataclass
class VideoInfo:
    duration: float
    size: int
    codec: str
    width: int
    height: int
    pix_fmt: str
    bit_depth: int
    color_transfer: str | None
    color_primaries: str | None
    color_space: str | None
    fps: float | None
    audio_codec: str | None
    creation_time: str | None
    dolby_vision_profile: int | None = None
    streams: int = 0
    extra: dict = field(default_factory=dict)

    @property
    def is_hdr_pq(self) -> bool:
        return self.color_transfer == "smpte2084"

    @property
    def is_hlg(self) -> bool:
        return self.color_transfer == "arib-std-b67"

    @property
    def is_10bit(self) -> bool:
        return self.bit_depth >= 10


def _fraction(text: str | None) -> float | None:
    try:
        a, _, b = (text or "").partition("/")
        return float(a) / float(b or 1) if float(b or 1) else None
    except ValueError:
        return None


def probe(tools: Tools, path: Path) -> VideoInfo:
    """What is in the file. Raises ValueError with a plain message when it is not a usable video."""
    try:
        done = _run([tools.ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"ffprobe could not read it ({exc})") from exc
    if done.returncode != 0:
        raise ValueError("it could not be read as a video (" + (done.stderr.strip().splitlines() or ["unknown error"])[-1][:120] + ")")
    data = json.loads(done.stdout or "{}")
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise ValueError("it has no video picture")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format", {})
    try:
        duration = float(fmt.get("duration") or video.get("duration") or 0)
    except ValueError:
        duration = 0.0
    pix_fmt = video.get("pix_fmt") or ""
    depth = int(video.get("bits_per_raw_sample") or 0) or (10 if "10" in pix_fmt else 12 if "12" in pix_fmt else 8)
    dovi = next((d.get("dv_profile") for d in video.get("side_data_list", []) if "DOVI" in str(d.get("side_data_type", ""))), None)
    return VideoInfo(
        duration=duration, size=int(fmt.get("size") or 0), codec=video.get("codec_name", ""), width=int(video.get("width") or 0),
        height=int(video.get("height") or 0), pix_fmt=pix_fmt, bit_depth=depth, color_transfer=video.get("color_transfer"),
        color_primaries=video.get("color_primaries"), color_space=video.get("color_space"),
        fps=_fraction(video.get("avg_frame_rate")), audio_codec=audio.get("codec_name") if audio else None,
        creation_time=(fmt.get("tags") or {}).get("creation_time"), dolby_vision_profile=dovi, streams=len(streams))
