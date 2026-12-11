"""Making ONE photo smaller, in memory. The photo keeps its format, its camera details (EXIF), its colour profile and
its rotation note. Nothing is written here; the caller decides whether the result is worth keeping.

JPEG  : saved again at the chosen quality, keeping the original colour detail layout.
PNG   : saved again with the strongest lossless packing (the picture does not change at all).
WEBP  : lossy files at the chosen quality; lossless files stay lossless.
HEIC  : saved again at the chosen quality (only when the caller asks for it).
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from ...core.imaging import register_heif
from ...core.platform import to_long_path


class PhotoSkip(Exception):
    """This photo should be left alone. The message is shown to the person."""


@dataclass
class PhotoResult:
    data: bytes
    format: str
    similarity_db: float | None      # None = identical picture (lossless)
    width: int
    height: int


def similarity_label(db: float | None) -> str:
    if db is None:
        return "identical"
    if db >= 40:
        return "invisible change"
    if db >= 36:
        return "very close"
    if db >= 33:
        return "close"
    return "visible change"


def _webp_is_lossless(path: Path) -> bool:
    try:
        with open(to_long_path(path), "rb") as handle:
            head = handle.read(64)
    except OSError:
        return False
    return head[12:16] == b"VP8L" or (head[12:16] == b"VP8X" and head[30:34] == b"VP8L")


def _reference(img: Image.Image) -> np.ndarray:
    small = img.convert("RGB")
    small.thumbnail((1024, 1024), Image.Resampling.BILINEAR)
    return np.asarray(small, dtype=np.float32)


def _similarity(original: Image.Image, data: bytes) -> float:
    """PSNR in dB between the original and the new picture, both looked at on a reduced copy."""
    with Image.open(io.BytesIO(data)) as new:
        new.load()
        if new.size != original.size:                       # cannot compare different sizes pixel by pixel
            new = new.resize(original.size, Image.Resampling.BILINEAR)
        a, b = _reference(original), _reference(new)
    mse = float(np.mean((a - b) ** 2))
    return 99.0 if mse <= 1e-9 else 10 * math.log10(255.0 ** 2 / mse)


def compress_photo(path: Path, quality: int, max_side: int | None = None) -> PhotoResult:
    register_heif()
    with Image.open(to_long_path(path)) as img:
        fmt = (img.format or "").upper()
        if fmt == "MPO":
            fmt = "JPEG"
        if fmt not in ("JPEG", "PNG", "WEBP", "HEIF"):
            raise PhotoSkip(f"format {fmt or 'unknown'} is not supported")
        if fmt in ("PNG", "WEBP") and getattr(img, "n_frames", 1) > 1:
            raise PhotoSkip("animated pictures are left alone")
        img.load()
        exif, icc = img.info.get("exif"), img.info.get("icc_profile")
        lossless_webp = fmt == "WEBP" and _webp_is_lossless(path)
        was_jpeg = fmt == "JPEG"
        original = img.copy()
        picture = img
        resized = False
        if max_side and max(img.size) > max_side:
            picture = img.copy()
            picture.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            resized = True
        options: dict = {}
        if exif:
            options["exif"] = exif
        if icc:
            options["icc_profile"] = icc
        buffer = io.BytesIO()
        try:
            if fmt == "JPEG":
                options.update(quality=quality, optimize=True)
                if not resized:
                    options["subsampling"] = "keep" if was_jpeg else -1
                picture.save(buffer, "JPEG", **options)
            elif fmt == "PNG":
                picture.save(buffer, "PNG", optimize=True, compress_level=9, **options)
            elif fmt == "WEBP":
                if lossless_webp:
                    picture.save(buffer, "WEBP", lossless=True, quality=100, method=6, **options)
                else:
                    picture.save(buffer, "WEBP", quality=quality, method=6, **options)
            else:
                picture.save(buffer, "HEIF", quality=quality, **options)
        except (OSError, ValueError, KeyError) as exc:
            raise PhotoSkip(f"could not be saved again ({type(exc).__name__}: {exc})") from exc
        data = buffer.getvalue()
        lossless = (fmt == "PNG" or lossless_webp) and not resized
        db = None if lossless else _similarity(picture if resized else original, data)
        return PhotoResult(data=data, format=fmt, similarity_db=db, width=picture.size[0], height=picture.size[1])
