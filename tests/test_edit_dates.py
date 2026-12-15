"""F3: suggesting dates and writing approved ones into NEW copies (dates.py, tools, client commands)."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

from photos_toolkit_mcp_client.commands import BY_NAME, CommandError, build_arguments
from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.core.imaging import read_exif_datetime, register_heif
from photos_toolkit_mcp_server.features.edit import dates
from photos_toolkit_mcp_server.features.edit.fix_models import DateFix
from photos_toolkit_mcp_server.features.edit.service import EditError
from photos_toolkit_mcp_server.features.library.scanner import run_scan

from conftest import make_base_image

FILE_TIME_NS = 1_500_000_000_000_000_000


@pytest.mark.parametrize("name,expected,has_time", [
    ("IMG_20240105_143022.jpg", datetime(2024, 1, 5, 14, 30, 22), True),
    ("PXL_20240105_143022123.jpg", datetime(2024, 1, 5, 14, 30, 22), True),
    ("Screenshot_2024-01-05-14-30-22.png", datetime(2024, 1, 5, 14, 30, 22), True),
    ("Screenshot 2024-01-05 at 14.30.22.png", datetime(2024, 1, 5, 14, 30, 22), True),
    ("IMG-20240105-WA0001.jpg", datetime(2024, 1, 5, 12, 0, 0), False),
    ("2019-12-31 23.59.58.jpg", datetime(2019, 12, 31, 23, 59, 58), True),
])
def test_dates_found_in_file_names(name, expected, has_time):
    assert dates.date_from_name(name) == (expected, has_time)


@pytest.mark.parametrize("name", ["IMG_1234.jpg", "photo.jpg", "IMG_20241345_101010.jpg", "IMG_18000101.jpg",
                                  "img_99999999.jpg", "scan_123456789012.jpg", "IMG_20991231.jpg"])
def test_names_without_a_believable_date(name):
    assert dates.date_from_name(name) is None


@pytest.fixture
def folder(tmp_path):
    register_heif()
    out = tmp_path / "photos"
    out.mkdir()
    base = lambda n: make_base_image(n).resize((320, 240))       # noqa: E731
    base(1).save(out / "IMG_20240105_143022.jpg", quality=92)                 # no EXIF date, date in name
    base(2).save(out / "IMG-20230704-WA0003.jpg", quality=92)                 # date only
    base(3).save(out / "IMG_0004.jpg", quality=92)                            # nothing to go on
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9003] = "2020:02:02 10:00:00"
    exif[0x010F] = "TestCam"
    base(4).save(out / "IMG_20240105_090000.jpg", quality=92, exif=exif)      # has a date, name disagrees
    base(5).save(out / "Screenshot_2022-03-04-05-06-07.png")
    base(6).save(out / "phone_20210101_101010.heic", format="HEIF")
    for p in out.iterdir():
        os.utime(p, ns=(FILE_TIME_NS, FILE_TIME_NS))
    return out


@pytest.fixture
def scanned(ctx, folder):
    run_scan(ctx, str(folder))
    return folder


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_suggestions_come_from_file_names(ctx, scanned):
    result = dates.suggest_dates(ctx)
    by_name = {s.name: s for s in result.suggestions}
    assert by_name["IMG_20240105_143022.jpg"].suggested_date == "2024-01-05 14:30:22"
    assert by_name["IMG_20240105_143022.jpg"].source == "file name" and by_name["IMG_20240105_143022.jpg"].fixable
    assert by_name["IMG-20230704-WA0003.jpg"].suggested_date == "2023-07-04 12:00:00"
    assert by_name["Screenshot_2022-03-04-05-06-07.png"].fixable
    assert by_name["phone_20210101_101010.heic"].fixable is False and "JPEG" in by_name["phone_20210101_101010.heic"].problem
    assert "IMG_0004.jpg" not in by_name and "IMG_20240105_090000.jpg" not in by_name
    assert result.scanned == 6 and result.with_date == 1 and result.no_suggestion == 1


def test_options_add_file_time_and_disagreeing_names(ctx, scanned):
    result = dates.suggest_dates(ctx, include_file_time=True, include_different=True)
    by_name = {s.name: s for s in result.suggestions}
    weak = by_name["IMG_0004.jpg"]
    assert weak.source == "file time" and weak.suggested_date.startswith("2017-07-1")
    diff = by_name["IMG_20240105_090000.jpg"]
    assert diff.current_date == "2020-02-02 10:00:00" and diff.suggested_date == "2024-01-05 09:00:00"


def test_paging(ctx, scanned):
    first = dates.suggest_dates(ctx, limit=1)
    assert first.total == 4 and first.shown == 1 and any("offset=1" in n for n in first.notes)


def test_dry_run_writes_nothing_and_needs_confirm(ctx, scanned, tmp_path):
    out = tmp_path / "fixed"
    plan = dates.fix_dates(ctx, use_file_names=True, output_dir=str(out))
    assert plan.dry_run and not out.exists()
    assert sorted(i.status for i in plan.items) == ["new", "new", "new", "skipped"]
    with pytest.raises(EditError, match="confirm=true"):
        dates.fix_dates(ctx, use_file_names=True, output_dir=str(out), dry_run=False)
    with pytest.raises(EditError, match="Choose what to fix"):
        dates.fix_dates(ctx, output_dir=str(out))


def test_jpeg_copy_keeps_the_exact_picture_and_gets_the_date(ctx, scanned, tmp_path):
    out = tmp_path / "fixed"
    source = scanned / "IMG_20240105_143022.jpg"
    before = digest(source)
    result = dates.fix_dates(ctx, use_file_names=True, output_dir=str(out), dry_run=False, confirm=True)
    assert result.written == 3 and result.failed == 0 and result.skipped == 1
    copy = out / "IMG_20240105_143022.jpg"
    assert digest(source) == before and not os.path.samefile(source, copy)
    assert read_exif_datetime(copy).replace(tzinfo=None) == datetime(2024, 1, 5, 14, 30, 22)
    with Image.open(source) as a, Image.open(copy) as b:
        assert a.tobytes() == b.tobytes()                          # same pixels, no new compression
    assert datetime.fromtimestamp(copy.stat().st_mtime) == datetime(2024, 1, 5, 14, 30, 22)
    png = out / "Screenshot_2022-03-04-05-06-07.png"
    assert read_exif_datetime(png).replace(tzinfo=None) == datetime(2022, 3, 4, 5, 6, 7)
    with Image.open(scanned / png.name) as a, Image.open(png) as b:
        assert a.tobytes() == b.tobytes()


def test_other_camera_details_survive(ctx, scanned, tmp_path):
    out = tmp_path / "fixed"
    dates.fix_dates(ctx, dates=[DateFix(photo_id=_id(ctx, "IMG_20240105_090000.jpg"), date="2019-06-07T08:09:10")],
                    output_dir=str(out), dry_run=False, confirm=True)
    with Image.open(out / "IMG_20240105_090000.jpg") as img:
        assert img.getexif().get(0x010F) == "TestCam"
    assert read_exif_datetime(out / "IMG_20240105_090000.jpg").replace(tzinfo=None) == datetime(2019, 6, 7, 8, 9, 10)


def _id(ctx, name):
    with ctx.db.session() as conn:
        return conn.execute("SELECT id FROM photos WHERE path LIKE ?", (f"%{name}",)).fetchone()["id"]


def test_chosen_date_wins_and_existing_copies_are_not_overwritten(ctx, scanned, tmp_path):
    out = tmp_path / "fixed"
    fix = [DateFix(photo_id=_id(ctx, "IMG_0004.jpg"), date="2018-08-08 08:08:08")]
    first = dates.fix_dates(ctx, dates=fix, output_dir=str(out), dry_run=False, confirm=True)
    second = dates.fix_dates(ctx, dates=fix, output_dir=str(out), dry_run=False, confirm=True)
    assert first.items[0].chosen_by == "you"
    assert sorted(p.name for p in out.iterdir()) == ["IMG_0004 (2).jpg", "IMG_0004.jpg"]
    assert second.items[0].target_path.endswith("IMG_0004 (2).jpg")


def test_bad_input_is_refused_clearly(ctx, scanned, tmp_path):
    ident = _id(ctx, "IMG_0004.jpg")
    for bad in ("yesterday", "1850-01-01", "2999-01-01"):
        with pytest.raises(EditError):
            dates.fix_dates(ctx, dates=[DateFix(photo_id=ident, date=bad)], output_dir=str(tmp_path / "o"))
    with pytest.raises(EditError, match="not in the index"):
        dates.fix_dates(ctx, dates=[DateFix(photo_id=99999, date="2020-01-01")], output_dir=str(tmp_path / "o"))
    with pytest.raises(EditError, match="only be fixed once"):
        dates.fix_dates(ctx, dates=[DateFix(photo_id=ident, date="2020-01-01")] * 2, output_dir=str(tmp_path / "o"))


def test_output_inside_the_photos_is_refused(ctx, scanned):
    with pytest.raises(EditError):
        dates.fix_dates(ctx, use_file_names=True, output_dir=str(scanned / "new"))


def test_a_changed_original_is_skipped(ctx, scanned, tmp_path):
    source = scanned / "IMG_20240105_143022.jpg"
    source.write_bytes(source.read_bytes() + b"\0")
    plan = dates.fix_dates(ctx, use_file_names=True, output_dir=str(tmp_path / "o"))
    changed = next(i for i in plan.items if i.name == source.name)
    assert changed.status == "skipped" and "changed" in changed.reason


def test_client_commands():
    cmd = BY_NAME["fix-dates"]
    args = build_arguments(cmd, {"dates": "12=2024-01-05T14:30:22, 15=2023-12-31", "yes": True})
    assert args["dates"] == [{"photo_id": 12, "date": "2024-01-05T14:30:22"}, {"photo_id": 15, "date": "2023-12-31"}]
    assert args["confirm"] is True and args["dry_run"] is False
    with pytest.raises(CommandError, match="--dates"):
        build_arguments(cmd, {"dates": "12:2024"})
    assert BY_NAME["dates"].tool == "edit_suggest_dates"


def test_formatters_show_the_plan():
    plan = {"dry_run": True, "output_dir": "/x", "planned": 1, "written": 0, "skipped": 0, "failed": 0, "items_shown": 1, "notes": [],
            "items": [{"photo_id": 3, "name": "a.jpg", "date": "2024-01-05 14:30:22", "chosen_by": "file name",
                       "target_path": "/x/a.jpg", "status": "new", "reason": None}]}
    text = format_result("fix-dates", plan)
    assert "PLAN" in text and "2024-01-05 14:30:22" in text and "--yes" in text
