"""F2: turning photos into NEW files (rotate.py, the tools, the client command)."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from PIL import Image

from photos_toolkit_mcp_client.commands import BY_NAME, CommandError, build_arguments, parse_line
from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.core.imaging import register_heif
from photos_toolkit_mcp_server.features.edit import rotate
from photos_toolkit_mcp_server.features.edit.fix_models import PhotoTurn
from photos_toolkit_mcp_server.features.edit.service import EditError
from photos_toolkit_mcp_server.features.library.scanner import run_scan

from conftest import make_base_image

FILE_TIME_NS = 1_500_000_000_000_000_000


def quadrants(size=(320, 240)) -> Image.Image:
    """Top-left red, top-right green, bottom-left blue, bottom-right yellow."""
    img = Image.new("RGB", size)
    w, h = size
    for box, colour in (((0, 0, w // 2, h // 2), (255, 0, 0)), ((w // 2, 0, w, h // 2), (0, 255, 0)),
                        ((0, h // 2, w // 2, h), (0, 0, 255)), ((w // 2, h // 2, w, h), (255, 255, 0))):
        img.paste(colour, box)
    return img


def near(pixel, colour, tolerance=60) -> bool:
    return all(abs(a - b) <= tolerance for a, b in zip(pixel[:3], colour))


@pytest.fixture
def folder(tmp_path):
    register_heif()
    out = tmp_path / "photos"
    out.mkdir()
    quadrants().save(out / "level.jpg", quality=95)
    exif = Image.Exif()
    exif[0x0112] = 6                                         # "turn me 90 degrees clockwise"
    exif[0x010F] = "TestCam"
    quadrants((320, 240)).save(out / "sideways.jpg", quality=95, exif=exif)
    quadrants().save(out / "plain.png")
    make_base_image(7).resize((320, 240)).save(out / "phone.heic", format="HEIF")
    for p in out.iterdir():
        os.utime(p, ns=(FILE_TIME_NS, FILE_TIME_NS))
    return out


@pytest.fixture
def scanned(ctx, folder):
    run_scan(ctx, str(folder))
    return folder


def ids(ctx) -> dict[str, int]:
    out = rotate.list_photos(ctx, limit=60)
    return {p.name: p.id for p in out.photos}


def snapshot(folder: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir() if p.is_file()}


def test_list_photos_pages_with_upright_pictures(ctx, scanned):
    page = rotate.list_photos(ctx, limit=2)
    assert page.total == 4 and page.shown == 2 and "offset=2" in page.notes[0]
    assert all(p.thumbnail.startswith("data:image/jpeg") for p in page.photos)
    second = rotate.list_photos(ctx, offset=2, limit=2)
    assert {p.id for p in page.photos}.isdisjoint({p.id for p in second.photos})
    assert rotate.list_photos(ctx, folder=str(scanned)).total == 4


def test_dry_run_default_and_both_flags_needed(ctx, scanned):
    before = snapshot(scanned)
    plan = rotate.rotate_photos(ctx, [PhotoTurn(photo_id=ids(ctx)["level.jpg"], degrees=90)])
    assert plan.dry_run and plan.items[0].status == "new" and not ctx.settings.converted_dir.exists()
    with pytest.raises(EditError, match="dry_run=false AND confirm=true"):
        rotate.rotate_photos(ctx, [PhotoTurn(photo_id=1, degrees=90)], dry_run=False)
    with pytest.raises(EditError, match="Choose what to turn"):
        rotate.rotate_photos(ctx)
    assert snapshot(scanned) == before


def test_clockwise_turn_moves_the_corners_and_keeps_details(ctx, scanned):
    before = snapshot(scanned)
    pid = ids(ctx)["level.jpg"]
    result = rotate.rotate_photos(ctx, [PhotoTurn(photo_id=pid, degrees=90)], dry_run=False, confirm=True)
    assert result.written == 1
    out = ctx.settings.converted_dir / "level.jpg"
    with Image.open(out) as img:
        assert img.size == (240, 320)
        w, h = img.size
        # turned 90 degrees clockwise: old bottom-left (blue) is now top-left, old top-left (red) top-right
        assert near(img.getpixel((10, 10)), (0, 0, 255)) and near(img.getpixel((w - 10, 10)), (255, 0, 0))
        assert near(img.getpixel((w - 10, h - 10)), (0, 255, 0)) and near(img.getpixel((10, h - 10)), (255, 255, 0))
    assert out.stat().st_mtime_ns == FILE_TIME_NS
    assert snapshot(scanned) == before


def test_180_and_270(ctx, scanned):
    pid = ids(ctx)["plain.png"]
    rotate.rotate_photos(ctx, [PhotoTurn(photo_id=pid, degrees=180)], output_dir=str(ctx.settings.data_dir / "a"),
                         dry_run=False, confirm=True)
    with Image.open(ctx.settings.data_dir / "a" / "plain.png") as img:
        assert img.format == "PNG" and img.size == (320, 240) and near(img.getpixel((10, 10)), (255, 255, 0))
    rotate.rotate_photos(ctx, [PhotoTurn(photo_id=pid, degrees=270)], output_dir=str(ctx.settings.data_dir / "b"),
                         dry_run=False, confirm=True)
    with Image.open(ctx.settings.data_dir / "b" / "plain.png") as img:
        assert img.size == (240, 320) and near(img.getpixel((10, 10)), (0, 255, 0))


def test_straighten_bakes_the_turn_me_note_and_ignores_the_rest(ctx, scanned):
    plan = rotate.rotate_photos(ctx, straighten=True)
    assert [(i.name, i.why) for i in plan.items] == [("sideways.jpg", "turn-me note")]
    done = rotate.rotate_photos(ctx, straighten=True, dry_run=False, confirm=True)
    assert done.written == 1
    out = ctx.settings.converted_dir / "sideways.jpg"
    with Image.open(out) as img:
        assert img.size == (240, 320)                             # pixels really turned
        assert img.getexif().get(0x0112) in (None, 1)             # and the note is gone, so nothing turns it twice
        assert img.getexif().get(0x010F) == "TestCam"
        assert near(img.getpixel((10, 10)), (0, 0, 255))
    assert out.stat().st_mtime_ns == FILE_TIME_NS


def test_explicit_turn_wins_over_straighten_and_heic_becomes_jpeg(ctx, scanned):
    table = ids(ctx)
    result = rotate.rotate_photos(
        ctx, [PhotoTurn(photo_id=table["sideways.jpg"], degrees=180), PhotoTurn(photo_id=table["phone.heic"], degrees=90)],
        straighten=True)
    names = [(i.name, i.why) for i in result.items]
    assert names.count(("sideways.jpg", "asked")) == 1 and all(n != "sideways.jpg" or w == "asked" for n, w in names)
    heic = next(i for i in result.items if i.name == "phone.heic")
    assert heic.target_path.endswith(".jpg") and "HEIC cannot be written" in heic.reason


def test_errors_and_safety(ctx, scanned):
    table = ids(ctx)
    with pytest.raises(EditError, match="twice"):
        rotate.rotate_photos(ctx, [PhotoTurn(photo_id=1, degrees=90), PhotoTurn(photo_id=1, degrees=180)])
    with pytest.raises(EditError, match="not in the index"):
        rotate.rotate_photos(ctx, [PhotoTurn(photo_id=9999, degrees=90)])
    with pytest.raises(EditError, match="inside a photo folder"):
        rotate.rotate_photos(ctx, [PhotoTurn(photo_id=table["level.jpg"], degrees=90)], output_dir=str(scanned / "out"))
    ctx.settings.converted_dir.mkdir(parents=True)
    (ctx.settings.converted_dir / "level.jpg").write_bytes(b"mine")
    rotate.rotate_photos(ctx, [PhotoTurn(photo_id=table["level.jpg"], degrees=90)], dry_run=False, confirm=True)
    assert (ctx.settings.converted_dir / "level.jpg").read_bytes() == b"mine"
    assert (ctx.settings.converted_dir / "level (2).jpg").is_file()


def test_changed_original_is_skipped(ctx, scanned):
    pid = ids(ctx)["level.jpg"]
    (scanned / "level.jpg").write_bytes(b"changed")
    result = rotate.rotate_photos(ctx, [PhotoTurn(photo_id=pid, degrees=90)], dry_run=False, confirm=True)
    assert result.items[0].status == "skipped" and "changed" in result.items[0].reason and result.written == 0


def test_client_commands_and_text(ctx, scanned):
    name, values = parse_line("rotate --turns 12:90,15:270 --yes")
    args = build_arguments(BY_NAME[name], values)
    assert args["turns"] == [{"photo_id": 12, "degrees": 90}, {"photo_id": 15, "degrees": 270}]
    assert args["confirm"] is True and args["dry_run"] is False
    name, values = parse_line("rotate --straighten")
    args = build_arguments(BY_NAME[name], values)
    assert args["straighten"] is True and args["dry_run"] is True and "turns" not in args
    name, values = parse_line("rotate --turns 12:45")
    with pytest.raises(CommandError, match="--turns must look like"):
        build_arguments(BY_NAME[name], values)
    listing = format_result("photos", rotate.list_photos(ctx, limit=2).model_dump())
    assert "id " in listing and "level.jpg" in listing or "plain.png" in listing
    plan = format_result("rotate", rotate.rotate_photos(ctx, straighten=True).model_dump())
    assert plan.startswith("PLAN (nothing written yet)") and "turn me" in plan and "--yes" in plan
