"""The incremental, resumable photo scan.

How it works, in order:
  1. List the photos in the folder (names, sizes, modified times; no pixels yet).
  2. Compare with the index: a photo whose path, size and modified time are unchanged is skipped.
  3. Read the rest in batches. Each batch is saved (committed) before the next one starts,
     so if the scan is interrupted, everything finished so far is kept and the next run
     simply continues.
  4. Only after a COMPLETE scan, forget index entries for files that no longer exist.
"""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from ...core.context import AppContext
from ...core.hashing import fingerprint_file
from ...core.imaging import read_exif_datetime
from ...core.logging import safe_text
from ...core.models import PhotoRecord, ScanResult, TakenAtSource
from ...core.platform import resolve_user_path
from ...sources import get_source
from ...sources.base import MAX_WARNINGS, DiscoveryStats, SourceItem, check_root
from . import store

# Progress callback: (finished, total, message)
ProgressFn = Callable[[int, int, str], None]

# One scan at a time: two scans writing the same index would only slow each other down.
SCAN_LOCK = threading.Lock()


class ScanBusyError(RuntimeError):
    """Another scan is still running."""


def resolve_taken_at(item: SourceItem) -> tuple[datetime | None, TakenAtSource]:
    """When was the photo taken? Best source first: Takeout sidecar, then EXIF, then file time."""
    if item.sidecar_taken_at is not None:
        return item.sidecar_taken_at, "sidecar"
    exif = read_exif_datetime(item.path)
    if exif is not None:
        return exif, "exif"
    try:
        return datetime.fromtimestamp(item.mtime_ns / 1e9, tz=timezone.utc), "file"
    except (OverflowError, OSError, ValueError):
        return None, "file"


def read_photo(item: SourceItem) -> PhotoRecord | str:
    """Read one photo. Returns the record, or a short error text (never raises)."""
    try:
        fp = fingerprint_file(item.path)
        taken_at, taken_source = resolve_taken_at(item)
        return PhotoRecord(
            path=str(item.path), size=item.size, mtime_ns=item.mtime_ns,
            sha256=fp.sha256, phash=fp.phash, dhash=fp.dhash,
            phash_rot=list(fp.rotated.phash) if fp.rotated else None,
            dhash_rot=list(fp.rotated.dhash) if fp.rotated else None,
            width=fp.width, height=fp.height, format=fp.format,
            taken_at=taken_at, taken_at_source=taken_source,
            original_name=item.original_name, is_edited=item.is_edited,
        )
    except Exception as exc:  # one bad photo must never stop the scan
        return f"{safe_text(item.path.name)}: {safe_text(exc)}"


def run_scan(
    ctx: AppContext,
    path: str,
    recursive: bool = True,
    limit: int | None = None,
    source: str = "auto",
    progress: ProgressFn | None = None,
) -> ScanResult:
    """Scan a folder into the index. Blocking: the MCP tool runs it in a worker thread."""
    if limit is not None and limit < 1:
        raise ValueError("limit must be at least 1 (or leave it out to scan everything)")
    if not SCAN_LOCK.acquire(blocking=False):
        raise ScanBusyError("Another scan is still running. Wait for it to finish, then try again.")
    try:
        return _scan(ctx, path, recursive, limit, source, progress or (lambda *_: None))
    finally:
        SCAN_LOCK.release()


