"""F1: converting formats into NEW files (convert.py, the tool, the client command)."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from PIL import Image

from photos_toolkit_mcp_client.commands import BY_NAME, build_arguments, parse_line
from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.core.imaging import read_exif_datetime, register_heif
from photos_toolkit_mcp_server.features.edit import convert
from photos_toolkit_mcp_server.features.edit.service import EditError
from photos_toolkit_mcp_server.features.library.scanner import run_scan

from conftest import make_base_image as _base


def make_base_image(seed: int, size: tuple[int, int] = (320, 240)) -> Image.Image:
    return _base(seed).resize(size)

FILE_TIME_NS = 1_600_000_000_000_000_000


def tagged_exif(orientation: int = 1) -> Image.Exif:
    exif = Image.Exif()
    exif[0x0112] = orientation
    exif[0x010F] = "TestCam"
    exif.get_ifd(0x8769)[0x9003] = "2021:03:04 05:06:07"
    return exif


@pytest.fixture
def mixed(tmp_path):
    """A folder with two HEICs, a JPEG that carries a "turn me" note, a transparent PNG, a JPEG and a WEBP."""
    register_heif()
    folder = tmp_path / "mixed"
    folder.mkdir()
    base = make_base_image(3, (320, 240))                         # landscape pixels, note says "turn 90 degrees"
    base.save(folder / "turned.heic", format="HEIF", quality=90, exif=tagged_exif())
    base.save(folder / "sideways.jpg", quality=92, exif=tagged_exif(6))
    make_base_image(4, (200, 150)).save(folder / "plain.heic", format="HEIF", quality=90)
    clear = Image.new("RGBA", (120, 90), (255, 0, 0, 0))
    clear.paste((0, 0, 255, 255), (0, 0, 60, 90))
    clear.save(folder / "clear.png")
    make_base_image(5, (160, 120)).save(folder / "photo.jpg", quality=90)
    make_base_image(6, (160, 120)).save(folder / "pic.webp", quality=90)
    for p in folder.iterdir():
        os.utime(p, ns=(FILE_TIME_NS, FILE_TIME_NS))
    return folder


@pytest.fixture
def scanned(ctx, mixed):
    run_scan(ctx, str(mixed))
    return mixed


def snapshot(folder: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir() if p.is_file()}


def test_dry_run_is_the_default_and_writes_nothing(ctx, scanned):
    before = snapshot(scanned)
    result = convert.convert_photos(ctx)
    assert result.dry_run and result.written == 0
    assert sorted(i.name for i in result.items if i.status == "new") == ["plain.heic", "turned.heic"]
    assert not ctx.settings.converted_dir.exists() and snapshot(scanned) == before


def test_both_flags_are_required_to_write(ctx, scanned):
    with pytest.raises(EditError, match="dry_run=false AND confirm=true"):
        convert.convert_photos(ctx, dry_run=False, confirm=False)
    assert not ctx.settings.converted_dir.exists()


def test_heic_to_jpeg_keeps_upright_pixels_exif_and_file_time(ctx, scanned):
    before = snapshot(scanned)
    result = convert.convert_photos(ctx, dry_run=False, confirm=True)
    assert result.written == 2 and result.failed == 0
    out = ctx.settings.converted_dir / "turned.jpg"
    with Image.open(out) as img:
        assert img.format == "JPEG"
        assert img.size == (320, 240)
        assert img.getexif().get(0x010F) == "TestCam"
    assert read_exif_datetime(out).strftime("%Y-%m-%d %H:%M:%S") == "2021-03-04 05:06:07"
    assert out.stat().st_mtime_ns == FILE_TIME_NS
    assert snapshot(scanned) == before                             # originals untouched


def test_a_turn_me_note_is_applied_once(ctx, scanned):
    convert.convert_photos(ctx, from_formats=["jpeg"], target_format="png", dry_run=False, confirm=True)
    with Image.open(ctx.settings.converted_dir / "sideways.png") as img:
        assert img.size == (240, 320)                              # turned upright: width and height swapped
        assert img.getexif().get(0x0112) in (None, 1)              # no program turns it a second time
        assert img.getexif().get(0x010F) == "TestCam"


def test_other_targets_and_alpha(ctx, scanned):
    to_png = convert.convert_photos(ctx, from_formats=["webp", "jpeg"], target_format="png", dry_run=False, confirm=True,
                                    output_dir=str(ctx.settings.data_dir / "png"))
    assert to_png.written == 3
    assert {p.suffix for p in (ctx.settings.data_dir / "png").iterdir()} == {".png"}
    jpg = convert.convert_photos(ctx, from_formats=["png"], dry_run=False, confirm=True,
                                 output_dir=str(ctx.settings.data_dir / "j"))
    with Image.open(ctx.settings.data_dir / "j" / "clear.jpg") as img:
        assert img.mode == "RGB" and img.getpixel((100, 50))[0] > 240 and img.getpixel((100, 50))[1] > 240   # clear area is white
    webp = convert.convert_photos(ctx, from_formats=["png"], target_format="webp", dry_run=False, confirm=True,
                                  output_dir=str(ctx.settings.data_dir / "w"))
    with Image.open(ctx.settings.data_dir / "w" / "clear.webp") as img:
        assert img.format == "WEBP" and img.mode == "RGBA"
    assert jpg.written == webp.written == 1


def test_same_format_is_skipped(ctx, scanned):
    result = convert.convert_photos(ctx, from_formats=["jpeg"], target_format="jpeg")
    assert {i.status for i in result.items} == {"skipped"} and result.items[0].reason == "already JPEG"


def test_existing_files_are_never_overwritten(ctx, scanned):
    ctx.settings.converted_dir.mkdir(parents=True)
    (ctx.settings.converted_dir / "plain.jpg").write_bytes(b"my own file")
    result = convert.convert_photos(ctx, dry_run=False, confirm=True)
    assert (ctx.settings.converted_dir / "plain.jpg").read_bytes() == b"my own file"
    assert (ctx.settings.converted_dir / "plain (2).jpg").is_file() and result.written == 2


def test_same_name_in_two_folders_gets_two_files(ctx, tmp_path):
    register_heif()
    for sub in ("a", "b"):
        (tmp_path / sub).mkdir()
        make_base_image(len(sub) + ord(sub), (100, 80)).save(tmp_path / sub / "IMG_1.heic", format="HEIF")
        run_scan(ctx, str(tmp_path / sub))
    result = convert.convert_photos(ctx, dry_run=False, confirm=True)
    assert sorted(p.name for p in ctx.settings.converted_dir.iterdir()) == ["IMG_1 (2).jpg", "IMG_1.jpg"] and result.written == 2


def test_changed_original_is_skipped_and_broken_one_does_not_stop_the_rest(ctx, scanned):
    (scanned / "plain.heic").write_bytes(b"changed afterwards")
    result = convert.convert_photos(ctx, dry_run=False, confirm=True)
    by_name = {i.name: i for i in result.items}
    assert by_name["plain.heic"].status == "skipped" and "changed" in by_name["plain.heic"].reason
    assert by_name["turned.heic"].status == "written"


def test_folder_filter_and_errors(ctx, scanned, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    with pytest.raises(EditError, match="No scanned photos"):
        convert.convert_photos(ctx, folder=str(other))
    with pytest.raises(EditError, match="target_format"):
        convert.convert_photos(ctx, target_format="gif")
    with pytest.raises(EditError, match="from_formats"):
        convert.convert_photos(ctx, from_formats=["bmp"])
    inside = scanned / "out"
    with pytest.raises(EditError, match="inside a photo folder"):
        convert.convert_photos(ctx, output_dir=str(inside))


def test_empty_index_is_explained(ctx):
    with pytest.raises(EditError, match="index is empty"):
        convert.convert_photos(ctx)


def test_client_command_and_text(ctx, scanned):
    name, values = parse_line("convert --from heic,png --to webp --quality 80 --yes")
    args = build_arguments(BY_NAME[name], values)
    assert args["confirm"] is True and args["dry_run"] is False
    assert args["from_formats"] == ["heic", "png"] and args["target_format"] == "webp" and args["quality"] == 80
    name, values = parse_line("convert")
    args = build_arguments(BY_NAME[name], values)
    assert args["dry_run"] is True and args["confirm"] is False
    plan = convert.convert_photos(ctx).model_dump()
    text = format_result("convert", plan)
    assert text.startswith("PLAN (nothing written yet)") and "--yes" in text and "turned.heic" in text
    done = convert.convert_photos(ctx, dry_run=False, confirm=True).model_dump()
    assert format_result("convert", done).startswith("Wrote 2 JPEG file(s)")
