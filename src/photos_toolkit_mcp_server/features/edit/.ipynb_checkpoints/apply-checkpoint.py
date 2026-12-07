"""Writing the approved crops as NEW files. The original is only read, and no existing file is overwritten.

Rules, in the order they are checked for every approved screenshot:
  1. the original must still be where it was, with the same size and time stamp as when it was proposed;
  2. the box must still be valid for the picture;
  3. the cropped copy gets a name that does not exist yet (`<name>-cropped.jpg`, then `<name>-cropped (2).jpg`).
Nothing is written unless dry_run=false AND confirm=true.
"""
from __future__ import annotations

import errno
import os
from collections.abc import Callable
from pathlib import Path

from PIL import Image

from ...core.context import AppContext
from ...core.imaging import ImageReadError, load_image
from ...core.logging import safe_text
from ...core.outputs import OutputDirError, ensure_outside_library, resolve_output_dir
from ...core.platform import format_bytes, free_disk_bytes, to_long_path
from . import crop, store
from .models import ApplyCropsResult, CropPlanItem
from .review import latest_run_or_error
from .service import EDIT_LOCK, EditError, effective_box

MAX_ITEMS_SHOWN = 100
ProgressFn = Callable[[int, int, str], None]


def _output_dir(ctx: AppContext, requested: str | None) -> tuple[Path, bool]:
    try:
        folder, chosen = resolve_output_dir(requested, ctx.settings.crops_dir)
        with ctx.db.session() as conn:
            ensure_outside_library(conn, folder)
    except OutputDirError as exc:
        raise EditError(str(exc)) from exc
    return folder, chosen


def _source_problem(row) -> str | None:
    """Why the original can no longer be cropped, or None if it is as it was."""
    try:
        info = os.stat(row["path"])
    except OSError:
        return "the original is no longer where the index says"
    if info.st_size != row["file_size"] or info.st_mtime_ns != row["file_mtime_ns"]:
        return "the original changed after the proposal was made (run edit_find_screenshots again)"
    return None


def apply_crops(
    ctx: AppContext, proposal_ids: list[int] | None = None, output_dir: str | None = None,
    dry_run: bool = True, confirm: bool = False, progress: ProgressFn | None = None,
) -> ApplyCropsResult:
    if not dry_run and not confirm:
        raise EditError(
            "Cropping needs both dry_run=false AND confirm=true. Run with dry_run=true first to see exactly "
            "which files would be made, then repeat with dry_run=false and confirm=true."
        )
    if not EDIT_LOCK.acquire(blocking=False):
        raise EditError("A screenshot search or crop job is still running. Wait for it to finish, then try again.")
    try:
        return _apply(ctx, proposal_ids, output_dir, dry_run, progress)
    finally:
        EDIT_LOCK.release()


def _select(ctx: AppContext, proposal_ids: list[int] | None) -> list:
    with ctx.db.session() as conn:
        run = latest_run_or_error(conn)
        if proposal_ids:
            ids = list(dict.fromkeys(proposal_ids))
            found = store.fetch_many(conn, ids)
            missing = [i for i in ids if i not in found]
            if missing:
                raise EditError(f"Proposal id(s) {missing} not found. Use edit_list_proposals to see the current ids.")
            not_approved = [i for i in ids if found[i]["status"] not in ("approved", "applied")]
            if not_approved:
                raise EditError(
                    f"Proposal(s) {not_approved} are not approved. Only approved screenshots are cropped: approve "
                    "them first with edit_update_proposal."
                )
            return [found[i] for i in ids]
        rows = store.fetch_by_status(conn, run["id"], "approved")
    if not rows:
        raise EditError("Nothing is approved yet. Approve proposals with edit_update_proposal "
                        "(for example all_sure=true), then run this again.")
    return rows


