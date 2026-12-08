"""Create a folder of made-up phone screenshots for trying the screenshot cropper safely.

    uv run python scripts/make_demo_screenshots.py ~/photos-toolkit-demo/screenshots

The folder holds 6 files. Nothing is copied from a real app or person.
  * 3 phone screenshots with a clear picture (a text card, a meme-style photo, a photo with a quiet sky)
  * 1 screenshot with no picture at all (only app bars and text), which must be left alone
  * 2 ordinary landscape photos, which are not screenshots and must be left alone
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

SIZE = (720, 1600)
DARK = (12, 15, 20)


def _lines(draw: ImageDraw.ImageDraw, x: int, y: int, widths: list[int], colour, height: int = 10, gap: int = 14) -> None:
    for i, w in enumerate(widths):
        top = y + i * (height + gap)
        draw.rectangle([x, top, x + w, top + height], fill=colour)


def _photo(width: int, height: int, seed: int) -> Image.Image:
    """A colourful, slightly noisy picture, like a photo (never flat)."""
    rng = np.random.default_rng(seed)
    coarse = rng.integers(40, 220, size=(max(2, height // 60), max(2, width // 60), 3), dtype=np.uint8)
    base = Image.fromarray(coarse).resize((width, height), Image.Resampling.BICUBIC)
    arr = np.asarray(base, dtype=np.float32) + rng.normal(0, 7, size=(height, width, 3))
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def screenshot(kind: str, seed: int = 1) -> Image.Image:
    """kind: "quote" (white card with text), "photo", "story" (quiet sky) or "none" (no picture)."""
    width, height = SIZE
    ink = (200, 200, 205)
    top, bottom = 207, 207 + 900
    nav_top = height - 185
    img = Image.new("RGB", SIZE, DARK)
    d = ImageDraw.Draw(img)
    d.rectangle([20, 14, 140, 30], fill=ink)
    d.rectangle([width - 200, 14, width - 30, 30], fill=ink)
    d.ellipse([24, top - 120, 84, top - 60], outline=(200, 80, 160), width=4)
    d.rectangle([110, top - 100, 300, top - 84], fill=ink)
    for x in (36, 120, 205):
        d.rectangle([x, bottom + 30, x + 40, bottom + 66], outline=ink, width=4)
    _lines(d, 28, bottom + 100, [260, 420, 180], ink)
    for i in range(5):
        x = 50 + i * 140
        d.rectangle([x, nav_top + 40, x + 44, nav_top + 84], outline=ink, width=4)
    if kind == "quote":
        card = Image.new("RGB", (width, bottom - top), (247, 247, 247))
        _lines(ImageDraw.Draw(card), 120, (bottom - top) // 4, [420, 380, 440, 300, 360, 400], (20, 20, 20), 44, 28)
        img.paste(card, (0, top))
    elif kind == "photo":
        img.paste(_photo(width, bottom - top, seed), (0, top))
    elif kind == "story":
        grad = np.linspace((13, 23, 41), (19, 13, 23), height).astype(np.uint8)[:, None, :].repeat(width, axis=1)
        img = Image.fromarray(grad)
        d = ImageDraw.Draw(img)
        d.rectangle([20, 14, 140, 30], fill=ink)
        d.ellipse([24, 100, 84, 160], outline=(220, 180, 60), width=4)
        d.rectangle([110, 120, 300, 136], fill=ink)
        d.rectangle([0, nav_top, width, height], fill=DARK)
        top, bottom = 375, 1050
        pic = _photo(width, bottom - top, seed)
        sky = int(0.35 * (bottom - top))
        quiet = np.random.default_rng(seed).normal(0, 0.6, size=(sky, width, 3))
        pic.paste(Image.fromarray(np.clip(np.array((13, 32, 55)) + quiet, 0, 255).astype(np.uint8)), (0, 0))
        img.paste(pic, (0, top))
    elif kind != "none":
        raise ValueError(kind)
    return img


def make(folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []

    def save(name: str, img: Image.Image, **options) -> None:
        path = folder / name
        img.save(path, **options)
        made.append(path)

    save("Screenshot_2026-01-05-quote.jpg", screenshot("quote"), quality=95)
    save("Screenshot_2026-01-06-meme.jpg", screenshot("photo", seed=5), quality=95)
    save("Screenshot_2026-01-07-story.png", screenshot("story", seed=7))
    save("Screenshot_2026-01-08-settings.png", screenshot("none"))
    save("IMG_0101.jpg", _photo(960, 640, seed=101), quality=92)
    save("IMG_0102.jpg", _photo(960, 640, seed=102), quality=92)
    return made


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="where to create the demo screenshots (created if missing)")
    folder = parser.parse_args(argv).folder.expanduser().resolve()
    if folder.exists() and any(folder.iterdir()):
        print(f"Error: {folder} is not empty. Choose a new or empty folder.", file=sys.stderr)
        return 1
    made = make(folder)
    print(f"Created {len(made)} demo files in {folder}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())