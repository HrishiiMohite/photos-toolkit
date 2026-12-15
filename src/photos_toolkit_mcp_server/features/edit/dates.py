"""Fixing photo dates: suggest a date, you approve it, it is written into a NEW copy.

Suggestions come from the file name (IMG_20240105_143022.jpg, Screenshot_2024-01-05-14-30-22.png,
IMG-20240105-WA0001.jpg ...) or, only if asked, from the file's own time (a weak guess). Nothing is guessed
for a photo that already has a date unless include_different is set and the file name disagrees by more than a day.

The copy is byte-for-byte the same picture: a JPEG gets a rewritten EXIF block and its pixels are not touched
(no new compression); a PNG is saved again without loss. HEIC, WEBP and other formats cannot be written this way
(convert them to JPEG first). The copy also gets the chosen date as its file time. Originals are only read.
Nothing is written unless dry_run=false AND confirm=true.
"""
from __future__ import annotations

import os
import re
import struct
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PIL import Image

from ...core.context import AppContext
from ...core.imaging import (_DATETIME, _DATETIME_DIGITIZED, _DATETIME_ORIGINAL, _EXIF_IFD, read_exif_datetime,
                             register_heif)
from ...core.logging import safe_text
from ...core.platform import format_bytes, free_disk_bytes, safe_filename, to_long_path
from . import crop
from .convert import MAX_ITEMS_SHOWN, _output_dir, _source_problem
from .fix_models import DateFix, DateSuggestion, FixDateItem, FixDatesResult, SuggestDatesResult
from .rotate import _rows
from .service import EDIT_LOCK, EditError

ProgressFn = Callable[[int, int, str], None]
WRITABLE = {"JPEG": ".jpg", "PNG": ".png"}
MIN_YEAR = 1990
NAME_DATE = re.compile(
    r"(?<!\d)((?:19|20)\d\d)[-_. ]?(0[1-9]|1[0-2])[-_. ]?(0[1-9]|[12]\d|3[01])(?!\d)"
    r"(?:(?:[-_. T]|at)*([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d))?"
)


def date_from_name(name: str, today: datetime | None = None) -> tuple[datetime, bool] | None:
    """A date found in a file name, and whether it also had a time. None if there is no believable date."""
    today = today or datetime.now()
    for match in NAME_DATE.finditer(Path(name).stem):
        y, mo, d, hh, mm, ss = match.groups()
        has_time = hh is not None
        try:
            moment = datetime(int(y), int(mo), int(d), int(hh or 12), int(mm or 0), int(ss or 0))
        except ValueError:
            continue
        if MIN_YEAR <= moment.year <= today.year and moment <= today:
            return moment, has_time
    return None


def parse_date(text: str) -> datetime:
    value = (text or "").strip().replace("T", " ").replace("/", "-")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y:%m:%d %H:%M:%S"):
        try:
            moment = datetime.strptime(value, fmt)
        except ValueError:
            continue
        if not MIN_YEAR <= moment.year <= datetime.now().year or moment > datetime.now():
            raise EditError(f"The date '{safe_text(text)}' is outside {MIN_YEAR} to today.")
        return moment
    raise EditError(f"'{safe_text(text)}' is not a date. Use YYYY-MM-DD HH:MM:SS, for example 2024-01-05 14:30:22.")


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def _current(path: str) -> datetime | None:
    found = read_exif_datetime(Path(path))
    return found.replace(tzinfo=None) if found else None


def suggest_dates(ctx: AppContext, folder: str | None = None, include_file_time: bool = False,
                  include_different: bool = False, offset: int = 0, limit: int = 60,
                  progress: ProgressFn | None = None) -> SuggestDatesResult:
    rows = _rows(ctx, folder)
    found: list[DateSuggestion] = []
    with_date = no_suggestion = 0
    for number, row in enumerate(rows, start=1):
        if progress and number % 25 == 0:
            progress(number, len(rows), f"Reading dates: {number} of {len(rows)}")
        current = _current(row["path"])
        from_name = date_from_name(Path(row["path"]).name)
        suggestion: tuple[datetime, str, str] | None = None
        if current is None:
            if from_name:
                moment, has_time = from_name
                suggestion = (moment, "file name", "date and time from the file name" if has_time
                              else "date from the file name (no time in the name, so 12:00 is used)")
            elif include_file_time:
                suggestion = (datetime.fromtimestamp(row["mtime_ns"] / 1e9), "file time",
                              "the time the file was last changed (a weak guess; it may be the day it was copied)")
        else:
            with_date += 1
            if include_different and from_name and abs((from_name[0] - current).days) > 1:
                suggestion = (from_name[0], "file name", f"the file name says a different day than the picture's date ({_stamp(current)})")
        if suggestion is None:
            no_suggestion += current is None
            continue
        suffix = {"JPEG": ".jpg", "PNG": ".png"}.get((row["format"] or "").upper())
        found.append(DateSuggestion(
            photo_id=row["id"], name=Path(row["path"]).name, path=row["path"], format=row["format"],
            current_date=_stamp(current) if current else None, suggested_date=_stamp(suggestion[0]),
            source=suggestion[1], detail=suggestion[2], fixable=suffix is not None,
            problem=None if suffix else f"{row['format']} files cannot be changed this way; convert to JPEG first",
        ))
    page = found[offset: offset + limit]
    notes = []
    if offset + len(page) < len(found):
        notes.append(f"Showing {offset + 1}-{offset + len(page)} of {len(found)}. Use offset={offset + len(page)} for the next page.")
    if no_suggestion and not include_file_time:
        notes.append(f"{no_suggestion} photo(s) have no date and no date in their name. Turn on 'include_file_time' to also get weak guesses from the file time.")
    return SuggestDatesResult(folder=folder, scanned=len(rows), with_date=with_date, without_date=len(rows) - with_date,
                              no_suggestion=no_suggestion, total=len(found), offset=offset, shown=len(page),
                              suggestions=page, notes=notes)


