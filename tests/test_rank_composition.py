"""Composition, colour and utility layers: synthetic scenes that fix the ORDER of scores, not exact numbers."""
from __future__ import annotations

import colorsys

import numpy as np
import pytest
from PIL import Image, ImageDraw

from photos_toolkit_mcp_server.features.rank import analysis, composition, scoring, utility

W, H = 960, 640


def _noise(seed: int, amount: float = 6.0):
    return np.random.default_rng(seed).normal(0, amount, (H, W, 1))


def scene(cx: float, cy: float, bg=(120, 150, 175), disc=(230, 120, 40), r=110) -> np.ndarray:
    img = Image.new("RGB", (W, H), bg)
    ImageDraw.Draw(img).ellipse((cx * W - r, cy * H - r, cx * W + r, cy * H + r), fill=disc)
    return np.clip(np.asarray(img, dtype=float) + _noise(1), 0, 255).astype(np.uint8)


def horizon(tilt_deg: float) -> np.ndarray:
    yy, xx = np.mgrid[0:H, 0:W]
    line = H * 0.62 + np.tan(np.radians(tilt_deg)) * (xx - W / 2)
    img = np.where((yy < line)[..., None], np.array([150, 190, 235]), np.array([60, 110, 70])).astype(float)
    return np.clip(img + _noise(2, 4.0), 0, 255).astype(np.uint8)


def composition_score(rgb: np.ndarray) -> float:
    return scoring.composition_score(scoring.composition_parts(composition.measure_array(rgb)))


def test_subject_on_a_third_beats_corner_and_edge():
    third = composition_score(scene(0.34, 0.36))
    corner = composition_score(scene(0.07, 0.08, r=70))
    assert third > corner + 4


def test_plain_background_beats_busy_texture():
    plain = scene(0.34, 0.5)
    busy = np.random.default_rng(5).integers(0, 255, (H, W, 3), dtype=np.uint8)
    assert composition_score(plain) > composition_score(busy) + 8
    assert composition.measure_array(busy)["background_detail"] > composition.measure_array(plain)["background_detail"]


def test_level_horizon_beats_tilted_horizon():
    level, tilted = composition.measure_array(horizon(0.0)), composition.measure_array(horizon(3.0))
    assert abs(tilted["tilt_degrees"]) > abs(level["tilt_degrees"]) + 1.5
    assert composition_score(horizon(0.0)) > composition_score(horizon(3.0))
    flags, _ = scoring.describe_composition(tilted, scoring.composition_parts(tilted))
    assert "tilted" in flags


def test_black_and_white_is_flagged_as_muted_not_penalised_to_zero():
    colour = scene(0.34, 0.4)
    grey = np.repeat(colour.mean(axis=2, keepdims=True), 3, axis=2).astype(np.uint8)
    m = composition.measure_array(grey)
    assert m["sat_mean"] < 0.05
    parts = scoring.composition_parts(m)
    assert parts.colour >= 40  # monochrome is a style, not a fault


def test_colour_cast_is_noticed():
    cast = np.clip(scene(0.34, 0.4).astype(float) * np.array([1.0, 0.8, 0.55]), 0, 255).astype(np.uint8)
    assert composition.measure_array(cast)["cast"] > composition.measure_array(scene(0.34, 0.4))["cast"]


def _palette(hues, size=64):
    tiles = [np.full((H, W // len(hues) + 1, 3), [int(255 * c) for c in colorsys.hsv_to_rgb(h, 0.7, 0.85)], dtype=np.uint8) for h in hues]
    return np.concatenate(tiles, axis=1)[:, :W]


def test_harmonious_palette_beats_random_rainbow():
    analogous = composition.measure_array(_palette([0.55, 0.58, 0.61, 0.64]))
    rainbow = composition.measure_array(_palette([0.0, 0.17, 0.33, 0.5, 0.67, 0.83]))
    assert analogous["harmony"] > rainbow["harmony"]


def test_saliency_finds_the_subject_side():
    left = composition.measure_array(scene(0.25, 0.5))
    right = composition.measure_array(scene(0.75, 0.5))
    assert left["focus_x"] < 0.45 < 0.55 < right["focus_x"]


def _doc_page() -> Image.Image:
    img = Image.new("RGB", (900, 1200), (246, 246, 242))
    d = ImageDraw.Draw(img)
    for y in range(120, 1100, 28):
        d.rectangle((90, y, 90 + int(np.random.default_rng(y).integers(500, 720)), y + 9), fill=(40, 40, 40))
    return img


def test_document_page_is_detected(tmp_path):
    path = tmp_path / "page.jpg"
    _doc_page().save(path, quality=90)
    out = analysis.measure_layers(path, {"utility"})["utility"]
    assert out["kind"] == "document"


def test_screenshot_by_name_is_detected(tmp_path):
    path = tmp_path / "Screenshot 2026-01-02 at 10.00.00.png"
    Image.fromarray(scene(0.4, 0.5)).save(path)
    assert analysis.measure_layers(path, {"utility"})["utility"]["kind"] == "screenshot"


def test_ordinary_photo_is_not_utility(tmp_path):
    path = tmp_path / "IMG_0001.jpg"
    Image.fromarray(scene(0.34, 0.4)).save(path, quality=92)
    assert analysis.measure_layers(path, {"utility"})["utility"]["kind"] is None


def test_utility_caps_the_combined_score():
    t, c = 90.0, 90.0
    normal = scoring.combined_score(t, c, None)
    capped = scoring.combined_score(t, c, "document")
    assert normal > 80 and capped <= scoring.UTILITY_CAP
    assert scoring.LAYER_MIX["technical"] + scoring.LAYER_MIX["composition"] == 100


def test_measure_layers_only_runs_what_is_needed(tmp_path):
    path = tmp_path / "a.jpg"
    Image.fromarray(scene(0.4, 0.4)).save(path, quality=90)
    assert set(analysis.measure_layers(path, {"composition"})) == {"composition"}
    assert set(analysis.measure_layers(path, set(analysis.LAYERS))) == set(analysis.LAYERS)
