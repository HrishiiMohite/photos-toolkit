"""Add rotation fingerprints to photos that were scanned before they existed."""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ...core.context import AppContext
from ...core.hashing import rotated_hashes_of_file
from ...core.logging import safe_text
from ...core.models import RehashResult
from . import store
from .scanner import SCAN_LOCK, ScanBusyError

ProgressFn = Callable[[int, int, str], None]


def _read_one(row) -> tuple | str:
    """Fingerprint one photo. Returns a tuple for the database, or a short error text (never raises).

    The file must still be the one that was scanned (same size and time), otherwise the new fingerprints
    would belong to a different picture than the stored ones.
    """
    path = Path(row["path"])
    try:
        stat = path.stat()
        if stat.st_size != row["size"] or stat.st_mtime_ns != row["mtime_ns"]:
            return "changed"
        rotated = rotated_hashes_of_file(path)
        return (rotated.phash, rotated.dhash, row["id"], row["size"], row["mtime_ns"])
    except Exception as exc:  # one bad photo must never stop the run
        return f"{safe_text(path.name)}: {safe_text(exc)}"


def run_rehash(ctx: AppContext, limit: int | None = None, progress: ProgressFn | None = None) -> RehashResult:
    """Blocking. Shares the scan lock because both write the photo index."""
    if limit is not None and limit < 1:
        raise ValueError("limit must be at least 1 (or leave it out to do everything)")
    if not SCAN_LOCK.acquire(blocking=False):
        raise ScanBusyError("A scan or rehash is still running. Wait for it to finish, then try again.")
    try:
        return _rehash(ctx, limit, progress or (lambda *_: None))
    finally:
        SCAN_LOCK.release()


def _rehash(ctx: AppContext, limit: int | None, progress: ProgressFn) -> RehashResult:
    started = time.monotonic()
    with ctx.db.session() as conn:
        missing_before = store.count_missing_rotation(conn)
        rows = store.load_missing_rotation(conn, limit)

    total, updated, changed, failed = len(rows), 0, 0, 0
    warnings: list[str] = []
    workers = max(1, min(4, os.cpu_count() or 1))
    progress(0, total, f"{missing_before} photo(s) need rotation fingerprints")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for begin in range(0, total, ctx.settings.batch_size):
            batch = rows[begin:begin + ctx.settings.batch_size]
            outcomes = list(pool.map(_read_one, batch))
            good = [o for o in outcomes if isinstance(o, tuple)]
            with ctx.db.session() as conn:
                store.save_rotation_hashes(conn, good)
            updated += len(good)
            for o in outcomes:
                if o == "changed":
                    changed += 1
                elif isinstance(o, str):
                    failed += 1
                    if len(warnings) < 10:
                        warnings.append(o)
            progress(begin + len(batch), total, f"Done {begin + len(batch)} of {total}")

    with ctx.db.session() as conn:
        remaining = store.count_missing_rotation(conn)
    notes: list[str] = []
    if changed:
        notes.append(f"{changed} photo(s) changed on disk since they were scanned. Run scan on their folder again.")
    if failed:
        notes.append(f"{failed} photo(s) could not be read; they stay without rotation fingerprints.")
    if remaining and not (changed or failed):
        notes.append(f"{remaining} photo(s) are still waiting: run rehash again to continue.")
    if not remaining:
        notes.append("Every photo in the index now has rotation fingerprints.")
    return RehashResult(
        missing_before=missing_before, updated=updated, skipped_changed=changed, failed=failed,
        remaining=remaining, elapsed_seconds=round(time.monotonic() - started, 2),
        warnings=warnings, notes=notes,
    )
