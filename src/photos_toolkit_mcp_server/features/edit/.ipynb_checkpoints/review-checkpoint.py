"""Looking at, previewing and approving the saved proposals. Nothing here writes an image file."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PIL import ImageDraw

from ...core.context import AppContext
from ...core.imaging import ImageReadError, data_uri, jpeg_bytes, load_image
from . import crop, store
from .models import ListProposalsResult, PreviewCropResult, UpdateProposalsResult
from .service import EDIT_LOCK, EditError, effective_box, to_proposal

SETTABLE = ("proposed", "approved", "rejected")        # "applied" is only ever set by edit_apply_crops


def latest_run_or_error(conn):
    run = store.latest_run(conn)
    if run is None:
        raise EditError("There are no screenshot proposals yet. Run edit_find_screenshots first.")
    return run


def get_proposal(conn, proposal_id: int):
    row = store.fetch_one(conn, proposal_id)
    if row is None:
        raise EditError(
            f"Proposal {proposal_id} was not found. Proposal ids belong to the latest edit_find_screenshots "
            "run and change every time it runs; use edit_list_proposals to see the current ids."
        )
    return row


def list_proposals(ctx: AppContext, status: str | None = None, confidence: str | None = None,
                   offset: int = 0, limit: int = 25) -> ListProposalsResult:
    with ctx.db.session() as conn:
        run = latest_run_or_error(conn)
        total = store.count_matching(conn, run["id"], status, confidence)
        rows = store.fetch_proposals(conn, run["id"], limit, offset, status, confidence)
        counts = store.counts_by_status(conn, run["id"])
    shown = [to_proposal(r) for r in rows]
    notes = []
    if not total:
        notes.append("No proposals match. Change the status or confidence filter, or run edit_find_screenshots again.")
    elif offset + len(shown) < total:
        notes.append(f"Showing {len(shown)} of {total}. Use offset={offset + len(shown)} for the next page.")
    if counts["proposed"]:
        notes.append("Proposals start as 'proposed'. Approve the ones you want cropped with edit_update_proposal; "
                     "edit_apply_crops only ever crops approved ones.")
    return ListProposalsResult(
        run_id=run["id"], created_at=datetime.fromisoformat(run["created_at"]), folder=run["folder"], total=total,
        counts=counts, offset=offset, shown=len(shown), truncated=offset + len(shown) < total,
        proposals=shown, notes=notes,
    )


def _candidate_box(row, number: int) -> list[int]:
    candidates = to_proposal(row).candidates
    if not 1 <= number <= len(candidates):
        raise EditError(f"Proposal {row['id']} has {len(candidates)} candidate(s); candidate must be 1 to {len(candidates)}.")
    c = candidates[number - 1]
    return [c.left, c.top, c.right, c.bottom]


def _checked_box(row, box: list[int]) -> list[int]:
    try:
        return list(crop.check_box(box, row["image_width"], row["image_height"]))
    except crop.BoxError as exc:
        raise EditError(str(exc)) from exc


def preview_crop(ctx: AppContext, proposal_id: int, candidate: int | None = None, box: list[int] | None = None,
                 max_side: int = 480, outline: bool = True) -> PreviewCropResult:
    if candidate is not None and box is not None:
        raise EditError("Give either candidate or box, not both.")
    with ctx.db.session() as conn:
        row = get_proposal(conn, proposal_id)
    if box is not None:
        use = _checked_box(row, box)
    elif candidate is not None:
        use = _candidate_box(row, candidate)
    else:
        use = effective_box(row)[0]
    try:
        loaded = load_image(Path(row["path"]))
    except ImageReadError as exc:
        raise EditError(f"Cannot show the preview: {exc}") from exc
    if (loaded.width, loaded.height) != (row["image_width"], row["image_height"]):
        raise EditError("This screenshot changed after the proposal was made. Run edit_find_screenshots again.")
    left, top, right, bottom = use
    after = loaded.image.crop((left, top, right, bottom))
    before = loaded.image.copy()
    before.thumbnail((max_side, max_side))
    scale = before.width / loaded.width
    line = max(2, round(max_side / 160))
    if outline:                                   # the web page draws its own box, so it asks for a clean picture
        line = max(2, round(max_side / 160))
        ImageDraw.Draw(before).rectangle(
            [left * scale, top * scale, right * scale - 1, bottom * scale - 1], outline=(255, 40, 40), width=line
        )
    after.thumbnail((max_side, max_side))
    crop_w, crop_h = right - left, bottom - top
    return PreviewCropResult(
        proposal_id=proposal_id, name=Path(row["path"]).name,
        image_width=loaded.width, image_height=loaded.height, box=use, crop_width=crop_w, crop_height=crop_h,
        removed_fraction=round(1 - crop_w * crop_h / (loaded.width * loaded.height), 3),
        before=data_uri(jpeg_bytes(before, 75)), after=data_uri(jpeg_bytes(after, 80)),
        notes=["Preview only: no file was written. Use edit_update_proposal to approve or adjust."],
    )


def update_proposals(
    ctx: AppContext, proposal_ids: list[int] | None = None, all_sure: bool = False, status: str | None = None,
    candidate: int | None = None, box: list[int] | None = None,
) -> UpdateProposalsResult:
    if status is not None and status not in SETTABLE:
        raise EditError(f"status must be one of {', '.join(SETTABLE)}. 'applied' is set by edit_apply_crops itself.")
    if all_sure and proposal_ids:
        raise EditError("Give proposal_ids or all_sure=true, not both.")
    if not all_sure and not proposal_ids:
        raise EditError("Say which proposals to change: proposal_ids=[...], or all_sure=true to approve every sure one.")
    if candidate is not None and box is not None:
        raise EditError("Give either candidate or box, not both.")
    if (candidate is not None or box is not None) and (all_sure or len(set(proposal_ids or [])) != 1):
        raise EditError("candidate and box change the crop of one screenshot: give exactly one proposal id.")
    if status is None and candidate is None and box is None and not all_sure:
        raise EditError("Nothing to change. Give status, candidate or box.")
    if not EDIT_LOCK.acquire(blocking=False):
        raise EditError("A screenshot search or crop job is still running. Wait for it to finish, then try again.")
    try:
        if all_sure and status is None:
            status = "approved"                                    # all_sure means "approve every sure one"
        return _update(ctx, proposal_ids, all_sure, status, candidate, box)
    finally:
        EDIT_LOCK.release()


def _update(ctx, proposal_ids, all_sure, status, candidate, box) -> UpdateProposalsResult:
    notes: list[str] = []
    with ctx.db.session() as conn:
        run = latest_run_or_error(conn)
        if all_sure:
            rows = store.fetch_by_status(conn, run["id"], "proposed", "sure")
            if not rows:
                notes.append("No proposals with clear edges are waiting for approval.")
        else:
            ids = list(dict.fromkeys(proposal_ids))
            found = store.fetch_many(conn, ids)
            missing = [i for i in ids if i not in found]
            if missing:
                raise EditError(f"Proposal id(s) {missing} not found. Use edit_list_proposals to see the current ids.")
            rows = [found[i] for i in ids]
        applied = [r["id"] for r in rows if r["status"] == "applied"]
        if applied:
            raise EditError(f"Proposal(s) {applied} are already applied (the cropped copy exists), so they cannot be changed.")
        new_box = None
        if box is not None:
            new_box = _checked_box(rows[0], box)
        if candidate is not None:
            _candidate_box(rows[0], candidate)             # raises if the number is out of range
        for row in rows:
            if candidate is not None:
                store.update_choice(conn, row["id"], status=status, chosen=candidate - 1, clear_override=True)
            elif new_box is not None:
                store.update_choice(conn, row["id"], status=status, box_override=new_box)
            else:
                store.update_choice(conn, row["id"], status=status)
            if status == "approved" and row["confidence"] == "check" and candidate is None and box is None and not row["box_override"]:
                notes.append(f"Proposal {row['id']} is marked 'check': make sure you looked at its preview.")
        counts = store.counts_by_status(conn, run["id"])
        updated = [to_proposal(store.fetch_one(conn, r["id"])) for r in rows]
    if status == "approved" and updated:
        notes.append(f"{len(updated)} approved. Nothing is cropped yet: run edit_apply_crops (dry_run first).")
    return UpdateProposalsResult(updated=updated, counts=counts, notes=notes)