# ---------- writing ----------

def _exif_with_date(img: Image.Image, stamp: str) -> bytes:
    exif = img.getexif()
    shown = stamp.replace("-", ":")
    exif[_DATETIME] = shown
    inner = exif.get_ifd(_EXIF_IFD)
    inner[_DATETIME_ORIGINAL] = shown
    inner[_DATETIME_DIGITIZED] = shown
    return exif.tobytes()          # starts with b"Exif\0\0"


def _jpeg_with_exif(data: bytes, exif_block: bytes) -> bytes:
    """The same JPEG with its Exif block replaced. Pixels are never decoded or re-compressed."""
    if data[:2] != b"\xff\xd8":
        raise OSError("not a JPEG file")
    if len(exif_block) > 65533:
        raise OSError("the camera data is too large to rewrite")
    pos, kept = 2, []
    while pos + 4 <= len(data) and data[pos] == 0xFF:
        marker = data[pos + 1]
        if marker == 0xDA or marker == 0xD9:                 # start of picture data
            break
        (length,) = struct.unpack(">H", data[pos + 2: pos + 4])
        segment = data[pos: pos + 2 + length]
        if not (marker == 0xE1 and segment[4:10] == b"Exif\x00\x00"):
            kept.append((marker, segment))
        pos += 2 + length
    new = b"\xff\xe1" + struct.pack(">H", len(exif_block) + 2) + exif_block
    head, rest = (kept[:1], kept[1:]) if kept and kept[0][0] == 0xE0 else ([], kept)   # keep the JFIF header first
    return b"\xff\xd8" + b"".join(s for _, s in head) + new + b"".join(s for _, s in rest) + data[pos:]


def _write_copy(row, item: FixDateItem, moment: datetime) -> Path:
    source = Path(row["path"])
    stamp = _stamp(moment)
    register_heif()
    with Image.open(to_long_path(source)) as img:
        fmt = (img.format or "").upper()
        block = _exif_with_date(img, stamp)
        if fmt == "PNG":
            img.load()
            picture, icc = img.copy(), img.info.get("icc_profile")
    if fmt == "JPEG":
        payload = _jpeg_with_exif(Path(to_long_path(source)).read_bytes(), block)
    elif fmt == "PNG":
        import io
        buffer = io.BytesIO()
        options = {"exif": block, "optimize": True}
        if icc:
            options["icc_profile"] = icc
        picture.save(buffer, format="PNG", **options)
        payload = buffer.getvalue()
    else:
        raise OSError(f"{fmt} files cannot be changed this way")
    target = Path(item.target_path)
    for attempt in range(1, 1000):                           # opened with 'x': an existing file is never overwritten
        path = target if attempt == 1 else target.with_name(f"{target.stem} ({attempt}){target.suffix}")
        try:
            handle = open(to_long_path(path), "xb")
        except FileExistsError:
            continue
        try:
            with handle:
                handle.write(payload)
            with Image.open(to_long_path(path)) as check:     # read back what was written
                check.load()
                size = check.size
            read_back = read_exif_datetime(path)
            if size != (row["width"], row["height"]) and size != (row["height"], row["width"]):
                raise OSError("the file written has the wrong size")
            if read_back is None or _stamp(read_back.replace(tzinfo=None)) != stamp:
                raise OSError("the date was not saved correctly")
        except BaseException:
            try:
                os.unlink(to_long_path(path))
            except OSError:
                pass
            raise
        when = moment.timestamp()
        os.utime(to_long_path(path), (when, when))
        return path
    raise OSError(f"Could not find a free file name next to {target.name}")


