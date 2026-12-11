"""The match feature's logic: find, list, preview and estimate. The tools are thin wrappers."""
from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path

from ...core import clip
from ...core.context import AppContext
from ...core.imaging import ImageReadError, data_uri, ensure_thumbnail
from ...core.logging import safe_text
from ...core.platform import format_bytes
from . import engine, store
from .models import (
    ClipModelInfo, FindGroupsResult, ListGroupsResult, MatchGroup, PreviewMember, PreviewResult,
    SavingsEstimate, SavingsPart,
)

MATCH_LOCK = threading.Lock()  # one search at a time: each one holds every photo's hashes in memory


class MatchError(Exception):
    """A problem the person can fix (their message is shown to them as is)."""


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def find_groups(
    ctx: AppContext, mode: str = "auto", max_distance: int = 8, method: str = "phash",
    include_album_copies: bool = False, max_groups: int = 25, rotations: bool = False,
) -> FindGroupsResult:
    """Search the index for exact and similar photos, save the groups and return the first page."""
    if method == "clip":
        raise MatchError(
            "method='clip' is not available: CLIP matching is an optional extra that has not been "
            "built yet. Use method='phash' (default), 'dhash' or 'both'."
        )
    if not MATCH_LOCK.acquire(blocking=False):
        raise MatchError("Another match search is still running. Wait for it to finish, then try again.")
    try:
        return _find_groups(ctx, mode, max_distance, method, include_album_copies, max_groups, rotations)
    finally:
        MATCH_LOCK.release()


def _find_groups(
    ctx: AppContext, mode: str, max_distance: int, method: str, include_album: bool, max_groups: int,
    rotations: bool = False,
) -> FindGroupsResult:
    started = time.monotonic()
    with ctx.db.session() as conn:
        candidates = store.load_candidates(conn)
    candidates.sort(key=engine.rank_key)
    reps, album_sets = engine.collapse_album_copies(candidates)
    reps.sort(key=engine.rank_key)
    album_groups = engine.album_copy_groups(album_sets)
    notes: list[str] = []

    exact = engine.group_exact(reps) + (album_groups if include_album else [])
    fallback = False
    if mode == "exact":
        used, groups = "exact", exact
        notes.append("Exact mode compares file contents only, so max_distance and method were not used.")
        message = f"Exact search: {_plural(len(groups), 'group')} of byte-identical files."
    elif mode == "similar":
        used = "similar"
        groups = engine.group_similar(reps, max_distance, method, rotations) + (album_groups if include_album else [])
        message = (f"Similar search ({method}, max_distance {max_distance}): "
                   f"{_plural(len(groups), 'group')} of photos that look alike.")
    else:  # auto: exact first, similar only when there is nothing exact to show
        if exact:
            used, groups = "exact", exact
            message = (f"Exact duplicates found ({_plural(len(groups), 'group')}), so the similar-photo "
                       "search was not run. Use mode='similar' to look for near-matches as well.")
        else:
            used, fallback = "similar", True
            groups = engine.group_similar(reps, max_distance, method, rotations)
            message = (f"No exact duplicates were found, so I continued with a similar-photo search "
                       f"({method}, max_distance {max_distance}): {_plural(len(groups), 'group')} "
                       "of photos that look alike.")

    if album_sets and not include_album:
        notes.append(
            f"{_plural(len(album_sets), 'set')} of identical files with the same name in different folders "
            "(typical Google Takeout album copies) are hidden. They are one photo in Google Photos, so "
            "they are not duplicates to clean up. Use include_album_copies=true to list them."
        )
    if rotations and mode == "exact":
        notes.append("rotations only applies to the similar search; exact mode compares file contents.")
    if rotations and used == "similar":
        missing = sum(1 for c in reps if c.phash_rot is None or c.dhash_rot is None)
        turned = sum(1 for g in groups if any(g.rotations))
        notes.append(
            f"Rotation search: photos were also compared turned 90, 180 and 270 degrees. "
            f"{_plural(turned, 'group')} {'contains' if turned == 1 else 'contain'} a photo that only matches "
            "after being turned (marked 'turn N degrees' in the results). "
            "This gives about four times as many chances to match, so review the groups with a little more care."
        )
        if missing:
            notes.append(f"{_plural(missing, 'photo')} have no rotation fingerprints yet, so they only matched "
                         "as they are. Run library_rehash_photos (command: rehash), then search again.")
    if not candidates:
        message = "The library is empty. Run library_scan_folder first."
    if used == "similar" and max_distance >= 12 and groups:
        notes.append("A high max_distance finds more matches but also more false positives. Review before acting.")

    groups.sort(key=lambda g: (g.album_copy, -g.reclaimable_bytes, g.keeper.path, g.keeper.photo_id))
    with ctx.db.session() as conn:
        run_id = store.save_run(
            conn, mode_requested=mode, mode_used=used, method=method, max_distance=max_distance,
            photos_considered=len(candidates), album_copy_groups=len(album_sets),
            include_album_copies=include_album, fallback_used=fallback, message=message, groups=groups,
            rotations=rotations and used == "similar",
        )
        counts = store.count_groups(conn, run_id, include_album)
        page = store.fetch_groups(conn, run_id, 0, max_groups, include_album)

    result = FindGroupsResult(
        run_id=run_id, mode_requested=mode, mode_used=used, method=method, max_distance=max_distance,
        rotations=rotations and used == "similar", fallback_used=fallback, message=message, photos_considered=len(candidates),
        groups_total=counts["n"], exact_groups=counts["exact"], similar_groups=counts["similar"],
        album_copy_groups_found=len(album_sets), reclaimable_files=counts["files"],
        reclaimable_bytes=counts["bytes"], groups_returned=len(page), groups=page, notes=notes,
        elapsed_seconds=round(time.monotonic() - started, 2),
    )
    ctx.logger.info("Match run %d: %s", run_id, message)
    return result


