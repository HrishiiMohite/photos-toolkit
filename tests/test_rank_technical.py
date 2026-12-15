"""R1: measuring technical quality and turning it into scores (order of results, not exact values)."""
from __future__ import annotations

import random

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from photos_toolkit_mcp_server.features.rank import scoring, technical


def detailed(seed: int = 1, size=(1200, 900)) -> Image.Image:
    """A busy, sharp scene: many lines, shapes and fine texture, evenly lit."""
    rng = random.Random(seed)
    img = Image.new("RGB", size, (120, 125, 130))
    d = ImageDraw.Draw(img)
    for _ in range(160):
        x, y = rng.randrange(size[0]), rng.randrange(size[1])
        w, h = rng.randrange(4, 90), rng.randrange(4, 90)
        colour = tuple(rng.randrange(30, 225) for _ in range(3))
        (d.rectangle if rng.random() < 0.5 else d.ellipse)([x, y, x + w, y + h], fill=colour, outline=(20, 20, 20))
    for _ in range(80):
        d.line([rng.randrange(size[0]), rng.randrange(size[1]), rng.randrange(size[0]), rng.randrange(size[1])],
               fill=(10, 10, 10), width=1)
    return img


def metrics_of(img: Image.Image) -> dict:
    small = img.copy()
    small.thumbnail((technical.WORK_SIDE, technical.WORK_SIDE))
    return technical.measure_array(np.asarray(small.convert("RGB")), img.width, img.height)


def score_of(metrics: dict) -> float:
    return scoring.technical_score(scoring.technical_parts(metrics))


def noisy(img: Image.Image, sigma: float) -> Image.Image:
    arr = np.asarray(img, dtype=np.float32)
    arr = arr + np.random.default_rng(1).normal(0, sigma, arr.shape)
    return Image.fromarray(np.clip(arr, 0, 255).astype("uint8"))


def test_blurry_scores_below_sharp_and_is_flagged():
    sharp, blur = metrics_of(detailed()), metrics_of(detailed().filter(ImageFilter.GaussianBlur(6)))
    assert blur["sharp_top"] < sharp["sharp_top"] / 5
    assert score_of(blur) < score_of(sharp) - 10
    flags, _ = scoring.describe(blur, scoring.technical_parts(blur))
    assert any(f.startswith("blurry") for f in flags)
    assert not any(f.startswith("blurry") for f in scoring.describe(sharp, scoring.technical_parts(sharp))[0])


def test_motion_blur_is_told_apart_from_defocus():
    img = detailed()
    arr = np.asarray(img, dtype=np.float32)
    kernel = 25                                   # smear sideways only
    moved = np.mean([np.roll(arr, s, axis=1) for s in range(kernel)], axis=0)
    flags, _ = scoring.describe(metrics_of(Image.fromarray(moved.astype("uint8"))),
                                scoring.technical_parts(metrics_of(Image.fromarray(moved.astype("uint8")))))
    assert "blurry (looks like motion blur)" in flags


def test_dark_and_bright_photos_score_lower_and_are_flagged():
    base = detailed()
    dark = Image.eval(base, lambda v: int(v * 0.25))
    bright = Image.eval(base, lambda v: min(255, int(v * 0.4 + 190)))
    clipped = Image.eval(base, lambda v: 255 if v > 90 else v)
    good = score_of(metrics_of(base))
    for name, img, flag in (("dark", dark, "too dark"), ("bright", bright, "too bright"), ("clipped", clipped, "highlights blown out")):
        m = metrics_of(img)
        assert score_of(m) < good - 8, name
        assert flag in scoring.describe(m, scoring.technical_parts(m))[0], name


def test_noise_is_measured_and_penalised():
    clean, grainy = metrics_of(detailed()), metrics_of(noisy(detailed(), 14))
    assert clean["noise_sigma"] < 3 < grainy["noise_sigma"]
    assert scoring.noise_part(grainy) < scoring.noise_part(clean) - 40
    assert "grainy" in scoring.describe(grainy, scoring.technical_parts(grainy))[0]


