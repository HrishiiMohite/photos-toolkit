"""C1: compressing photos into NEW files (media.py, photo.py, service.py, client command)."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from PIL import Image

from photos_toolkit_mcp_client.commands import BY_NAME, build_arguments, parse_line
from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.core.imaging import register_heif
from photos_toolkit_mcp_server.features.compress import service
from photos_toolkit_mcp_server.features.compress.service import CompressError
from photos_toolkit_mcp_server.features.library.scanner import run_scan

from conftest import make_base_image

FILE_TIME_NS = 1_450_000_000_000_000_000


def big(seed: int, size=(1200, 900)) -> Image.Image:
    return make_base_image(seed).resize(size)


def tagged_exif() -> Image.Exif:
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x010F] = "TestCam"
    return exif


@pytest.fixture
def tree(tmp_path):
    """photos/  trip/a.jpg (q98, tagged)  trip/deep/b.jpg  shot.png (uncompressed)  tiny.jpg (q40)  clip.mp4  notes.txt"""
    register_heif()
    root = tmp_path / "photos"
    (root / "trip" / "deep").mkdir(parents=True)
    big(1).save(root / "trip" / "a.jpg", quality=98, exif=tagged_exif())
    big(2).save(root / "trip" / "deep" / "b.jpg", quality=98)
    big(3, (600, 400)).save(root / "shot.png", compress_level=0)
    big(4, (600, 400)).save(root / "tiny.jpg", quality=40)
    (root / "clip.mp4").write_bytes(b"not a real video")
    (root / "notes.txt").write_text("hello")
    (root / ".hidden.jpg").write_bytes(b"x")
    for p in root.rglob("*"):
        if p.is_file():
            os.utime(p, ns=(FILE_TIME_NS, FILE_TIME_NS))
    return root


def snapshot(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file()}


def names(result) -> dict[str, object]:
    return {i.name: i for i in result.items}


def test_list_media_counts_without_a_scan(ctx, tree):
    out = service.list_media(ctx, str(tree))
    assert (out.photo_count, out.video_count, out.other_files_ignored) == (4, 1, 1)      # .hidden.jpg is not counted
    assert out.is_folder and out.total == 5 and out.photo_bytes > 0
    flat = service.list_media(ctx, str(tree), recursive=False)
    assert flat.photo_count == 2
    single = service.list_media(ctx, str(tree / "trip" / "a.jpg"))
    assert single.is_folder is False and single.total == 1
    with pytest.raises(CompressError, match="not a photo or video"):
        service.list_media(ctx, str(tree / "notes.txt"))
    with pytest.raises(CompressError, match="does not exist"):
        service.list_media(ctx, str(tree / "nope"))


def test_dry_run_default_writes_nothing_and_estimates(ctx, tree):
    before = snapshot(tree)
    plan = service.compress_media(ctx, [str(tree)])
    assert plan.dry_run and plan.written == 0 and not ctx.settings.compressed_dir.exists()
    assert {e.format for e in plan.estimates} == {"JPEG", "PNG"}
    assert plan.saved_bytes > 0 and 0 < plan.saved_percent < 100
    clip = names(plan)["clip.mp4"]                                     # not a real video: skipped, never a failure
    assert clip.status == "skipped" and ("could not be read" in clip.reason or "ffmpeg was not found" in clip.reason)
    assert snapshot(tree) == before
    with pytest.raises(CompressError, match="dry_run=false AND confirm=true"):
        service.compress_media(ctx, [str(tree)], dry_run=False)


def test_folder_run_writes_new_files_keeps_details_and_originals(ctx, tree):
    before = snapshot(tree)
    result = service.compress_media(ctx, [str(tree)], dry_run=False, confirm=True)
    out = ctx.settings.compressed_dir / "photos"
    a = out / "trip" / "a.jpg"
    assert a.is_file() and (out / "trip" / "deep" / "b.jpg").is_file() and (out / "shot.png").is_file()
    assert a.stat().st_size < (tree / "trip" / "a.jpg").stat().st_size
    assert a.stat().st_mtime_ns == FILE_TIME_NS
    with Image.open(a) as img:
        assert img.size == (1200, 900) and img.getexif().get(0x010F) == "TestCam" and img.getexif().get(0x0112) == 6
    item = names(result)["a.jpg"]
    assert item.status == "written" and item.similarity_label in ("invisible change", "very close", "close")
    assert result.written == 3 and result.saved_bytes > 0
    assert snapshot(tree) == before                                    # originals untouched


def test_png_is_repacked_without_any_change_to_the_picture(ctx, tree):
    service.compress_media(ctx, [str(tree)], dry_run=False, confirm=True)
    with Image.open(tree / "shot.png") as before, Image.open(ctx.settings.compressed_dir / "photos" / "shot.png") as after:
        assert after.format == "PNG" and before.convert("RGB").tobytes() == after.convert("RGB").tobytes()


def test_not_worth_it_is_left_alone(ctx, tree):
    result = service.compress_media(ctx, [str(tree)], dry_run=False, confirm=True)
    tiny = names(result)["tiny.jpg"]
    assert tiny.status == "skipped" and "left alone" in tiny.reason
    assert not (ctx.settings.compressed_dir / "photos" / "tiny.jpg").exists()


def test_quality_floor_protects_the_picture(ctx, tree):
    result = service.compress_media(ctx, [str(tree / "trip")], preset="strong", min_quality_db=60.0, dry_run=False, confirm=True)
    assert all(i.status == "skipped" and "visibly change" in i.reason for i in result.items)
    assert not (ctx.settings.compressed_dir / "trip").exists()


def test_single_file_and_rerun_never_overwrites(ctx, tree):
    first = service.compress_media(ctx, [str(tree / "trip" / "a.jpg")], dry_run=False, confirm=True)
    target = ctx.settings.compressed_dir / "a.jpg"
    assert first.written == 1 and target.is_file()
    target.write_bytes(b"edited by me")
    again = service.compress_media(ctx, [str(tree / "trip" / "a.jpg")], dry_run=False, confirm=True)
    assert again.written == 0 and "already exists" in again.items[0].reason and target.read_bytes() == b"edited by me"


def test_same_name_from_two_places_gets_two_files(ctx, tree):
    result = service.compress_media(ctx, [str(tree / "trip" / "a.jpg"), str(tree / "trip" / "deep" / "b.jpg"), str(tree / "trip" / "a.jpg")],
                                    dry_run=False, confirm=True)
    assert result.planned == 2 and result.written == 2                  # a duplicated selection is counted once


def test_max_side_shrinks_and_preset_quality(ctx, tree):
    result = service.compress_media(ctx, [str(tree / "trip" / "a.jpg")], max_side=800, photo_quality=70, dry_run=False, confirm=True)
    assert result.photo_quality == 70
    with Image.open(ctx.settings.compressed_dir / "a.jpg") as img:
        assert max(img.size) == 800
    with pytest.raises(CompressError, match="at least 800"):
        service.compress_media(ctx, [str(tree)], max_side=400)
    with pytest.raises(CompressError, match="between 60 and 95"):
        service.compress_media(ctx, [str(tree)], photo_quality=30)


def test_heic_is_skipped_unless_asked(ctx, tmp_path):
    register_heif()
    folder = tmp_path / "iphone"
    folder.mkdir()
    big(5, (800, 600)).save(folder / "IMG_1.heic", format="HEIF", quality=98)
    plan = service.compress_media(ctx, [str(folder)])
    assert plan.items[0].status == "skipped" and "include HEIC" in plan.items[0].reason
    asked = service.compress_media(ctx, [str(folder)], include_heic=True, dry_run=False, confirm=True)
    assert asked.items[0].status in ("written", "skipped") and asked.failed == 0


def test_lossless_webp_stays_lossless(ctx, tmp_path):
    folder = tmp_path / "w"
    folder.mkdir()
    big(6, (600, 400)).save(folder / "l.webp", lossless=True, quality=10, method=0)
    result = service.compress_media(ctx, [str(folder)], dry_run=False, confirm=True)
    item = result.items[0]
    assert item.status in ("written", "skipped") and item.similarity_label in (None, "identical")
    if item.status == "written":
        with Image.open(folder / "l.webp") as a, Image.open(ctx.settings.compressed_dir / "w" / "l.webp") as b:
            assert a.convert("RGB").tobytes() == b.convert("RGB").tobytes()


def test_output_folder_rules(ctx, tree, tmp_path):
    with pytest.raises(CompressError, match="inside the folder you chose"):
        service.compress_media(ctx, [str(tree)], output_dir=str(tree / "out"))
    run_scan(ctx, str(tree))
    with pytest.raises(CompressError, match="inside a photo folder"):
        service.compress_media(ctx, [str(tree / "trip" / "a.jpg")], output_dir=str(tree / "more"))
    with pytest.raises(CompressError, match="full path"):
        service.compress_media(ctx, [str(tree)], output_dir="relative/out")
    with pytest.raises(CompressError, match="No photos or videos"):
        empty = tmp_path / "empty"
        empty.mkdir()
        service.compress_media(ctx, [str(empty)])


def test_client_commands_and_text(ctx, tree):
    name, values = parse_line(f"compress {tree} {tree}/trip/a.jpg --preset strong --quality 70 --min-saving 5 --include-heic --yes")
    args = build_arguments(BY_NAME[name], values)
    assert args["paths"] == [str(tree), f"{tree}/trip/a.jpg"] and args["preset"] == "strong" and args["photo_quality"] == 70
    assert args["min_saving_percent"] == 5 and args["include_heic"] is True and args["confirm"] is True and args["dry_run"] is False
    name, values = parse_line(f"compress {tree}")
    assert build_arguments(BY_NAME[name], values)["dry_run"] is True
    plan = format_result("compress", service.compress_media(ctx, [str(tree)]).model_dump())
    assert plan.startswith("PLAN (nothing written yet)") and "--yes" in plan and "JPEG:" in plan
    done = format_result("compress", service.compress_media(ctx, [str(tree)], dry_run=False, confirm=True).model_dump())
    assert done.startswith("Wrote 3 file(s)") and "Delete the originals yourself" in done
    listing = format_result("media", service.list_media(ctx, str(tree)).model_dump())
    assert "4 photo(s)" in listing and "1 video(s)" in listing


def test_cannot_compress_is_clear_in_estimate_and_run(ctx, tmp_path):
    """Files that cannot get smaller are shown as skipped, not 'would make', with one clear message."""
    folder = tmp_path / "already_small"
    folder.mkdir()
    big(4, (600, 400)).save(folder / "tiny.jpg", quality=30)
    out = tmp_path / "out"
    plan = service.compress_media(ctx, [str(folder)], min_saving_percent=90, output_dir=str(out))
    assert plan.cannot_compress and plan.to_make == 0
    assert plan.message == "Cannot compress. Please select lower compression values."
    assert plan.items[0].status == "skipped" and "skipped" in plan.items[0].reason
    assert plan.source_bytes == 0 and plan.result_bytes == 0
    text = "\n".join(format_result("compress", plan.model_dump(mode="json")).splitlines())
    assert text.startswith("Cannot compress. Please select lower compression values.")
    done = service.compress_media(ctx, [str(folder)], min_saving_percent=90, output_dir=str(out), dry_run=False, confirm=True)
    assert done.cannot_compress and done.written == 0 and done.skipped == 1
    assert not list(out.rglob("*.jpg"))


def test_normal_run_has_no_cannot_compress_message(ctx, tree):
    plan = service.compress_media(ctx, [str(tree)])
    assert plan.to_make > 0 and not plan.cannot_compress and plan.message is None