def check_clip(ctx: AppContext) -> ClipModelInfo:
    """Look for the CLIP model, load it and test it on a blank picture. Never raises: problems go in `problem`."""
    settings = ctx.settings
    path = settings.clip_model_path
    info = ClipModelInfo(
        ready=False, runtime_installed=clip.runtime_version() is not None, runtime_version=clip.runtime_version(),
        model_path=str(path),
        model_source="PHOTOS_TOOLKIT_CLIP_MODEL" if settings.clip_model else "models folder (default name)",
        model_found=path.is_file(), model_size_bytes=clip.describe_size(path) if path.is_file() else None,
    )
    try:
        model = clip.load_model(path)
    except clip.ClipError as exc:
        info.problem = str(exc)
        return info
    info.ready, info.input_name, info.output_name = True, model.input_name, model.output_name
    info.picture_size, info.embedding_size, info.model_key = model.size, model.dim, model.key
    info.notes = [*model.notes, "The model works. Nothing was downloaded or changed."]
    return info


def list_groups(
    ctx: AppContext, offset: int = 0, limit: int = 25, match_type: str = "any", include_album_copies: bool = False
) -> ListGroupsResult:
    """A page of the groups saved by the latest match_find_groups run."""
    with ctx.db.session() as conn:
        run = store.latest_run(conn)
        if run is None:
            return ListGroupsResult(notes=["No match results yet. Run match_find_groups first."])
        kind = None if match_type == "any" else match_type
        total = store.count_groups(conn, run["id"], include_album_copies, kind)["n"]
        page = store.fetch_groups(conn, run["id"], offset, limit, include_album_copies, kind)
        notes = []
        if store.is_stale(conn, run):
            notes.append("The library changed after these results were made. Run match_find_groups again to refresh them.")
    return ListGroupsResult(
        run_id=run["id"], created_at=datetime.fromisoformat(run["created_at"]), groups_total=total,
        offset=offset, groups_returned=len(page), groups=page, notes=notes,
    )


def get_group(ctx: AppContext, group_id: int) -> tuple[MatchGroup, list[str]]:
    with ctx.db.session() as conn:
        group = store.fetch_group(conn, group_id)
        if group is None:
            raise MatchError(
                f"Group {group_id} was not found. Group ids belong to the latest match_find_groups run: "
                "run it again (or match_list_groups) to get current ids."
            )
        run = store.latest_run(conn)
        notes = []
        if run is not None and store.is_stale(conn, run):
            notes.append("The library changed after this group was made. Run match_find_groups again to refresh.")
    return group, notes


def preview_group(ctx: AppContext, group_id: int, thumbnail_size: int = 160, max_members: int = 12) -> PreviewResult:
    """Metadata plus a small base64 thumbnail for each member, so a group can be compared by eye."""
    group, notes = get_group(ctx, group_id)
    shown = group.members[:max_members]
    members: list[PreviewMember] = []
    for m in shown:
        thumb, error = None, None
        path = Path(m.path)
        try:
            with ctx.db.session() as conn:
                sha = conn.execute("SELECT sha256 FROM photos WHERE id = ?", (m.photo_id,)).fetchone()["sha256"]
            if not path.is_file():
                error = "File not found. It may have been moved or deleted since the scan."
            else:
                cached = ensure_thumbnail(path, sha, ctx.settings.thumbs_dir, size=thumbnail_size)
                thumb = data_uri(cached.read_bytes())
        except (ImageReadError, OSError, ValueError) as exc:
            error = safe_text(exc)
        members.append(PreviewMember(**m.model_dump(), thumbnail=thumb, thumbnail_error=error))
    if len(group.members) > len(shown):
        notes.append(f"Showing {len(shown)} of {len(group.members)} photos. Raise max_members to see more.")
    if group.album_copy:
        notes.append("Album copies: the same photo stored in several Takeout folders. Google Photos shows it once.")
    return PreviewResult(
        group_id=group.group_id, match_type=group.match_type, score=group.score, album_copy=group.album_copy,
        keeper_photo_id=group.keeper_photo_id, member_count=group.member_count,
        members_previewed=len(members), members=members, notes=notes,
    )


def estimate_savings(ctx: AppContext) -> SavingsEstimate:
    """How much space would be freed if only each group's keeper stayed. Information only."""
    with ctx.db.session() as conn:
        run = store.latest_run(conn)
        if run is None:
            raise MatchError("There are no match results to estimate from. Run match_find_groups first.")
        parts = store.savings_by_type(conn, run["id"])
        album_hidden = store.count_hidden_album_groups(conn, run["id"])
        stale = store.is_stale(conn, run)
    exact = SavingsPart(**parts.get("exact", {}))
    similar = SavingsPart(**parts.get("similar", {}))
    files, size = exact.files + similar.files, exact.bytes + similar.bytes
    notes = ["Information only: nothing is deleted. Cleaning up Google Photos is done by hand in the app."]
    if similar.groups:
        notes.append("Similar groups need a human look: 'looks alike' is not 'safe to delete'.")
    if album_hidden or run["album_copy_groups"]:
        notes.append("Takeout album copies are never counted: deleting them frees nothing in Google Photos.")
    if stale:
        notes.append("The library changed after these results were made. Run match_find_groups again to refresh.")
    return SavingsEstimate(
        run_id=run["id"], created_at=datetime.fromisoformat(run["created_at"]), files_removable=files,
        bytes_reclaimable=size, gigabytes_reclaimable=round(size / 1024**3, 3), readable=format_bytes(size),
        exact=exact, similar=similar, album_copy_groups_excluded=run["album_copy_groups"], notes=notes,
    )
