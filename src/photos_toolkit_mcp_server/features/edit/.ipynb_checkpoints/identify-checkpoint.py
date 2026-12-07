"""Is this photo a phone screenshot? A few cheap clues, added up, in plain words.

No single clue is trusted on its own:

    +0.50  the file name says screenshot ("Screenshot_2026-...jpg", "Screen Shot ...png")
    +0.50  the photo's own notes (EXIF) say screenshot
    +0.25  the picture is tall like a phone screen (height at least 1.9 times the width)
    +0.10  ... or a bit less tall (1.7 to 1.9 times)
    +0.10  the width is a common phone screen width (720, 1080, 1170, ...)
    +0.05  it is a PNG and tall (phones save screenshots as PNG)
    +0.20  it has no camera data (every camera records its make and model; a screenshot has none)

A photo with camera data (make or model) is never a screenshot. A photo that is not taller than it is wide
is skipped: this version crops portrait screenshots only. The score needs to reach `min_score` (0.5 by
default). The pixel check in detect.py is the second gate: a screenshot only gets a proposal if cropping
would really remove something.

Examples (no file name needed): a 720x1600 JPEG with no camera data scores 0.25 + 0.10 + 0.20 = 0.55, while
a 1080x1920 picture saved by a messaging app (ratio 1.78) scores 0.10 + 0.10 + 0.20 = 0.40 and is left alone.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from ...core.platform import to_long_path

NAME_SAYS_SCREENSHOT = re.compile(r"screen[\s_.\-]*(?:shot|capture|cap)|scrnshot", re.IGNORECASE)
PHONE_WIDTHS = {720, 750, 828, 1080, 1125, 1170, 1179, 1242, 1284, 1290, 1440}
TALL = 1.9
QUITE_TALL = 1.7
LOOKS_PHONE_SHAPED = 1.6        # below this a portrait photo is not even opened to check its EXIF
DEFAULT_MIN_SCORE = 0.5

_MAKE, _MODEL, _SOFTWARE, _EXIF_IFD, _USER_COMMENT = 0x010F, 0x0110, 0x0131, 0x8769, 0x9286


@dataclass
class ExifFlags:
    camera: bool = False            # has a camera make or model
    says_screenshot: bool = False   # software or comment mentions a screenshot


@dataclass
class Verdict:
    score: float
    reasons: list[str] = field(default_factory=list)


def read_exif_flags(path: Path) -> ExifFlags | None:
    """Read only the photo's notes. Returns None if the file cannot be read as an image."""
    try:
        with Image.open(to_long_path(path)) as img:
            exif = img.getexif()
            flags = ExifFlags(camera=bool(exif.get(_MAKE) or exif.get(_MODEL)))
            texts = [exif.get(_SOFTWARE)]
            try:
                comment = exif.get_ifd(_EXIF_IFD).get(_USER_COMMENT)
                texts.append(comment.decode("utf-8", "ignore") if isinstance(comment, bytes) else comment)
            except Exception:
                pass                                  # a damaged EXIF block is simply "no clue"
            flags.says_screenshot = any(isinstance(t, str) and NAME_SAYS_SCREENSHOT.search(t) for t in texts)
            return flags
    except Exception:
        return None


def shape_clues(names: list[str | None], width: int, height: int, fmt: str) -> Verdict:
    """The clues that need no file access: name, shape, width, format."""
    verdict = Verdict(0.0)
    if any(n and NAME_SAYS_SCREENSHOT.search(n) for n in names):
        verdict.score += 0.50
        verdict.reasons.append("the file name says screenshot")
    ratio = height / width if width else 0.0
    if ratio >= TALL:
        verdict.score += 0.25
        verdict.reasons.append(f"tall like a phone screen ({ratio:.2f} times as high as wide)")
    elif ratio >= QUITE_TALL:
        verdict.score += 0.10
        verdict.reasons.append(f"fairly tall ({ratio:.2f} times as high as wide)")
    if width in PHONE_WIDTHS:
        verdict.score += 0.10
        verdict.reasons.append(f"{width} pixels wide is a common phone screen width")
    if fmt.upper() == "PNG" and ratio >= QUITE_TALL:
        verdict.score += 0.05
        verdict.reasons.append("a tall PNG (phones save screenshots as PNG)")
    return verdict


def is_worth_opening(names: list[str | None], width: int, height: int) -> bool:
    """Portrait and phone-shaped (or named like a screenshot): only then is the file opened to read its notes."""
    if height <= width:
        return False
    return height / width >= LOOKS_PHONE_SHAPED or any(n and NAME_SAYS_SCREENSHOT.search(n) for n in names)


def add_exif_clues(verdict: Verdict, flags: ExifFlags) -> Verdict | None:
    """Add the clues from the photo's notes. Returns None for a camera photo (never a screenshot)."""
    if flags.camera:
        return None
    score, reasons = verdict.score + 0.20, [*verdict.reasons, "no camera data"]
    if flags.says_screenshot:
        score += 0.50
        reasons.append("the photo's own notes say screenshot")
    return Verdict(score, reasons)