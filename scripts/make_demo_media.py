"""Create a small folder of made-up photos (and one video) for trying the compression.

    uv run python scripts/make_demo_media.py ~/photos-toolkit-compress-demo

The folder holds 3 large, lightly compressed JPEGs (two in a sub-folder), 1 PNG and, when ffmpeg is installed,
a 4-second 720p video. Try it with:

    uv run photos-toolkit-client compress ~/photos-toolkit-compress-demo
    uv run photos-toolkit-client compress ~/photos-toolkit-compress-demo --yes
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_demo_photos import base_image  # noqa: E402


def make(folder: Path, with_video: bool = True) -> list[Path]:
    (folder / "day2").mkdir(parents=True, exist_ok=True)
    made: list[Path] = []
    for number, where in enumerate([folder, folder, folder / "day2"], start=1):
        path = where / f"IMG_{number:04d}.jpg"
        base_image(number, (2000, 1500)).save(path, quality=97)
        made.append(path)
    png = folder / "drawing.png"
    base_image(9, (1200, 900)).save(png)
    made.append(png)
    ffmpeg = shutil.which("ffmpeg")
    if with_video and ffmpeg:
        video = folder / "clip.mp4"
        subprocess.run([ffmpeg, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "4", "-c:v", "libx264", "-crf", "14",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", str(video)], check=True)
        made.append(video)
    return made


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--no-video", action="store_true", help="photos only")
    args = parser.parse_args()
    made = make(args.folder.expanduser(), with_video=not args.no_video)
    print(f"Made {len(made)} files in {args.folder}")
    if not args.no_video and not shutil.which("ffmpeg"):
        print("ffmpeg was not found, so no demo video was made (photos only).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
