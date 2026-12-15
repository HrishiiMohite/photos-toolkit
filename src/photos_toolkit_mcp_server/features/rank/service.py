"""Measuring photos (cached in the database) and scoring them. Photos are only ever read."""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from ...core.context import AppContext
from ...core.imaging import ImageReadError
from ...core.logging import safe_text
from ...core.platform import resolve_user_path
from ..edit.service import _inside, _key
from . import scoring
from .analysis import LAYERS, measure_layers
from .models import AnalyzeResult, ExplainResult, ListBestResult, ScoredPhoto

ProgressFn = Callable[[int, int, str], None]
RANK_LOCK = threading.Lock()
CANCEL = threading.Event()
MAX_FAILURES_SHOWN = 20


class RankError(Exception):
    """The request cannot be done. The message says why and what to do."""


def request_stop() -> bool:
    """Ask a running analysis to stop after the photos in progress. Returns True when one is running."""
    running = RANK_LOCK.locked()
    if running:
        CANCEL.set()
    return running


def _rows(ctx: AppContext, folder: str | None):
    with ctx.db.session() as conn:
        rows = conn.execute("SELECT id, path, size, mtime_ns, width, height FROM photos ORDER BY path").fetchall()
    if not rows:
        raise RankError("The photo index is empty. Read a folder of photos first (library_scan_folder, or the Read photos step).")
    if folder:
        key = _key(str(resolve_user_path(folder)))
        rows = [r for r in rows if _inside(r["path"], key)]
        if not rows:
            raise RankError(f"No scanned photos are inside '{safe_text(folder)}'. Check the folder path, or read that folder first.")
    return rows


def _cached(ctx: AppContext, ids: list[int]) -> dict[int, dict[str, dict]]:
    """{photo_id: {layer: {algo, size, mtime, metrics}}} for the saved measurements."""
    found: dict[int, dict[str, dict]] = {}
    with ctx.db.session() as conn:
        for start in range(0, len(ids), 500):
            chunk = ids[start: start + 500]
            marks = ",".join("?" * len(chunk))
            for r in conn.execute(
                f"SELECT photo_id, layer, algo_version, file_size, file_mtime_ns, metrics FROM photo_quality "
                f"WHERE photo_id IN ({marks})", chunk
            ):
                found.setdefault(r["photo_id"], {})[r["layer"]] = {
                    "algo": r["algo_version"], "size": r["file_size"], "mtime": r["file_mtime_ns"], "metrics": json.loads(r["metrics"])}
    return found


def _fresh_layers(row, layers: dict[str, dict]) -> dict[str, dict]:
    """The saved layers that still match the file and the current maths."""
    return {name: c for name, c in layers.items()
            if name in LAYERS and c["algo"] == scoring.LAYER_VERSIONS[name] and c["size"] == row["size"] and c["mtime"] == row["mtime_ns"]}


