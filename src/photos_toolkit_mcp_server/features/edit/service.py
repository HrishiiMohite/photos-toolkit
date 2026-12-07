"""Finding screenshots in the index and proposing crops. Nothing here changes a photo or writes an image."""
from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from ...core.context import AppContext
from ...core.imaging import ImageReadError, load_image
from ...core.logging import safe_text
from ...core.platform import resolve_user_path
from . import identify, store
from .detect import find_crop_candidates
from .models import CropCandidate, FindScreenshotsResult, ScreenshotProposal

EDIT_LOCK = threading.Lock()
DEFAULT_MIN_REMOVED = 0.08          # a crop must cut away at least this share of the image to be worth proposing
ProgressFn = Callable[[int, int, str], None]

SKIP_TEXT = {
    "landscape": "wider than tall (this version crops portrait screenshots only)",
    "not_screenshot_like": "do not look like screenshots",
    "camera_photo": "have camera data, so they are camera photos",
    "no_picture_found": "screenshots where no picture area could be found",
    "nothing_to_crop": "screenshots with nothing worth cropping",
    "unreadable": "could not be read",
    "file_missing": "are no longer where the index says",
    "duplicate_copy": "are exact copies of a screenshot already looked at",
}


class EditError(Exception):
    """A problem the person can fix; its text is shown to them."""


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _inside(path: str, folder_key: str) -> bool:
    prefix = folder_key if folder_key.endswith(os.sep) else folder_key + os.sep    # "C:\\" and "/" already end with it
    return _key(path) == folder_key or _key(path).startswith(prefix)


def find_screenshots(
    ctx: AppContext, folder: str | None = None, min_score: float = identify.DEFAULT_MIN_SCORE,
    min_removed: float = DEFAULT_MIN_REMOVED, max_shown: int = 25, progress: ProgressFn | None = None,
) -> FindScreenshotsResult:
    """Look through the index for portrait screenshots and save a crop proposal for each."""
    if not EDIT_LOCK.acquire(blocking=False):
        raise EditError("Another screenshot search is still running. Wait for it to finish, then try again.")
    try:
        return _find(ctx, folder, min_score, min_removed, max_shown, progress)
    finally:
        EDIT_LOCK.release()


def _find(ctx, folder, min_score, min_removed, max_shown, progress) -> FindScreenshotsResult:
    folder_key = _key(str(resolve_user_path(folder))) if folder else None      # the same way the scan wrote the paths
    with ctx.db.session() as conn:
        rows = conn.execute(
            "SELECT id, path, size, mtime_ns, sha256, width, height, format, original_name FROM photos ORDER BY id"
        ).fetchall()
    if not rows:
        raise EditError("The photo index is empty. Run library_scan_folder on a folder of photos first.")
    if folder_key:
        rows = [r for r in rows if _inside(r["path"], folder_key)]
        if not rows:
            raise EditError(
                f"No scanned photos are inside '{safe_text(folder)}'. Check the folder path, or run "
                "library_scan_folder on it first."
            )

    skipped: dict[str, int] = {}
    warnings: list[str] = []

    def skip(reason: str) -> None:
        skipped[reason] = skipped.get(reason, 0) + 1

    proposals: list[store.NewProposal] = []
    seen_content: set[str] = set()
    screenshots = 0
    total = len(rows)
    for number, row in enumerate(rows, start=1):
        if progress and (number == total or number % 200 == 0):
            progress(number, total, f"Looked at {number} of {total} photos, {len(proposals)} proposals so far")
        path = Path(row["path"])
        names = [path.name, row["original_name"]]
        if row["height"] <= row["width"]:
            skip("landscape")
            continue
        verdict = identify.shape_clues(names, row["width"], row["height"], row["format"])
        if not identify.is_worth_opening(names, row["width"], row["height"]):
            skip("not_screenshot_like")
            continue
        flags = identify.read_exif_flags(path)
        if flags is None:
            skip("file_missing" if not path.exists() else "unreadable")
            continue
        verdict = identify.add_exif_clues(verdict, flags)
        if verdict is None:
            skip("camera_photo")
            continue
        if verdict.score < min_score:
            skip("not_screenshot_like")
            continue
        screenshots += 1
        if row["sha256"] in seen_content:
            skip("duplicate_copy")
            continue
        seen_content.add(row["sha256"])
        try:
            loaded = load_image(path)
        except ImageReadError as exc:
            skip("unreadable")
            warnings.append(str(exc))
            continue
        candidates = find_crop_candidates(loaded.image)
        if not candidates:
            skip("no_picture_found")
            continue
        if candidates[0].removed_fraction(loaded.width, loaded.height) < min_removed:
            skip("nothing_to_crop")
            continue
        proposals.append(store.NewProposal(
            photo_id=row["id"], file_size=row["size"], file_mtime_ns=row["mtime_ns"],
            image_width=loaded.width, image_height=loaded.height, screenshot_score=round(verdict.score, 2),
            reasons=verdict.reasons, candidates=candidates,
        ))

    created = store.now_text()
    with ctx.db.session() as conn:
        run_id = store.save_run(
            conn, created_at=created, folder=folder, min_score=min_score, min_removed=min_removed,
            examined=total, screenshots=screenshots, skipped=skipped, proposals=proposals,
        )
        shown_rows = store.fetch_proposals(conn, run_id, max_shown)
    shown = [to_proposal(r) for r in shown_rows]
    sure = sum(1 for p in proposals if p.confidence == "sure")
    return FindScreenshotsResult(
        run_id=run_id, created_at=datetime.fromisoformat(created), folder=folder, photos_examined=total,
        screenshots_found=screenshots, proposals=len(proposals), sure=sure, needs_check=len(proposals) - sure,
        skipped=skipped, proposals_shown=shown, shown=len(shown), truncated=len(proposals) > len(shown),
        message=_message(total, screenshots, len(proposals), sure),
        notes=_notes(proposals, skipped, warnings, screenshots),
    )


