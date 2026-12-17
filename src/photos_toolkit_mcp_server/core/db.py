"""SQLite access: connection settings, schema and migrations."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS: list[str] = [
    """
    CREATE TABLE photos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT NOT NULL UNIQUE,
        size INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        phash TEXT NOT NULL,
        dhash TEXT NOT NULL,
        width INTEGER NOT NULL,
        height INTEGER NOT NULL,
        format TEXT NOT NULL,
        taken_at TEXT,
        taken_at_source TEXT NOT NULL DEFAULT 'file',
        original_name TEXT,
        is_edited INTEGER NOT NULL DEFAULT 0,
        scanned_at TEXT NOT NULL
    );
    CREATE INDEX idx_photos_sha256 ON photos(sha256);
    CREATE INDEX idx_photos_taken_at ON photos(taken_at);

    CREATE TABLE scans (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        folder TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        scanned INTEGER NOT NULL DEFAULT 0,
        skipped INTEGER NOT NULL DEFAULT 0,
        failed INTEGER NOT NULL DEFAULT 0
    );
    """,

    # Version 2: results of the last match search (one run is kept at a time)
    """
    CREATE TABLE match_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        mode_requested TEXT NOT NULL,
        mode_used TEXT NOT NULL,
        method TEXT NOT NULL,
        max_distance INTEGER NOT NULL,
        photos_considered INTEGER NOT NULL,
        album_copy_groups INTEGER NOT NULL,
        include_album_copies INTEGER NOT NULL,
        fallback_used INTEGER NOT NULL,
        message TEXT NOT NULL
    );
    CREATE TABLE match_groups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id INTEGER NOT NULL REFERENCES match_runs(id) ON DELETE CASCADE,
        match_type TEXT NOT NULL,
        score REAL NOT NULL,
        max_distance INTEGER NOT NULL,
        album_copy INTEGER NOT NULL DEFAULT 0,
        keeper_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
        reclaimable_files INTEGER NOT NULL,
        reclaimable_bytes INTEGER NOT NULL
    );
    CREATE INDEX idx_match_groups_run ON match_groups(run_id);
    CREATE TABLE match_members (
        group_id INTEGER NOT NULL REFERENCES match_groups(id) ON DELETE CASCADE,
        photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
        distance INTEGER NOT NULL,
        PRIMARY KEY (group_id, photo_id)
    );
    CREATE INDEX idx_match_members_photo ON match_members(photo_id);
    """,

    # Version 3: a history of exported reports (the files themselves live wherever the person chose)
    """
    CREATE TABLE reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        format TEXT NOT NULL,
        path TEXT NOT NULL,
        run_id INTEGER,
        groups INTEGER NOT NULL,
        files_removable INTEGER NOT NULL,
        bytes_reclaimable INTEGER NOT NULL,
        file_bytes INTEGER NOT NULL
    );
    """,

    # Version 4: screenshot crop proposals (the edit feature). Only the latest run is kept, like match_runs.
    """
    CREATE TABLE edit_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        folder TEXT,
        min_score REAL NOT NULL,
        min_removed REAL NOT NULL,
        examined INTEGER NOT NULL,
        screenshots INTEGER NOT NULL,
        proposed INTEGER NOT NULL,
        sure INTEGER NOT NULL,
        needs_check INTEGER NOT NULL,
        skipped TEXT NOT NULL
    );
    CREATE TABLE edit_proposals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id INTEGER NOT NULL REFERENCES edit_runs(id) ON DELETE CASCADE,
        photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
        file_size INTEGER NOT NULL,
        file_mtime_ns INTEGER NOT NULL,
        image_width INTEGER NOT NULL,
        image_height INTEGER NOT NULL,
        screenshot_score REAL NOT NULL,
        reasons TEXT NOT NULL,
        confidence TEXT NOT NULL,
        removed_fraction REAL NOT NULL,
        candidates TEXT NOT NULL,
        chosen INTEGER NOT NULL DEFAULT 0,
        box_override TEXT,
        status TEXT NOT NULL DEFAULT 'proposed',
        UNIQUE (run_id, photo_id)
    );
    CREATE INDEX idx_edit_proposals_run ON edit_proposals(run_id, confidence);
    """,
    # Version 5: remember where an approved crop was written (edit feature).
    """
    ALTER TABLE edit_proposals ADD COLUMN output_path TEXT;
    ALTER TABLE edit_proposals ADD COLUMN applied_at TEXT;
    """,
    # Version 6: fingerprints of each photo turned 90/180/270 degrees (rotation matching).
    # NULL means "not computed yet" (photos scanned earlier): library_rehash_photos fills them in.
    """
    ALTER TABLE photos ADD COLUMN phash_r90 TEXT;
    ALTER TABLE photos ADD COLUMN phash_r180 TEXT;
    ALTER TABLE photos ADD COLUMN phash_r270 TEXT;
    ALTER TABLE photos ADD COLUMN dhash_r90 TEXT;
    ALTER TABLE photos ADD COLUMN dhash_r180 TEXT;
    ALTER TABLE photos ADD COLUMN dhash_r270 TEXT;
    """,
    # Version 7: which turn made a group member match (0, 90, 180 or 270 degrees counter-clockwise).
    """
    ALTER TABLE match_members ADD COLUMN rotation INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE match_runs ADD COLUMN rotations INTEGER NOT NULL DEFAULT 0;
    """,
    # Version 8: measurements used to rank the best photos (rank feature). One row per photo AND layer
    # ('technical' now; composition, faces, aesthetic later), so one layer can be redone without the others.
    # file_size + file_mtime_ns say which version of the file was measured; algo_version says which maths was used.
    """
    CREATE TABLE photo_quality (
        photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
        layer TEXT NOT NULL,
        algo_version INTEGER NOT NULL,
        file_size INTEGER NOT NULL,
        file_mtime_ns INTEGER NOT NULL,
        metrics TEXT NOT NULL,
        analyzed_at TEXT NOT NULL,
        PRIMARY KEY (photo_id, layer)
    );
    """,
    # Version 9: measurements used to rank videos (rank feature). Videos are not in the photo index, so they are
    # remembered by path; file_size + file_mtime_ns say which version of the file was measured.
    """
    CREATE TABLE video_quality (
        path TEXT PRIMARY KEY,
        algo_version INTEGER NOT NULL,
        file_size INTEGER NOT NULL,
        file_mtime_ns INTEGER NOT NULL,
        metrics TEXT NOT NULL,
        analyzed_at TEXT NOT NULL
    );
    """,
]

LATEST_VERSION = len(MIGRATIONS)


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def schema_version(self) -> int:
        with self.session() as conn:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])

    def initialize(self) -> int:
        with self.session() as conn:
            current = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if current > LATEST_VERSION:
                raise RuntimeError(
                    f"Database is version {current} but this program only knows {LATEST_VERSION}. "
                    "It was created by a newer photos-toolkit."
                )
            for version in range(current + 1, LATEST_VERSION + 1):
                try:
                    conn.executescript(
                        f"BEGIN;\n{MIGRATIONS[version - 1]}\nPRAGMA user_version = {version};\nCOMMIT;"
                    )
                except sqlite3.Error:
                    conn.rollback()
                    raise
            return LATEST_VERSION