def analyze_photos(ctx: AppContext, folder: str | None = None, force: bool = False,
                   progress: ProgressFn | None = None, workers: int | None = None,
                   only_ids: set[int] | None = None) -> AnalyzeResult:
    """Measure every scanned photo in `folder` (or all) that is new, changed or measured with older maths."""
    if not RANK_LOCK.acquire(blocking=False):
        raise RankError("A ranking analysis is already running. Wait for it to finish, or stop it, then try again.")
    CANCEL.clear()
    started = time.monotonic()
    try:
        rows = _rows(ctx, folder)
        if only_ids is not None:
            rows = [r for r in rows if r["id"] in only_ids]
        cache = _cached(ctx, [r["id"] for r in rows])
        todo, cached = [], 0
        for r in rows:
            needed = set(LAYERS) if force else set(LAYERS) - set(_fresh_layers(r, cache.get(r["id"], {})))
            if needed:
                todo.append((r, needed))
            else:
                cached += 1
        failures: list[str] = []
        analyzed, done = 0, 0

        def work(item):
            row, needed = item
            if CANCEL.is_set():
                return row, None, "stopped"
            try:
                return row, measure_layers(Path(row["path"]), needed), None
            except ImageReadError as exc:
                return row, None, str(exc)
            except Exception as exc:                      # one odd file must not stop the whole run
                return row, None, f"{type(exc).__name__}: {safe_text(exc)}"

        stopped = False
        pool_size = max(1, min(workers or (os.cpu_count() or 2), 8))
        with ThreadPoolExecutor(max_workers=pool_size) as pool, ctx.db.session() as conn:
            for row, layers, problem in pool.map(work, todo):
                done += 1
                if problem == "stopped":
                    stopped = True
                    continue
                if progress:
                    progress(done, len(todo), f"Measuring photo {done} of {len(todo)}: {Path(row['path']).name}")
                if layers is None:
                    failures.append(f"{Path(row['path']).name}: {problem}")
                    continue
                for layer, metrics in layers.items():
                    conn.execute(
                        "INSERT INTO photo_quality (photo_id, layer, algo_version, file_size, file_mtime_ns, metrics, analyzed_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(photo_id, layer) DO UPDATE SET algo_version = excluded.algo_version, "
                        "file_size = excluded.file_size, file_mtime_ns = excluded.file_mtime_ns, metrics = excluded.metrics, "
                        "analyzed_at = excluded.analyzed_at",
                        (row["id"], layer, scoring.LAYER_VERSIONS[layer], row["size"], row["mtime_ns"], json.dumps(metrics),
                         datetime.now(timezone.utc).isoformat(timespec="seconds")),
                    )
                analyzed += 1
        notes = []
        if stopped:
            notes.append("Stopped. Photos measured so far are saved; run it again to continue.")
        if failures:
            notes.append(f"{len(failures)} photo(s) could not be read and are left out of the ranking.")
        return AnalyzeResult(folder=folder, photos=len(rows), analyzed=analyzed, cached=cached, failed=len(failures),
                             stopped=stopped, seconds=round(time.monotonic() - started, 2),
                             failures=failures[:MAX_FAILURES_SHOWN], notes=notes)
    finally:
        CANCEL.clear()
        RANK_LOCK.release()


def _scored(ctx: AppContext, folder: str | None) -> tuple[list[tuple[ScoredPhoto, dict]], int]:
    """(photo, raw measurements by layer) for every fully measured photo in scope, best first, and how many are not."""
    rows = _rows(ctx, folder)
    cache = _cached(ctx, [r["id"] for r in rows])
    usable = []
    for r in rows:
        fresh = _fresh_layers(r, cache.get(r["id"], {}))
        if set(LAYERS) <= set(fresh):
            usable.append((r, {name: fresh[name]["metrics"] for name in LAYERS}))
    population = [m["technical"]["sharp_top"] for _, m in usable]
    scored: list[tuple[ScoredPhoto, dict]] = []
    for r, m in usable:
        t_parts = scoring.technical_parts(m["technical"], population)
        c_parts = scoring.composition_parts(m["composition"])
        t_score, c_score = scoring.technical_score(t_parts), scoring.composition_score(c_parts)
        flags, reasons = scoring.describe(m["technical"], t_parts)
        c_flags, c_reasons = scoring.describe_composition(m["composition"], c_parts)
        u_flags, u_reasons = scoring.describe_utility(m["utility"])
        scored.append((ScoredPhoto(
            photo_id=r["id"], path=r["path"], name=Path(r["path"]).name,
            score=scoring.combined_score(t_score, c_score, m["utility"]["kind"]), technical_score=t_score,
            composition_score=c_score, parts=t_parts, composition=c_parts, utility=m["utility"]["kind"],
            flags=[*u_flags, *flags, *c_flags], reasons=[*u_reasons, *reasons, *c_reasons],
            width=int(m["technical"]["width"]), height=int(m["technical"]["height"])), m))
    scored.sort(key=lambda item: (-item[0].score, item[0].path))
    return scored, len(rows) - len(usable)


def score_photos(ctx: AppContext, folder: str | None = None) -> tuple[list[ScoredPhoto], int]:
    """Scores for every measured photo in scope, best first, and how many photos still have no measurement.

    Sharpness is also compared with the other photos in the folder when there are enough of them.
    """
    scored, missing = _scored(ctx, folder)
    return [photo for photo, _ in scored], missing


