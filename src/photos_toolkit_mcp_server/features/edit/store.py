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


def fetch_proposals(
    conn: sqlite3.Connection, run_id: int, limit: int, offset: int = 0,
    status: str | None = None, confidence: str | None = None,
) -> list[sqlite3.Row]:
    """Proposals that need a look first ('check'), then the sure ones; larger crops first inside each kind."""
    where, args = _filter(run_id, status, confidence)
    return conn.execute(
        "SELECT e.*, p.path AS path FROM edit_proposals e JOIN photos p ON p.id = e.photo_id "
        f"WHERE {where} ORDER BY (e.confidence = 'sure'), e.removed_fraction DESC, e.id LIMIT ? OFFSET ?",
        (*args, limit, offset),
    ).fetchall()


def _filter(run_id: int, status: str | None, confidence: str | None) -> tuple[str, list]:
    where, args = ["e.run_id = ?"], [run_id]
    if status:
        where.append("e.status = ?")
        args.append(status)
    if confidence:
        where.append("e.confidence = ?")
        args.append(confidence)
    return " AND ".join(where), args


def count_matching(conn: sqlite3.Connection, run_id: int, status: str | None, confidence: str | None) -> int:
    where, args = _filter(run_id, status, confidence)
    return int(conn.execute(f"SELECT COUNT(*) FROM edit_proposals e WHERE {where}", args).fetchone()[0])


def counts_by_status(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
    counts = {"proposed": 0, "approved": 0, "rejected": 0, "applied": 0}
    for row in conn.execute("SELECT status, COUNT(*) AS n FROM edit_proposals WHERE run_id = ? GROUP BY status", (run_id,)):
        counts[row["status"]] = row["n"]
    return counts


def fetch_one(conn: sqlite3.Connection, proposal_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT e.*, p.path AS path FROM edit_proposals e JOIN photos p ON p.id = e.photo_id WHERE e.id = ?",
        (proposal_id,),
    ).fetchone()


def fetch_many(conn: sqlite3.Connection, ids: list[int]) -> dict[int, sqlite3.Row]:
    return {i: r for i in ids if (r := fetch_one(conn, i)) is not None}


def fetch_by_status(conn: sqlite3.Connection, run_id: int, status: str, confidence: str | None = None) -> list[sqlite3.Row]:
    where, args = _filter(run_id, status, confidence)
    return conn.execute(
        "SELECT e.*, p.path AS path FROM edit_proposals e JOIN photos p ON p.id = e.photo_id "
        f"WHERE {where} ORDER BY e.id", args,
    ).fetchall()


def update_choice(
    conn: sqlite3.Connection, proposal_id: int, *, status: str | None = None, chosen: int | None = None,
    box_override: list[int] | None = None, clear_override: bool = False,
) -> None:
    """Change only what is given. chosen=... picks a candidate; box_override=[l,t,r,b] sets the person's own box."""
    sets, args = [], []
    if status is not None:
        sets.append("status = ?")
        args.append(status)
    if chosen is not None:
        sets.append("chosen = ?")
        args.append(chosen)
    if clear_override:
        sets.append("box_override = NULL")
    if box_override is not None:
        sets.append("box_override = ?")
        args.append(json.dumps(box_override))
    if sets:
        conn.execute(f"UPDATE edit_proposals SET {', '.join(sets)} WHERE id = ?", (*args, proposal_id))


def mark_applied(conn: sqlite3.Connection, proposal_id: int, output_path: str) -> None:
    conn.execute(
        "UPDATE edit_proposals SET status = 'applied', output_path = ?, applied_at = ? WHERE id = ?",
        (output_path, now_text(), proposal_id),
    )