"""Database reads and writes for the library feature."""
from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from pathlib import Path

from ...core.models import LibraryStatus, PhotoRecord

CHUNK = 500  # stay far below SQLite's limit on "?" placeholders

UPSERT_SQL = """
INSERT INTO photos (path, size, mtime_ns, sha256, phash, dhash, width, height, format,
                    taken_at, taken_at_source, original_name, is_edited, scanned_at,
                    phash_r90, phash_r180, phash_r270, dhash_r90, dhash_r180, dhash_r270)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(path) DO UPDATE SET
    size = excluded.size, mtime_ns = excluded.mtime_ns, sha256 = excluded.sha256,
    phash = excluded.phash, dhash = excluded.dhash, width = excluded.width,
    height = excluded.height, format = excluded.format, taken_at = excluded.taken_at,
    taken_at_source = excluded.taken_at_source, original_name = excluded.original_name,
    is_edited = excluded.is_edited, scanned_at = excluded.scanned_at,
    phash_r90 = excluded.phash_r90, phash_r180 = excluded.phash_r180, phash_r270 = excluded.phash_r270,
    dhash_r90 = excluded.dhash_r90, dhash_r180 = excluded.dhash_r180, dhash_r270 = excluded.dhash_r270
"""


def utc_now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def folder_prefix(root: Path) -> str:
    """The start of every path inside root. Ends with a separator, so /photos never matches /photos2."""
    text = str(root)
    return text if text.endswith(os.sep) else text + os.sep


def is_in_scope(path: str, prefix: str, recursive: bool) -> bool:
    """Is this stored path something a scan of `prefix` (recursive or not) would have listed?"""
    if not path.startswith(prefix):
        return False
    return recursive or os.sep not in path[len(prefix):]


def load_cached(conn: sqlite3.Connection, prefix: str) -> dict[str, sqlite3.Row]:
    """All indexed photos whose path starts with prefix (case-sensitive)."""
    rows = conn.execute(
        "SELECT path, size, mtime_ns, taken_at_source FROM photos WHERE substr(path, 1, ?) = ?",
        (len(prefix), prefix),
    )
    return {row["path"]: row for row in rows}


def upsert_photos(conn: sqlite3.Connection, records: Iterable[PhotoRecord]) -> int:
    scanned_at = utc_now_text()
    params = [
        (
            r.path, r.size, r.mtime_ns, r.sha256, r.phash, r.dhash, r.width, r.height, r.format,
            r.taken_at.isoformat() if r.taken_at else None, r.taken_at_source,
            r.original_name, int(r.is_edited), scanned_at,
            *(r.phash_rot or (None, None, None)), *(r.dhash_rot or (None, None, None)),
        )
        for r in records
    ]
    conn.executemany(UPSERT_SQL, params)
    return len(params)


def count_missing_rotation(conn: sqlite3.Connection) -> int:
    return int(conn.execute(
        "SELECT COUNT(*) FROM photos WHERE phash_r90 IS NULL OR dhash_r90 IS NULL").fetchone()[0])


def load_missing_rotation(conn: sqlite3.Connection, limit: int | None) -> list[sqlite3.Row]:
    sql = ("SELECT id, path, size, mtime_ns FROM photos "
           "WHERE phash_r90 IS NULL OR dhash_r90 IS NULL ORDER BY id")
    return conn.execute(sql + (" LIMIT ?" if limit else ""), (limit,) if limit else ()).fetchall()


def save_rotation_hashes(
    conn: sqlite3.Connection, rows: Sequence[tuple[tuple[str, str, str], tuple[str, str, str], int, int, int]]
) -> None:
    """rows: (phash x3, dhash x3, photo id, size, mtime_ns). Only updates a photo whose file is unchanged."""
    conn.executemany(
        "UPDATE photos SET phash_r90 = ?, phash_r180 = ?, phash_r270 = ?, "
        "dhash_r90 = ?, dhash_r180 = ?, dhash_r270 = ? WHERE id = ? AND size = ? AND mtime_ns = ?",
        [(*p, *d, pid, size, mtime) for p, d, pid, size, mtime in rows],
    )


def update_metadata(conn: sqlite3.Connection, rows: Sequence[tuple[str, str | None, int, str]]) -> None:
    """rows: (taken_at text, original_name, is_edited, path). Marks the date as coming from a sidecar."""
    conn.executemany(
        "UPDATE photos SET taken_at = ?, taken_at_source = 'sidecar', original_name = ?, is_edited = ? "
        "WHERE path = ?",
        rows,
    )


def delete_paths(conn: sqlite3.Connection, paths: Sequence[str]) -> None:
    """Remove entries from OUR index only. Photo files are never touched."""
    for start in range(0, len(paths), CHUNK):
        chunk = paths[start:start + CHUNK]
        conn.execute(f"DELETE FROM photos WHERE path IN ({','.join('?' * len(chunk))})", chunk)


def start_scan(conn: sqlite3.Connection, folder: str) -> int:
    cursor = conn.execute("INSERT INTO scans (folder, started_at) VALUES (?, ?)", (folder, utc_now_text()))
    return int(cursor.lastrowid)


def finish_scan(conn: sqlite3.Connection, scan_id: int, scanned: int, skipped: int, failed: int) -> None:
    conn.execute(
        "UPDATE scans SET finished_at = ?, scanned = ?, skipped = ?, failed = ? WHERE id = ?",
        (utc_now_text(), scanned, skipped, failed, scan_id),
    )


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def read_status(conn: sqlite3.Connection, database_path: Path) -> LibraryStatus:
    total, size, first, last, edited = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(size), 0), MIN(taken_at), MAX(taken_at), "
        "COALESCE(SUM(is_edited), 0) FROM photos"
    ).fetchone()
    formats = {r["format"]: r["n"] for r in conn.execute(
        "SELECT format, COUNT(*) AS n FROM photos GROUP BY format ORDER BY n DESC")}
    sources = {r["taken_at_source"]: r["n"] for r in conn.execute(
        "SELECT taken_at_source, COUNT(*) AS n FROM photos GROUP BY taken_at_source ORDER BY n DESC")}
    scan = conn.execute(
        "SELECT folder, finished_at FROM scans WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()

    notes: list[str] = []
    if total == 0:
        notes.append("The library is empty. Run library_scan_folder on a folder of photos (a plain folder or an unzipped Google Takeout).")
    elif sources.get("file", 0) > total * 0.5:
        notes.append(
            "Most dates come from file times, which are often just the date the file was copied. "
            "A Google Takeout folder with its .json files gives real dates."
        )
    missing = count_missing_rotation(conn)
    if missing:
        notes.append(
            f"{missing} photo(s) have no rotation fingerprints (they were scanned before that existed). "
            "Run library_rehash_photos (command: rehash) so a rotation search can include them."
        )
    return LibraryStatus(
        without_rotation_hashes=missing, total_photos=total, total_size_bytes=size, formats=formats, taken_at_sources=sources,
        edited_copies=edited, earliest_taken_at=_parse(first), latest_taken_at=_parse(last),
        last_scan_at=_parse(scan["finished_at"]) if scan else None,
        last_scan_folder=scan["folder"] if scan else None,
        database_path=str(database_path), notes=notes,
    )
