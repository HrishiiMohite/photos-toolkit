"""Turning photos upright or by a chosen angle, always into NEW files.

Two ways to choose photos: by id with a clockwise angle (`turns`), or `straighten` which finds photos that carry
a "turn me" note (EXIF orientation) and saves them with the pixels really turned, so every program shows them
upright. The original is only read. JPEG is re-encoded at high quality (95); PNG and WEBP stay lossless-ish;
HEIC cannot be written, so it is saved as JPEG. Camera data and colour profile are kept; the new file gets
the original's file time. Nothing is written unless dry_run=false AND confirm=true.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from PIL import Image

from ...core.context import AppContext
from ...core.imaging import ImageReadError, data_uri, ensure_thumbnail, register_heif
from ...core.logging import safe_text
from ...core.platform import format_bytes, free_disk_bytes, resolve_user_path, safe_filename, to_long_path
from . import crop
from .convert import MAX_ITEMS_SHOWN, SOURCE_NAMES, _output_dir, _source_problem, _write_one
from .fix_models import ListPhotosResult, PhotoTile, PhotoTurn, RotateItem, RotatePhotosResult
from .service import EDIT_LOCK, EditError, _inside, _key

JPEG_QUALITY = 95
NOTE_DEGREES = {1: 0, 2: 0, 3: 180, 4: 180, 5: 90, 6: 90, 7: 270, 8: 270}   # what the 'turn me' note asks, clockwise
FORMAT_FOR = {"JPEG": ("JPEG", ".jpg"), "PNG": ("PNG", ".png"), "WEBP": ("WEBP", ".webp")}
ProgressFn = Callable[[int, int, str], None]


def _rows(ctx: AppContext, folder: str | None):
    with ctx.db.session() as conn:
        rows = conn.execute("SELECT id, path, size, mtime_ns, format, width, height, sha256 FROM photos ORDER BY path").fetchall()
    if not rows:
        raise EditError("The photo index is empty. Run library_scan_folder on a folder of photos first.")
    if folder:
        key = _key(str(resolve_user_path(folder)))
        rows = [r for r in rows if _inside(r["path"], key)]
        if not rows:
            raise EditError(f"No scanned photos are inside '{safe_text(folder)}'. Check the folder path, or run "
                            "library_scan_folder on it first.")
    return rows


def list_photos(ctx: AppContext, folder: str | None = None, offset: int = 0, limit: int = 24,
                thumbnail_size: int = 160) -> ListPhotosResult:
    """A page of scanned photos with small upright pictures, to choose which ones to turn."""
    rows = _rows(ctx, folder)
    page = rows[offset: offset + limit]
    tiles = []
    for row in page:
        thumb, error = None, None
        try:
            if not Path(row["path"]).is_file():
                error = "File not found. It may have been moved or deleted since the scan."
            else:
                cached = ensure_thumbnail(Path(row["path"]), row["sha256"], ctx.settings.thumbs_dir, size=thumbnail_size)
                thumb = data_uri(cached.read_bytes())
        except (ImageReadError, OSError, ValueError) as exc:
            error = safe_text(exc)
        tiles.append(PhotoTile(id=row["id"], name=Path(row["path"]).name, path=row["path"], width=row["width"],
                               height=row["height"], format=row["format"], thumbnail=thumb, thumbnail_error=error))
    notes = []
    if offset + len(page) < len(rows):
        notes.append(f"Showing {offset + 1}-{offset + len(page)} of {len(rows)}. Use offset={offset + len(page)} for the next page.")
    return ListPhotosResult(total=len(rows), offset=offset, shown=len(tiles), folder=folder, photos=tiles, notes=notes)


def _orientation(path: str) -> int:
    register_heif()
    try:
        with Image.open(to_long_path(Path(path))) as img:
            value = img.getexif().get(0x0112, 1)
            return value if value in NOTE_DEGREES else 1
    except Exception:
        return 1


def rotate_photos(
    ctx: AppContext, turns: list[PhotoTurn] | None = None, straighten: bool = False, folder: str | None = None,
    output_dir: str | None = None, dry_run: bool = True, confirm: bool = False, progress: ProgressFn | None = None,
) -> RotatePhotosResult:
    if not dry_run and not confirm:
        raise EditError(
            "Rotating needs both dry_run=false AND confirm=true. Run with dry_run=true first to see exactly "
            "which files would be made, then repeat with dry_run=false and confirm=true."
        )
    if not turns and not straighten:
        raise EditError("Choose what to turn: give turns (photo id and degrees clockwise) or set straighten=true.")
    ids = [t.photo_id for t in turns or []]
    if len(set(ids)) != len(ids):
        raise EditError("Each photo can only be turned once per run. A photo id appears twice in turns.")
    if not EDIT_LOCK.acquire(blocking=False):
        raise EditError("A screenshot, crop, conversion or rotation job is still running. Wait for it to finish, then try again.")
    try:
        return _rotate(ctx, turns or [], straighten, folder, output_dir, dry_run, progress)
    finally:
        EDIT_LOCK.release()


def _rotate(ctx, turns, straighten, folder, output_dir, dry_run, progress) -> RotatePhotosResult:
    out_folder, chosen = _output_dir(ctx, output_dir)
    rows = _rows(ctx, None)
    by_id = {r["id"]: r for r in rows}
    missing = [t.photo_id for t in turns if t.photo_id not in by_id]
    if missing:
        raise EditError(f"These photo ids are not in the index: {missing[:10]}. Use edit_list_photos to see valid ids.")
    plan: list[tuple[object, int, str]] = [(by_id[t.photo_id], t.degrees, "asked") for t in turns]
    chosen_ids = set(by_id) & {t.photo_id for t in turns}
    notes: list[str] = []
    if straighten:
        pool = _rows(ctx, folder) if folder else rows
        candidates = [r for r in pool if r["id"] not in chosen_ids and SOURCE_NAMES.get((r["format"] or "").upper()) != "heic"]
        for number, row in enumerate(candidates, start=1):
            if progress and number % 50 == 0:
                progress(number, len(candidates), f"Looking for 'turn me' notes: {number} of {len(candidates)}")
            if _orientation(row["path"]) != 1:
                plan.append((row, 0, "turn-me note"))
        if not any(why == "turn-me note" for _, _, why in plan):
            notes.append("No photo carries a 'turn me' note, so there is nothing to straighten.")

    reserved: set[str] = set()
    items: list[RotateItem] = []
    jobs: list[tuple[object, RotateItem]] = []
    for row, degrees, why in plan:
        source = Path(row["path"])
        kind = SOURCE_NAMES.get((row["format"] or "").upper())
        fmt, ext = FORMAT_FOR.get((row["format"] or "").upper(), ("JPEG", ".jpg"))
        item = RotateItem(photo_id=row["id"], name=source.name, source_path=str(source), degrees=degrees, why=why, status="skipped")
        items.append(item)
        problem = _source_problem(row)
        if problem:
            item.reason = problem
            continue
        item.target_path = str(crop.free_target(out_folder, safe_filename(source.stem, max_length=100) + ext, reserved))
        item.status = "new"
        if kind == "heic":
            item.reason = "saved as JPEG (HEIC cannot be written)"
        jobs.append((row, item))

    result = RotatePhotosResult(dry_run=dry_run, output_dir=str(out_folder), output_dir_chosen_by_caller=chosen,
                                quality=JPEG_QUALITY, planned=len(items), written=0, skipped=0, failed=0,
                                items=items, items_shown=0, notes=notes)
    if dry_run:
        result.notes.append(f"Nothing was written. Would make {len(jobs)} new file(s) in {out_folder}. To do it, repeat "
                            "with dry_run=false and confirm=true. Originals are never changed. JPEG files are saved "
                            f"again at quality {JPEG_QUALITY} (a very small, usually invisible loss).")
    else:
        _write_all(result, out_folder, jobs, progress)
    result.skipped = sum(i.status == "skipped" for i in items)
    result.failed = sum(i.status == "failed" for i in items)
    result.written = sum(i.status == "written" for i in items)
    if len(items) > MAX_ITEMS_SHOWN:
        result.notes.append(f"Showing {MAX_ITEMS_SHOWN} of {len(items)} items.")
        result.items = items[:MAX_ITEMS_SHOWN]
    result.items_shown = len(result.items)
    return result


def _write_all(result: RotatePhotosResult, folder: Path, jobs, progress) -> None:
    if not jobs:
        result.notes.append("There was nothing to write.")
        return
    if free_disk_bytes(folder) < sum(r["size"] for r, _ in jobs) * 2:
        raise EditError(f"Not enough free disk space in {folder}. Choose another folder with output_dir.")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise EditError(f"Could not create the output folder {folder}: {exc}") from exc
    for number, (row, item) in enumerate(jobs, start=1):
        if progress:
            progress(number, len(jobs), f"Turning {number} of {len(jobs)}: {item.name}")
        fmt = FORMAT_FOR.get((row["format"] or "").upper(), ("JPEG", ".jpg"))[0]
        try:
            written = _write_one(row, item, fmt, JPEG_QUALITY, item.degrees)
            item.target_path, item.status = str(written), "written"
            item.output_bytes = written.stat().st_size
        except Exception as exc:                          # one bad picture must not stop the others
            item.status, item.reason = "failed", safe_text(f"{type(exc).__name__}: {exc}")
    total = sum(i.output_bytes or 0 for i in result.items)
    done = sum(i.status == "written" for i in result.items)
    result.notes.append(f"Wrote {done} new file(s) ({format_bytes(total)}) to {folder}. The originals were not changed.")
