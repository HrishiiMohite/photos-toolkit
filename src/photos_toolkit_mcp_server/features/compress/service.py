"""compress_media: plan and write smaller COPIES of photos (videos arrive in the next stage).

Rules: originals are only read; every result is a NEW file in the output folder (the folder structure is copied);
an existing file is never overwritten (a rerun skips what is already there); a file that would not get at least
`min_saving_percent` smaller, or whose picture would visibly change, is skipped and nothing is written for it.
Nothing is written unless dry_run=false AND confirm=true.
"""
from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from ...core.context import AppContext
from ...core.logging import safe_text
from ...core.outputs import OutputDirError, ensure_outside_library, resolve_output_dir
from ...core.platform import format_bytes, free_disk_bytes, safe_filename, to_long_path
from ..edit.service import EDIT_LOCK
from . import media, photo
from .media import MediaError, MediaFile
from .models import CompressItem, CompressResult, FormatEstimate, ListMediaResult, MediaEntry
from .photo import PhotoSkip
from .presets import (DEFAULT_MIN_QUALITY_DB, DEFAULT_MIN_SAVING_PERCENT, DEFAULT_PRESET, MIN_SIDE,
                      PHOTO_QUALITY_RANGE, PRESETS)

MAX_ITEMS_SHOWN = 100
SAMPLE_SIZE = 8
VIDEO_LATER = "video compression is not available yet"
HEIC_SKIP = ("HEIC is already efficient, and saving it again can drop HDR detail. "
             "Tick 'include HEIC' (include_heic=true) to compress it anyway")
ProgressFn = Callable[[int, int, str], None]


class CompressError(Exception):
    """Something the person can fix. The message says what and how."""


def _output_dir(ctx: AppContext, requested: str | None) -> tuple[Path, bool]:
    try:
        folder, chosen = resolve_output_dir(requested, ctx.settings.compressed_dir)
        with ctx.db.session() as conn:
            ensure_outside_library(conn, folder)
    except OutputDirError as exc:
        raise CompressError(str(exc)) from exc
    return folder, chosen


def list_media(ctx: AppContext, path: str, recursive: bool = True, offset: int = 0, limit: int = 50) -> ListMediaResult:
    """Photos and videos in a folder (or one file) with their sizes, to decide what to compress."""
    try:
        files, ignored = media.collect([path], recursive)
    except MediaError as exc:
        raise CompressError(str(exc)) from exc
    photos = [f for f in files if f.kind == "photo"]
    videos = [f for f in files if f.kind == "video"]
    page = files[offset: offset + limit]
    notes = []
    if offset + len(page) < len(files):
        notes.append(f"Showing {offset + 1}-{offset + len(page)} of {len(files)}. Use offset={offset + len(page)} for the next page.")
    return ListMediaResult(
        path=path, is_folder=Path(os.path.expanduser(path)).is_dir(), recursive=recursive,
        photo_count=len(photos), photo_bytes=sum(f.size for f in photos),
        video_count=len(videos), video_bytes=sum(f.size for f in videos), other_files_ignored=ignored,
        total=len(files), offset=offset, shown=len(page),
        files=[MediaEntry(name=f.path.name, path=str(f.path), relative_path=f.relative, kind=f.kind, size_bytes=f.size) for f in page],
        notes=notes)


def _target(out: Path, f: MediaFile) -> Path:
    parts = [safe_filename(p, max_length=120) for p in f.relative.split("/")]
    return out.joinpath(safe_filename(f.root.name or "folder", max_length=120), *parts) if f.root_is_folder else out.joinpath(*parts)