def test_small_pictures_rank_below_big_ones():
    big, small = metrics_of(detailed(size=(3000, 2250))), metrics_of(detailed(size=(500, 375)))
    assert big["megapixels"] > 6 and small["megapixels"] < 0.3
    assert scoring.resolution_part(small) < 5 < 60 < scoring.resolution_part(big)
    assert "very small" in scoring.describe(small, scoring.technical_parts(small))[0]


def test_flat_pictures_have_low_contrast_score():
    flat = Image.new("RGB", (800, 600), (128, 128, 128))
    m = metrics_of(flat)
    assert scoring.contrast_part(m) == 0 and "flat" in scoring.describe(m, scoring.technical_parts(m))[0]


def test_jpeg_blockiness_needs_heavy_compression(tmp_path):
    img = detailed(3, (1600, 1200))
    heavy, light = tmp_path / "heavy.jpg", tmp_path / "light.jpg"
    img.save(heavy, quality=8)
    img.save(light, quality=95)
    assert technical.measure_file(heavy)["blockiness"] > 1.25 > technical.measure_file(light)["blockiness"]
    flags = scoring.describe(technical.measure_file(heavy), scoring.technical_parts(technical.measure_file(heavy)))[0]
    assert "compression blocks" in flags


def test_blurry_photo_is_not_called_blocky(tmp_path):
    path = tmp_path / "soft.jpg"
    detailed(2, (1600, 1200)).filter(ImageFilter.GaussianBlur(6)).save(path, quality=92)
    assert technical.measure_file(path)["blockiness"] == 1.0


def test_measure_file_reads_png_and_rotated_jpeg(tmp_path):
    png = tmp_path / "a.png"
    detailed().save(png)
    m = technical.measure_file(png)
    assert m["width"] == 1200 and m["blockiness"] is None
    exif = Image.Exif()
    exif[0x0112] = 6                                # stored sideways: shown 900 wide, 1200 tall
    jpg = tmp_path / "b.jpg"
    detailed().save(jpg, exif=exif)
    assert (technical.measure_file(jpg)["width"], technical.measure_file(jpg)["height"]) == (900, 1200)


def test_unreadable_and_tiny_files_raise_a_clear_error(tmp_path):
    from photos_toolkit_mcp_server.core.imaging import ImageReadError

    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"not a picture")
    with pytest.raises(ImageReadError):
        technical.measure_file(bad)
    tiny = tmp_path / "tiny.png"
    Image.new("RGB", (10, 10), "white").save(tiny)
    with pytest.raises(ImageReadError, match="too small"):
        technical.measure_file(tiny)


def test_relative_sharpness_uses_the_folder_only_when_it_has_enough_photos():
    m = metrics_of(detailed())
    alone = scoring.sharpness_part(m)
    assert scoring.sharpness_part(m, [m["sharp_top"]] * 5) == alone              # too few photos: ignore the folder
    weaker_folder = [m["sharp_top"] * 0.2] * 30                                   # this photo beats the whole folder
    stronger_folder = [m["sharp_top"] * 5] * 30
    assert scoring.sharpness_part(m, weaker_folder) > scoring.sharpness_part(m, stronger_folder)
    assert scoring.fraction_below(5, []) == 50 and scoring.fraction_below(5, [1, 2, 9]) == pytest.approx(66.67, abs=0.1)


def test_weights_add_up_and_parts_stay_in_range():
    assert sum(scoring.WEIGHTS.values()) == 100
    for img in (detailed(), Image.new("RGB", (400, 300), "black"), Image.new("RGB", (400, 300), "white")):
        parts = scoring.technical_parts(metrics_of(img))
        assert all(0 <= v <= 100 for v in parts.model_dump().values())