def _apply(ctx, proposal_ids, output_dir, dry_run, progress) -> ApplyCropsResult:
    folder, chosen = _output_dir(ctx, output_dir)
    rows = _select(ctx, proposal_ids)
    reserved: set[str] = set()
    items: list[CropPlanItem] = []
    jobs: list[tuple[object, CropPlanItem, str]] = []
    for row in rows:
        source = Path(row["path"])
        box, _ = effective_box(row)
        item = CropPlanItem(proposal_id=row["id"], name=source.name, source_path=str(source), box=box,
                            target_path=None, status="skipped")
        items.append(item)
        if row["status"] == "applied":
            item.reason = f"already cropped: {row['output_path']}"
            continue
        problem = _source_problem(row)
        if problem is None:
            try:
                crop.check_box(box, row["image_width"], row["image_height"])
            except crop.BoxError as exc:
                problem = str(exc)
        if problem:
            item.reason = problem
            continue
        fmt, _ = crop.output_format(source)
        target = crop.free_target(folder, crop.wanted_name(source), reserved)
        item.target_path, item.status = str(target), "new"
        jobs.append((row, item, fmt))

    result = ApplyCropsResult(
        dry_run=dry_run, output_dir=str(folder), output_dir_chosen_by_caller=chosen, planned=len(items),
        written=0, skipped=0, failed=0, items=items, items_shown=0, notes=[],
    )
    if dry_run:
        result.notes.append(
            f"Nothing was written. Would make {len(jobs)} new file(s) in {folder}. To do it, repeat with "
            "dry_run=false and confirm=true. Originals are never changed."
        )
    else:
        _write_all(ctx, result, folder, jobs, progress)
    result.skipped = sum(i.status == "skipped" for i in items)
    result.failed = sum(i.status == "failed" for i in items)
    result.written = sum(i.status == "written" for i in items)
    skipped_for_reason = [i for i in items if i.status == "skipped" and not (i.reason or "").startswith("already cropped")]
    if skipped_for_reason:
        result.notes.append(f"{len(skipped_for_reason)} skipped: " + "; ".join(
            f"{safe_text(i.name)}: {i.reason}" for i in skipped_for_reason[:5]) + ("." if len(skipped_for_reason) <= 5 else "; ..."))
    if len(items) > MAX_ITEMS_SHOWN:
        result.notes.append(f"Showing {MAX_ITEMS_SHOWN} of {len(items)} items.")
        result.items = items[:MAX_ITEMS_SHOWN]
    result.items_shown = len(result.items)
    return result


def _write_all(ctx, result: ApplyCropsResult, folder: Path, jobs, progress) -> None:
    if not jobs:
        result.notes.append("There was nothing to write.")
        return
    need = sum(r["file_size"] for r, _, _ in jobs) * 1.5
    if free_disk_bytes(folder) < need:
        raise EditError(f"Not enough free disk space in {folder}: need about {format_bytes(int(need))}. "
                        "Choose another folder with output_dir.")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise EditError(f"Could not create the output folder {folder}: {exc}") from exc
    for number, (row, item, fmt) in enumerate(jobs, start=1):
        if progress:
            progress(number, len(jobs), f"Cropping {number} of {len(jobs)}: {item.name}")
        try:
            loaded = load_image(Path(row["path"]))
            if (loaded.width, loaded.height) != (row["image_width"], row["image_height"]):
                raise ValueError("the picture's size is not what it was when proposed")
            box = crop.check_box(item.box, loaded.width, loaded.height)
            cropped = crop.crop(loaded, box)
            written = crop.write_new_file(cropped, Path(item.target_path), fmt)
            with Image.open(to_long_path(written)) as check:                                    # read back what was written
                if check.size != cropped.size:
                    raise OSError("the file written has the wrong size")
            item.target_path, item.status = str(written), "written"
            item.output_bytes = written.stat().st_size
            with ctx.db.session() as conn:
                store.mark_applied(conn, row["id"], str(written))
        except (ImageReadError, ValueError, crop.BoxError) as exc:
            item.status, item.reason = "failed", safe_text(str(exc))
        except OSError as exc:
            item.status, item.reason = "failed", safe_text(f"{type(exc).__name__}: {exc}")
            if exc.errno == errno.ENOSPC:
                result.notes.append("The disk is full, so the rest was not attempted.")
                break
    done = sum(i.status == "written" for i in result.items)
    total = sum(i.output_bytes or 0 for i in result.items)
    result.notes.append(f"Wrote {done} new file(s) ({format_bytes(total)}) to {folder}. The originals were not changed.")