def _format_name(path: Path) -> str:
    return {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP", ".heic": "HEIC", ".heif": "HEIC"}.get(path.suffix.lower(), path.suffix.upper().lstrip(".") or "?")


def compress_media(
    ctx: AppContext, paths: list[str], preset: str = DEFAULT_PRESET, photo_quality: int | None = None,
    max_side: int | None = None, min_saving_percent: int = DEFAULT_MIN_SAVING_PERCENT,
    min_quality_db: float = DEFAULT_MIN_QUALITY_DB, include_heic: bool = False, recursive: bool = True,
    output_dir: str | None = None, dry_run: bool = True, confirm: bool = False, progress: ProgressFn | None = None,
) -> CompressResult:
    if not dry_run and not confirm:
        raise CompressError("Compressing needs both dry_run=false AND confirm=true. Run with dry_run=true first to see "
                            "the plan and the estimate, then repeat with dry_run=false and confirm=true.")
    if preset not in PRESETS:
        raise CompressError(f"preset must be one of: {', '.join(PRESETS)}.")
    low, high = PHOTO_QUALITY_RANGE
    quality = PRESETS[preset].photo_quality if photo_quality is None else photo_quality
    if not low <= quality <= high:
        raise CompressError(f"photo_quality must be between {low} and {high}.")
    if max_side is not None and max_side < MIN_SIDE:
        raise CompressError(f"max_side must be at least {MIN_SIDE} pixels (or leave it out to keep the size).")
    if not EDIT_LOCK.acquire(blocking=False):
        raise CompressError("Another job (crop, convert, turn or compress) is still running. Wait for it to finish, then try again.")
    try:
        return _run(ctx, paths, preset, quality, max_side, min_saving_percent, min_quality_db, include_heic, recursive,
                    output_dir, dry_run, progress)
    finally:
        EDIT_LOCK.release()


def _sample(entries: list[tuple[MediaFile, CompressItem]], quality, max_side, progress) -> dict[str, tuple[int, int, float]]:
    """Compress a few photos of each format in memory. Returns format -> (files, sampled, average ratio new/old)."""
    by_format: dict[str, list[tuple[MediaFile, CompressItem]]] = defaultdict(list)
    for f, item in entries:
        by_format[item.source_format].append((f, item))
    out: dict[str, tuple[int, int, float]] = {}
    for fmt, group in by_format.items():
        group = sorted(group, key=lambda e: e[0].size)
        step = max(len(group) // SAMPLE_SIZE, 1)
        picks = group[::step][:SAMPLE_SIZE]
        ratios = []
        for number, (f, item) in enumerate(picks, start=1):
            if progress:
                progress(number, len(picks), f"Estimating {fmt}: {number} of {len(picks)}")
            try:
                result = photo.compress_photo(f.path, quality, max_side)
                ratios.append(min(len(result.data) / max(f.size, 1), 1.0))
            except (PhotoSkip, OSError, Exception):
                ratios.append(1.0)
        out[fmt] = (len(group), len(picks), sum(ratios) / len(ratios) if ratios else 1.0)
    return out


def _run(ctx, paths, preset, quality, max_side, min_saving, min_db, include_heic, recursive, output_dir, dry_run, progress):
    out_folder, chosen = _output_dir(ctx, output_dir)
    try:
        files, ignored = media.collect(paths, recursive, exclude=out_folder)
    except MediaError as exc:
        raise CompressError(str(exc)) from exc
    if not files:
        raise CompressError("No photos or videos were found there." + (f" ({ignored} other files were ignored.)" if ignored else ""))

    reserved: set[str] = set()
    todo: list[tuple[MediaFile, CompressItem]] = []
    items: list[CompressItem] = []
    for f in files:
        item = CompressItem(name=f.path.name, source_path=str(f.path), kind=f.kind, source_format=_format_name(f.path),
                            source_bytes=f.size, status="skipped")
        items.append(item)
        if f.kind == "video":
            item.reason = VIDEO_LATER
            continue
        if item.source_format == "HEIC" and not include_heic:
            item.reason = HEIC_SKIP
            continue
        target = _target(out_folder, f)
        if str(target).casefold() in reserved:
            n = 2
            while str(target.with_name(f"{target.stem} ({n}){target.suffix}")).casefold() in reserved:
                n += 1
            target = target.with_name(f"{target.stem} ({n}){target.suffix}")
        elif os.path.lexists(to_long_path(target)):
            item.reason = "already exists in the output folder (a rerun never overwrites)"
            continue
        reserved.add(str(target).casefold())
        item.target_path, item.status = str(target), "new"
        todo.append((f, item))

    notes: list[str] = []
    estimates: list[FormatEstimate] = []
    ratios: dict[str, float] = {}
    if dry_run:
        sample = _sample(todo, quality, max_side, progress)
        for fmt, (count, sampled, ratio) in sample.items():
            ratios[fmt] = ratio
            estimates.append(FormatEstimate(format=fmt, files=count, sampled=sampled, average_saving_percent=round((1 - ratio) * 100, 1)))
        for f, item in todo:
            ratio = ratios.get(item.source_format, 1.0)
            item.estimated_bytes = int(f.size * ratio)
            item.saved_percent = round((1 - ratio) * 100, 1)
            if (1 - ratio) * 100 < min_saving:
                item.reason = f"would only be about {item.saved_percent:g}% smaller, so it would be skipped"
        notes.append("This is an estimate from a few sample photos of each format; nothing was written. To do it, repeat with "
                     "dry_run=false and confirm=true. Originals are never changed or moved.")
    else:
        _write_all(out_folder, todo, quality, max_side, min_saving, min_db, progress, notes)

    would = [i for i in items if i.status in ("new", "written") and not (dry_run and (i.reason or "").startswith("would only"))]
    source_total = sum(i.source_bytes for i in would)
    result_total = sum((i.output_bytes if i.output_bytes is not None else i.estimated_bytes) or i.source_bytes for i in would)
    result = CompressResult(
        dry_run=dry_run, output_dir=str(out_folder), output_dir_chosen_by_caller=chosen, preset=preset, photo_quality=quality,
        min_saving_percent=min_saving, min_quality_db=min_db, max_side=max_side, planned=len(items),
        written=sum(i.status == "written" for i in items), skipped=sum(i.status == "skipped" for i in items),
        failed=sum(i.status == "failed" for i in items), source_bytes=source_total, result_bytes=result_total,
        saved_bytes=max(source_total - result_total, 0),
        saved_percent=round((1 - result_total / source_total) * 100, 1) if source_total else 0.0,
        estimates=estimates, items=items, items_shown=0, notes=notes)
    if any(i.kind == "video" for i in items):
        result.notes.append(f"{sum(i.kind == 'video' for i in items)} video(s) were left out: {VIDEO_LATER}.")
    if any(i.reason == HEIC_SKIP for i in items):
        result.notes.append(f"HEIC photos were left out. {HEIC_SKIP}.")
    if ignored:
        result.notes.append(f"{ignored} other file(s) (not photos or videos) were ignored.")
    if len(items) > MAX_ITEMS_SHOWN:
        result.notes.append(f"Showing {MAX_ITEMS_SHOWN} of {len(items)} items; the totals count all of them.")
        result.items = items[:MAX_ITEMS_SHOWN]
    result.items_shown = len(result.items)
    return result


def _write_all(folder: Path, todo, quality, max_side, min_saving, min_db, progress, notes) -> None:
    if not todo:
        notes.append("There was nothing to write.")
        return
    need = sum(f.size for f, _ in todo)
    if free_disk_bytes(folder) < need:
        raise CompressError(f"Not enough free disk space in {folder}: up to {format_bytes(need)} may be needed. "
                            "Choose another folder with output_dir.")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CompressError(f"Could not create the output folder {folder}: {exc}") from exc
    for number, (f, item) in enumerate(todo, start=1):
        if progress:
            progress(number, len(todo), f"Compressing {number} of {len(todo)}: {item.name}")
        try:
            result = photo.compress_photo(f.path, quality, max_side)
            saved = (1 - len(result.data) / max(f.size, 1)) * 100
            item.similarity_db = None if result.similarity_db is None else round(result.similarity_db, 1)
            item.similarity_label = photo.similarity_label(result.similarity_db)
            if result.similarity_db is not None and result.similarity_db < min_db:
                item.status, item.reason = "skipped", (f"would visibly change the picture (similarity {result.similarity_db:.1f} dB, "
                                                       f"minimum {min_db:g}). Try a gentler preset")
                continue
            if saved < min_saving:
                item.status, item.reason = "skipped", f"only {max(saved, 0):.0f}% smaller, so it was left alone"
                continue
            target = Path(item.target_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            if os.path.lexists(to_long_path(target)):
                item.status, item.reason = "skipped", "already exists in the output folder (a rerun never overwrites)"
                continue
            temp = target.with_name(f".{target.name}.{os.getpid()}.part")
            try:
                temp.write_bytes(result.data)
                os.utime(to_long_path(temp), ns=(f.path.stat().st_atime_ns, f.path.stat().st_mtime_ns))
                os.replace(temp, target)
            finally:
                if temp.exists():
                    temp.unlink()
            item.status, item.output_bytes, item.saved_percent = "written", len(result.data), round(saved, 1)
        except PhotoSkip as exc:
            item.status, item.reason = "skipped", safe_text(str(exc))
        except Exception as exc:                       # a corrupt photo must not stop the others
            item.status, item.reason = "failed", safe_text(f"{type(exc).__name__}: {exc}")
    done = [i for _, i in todo if i.status == "written"]
    notes.append(f"Wrote {len(done)} new file(s) to {folder}. The originals were not changed. "
                 "Delete the originals yourself only after you have checked the new files.")
