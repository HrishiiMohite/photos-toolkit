"""Database reads and writes for the match feature.

Only the latest run is kept. If photos are deleted from the index later, the database removes
the groups that contained them automatically (foreign keys with ON DELETE CASCADE).
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import PurePath

from .engine import Candidate, RawGroup
from .models import MatchGroup, MatchMember

# A group needs at least two photos left to be worth showing.
HAS_TWO_MEMBERS = "(SELECT COUNT(*) FROM match_members mm WHERE mm.group_id = g.id) >= 2"


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_candidates(conn: sqlite3.Connection) -> list[Candidate]:
    rows = conn.execute(
        "SELECT id, path, size, width, height, taken_at, sha256, phash, dhash, is_edited, "
        "phash_r90, phash_r180, phash_r270, dhash_r90, dhash_r180, dhash_r270 FROM photos"
    )
    return [
        Candidate(
            photo_id=r["id"], path=r["path"], size=r["size"], width=r["width"], height=r["height"],
            taken_at=r["taken_at"], sha256=r["sha256"], phash=int(r["phash"], 16),
            dhash=int(r["dhash"], 16), is_edited=bool(r["is_edited"]),
            phash_rot=_hashes(r, "phash"), dhash_rot=_hashes(r, "dhash"),
        )
        for r in rows
    ]


def _hashes(row: sqlite3.Row, kind: str) -> tuple[int, int, int] | None:
    """The three rotated hashes of a photo, or None if it has not been fingerprinted for rotations yet."""
    values = [row[f"{kind}_r{degrees}"] for degrees in (90, 180, 270)]
    return None if any(v is None for v in values) else tuple(int(v, 16) for v in values)


def save_run(
    conn: sqlite3.Connection, *, mode_requested: str, mode_used: str, method: str, max_distance: int,
    photos_considered: int, album_copy_groups: int, include_album_copies: bool, fallback_used: bool,
    message: str, groups: list[RawGroup], rotations: bool = False,
) -> int:
    """Replace the previous results with this run. Group ids follow the order of `groups`."""
    conn.execute("DELETE FROM match_runs")  # cascades to groups and members
    run_id = conn.execute(
        "INSERT INTO match_runs (created_at, mode_requested, mode_used, method, max_distance, "
        "photos_considered, album_copy_groups, include_album_copies, fallback_used, message, rotations) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (now_text(), mode_requested, mode_used, method, max_distance, photos_considered,
         album_copy_groups, int(include_album_copies), int(fallback_used), message, int(rotations)),
    ).lastrowid
    for g in groups:
        group_id = conn.execute(
            "INSERT INTO match_groups (run_id, match_type, score, max_distance, album_copy, keeper_id, "
            "reclaimable_files, reclaimable_bytes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, g.match_type, g.score, g.max_distance, int(g.album_copy), g.keeper.photo_id,
             g.reclaimable_files, g.reclaimable_bytes),
        ).lastrowid
        conn.executemany(
            "INSERT INTO match_members (group_id, photo_id, distance, rotation) VALUES (?, ?, ?, ?)",
            [(group_id, m.photo_id, d, r) for m, d, r in zip(g.members, g.distances, g.rotations)],
        )
    return int(run_id)


def latest_run(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM match_runs ORDER BY id DESC LIMIT 1").fetchone()


def is_stale(conn: sqlite3.Connection, run: sqlite3.Row) -> bool:
    """True if any photo was scanned after the run was made (the groups may be out of date)."""
    newest = conn.execute("SELECT MAX(scanned_at) FROM photos").fetchone()[0]
    return bool(newest and newest > run["created_at"])


def _filters(include_album_copies: bool, match_type: str | None) -> tuple[str, list]:
    clauses, params = [HAS_TWO_MEMBERS], []
    if not include_album_copies:
        clauses.append("g.album_copy = 0")
    if match_type in ("exact", "similar"):
        clauses.append("g.match_type = ?")
        params.append(match_type)
    return " AND ".join(clauses), params


def count_groups(
    conn: sqlite3.Connection, run_id: int, include_album_copies: bool, match_type: str | None = None
) -> dict[str, int]:
    where, params = _filters(include_album_copies, match_type)
    row = conn.execute(
        "SELECT COUNT(*) AS n, "
        "COALESCE(SUM(g.match_type = 'exact'), 0) AS exact, "
        "COALESCE(SUM(g.match_type = 'similar'), 0) AS similar, "
        "COALESCE(SUM(CASE WHEN g.album_copy = 0 THEN g.reclaimable_files END), 0) AS files, "
        "COALESCE(SUM(CASE WHEN g.album_copy = 0 THEN g.reclaimable_bytes END), 0) AS bytes "
        f"FROM match_groups g WHERE g.run_id = ? AND {where}",
        [run_id, *params],
    ).fetchone()
    return dict(row)


def _build_groups(conn: sqlite3.Connection, group_rows: list[sqlite3.Row]) -> list[MatchGroup]:
    if not group_rows:
        return []
    ids = [r["id"] for r in group_rows]
    members: dict[int, list[MatchMember]] = defaultdict(list)
    rows = conn.execute(
        "SELECT m.group_id, m.distance, m.rotation, p.id, p.path, p.size, p.width, p.height, p.taken_at, p.is_edited "
        f"FROM match_members m JOIN photos p ON p.id = m.photo_id "
        f"WHERE m.group_id IN ({','.join('?' * len(ids))})",
        ids,
    )
    keepers = {r["id"]: r["keeper_id"] for r in group_rows}
    for r in rows:
        members[r["group_id"]].append(MatchMember(
            photo_id=r["id"], path=r["path"], file_name=PurePath(r["path"]).name, size=r["size"],
            width=r["width"], height=r["height"],
            taken_at=datetime.fromisoformat(r["taken_at"]) if r["taken_at"] else None,
            is_edited=bool(r["is_edited"]), is_keeper=r["id"] == keepers[r["group_id"]],
            distance_to_keeper=r["distance"], similarity=round(1 - r["distance"] / 64, 4),
            rotation_degrees=r["rotation"],
        ))
    result = []
    for g in group_rows:
        ordered = sorted(members[g["id"]], key=lambda m: (not m.is_keeper, m.distance_to_keeper, m.path))
        result.append(MatchGroup(
            group_id=g["id"], match_type=g["match_type"], score=g["score"], max_distance=g["max_distance"],
            has_rotated_members=any(m.rotation_degrees for m in ordered),
            album_copy=bool(g["album_copy"]), keeper_photo_id=g["keeper_id"], member_count=len(ordered),
            reclaimable_files=g["reclaimable_files"], reclaimable_bytes=g["reclaimable_bytes"],
            members=ordered,
        ))
    return result


def fetch_groups(
    conn: sqlite3.Connection, run_id: int, offset: int, limit: int,
    include_album_copies: bool, match_type: str | None = None,
) -> list[MatchGroup]:
    where, params = _filters(include_album_copies, match_type)
    rows = conn.execute(
        f"SELECT g.* FROM match_groups g WHERE g.run_id = ? AND {where} ORDER BY g.id LIMIT ? OFFSET ?",
        [run_id, *params, limit, offset],
    ).fetchall()
    return _build_groups(conn, rows)


def fetch_group(conn: sqlite3.Connection, group_id: int) -> MatchGroup | None:
    row = conn.execute(
        f"SELECT g.* FROM match_groups g WHERE g.id = ? AND {HAS_TWO_MEMBERS}", (group_id,)
    ).fetchone()
    found = _build_groups(conn, [row]) if row else []
    return found[0] if found else None


def savings_by_type(conn: sqlite3.Connection, run_id: int) -> dict[str, dict[str, int]]:
    """Reclaimable files/bytes per match type. Album copies never count."""
    rows = conn.execute(
        "SELECT g.match_type, COUNT(*) AS groups, SUM(g.reclaimable_files) AS files, "
        f"SUM(g.reclaimable_bytes) AS bytes FROM match_groups g "
        f"WHERE g.run_id = ? AND g.album_copy = 0 AND {HAS_TWO_MEMBERS} GROUP BY g.match_type",
        (run_id,),
    )
    return {r["match_type"]: {"groups": r["groups"], "files": r["files"], "bytes": r["bytes"]} for r in rows}


def count_hidden_album_groups(conn: sqlite3.Connection, run_id: int) -> int:
    return conn.execute(
        f"SELECT COUNT(*) FROM match_groups g WHERE g.run_id = ? AND g.album_copy = 1 AND {HAS_TWO_MEMBERS}",
        (run_id,),
    ).fetchone()[0]