def best_photos(ctx: AppContext, folder: str | None = None, order: str = "best", top: int | None = None,
                min_score: float | None = None, offset: int = 0, limit: int = 20, measure_first: bool = True,
                progress: ProgressFn | None = None) -> ListBestResult:
    analysis = analyze_photos(ctx, folder, progress=progress) if measure_first else None
    if analysis and analysis.stopped:
        raise RankError("Stopped before every photo was measured. Photos measured so far are saved; run it again to continue.")
    scored, missing = _scored(ctx, folder)
    photos = [photo for photo, _ in scored]
    measured = len(photos)
    if min_score is not None:
        photos = [p for p in photos if p.score >= min_score]
    if order == "worst":
        photos = photos[::-1]
    if top is not None:
        photos = photos[:top]
    page = photos[offset: offset + limit]
    notes = []
    if missing and not measure_first:
        notes.append(f"{missing} photo(s) have no score yet. Run the rank command (or leave measuring on) first.")
    elif missing:
        notes.append(f"{missing} photo(s) could not be read and are not ranked.")
    if offset + len(page) < len(photos):
        notes.append(f"Showing {offset + 1}-{offset + len(page)} of {len(photos)}. Use offset={offset + len(page)} for the next page.")
    if measured and measured < scoring.RELATIVE_MIN_PHOTOS:
        notes.append(f"Only {measured} photos: sharpness is judged on its own, not against the rest of the folder.")
    return ListBestResult(folder=folder, order=order, measured=measured, not_measured=missing, total=len(photos),
                          offset=offset, shown=len(page), photos=page, analysis=analysis, notes=notes)


def _bar(value: float) -> str:
    filled = int(round(value / 10))
    return "#" * filled + "." * (10 - filled)


def explain_photo(ctx: AppContext, photo_id: int | None = None, path: str | None = None, folder: str | None = None,
                  progress: ProgressFn | None = None) -> ExplainResult:
    if photo_id is None and not path:
        raise RankError("Say which photo: give photo_id (the number shown in lists) or path (its full path).")
    everything = _rows(ctx, None)
    if photo_id is not None:
        match = [r for r in everything if r["id"] == photo_id]
    else:
        key = _key(str(resolve_user_path(path)))
        match = [r for r in everything if _key(r["path"]) == key]
    if not match:
        raise RankError(f"That photo is not in the index. Read its folder first, then use rank or best to see valid ids.")
    row = match[0]
    scope_rows = {r["id"] for r in _rows(ctx, folder)} if folder else None
    if scope_rows is not None and row["id"] not in scope_rows:
        raise RankError("That photo is not inside the folder you gave for comparison.")
    analyze_photos(ctx, folder, progress=progress, only_ids={row["id"]})
    # Score against the others measured in scope; measure none of them here (use rank / best for that).
    scored, _ = _scored(ctx, folder)
    for position, (photo, metrics) in enumerate(scored, start=1):
        if photo.photo_id == row["id"]:
            break
    else:
        raise RankError(f"'{safe_text(Path(row['path']).name)}' could not be read, so it has no score.")
    lines = [f"{photo.name}: score {photo.score:g} out of 100, number {position} of {len(scored)} measured photos"
             + (f" in {safe_text(folder)}." if folder else "."),
             f"Technical quality {photo.technical_score:g} (counts {scoring.LAYER_MIX['technical']}%), "
             f"composition and colour {photo.composition_score:g} (counts {scoring.LAYER_MIX['composition']}%)."
             + (f" Capped because it is a {photo.utility}." if photo.utility else ""), "", "Technical quality"]
    for name, weight in scoring.WEIGHTS.items():
        value = getattr(photo.parts, name)
        lines.append(f"  {name:<11} {value:>5.1f}  [{_bar(value)}]  counts {weight}%")
    lines.append("Composition and colour")
    for name, weight in scoring.COMPOSITION_WEIGHTS.items():
        value = getattr(photo.composition, name)
        lines.append(f"  {name:<11} {value:>5.1f}  [{_bar(value)}]  counts {weight}%")
    lines += ["", *[f"  - {reason}" for reason in photo.reasons]] if photo.reasons else []
    tech = metrics["technical"]
    lines += ["", f"Size {photo.width} x {photo.height} ({tech['megapixels']:g} megapixels). Edge detail {tech['sharp_top']:g}, "
              f"grain {tech['noise_sigma']:g}, average brightness {tech['mean']:g} of 255."]
    return ExplainResult(photo=photo, rank=position, of=len(scored), folder=folder, weights=dict(scoring.WEIGHTS),
                         measurements=metrics, lines=lines,
                         notes=["Scores are relative: sharpness is compared with the rest of the folder, so the same photo can score "
                                "differently next to other photos."] if len(scored) >= scoring.RELATIVE_MIN_PHOTOS else [])
