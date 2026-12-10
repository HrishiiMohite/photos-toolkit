"""Create a small folder of made-up photos for trying the toolkit.

    uv run python scripts/make_demo_photos.py ~/photos-toolkit-demo

The folder holds 11 pictures. There are NO byte-identical copies, but two groups of near-identical
pictures (resized / re-compressed / slightly cropped versions of one picture) and 5 unrelated pictures.
So the "exact" search finds nothing and the automatic mode falls back to the "similar" search.

With --with-turned-copy a 12th picture is added: `single-1-turned.jpg`, a copy of `single-1.jpg` turned 90 degrees
(by changing its pixels). Only the rotation search (`find --rotations`) pairs them.
"""
from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw


def base_image(seed: int, size: tuple[int, int] = (640, 480)) -> Image.Image:
    """A colourful, repeatable picture. The same seed always gives the same picture."""
    rng = random.Random(seed)
    grid = Image.new("RGB", (8, 6))
    grid.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(48)])
    img = grid.resize(size, Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(img)
    for _ in range(3):
        w, h = rng.randrange(80, 200), rng.randrange(80, 200)
        x, y = rng.randrange(0, size[0] - w), rng.randrange(0, size[1] - h)
        draw.ellipse([x, y, x + w, y + h], fill=(rng.randrange(256), rng.randrange(256), rng.randrange(256)))
    return img


def make(folder: Path, with_turned_copy: bool = False) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []

    def save(name: str, img: Image.Image, **options) -> None:
        path = folder / name
        img.save(path, **options)
        made.append(path)

    beach = base_image(seed=11)                                        # group 1: four versions of one picture
    save("beach-original.jpg", beach, quality=95)
    save("beach-small.jpg", beach.resize((320, 240), Image.Resampling.LANCZOS), quality=90)
    save("beach-compressed.jpg", beach, quality=35)
    save("beach-cropped.jpg", beach.crop((13, 10, 627, 470)), quality=92)

    hills = base_image(seed=22)                                        # group 2: two versions
    save("hills-original.png", hills)
    save("hills-whatsapp.jpg", hills.resize((480, 360), Image.Resampling.LANCZOS), quality=60)

    for number, seed in enumerate((33, 44, 55, 66, 77), start=1):      # five pictures with no look-alike
        save(f"single-{number}.jpg", base_image(seed=seed), quality=92)
    if with_turned_copy:
        save("single-1-turned.jpg", base_image(seed=33).transpose(Image.Transpose.ROTATE_90), quality=92)
    return made


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="where to create the demo pictures (created if missing)")
    parser.add_argument("--with-turned-copy", action="store_true",
                        help="also add single-1-turned.jpg, a copy of single-1.jpg turned 90 degrees")
    args = parser.parse_args(argv)
    folder = args.folder.expanduser().resolve()
    if folder.exists() and any(folder.iterdir()):
        print(f"Error: {folder} is not empty. Choose a new or empty folder.", file=sys.stderr)
        return 1
    made = make(folder, args.with_turned_copy)
    print(f"Created {len(made)} demo pictures in {folder}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())