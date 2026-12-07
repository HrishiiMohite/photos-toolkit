"""Saving and reading the crop proposals (tables edit_runs and edit_proposals).

Like match_runs, only the latest run is kept: a new search replaces the old one, and the proposals of the
old run disappear with it (foreign keys with ON DELETE CASCADE).
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from .models import CropCandidate


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class NewProposal:
    photo_id: int
    file_size: int
    file_mtime_ns: int
    image_width: int
    image_height: int
    screenshot_score: float
    reasons: list[str]
    candidates: list[CropCandidate]

    @property
    def confidence(self) -> str:
        return self.candidates[0].confidence

    @property
    def removed_fraction(self) -> float:
        return self.candidates[0].removed_fraction(self.image_width, self.image_height)


def save_run(
    conn: sqlite3.Connection, *, created_at: str, folder: str | None, min_score: float, min_removed: float,
    examined: int, screenshots: int, skipped: dict[str, int], proposals: list[NewProposal],
) -> int:
    conn.execute("DELETE FROM edit_runs")  # cascades to the old proposals
    sure = sum(1 for p in proposals if p.confidence == "sure")
    run_id = conn.execute(
        "INSERT INTO edit_runs (created_at, folder, min_score, min_removed, examined, screenshots, proposed, "
        "sure, needs_check, skipped) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (created_at, folder, min_score, min_removed, examined, screenshots, len(proposals), sure,
         len(proposals) - sure, json.dumps(skipped, sort_keys=True)),
    ).lastrowid
    conn.executemany(
        "INSERT INTO edit_proposals (run_id, photo_id, file_size, file_mtime_ns, image_width, image_height, "
        "screenshot_score, reasons, confidence, removed_fraction, candidates) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (run_id, p.photo_id, p.file_size, p.file_mtime_ns, p.image_width, p.image_height,
             p.screenshot_score, json.dumps(p.reasons), p.confidence, p.removed_fraction,
             json.dumps([c.model_dump() for c in p.candidates]))
            for p in proposals
        ],
    )
    return int(run_id)


def latest_run(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM edit_runs ORDER BY id DESC LIMIT 1").fetchone()


def fetch_proposals(conn: sqlite3.Connection, run_id: int, limit: int, offset: int = 0) -> list[sqlite3.Row]:
    """Proposals that need a look first ('check'), then the sure ones; larger crops first inside each kind."""
    return conn.execute(
        "SELECT e.*, p.path AS path FROM edit_proposals e JOIN photos p ON p.id = e.photo_id "
        "WHERE e.run_id = ? ORDER BY (e.confidence = 'sure'), e.removed_fraction DESC, e.id LIMIT ? OFFSET ?",
        (run_id, limit, offset),
    ).fetchall()