def _scan(
    ctx: AppContext, path: str, recursive: bool, limit: int | None, source_kind: str, progress: ProgressFn
) -> ScanResult:
    started = time.monotonic()
    root = resolve_user_path(path)
    check_root(root)  # clear error if the folder is missing or is a file
    source = get_source(source_kind, root)
    stats = DiscoveryStats()
    items = list(source.iter_items(root, recursive, stats))
    prefix = store.folder_prefix(root)
    ctx.logger.info("Scan of %s (%s source): %d photos listed", safe_text(root), source.name, len(items))

    with ctx.db.session() as conn:
        cached = store.load_cached(conn, prefix)
        scan_id = store.start_scan(conn, str(root))

    # --- decide what needs reading ---
    to_read: list[SourceItem] = []
    refresh: list[SourceItem] = []
    skipped_cached = 0
    for item in items:
        row = cached.get(str(item.path))
        if row is not None and row["size"] == item.size and row["mtime_ns"] == item.mtime_ns:
            skipped_cached += 1
            # Scanned earlier as a plain folder, now a sidecar is available: improve the date
            # without re-reading the photo.
            if item.sidecar_taken_at is not None and row["taken_at_source"] != "sidecar":
                refresh.append(item)
        else:
            to_read.append(item)

    hit_limit = limit is not None and len(to_read) > limit
    remaining = len(to_read) - limit if hit_limit else 0
    if hit_limit:
        to_read = to_read[:limit]

    if refresh:
        with ctx.db.session() as conn:
            store.update_metadata(conn, [
                (i.sidecar_taken_at.isoformat(), i.original_name, int(i.is_edited), str(i.path))
                for i in refresh
            ])

    # --- read in batches, committing each batch ---
    total = len(to_read)
    scanned = 0
    read_failed = 0
    warnings = list(stats.warnings)
    batch_size = ctx.settings.batch_size
    workers = max(1, min(4, os.cpu_count() or 1))
    progress(0, total, f"Found {len(items)} photos, {total} new or changed")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for begin in range(0, total, batch_size):
            batch = to_read[begin:begin + batch_size]
            outcomes = list(pool.map(read_photo, batch))
            good = [o for o in outcomes if isinstance(o, PhotoRecord)]
            bad_items = [item for item, o in zip(batch, outcomes) if isinstance(o, str)]
            with ctx.db.session() as conn:
                store.upsert_photos(conn, good)
                # A changed file that can no longer be read must not keep its old entry.
                store.delete_paths(conn, [str(i.path) for i in bad_items if str(i.path) in cached])
            scanned += len(good)
            read_failed += len(bad_items)
            for outcome in outcomes:
                if isinstance(outcome, str) and len(warnings) < MAX_WARNINGS:
                    warnings.append(outcome)
            progress(begin + len(batch), total, f"Read {begin + len(batch)} of {total} new or changed photos")

    # --- forget index entries for files that are gone (only after a complete, clean scan) ---
    removed = 0
    notes: list[str] = []
    seen = {str(i.path) for i in items}
    gone = [p for p in cached if store.is_in_scope(p, prefix, recursive) and p not in seen]
    if gone and not hit_limit and stats.failed == 0:
        with ctx.db.session() as conn:
            store.delete_paths(conn, gone)
        removed = len(gone)
    elif gone:
        notes.append(
            f"{len(gone)} indexed photo(s) were not found in the folder. They stay in the index until "
            "a complete scan without read errors confirms they are gone."
        )

    failed = stats.failed + read_failed
    with ctx.db.session() as conn:
        store.finish_scan(conn, scan_id, scanned, skipped_cached, failed)

    if hit_limit:
        notes.append(f"Stopped at the limit. {remaining} new or changed photo(s) are still waiting: "
                     "run the same scan again to continue.")
    if stats.videos_skipped:
        notes.append(f"{stats.videos_skipped} video file(s) were skipped. Videos are not supported in v1.")
    if source.name == "takeout" and stats.images_without_sidecar:
        notes.append(f"{stats.images_without_sidecar} photo(s) had no .json sidecar. Their dates come from "
                     "EXIF data or the file time.")
    if source.name == "folder":
        notes.append(
            "Read as a plain folder of photos (no Google Takeout .json files found). This is normal and "
            "works the same for matching. Dates come from the photo's EXIF data, or from the file time."
        )
    if refresh:
        notes.append(f"{len(refresh)} photo(s) already in the index got their date from a Takeout sidecar.")

    with ctx.db.session() as conn:
        missing = store.count_missing_rotation(conn)
    if missing:
        notes.append(f"{missing} indexed photo(s) have no rotation fingerprints yet. They are only needed for "
                     "a rotation search: run library_rehash_photos (command: rehash) to add them.")

    if not hit_limit and (scanned or skipped_cached):
        notes.append("Next step: run match_find_groups to look for duplicate and look-alike photos.")

    result = ScanResult(
        folder=str(root), source=source.name, images_found=len(items), scanned=scanned,
        skipped_cached=skipped_cached, metadata_updated=len(refresh),
        skipped_unsupported=stats.other_skipped, skipped_videos=stats.videos_skipped,
        failed=failed, removed_from_index=removed, sidecars_used=stats.sidecars_used,
        images_without_sidecar=stats.images_without_sidecar, hit_limit=hit_limit, remaining=remaining,
        elapsed_seconds=round(time.monotonic() - started, 2), warnings=warnings, notes=notes,
    )
    ctx.logger.info("Scan finished: %d read, %d cached, %d failed in %.1fs",
                    scanned, skipped_cached, failed, result.elapsed_seconds)
    return result
