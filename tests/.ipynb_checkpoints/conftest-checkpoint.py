"""Shared test setup: an isolated data folder, and generated sample photos."""
from __future__ import annotations

import random
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from photos_toolkit_mcp_server.core.config import get_settings
from photos_toolkit_mcp_server.core.imaging import register_heif

import logging
import os

from photos_toolkit_mcp_server.core.context import AppContext
from photos_toolkit_mcp_server.core.db import Database

@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """Every test gets its own empty app-data folder, never the real one."""
    monkeypatch.setenv("PHOTOS_TOOLKIT_DATA_DIR", str(tmp_path / "app-data"))
    for name in ("CACHE_DIR", "LOG_DIR", "REPORTS_DIR", "ALBUMS_DIR", "CROPS_DIR"):
        monkeypatch.delenv(f"PHOTOS_TOOLKIT_{name}", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def make_base_image(seed: int, size: tuple[int, int] = (640, 480)) -> Image.Image:
    """A smooth, colourful picture with a few shapes. The same seed always gives the same picture."""
    rng = random.Random(seed)
    grid = Image.new("RGB", (8, 6))
    grid.putdata([
        (rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(8 * 6)
    ])
    img = grid.resize(size, Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(img)
    for _ in range(3):
        w, h = rng.randrange(80, 200), rng.randrange(80, 200)
        x, y = rng.randrange(0, size[0] - w), rng.randrange(0, size[1] - h)
        colour = (rng.randrange(256), rng.randrange(256), rng.randrange(256))
        draw.ellipse([x, y, x + w, y + h], fill=colour)
    return img


@pytest.fixture(scope="session")
def sample_images(tmp_path_factory) -> dict[str, Path]:
    """Photos for tests: an original plus copies edited in different ways, and an unrelated one."""
    folder = tmp_path_factory.mktemp("sample-photos")
    base = make_base_image(seed=1)
    images: dict[str, Path] = {}

    def save(name: str, img: Image.Image, **options) -> None:
        path = folder / name
        img.save(path, **options)
        images[name.split(".")[0]] = path

    save("original.jpg", base, quality=95)
    shutil.copyfile(images["original"], folder / "exact_copy.jpg")
    images["exact_copy"] = folder / "exact_copy.jpg"
    save("resized.jpg", base.resize((320, 240), Image.Resampling.LANCZOS), quality=90)
    save("recompressed.jpg", base, quality=40)
    save("cropped.jpg", base.crop((13, 10, 627, 470)), quality=92)  # about 2% off every edge

    # Pixels turned on their side, with an EXIF note saying "display this rotated back".
    exif = Image.Exif()
    exif[0x0112] = 6
    save("rotated_exif.jpg", base.rotate(90, expand=True), quality=95, exif=exif)
    # Pixels really turned 90 degrees, no note. Plain hashes cannot match these (see the test).
    save("rotated_pixels.jpg", base.rotate(90, expand=True), quality=95)

    save("unrelated.jpg", make_base_image(seed=2), quality=95)
    save("as_png.png", base)
    save("as_webp.webp", base, quality=90)

    try:  # HEIC needs the pillow-heif encoder; skip quietly if this machine lacks it
        register_heif()
        save("as_heic.heic", base, format="HEIF", quality=90)
    except Exception:
        pass
    return images




# ---- shared by test_albums.py, test_reports.py and test_plain_folder.py ----

@pytest.fixture
def ctx():
    settings = get_settings()
    settings.ensure_dirs()
    db = Database(settings.db_path)
    db.initialize()
    return AppContext(settings=settings, db=db, logger=logging.getLogger("photos_toolkit.test"))


@pytest.fixture
def make_library(tmp_path, sample_images):
    """make_library(["original", "resized"], subfolder="photos") copies samples into a new folder."""
    def build(names: list[str], subfolder: str = "photos") -> Path:
        folder = tmp_path / subfolder
        folder.mkdir(parents=True, exist_ok=True)
        for name in names:
            dst = folder / sample_images[name].name
            shutil.copyfile(sample_images[name], dst)
            os.utime(dst, (1_600_000_000, 1_600_000_000))
        return folder
    return build