def fix_dates(ctx: AppContext, dates: list[DateFix] | None = None, use_file_names: bool = False,
              folder: str | None = None, output_dir: str | None = None, dry_run: bool = True,
              confirm: bool = False, progress: ProgressFn | None = None) -> FixDatesResult:
    if not dry_run and not confirm:
        raise EditError("Fixing dates needs both dry_run=false AND confirm=true. Run with dry_run=true first to see "
                        "which files would be made, then repeat with dry_run=false and confirm=true.")
    if not dates and not use_file_names:
        raise EditError("Choose what to fix: give dates (photo id and date) or set use_file_names=true.")
    ids = [d.photo_id for d in dates or []]
    if len(set(ids)) != len(ids):
        raise EditError("Each photo can only be fixed once per run. A photo id appears twice in dates.")
    if not EDIT_LOCK.acquire(blocking=False):
        raise EditError("A screenshot, crop, conversion, rotation or date job is still running. Wait for it to finish, then try again.")
    try:
        return _fix(ctx, dates or [], use_file_names, folder, output_dir, dry_run, progress)
    finally:
        EDIT_LOCK.release()


def _fix(ctx, dates, use_file_names, folder, output_dir, dry_run, progress) -> FixDatesResult:
    out_folder, chosen = _output_dir(ctx, output_dir)
    everything = _rows(ctx, None)
    by_id = {r["id"]: r for r in everything}
    missing = [d.photo_id for d in dates if d.photo_id not in by_id]
    if missing:
        raise EditError(f"These photo ids are not in the index: {missing[:10]}. Use edit_suggest_dates to see valid ids.")
    plan: list[tuple[object, datetime, str]] = [(by_id[d.photo_id], parse_date(d.date), "you") for d in dates]
    done_ids = set(ids := {d.photo_id for d in dates})
    notes: list[str] = []
    if use_file_names:
        pool = _rows(ctx, folder) if folder else everything
        for number, row in enumerate(pool, start=1):
            if row["id"] in done_ids:
                continue
            if progress and number % 25 == 0:
                progress(number, len(pool), f"Reading dates: {number} of {len(pool)}")
            named = date_from_name(Path(row["path"]).name)
            if named and _current(row["path"]) is None:
                plan.append((row, named[0], "file name"))
        if not any(why == "file name" for _, _, why in plan):
            notes.append("No photo without a date has a date in its file name.")

    reserved: set[str] = set()
    items: list[FixDateItem] = []
    jobs: list[tuple[object, FixDateItem, datetime]] = []
    for row, moment, why in plan:
        source = Path(row["path"])
        item = FixDateItem(photo_id=row["id"], name=source.name, source_path=str(source), date=_stamp(moment),
                           chosen_by=why, status="skipped")
        items.append(item)
        ext = WRITABLE.get((row["format"] or "").upper())
        problem = _source_problem(row)
        if ext is None:
            item.reason = f"{row['format']} files cannot be changed this way; convert to JPEG first"
        elif problem:
            item.reason = problem
        else:
            item.target_path = str(crop.free_target(out_folder, safe_filename(source.stem, max_length=100) + ext, reserved))
            item.status = "new"
            jobs.append((row, item, moment))

    result = FixDatesResult(dry_run=dry_run, output_dir=str(out_folder), output_dir_chosen_by_caller=chosen,
                            planned=len(items), written=0, skipped=0, failed=0, items=items, items_shown=0, notes=notes)
    if dry_run:
        result.notes.append(f"Nothing was written. Would make {len(jobs)} new file(s) in {out_folder}. To do it, repeat "
                            "with dry_run=false and confirm=true. Originals are never changed.")
    elif not jobs:
        result.notes.append("There was nothing to write.")
    else:
        if free_disk_bytes(out_folder) < sum(r["size"] for r, _, _ in jobs) * 2:
            raise EditError(f"Not enough free disk space in {out_folder}. Choose another folder with output_dir.")
        try:
            out_folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise EditError(f"Could not create the output folder {out_folder}: {exc}") from exc
        for number, (row, item, moment) in enumerate(jobs, start=1):
            if progress:
                progress(number, len(jobs), f"Writing dates {number} of {len(jobs)}: {item.name}")
            try:
                written = _write_copy(row, item, moment)
                item.target_path, item.status = str(written), "written"
                item.output_bytes = written.stat().st_size
            except Exception as exc:                          # one bad picture must not stop the others
                item.status, item.reason = "failed", safe_text(f"{type(exc).__name__}: {exc}")
        total = sum(i.output_bytes or 0 for i in items)
        result.notes.append(f"Wrote {sum(i.status == 'written' for i in items)} new file(s) ({format_bytes(total)}) to "
                            f"{out_folder}. The originals were not changed. The new files carry the chosen date as their file time too.")
    result.skipped = sum(i.status == "skipped" for i in items)
    result.failed = sum(i.status == "failed" for i in items)
    result.written = sum(i.status == "written" for i in items)
    if len(items) > MAX_ITEMS_SHOWN:
        result.notes.append(f"Showing {MAX_ITEMS_SHOWN} of {len(items)} items.")
        result.items = items[:MAX_ITEMS_SHOWN]
    result.items_shown = len(result.items)
    return result