def effective_box(row) -> tuple[list[int], bool]:
    """The box that will be cropped, and whether it is the person's own: their own box if they set one,
    else the candidate they selected (the first, by default)."""
    if row["box_override"]:
        return list(json.loads(row["box_override"])), True
    candidates = json.loads(row["candidates"])
    chosen = candidates[min(row["chosen"], len(candidates) - 1)]
    return [chosen["left"], chosen["top"], chosen["right"], chosen["bottom"]], False


def to_proposal(row) -> ScreenshotProposal:
    box, adjusted = effective_box(row)
    return ScreenshotProposal(
        proposal_id=row["id"], photo_id=row["photo_id"], path=row["path"], name=Path(row["path"]).name,
        image_width=row["image_width"], image_height=row["image_height"],
        screenshot_score=row["screenshot_score"], reasons=json.loads(row["reasons"]),
        confidence=row["confidence"], removed_fraction=round(row["removed_fraction"], 3),
        candidates=[CropCandidate(**c) for c in json.loads(row["candidates"])], status=row["status"],
        chosen=row["chosen"], box=box, box_adjusted=adjusted, output_path=row["output_path"],
    )


def _message(total: int, screenshots: int, proposed: int, sure: int) -> str:
    if not proposed:
        return f"Looked at {total} photo(s): {screenshots} look like screenshots, none has a picture to crop out."
    return (f"Looked at {total} photo(s): {screenshots} look like screenshots. Proposed crops for {proposed} "
            f"({sure} with clear edges, {proposed - sure} to check). Nothing was cropped or changed.")


def _notes(proposals, skipped, warnings, screenshots) -> list[str]:
    notes = ["Nothing was cropped, moved or written. These are proposals only; originals are never changed."]
    if proposals:
        notes.append("Proposals marked 'check' have a smooth dark or flat area next to the picture, or two "
                     "picture-like areas. Look at their alternatives before approving.")
    reasons = [f"{n} {SKIP_TEXT[k]}" for k, n in sorted(skipped.items(), key=lambda kv: -kv[1])
               if k not in ("landscape", "not_screenshot_like") and k in SKIP_TEXT]
    if reasons:
        notes.append("Not proposed: " + "; ".join(reasons) + ".")
    if not screenshots:
        notes.append("No photo looked like a screenshot. They are recognised by file name, a tall phone-screen "
                     "shape and missing camera data. Lower min_score to be less strict.")
    notes.extend(warnings[:5])
    return notes