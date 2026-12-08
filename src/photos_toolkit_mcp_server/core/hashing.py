"""Fingerprints of a photo: SHA-256 (exact), pHash and dHash (similar)."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import imagehash
from PIL import Image

from .imaging import ImageReadError, load_image
from .logging import safe_text
from .platform import to_long_path

HASH_SIZE = 8
ANALYSIS_MAX_SIDE = 512

# A photo is also fingerprinted as it would look turned 90, 180 and 270 degrees COUNTER-CLOCKWISE, so a copy
# that was rotated by changing its pixels can still be matched. Index 0 = 90, 1 = 180, 2 = 270.
ROTATIONS = (90, 180, 270)
_TURN = {
    90: Image.Transpose.ROTATE_90,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_270,
}


@dataclass(frozen=True)
class RotatedHashes:
    """pHash and dHash (16 hex characters each) of the photo turned 90, 180 and 270 degrees."""

    phash: tuple[str, str, str]
    dhash: tuple[str, str, str]


@dataclass(frozen=True)
class Fingerprint:
    sha256: str
    phash: str
    dhash: str
    width: int
    height: int
    format: str
    rotated: RotatedHashes | None = None


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(to_long_path(path), "rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def compute_perceptual_hashes(img: Image.Image) -> tuple[str, str]:
    return (
        str(imagehash.phash(img, hash_size=HASH_SIZE)),
        str(imagehash.dhash(img, hash_size=HASH_SIZE)),
    )


def compute_rotated_hashes(img: Image.Image) -> RotatedHashes:
    pairs = [compute_perceptual_hashes(img.transpose(_TURN[degrees])) for degrees in ROTATIONS]
    return RotatedHashes(
        phash=(pairs[0][0], pairs[1][0], pairs[2][0]),
        dhash=(pairs[0][1], pairs[1][1], pairs[2][1]),
    )


def rotated_hashes_of_file(path: Path) -> RotatedHashes:
    """Only the rotation fingerprints (used to fill them in for photos scanned before they existed)."""
    return compute_rotated_hashes(load_image(path, max_side=ANALYSIS_MAX_SIDE).image)


def hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def hamming_hex(a: str, b: str) -> int:
    return hamming_distance(int(a, 16), int(b, 16))


def fingerprint_file(path: Path) -> Fingerprint:
    try:
        sha = sha256_file(path)
    except OSError as exc:
        raise ImageReadError(f"Cannot read file '{safe_text(path.name)}': {safe_text(exc)}") from exc
    loaded = load_image(path, max_side=ANALYSIS_MAX_SIDE)
    phash, dhash = compute_perceptual_hashes(loaded.image)
    return Fingerprint(
        sha256=sha, phash=phash, dhash=dhash,
        width=loaded.width, height=loaded.height, format=loaded.format,
        rotated=compute_rotated_hashes(loaded.image),
    )
