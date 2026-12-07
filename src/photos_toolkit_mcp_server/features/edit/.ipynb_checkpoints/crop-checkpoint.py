"""Cutting a screenshot down to a box and saving the result as a NEW file. Originals are only ever read.

The box is [left, top, right, bottom] in pixels of the upright picture (the same picture the detector saw:
the photo's rotation note is already applied). right and bottom are exclusive.
"""
from __future__ import annotations

import os
from pathlib import Path

from PIL import Image

from ...core.imaging import LoadedImage
from ...core.platform import safe_filename, to_long_path

MIN_SIDE = 32                       # a crop smaller than this is certainly a mistake
JPEG_QUALITY = 95
SUFFIX = "-cropped"


class BoxError(ValueError):
    """The box cannot be used. The message says why."""


def check_box(box: list[int] | tuple[int, ...], width: int, height: int) -> tuple[int, int, int, int]:
    """Return the box as four ints, or raise BoxError explaining what is wrong."""
    if len(box) != 4:
        raise BoxError("A box needs four numbers: left, top, right, bottom.")
    try:
        left, top, right, bottom = (int(v) for v in box)
    except (TypeError, ValueError):
        raise BoxError("The box numbers must be whole numbers.") from None
    if left < 0 or top < 0 or right > width or bottom > height:
        raise BoxError(f"The box [{left}, {top}, {right}, {bottom}] sticks out of the {width}x{height} picture.")
    if right - left < MIN_SIDE or bottom - top < MIN_SIDE:
        raise BoxError(f"The box must be at least {MIN_SIDE} pixels wide and high (right > left, bottom > top).")
    if (left, top, right, bottom) == (0, 0, width, height):
        raise BoxError("That box is the whole picture, so there is nothing to crop.")
    return left, top, right, bottom


def output_format(source_path: Path) -> tuple[str, str]:
    """(Pillow format, file extension) for the cropped copy. Same type as the source where that is lossless
    or a normal JPEG; HEIC and other rare types become JPEG so any program can open them."""
    suffix = source_path.suffix.lower()
    if suffix in (".jpg", ".jpeg"):
        return "JPEG", suffix
    if suffix == ".png":
        return "PNG", ".png"
    if suffix == ".webp":
        return "WEBP", ".webp"
    return "JPEG", ".jpg"


def wanted_name(source_path: Path) -> str:
    _, ext = output_format(source_path)
    return safe_filename(source_path.stem, max_length=100) + SUFFIX + ext


def free_target(folder: Path, name: str, reserved: set[str]) -> Path:
    """A path in `folder` that does not exist yet and is not in `reserved` (lower-case names already planned)."""
    stem, suffix = Path(name).stem, Path(name).suffix
    candidate, n = name, 2
    while candidate.casefold() in reserved or os.path.lexists(folder / candidate):
        candidate = f"{stem} ({n}){suffix}"
        n += 1
    reserved.add(candidate.casefold())
    return folder / candidate


def crop(loaded: LoadedImage, box: tuple[int, int, int, int]) -> Image.Image:
    return loaded.image.crop(box)


def _save_options(fmt: str) -> dict:
    if fmt == "JPEG":
        return {"quality": JPEG_QUALITY, "subsampling": 0, "optimize": True}   # subsampling 0 keeps text edges crisp
    if fmt == "PNG":
        return {"optimize": True}
    return {"lossless": True, "quality": 100, "method": 4}                      # WEBP


def write_new_file(image: Image.Image, target: Path, fmt: str) -> Path:
    """Write `image` to `target`, which must not exist (opened with 'x', so a file is never overwritten).
    Returns the path written. If another program created the name a moment ago, the next free name is used."""
    stem, suffix = target.stem, target.suffix
    for attempt in range(1, 1000):
        path = target if attempt == 1 else target.with_name(f"{stem} ({attempt}){suffix}")
        try:
            handle = open(to_long_path(path), "xb")
        except FileExistsError:
            continue
        try:
            with handle:
                image.save(handle, format=fmt, **_save_options(fmt))
        except BaseException:
            try:
                os.unlink(to_long_path(path))          # never leave a half-written file behind
            except OSError:
                pass
            raise
        return path
    raise OSError(f"Could not find a free file name next to {target.name}")