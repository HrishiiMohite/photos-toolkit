"""The clues that decide whether a photo is a phone screenshot (features/edit/identify.py)."""
from __future__ import annotations

import pytest
from PIL import Image

from photos_toolkit_mcp_server.features.edit import identify


@pytest.mark.parametrize("name", [
    "Screenshot_2026-08-29-18-53-29-123_com.instagram.android.jpg",   # Xiaomi / Android
    "Screenshot_20231012_123456_Instagram.jpg",                        # Samsung
    "Screen Shot 2023-10-12 at 12.34.56.png",                          # older macOS
    "Screenshot 2023-10-12 at 12.34.56.png",                           # newer macOS / Windows
    "SCREENSHOT-1.PNG", "my screen_capture.png", "screencap-7.jpg", "Scrnshot001.bmp",
])
def test_names_that_say_screenshot(name):
    assert identify.NAME_SAYS_SCREENSHOT.search(name)


@pytest.mark.parametrize("name", ["IMG_20231012_123456.jpg", "DSC_0001.JPG", "holiday.png", "screen.jpg", "shot.jpg"])
def test_names_that_do_not(name):
    assert not identify.NAME_SAYS_SCREENSHOT.search(name)


def test_a_tall_phone_sized_jpeg_without_a_name_reaches_the_threshold():
    v = identify.add_exif_clues(identify.shape_clues(["x.jpg", None], 720, 1600, "JPEG"), identify.ExifFlags())
    assert v is not None and v.score == pytest.approx(0.55) and v.score >= identify.DEFAULT_MIN_SCORE
    assert any("tall" in r for r in v.reasons) and "no camera data" in v.reasons


def test_a_messaging_app_picture_at_16_by_9_stays_below_the_threshold():
    v = identify.add_exif_clues(identify.shape_clues(["x.jpg"], 1080, 1920, "JPEG"), identify.ExifFlags())
    assert v is not None and v.score == pytest.approx(0.40) and v.score < identify.DEFAULT_MIN_SCORE


def test_the_file_name_alone_is_enough_when_the_shape_is_odd():
    v = identify.shape_clues(["Screenshot_1.png"], 1000, 1500, "PNG")
    assert v.score == pytest.approx(0.50)
    assert identify.add_exif_clues(v, identify.ExifFlags()).score >= identify.DEFAULT_MIN_SCORE


def test_the_original_name_from_takeout_counts_too():
    assert identify.shape_clues(["abc123.jpg", "Screenshot_2023.jpg"], 1000, 1500, "JPEG").score >= 0.5


def test_a_camera_photo_is_never_a_screenshot():
    assert identify.add_exif_clues(identify.shape_clues(["Screenshot_1.png"], 1080, 2400, "PNG"),
                                   identify.ExifFlags(camera=True)) is None


def test_exif_that_says_screenshot_adds_to_the_score():
    v = identify.add_exif_clues(identify.shape_clues(["IMG_1.png"], 1000, 1500, "PNG"),
                                identify.ExifFlags(says_screenshot=True))
    assert v.score == pytest.approx(0.70) and "notes say screenshot" in v.reasons[-1]


def test_adding_clues_does_not_change_the_earlier_verdict():
    first = identify.shape_clues(["x.jpg"], 720, 1600, "JPEG")
    before = (first.score, list(first.reasons))
    identify.add_exif_clues(first, identify.ExifFlags())
    assert (first.score, first.reasons) == before


@pytest.mark.parametrize("size,name,expected", [
    ((720, 1600), "x.jpg", True),       # phone-shaped
    ((1200, 1600), "x.jpg", False),     # an ordinary portrait photo (4:3): not even opened
    ((1600, 720), "Screenshot_1.jpg", False),    # landscape
    ((1200, 1600), "Screenshot_1.jpg", True),    # the name is a reason to look
    ((1000, 1000), "x.jpg", False),
])
def test_which_photos_are_worth_opening(size, name, expected):
    assert identify.is_worth_opening([name], *size) is expected


def test_reading_the_photos_notes(tmp_path):
    img = Image.new("RGB", (100, 200), (5, 5, 5))
    plain = tmp_path / "plain.jpg"
    img.save(plain)
    exif = Image.Exif()
    exif[0x010F] = "Acme"
    cam = tmp_path / "cam.jpg"
    img.save(cam, exif=exif)
    note = Image.Exif()
    note.get_ifd(0x8769)[0x9286] = b"ASCII\x00\x00\x00Screenshot"
    noted = tmp_path / "noted.jpg"
    img.save(noted, exif=note)
    assert identify.read_exif_flags(plain) == identify.ExifFlags(False, False)
    assert identify.read_exif_flags(cam).camera is True
    assert identify.read_exif_flags(noted).says_screenshot is True


def test_unreadable_and_missing_files_give_none(tmp_path):
    (tmp_path / "broken.jpg").write_bytes(b"not an image")
    assert identify.read_exif_flags(tmp_path / "broken.jpg") is None
    assert identify.read_exif_flags(tmp_path / "missing.jpg") is None