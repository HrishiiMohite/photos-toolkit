"""How strong the compression is. One table, used by photos now and by videos in the next stage."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Preset:
    name: str
    photo_quality: int      # JPEG / WEBP / HEIC quality, 1-100 (higher keeps more detail)
    video_crf_h264: int     # video quality number for H.264 (lower keeps more detail)
    video_crf_h265: int     # the same for H.265 / HEVC
    typical_saving: str     # a rough rule of thumb; the plan's estimate shows real numbers


PRESETS: dict[str, Preset] = {
    "gentle": Preset("gentle", 90, 20, 24, "about 20-35% smaller"),
    "balanced": Preset("balanced", 85, 23, 26, "about 35-55% smaller"),
    "strong": Preset("strong", 75, 26, 29, "about 55-70% smaller"),
}
DEFAULT_PRESET = "balanced"
PHOTO_QUALITY_RANGE = (60, 95)
DEFAULT_MIN_SAVING_PERCENT = 10      # a file that would shrink by less than this is left alone
DEFAULT_MIN_QUALITY_DB = 33.0        # similarity floor (PSNR); below it the picture would visibly change
MIN_SIDE = 800                       # smallest allowed value for the optional "shrink to at most N pixels"
