"""Ranking videos from folders or files on the disk (videos are not in the photo index). Videos are only ever read."""
from __future__ import annotations

import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from ...core.context import AppContext
from ...core.ffmpeg import INSTALL_HELP, Tools, find_tools
from ...core.logging import safe_text
from ...core.outputs import OutputDirError, ensure_outside_library, resolve_output_dir
from ...core.platform import to_long_path
from ..compress import media
from . import service as photo_service
from . import goals, video, video_scoring
from .models import (AnalyzeVideosResult, CopiedVideo, CopyBestVideosResult, GoalInfo, ListBestVideosResult,
                     ScoredVideo)
from .service import CANCEL, MAX_FAILURES_SHOWN, RANK_LOCK, ProgressFn, RankError, _goal

MAX_WORKERS = 3                                  # each video starts several ffmpeg processes


def _tools(ctx: AppContext) -> Tools:
    tools = find_tools(ctx.settings.ffmpeg)
    if tools is None:
        raise RankError("ffmpeg was not found, and it is needed to measure videos. " + INSTALL_HELP)
    return tools


def _videos(paths: list[str], recursive: bool) -> tuple[list[media.MediaFile], int]:
    try:
        files, _ = media.collect(paths, recursive)
    except media.MediaError as exc:
        raise RankError(str(exc)) from exc
    videos = [f for f in files if f.kind == "video"]
    if not videos:
        raise RankError("No videos found in the chosen folders or files. Supported: "
                        + ", ".join(sorted(media.VIDEO_SUFFIXES)) + ".")
    return videos, len(files) - len(videos)


def _stat(file: media.MediaFile) -> tuple[int, int]:
    st = os.stat(to_long_path(file.path))
    return st.st_size, st.st_mtime_ns


def _cached(ctx: AppContext, files: list[media.MediaFile]) -> dict[str, dict]:
    """{path: metrics} for videos whose saved measurement still matches the file and the maths."""
    found: dict[str, dict] = {}
    keys = [str(f.path) for f in files]
    with ctx.db.session() as conn:
        for start in range(0, len(keys), 500):
            chunk = keys[start: start + 500]
            marks = ",".join("?" * len(chunk))
            for r in conn.execute(f"SELECT path, algo_version, file_size, file_mtime_ns, metrics FROM video_quality "
                                  f"WHERE path IN ({marks})", chunk):
                found[r["path"]] = {"algo": r["algo_version"], "size": r["file_size"], "mtime": r["file_mtime_ns"],
                                    "metrics": json.loads(r["metrics"])}
    fresh = {}
    for f in files:
        c = found.get(str(f.path))
        try:
            size, mtime = _stat(f)
        except OSError:
            continue
        if c and c["algo"] == video_scoring.VIDEO_ALGO_VERSION and c["size"] == size and c["mtime"] == mtime:
            fresh[str(f.path)] = c["metrics"]
    return fresh


def analyze_videos(ctx: AppContext, paths: list[str], recursive: bool = True, force: bool = False,
                   progress: ProgressFn | None = None) -> AnalyzeVideosResult:
    files, skipped_photos = _videos(paths, recursive)
    tools = _tools(ctx)
    if not RANK_LOCK.acquire(blocking=False):
        raise RankError("Another ranking job is still running. Wait for it to finish (or stop it), then try again.")
    CANCEL.clear()
    started = time.monotonic()
    try:
        fresh = {} if force else _cached(ctx, files)
        todo = [f for f in files if str(f.path) not in fresh]
        failures: list[str] = []
        analyzed = done = 0

        def work(file: media.MediaFile):
            if CANCEL.is_set():
                return file, None, "stopped"
            try:
                return file, video.measure_video(tools, file.path), None
            except video.VideoMeasureError as exc:
                return file, None, f"it could not be measured ({safe_text(exc)})"
            except Exception as exc:
                return file, None, f"{type(exc).__name__}: {safe_text(exc)}"

        stopped = False
        with ThreadPoolExecutor(max_workers=max(1, min(MAX_WORKERS, os.cpu_count() or 1))) as pool, ctx.db.session() as conn:
            for file, metrics, problem in pool.map(work, todo):
                done += 1
                if problem == "stopped":
                    stopped = True
                    continue
                if progress:
                    progress(done, len(todo), f"Measuring video {done} of {len(todo)}: {file.path.name}")
                if metrics is None:
                    failures.append(f"{file.path.name}: {problem}")
                    continue
                size, mtime = _stat(file)
                conn.execute(
                    "INSERT INTO video_quality (path, algo_version, file_size, file_mtime_ns, metrics, analyzed_at) "
                    "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(path) DO UPDATE SET algo_version = excluded.algo_version, "
                    "file_size = excluded.file_size, file_mtime_ns = excluded.file_mtime_ns, metrics = excluded.metrics, "
                    "analyzed_at = excluded.analyzed_at",
                    (str(file.path), video_scoring.VIDEO_ALGO_VERSION, size, mtime, json.dumps(metrics),
                     datetime.now(timezone.utc).isoformat(timespec="seconds")))
                analyzed += 1
        notes = []
        if skipped_photos:
            notes.append(f"{skipped_photos} photo file(s) in the chosen places were ignored here (use rank for photos).")
        if stopped:
            notes.append("Stopped. Videos measured so far are saved; run it again to continue.")
        if failures:
            notes.append(f"{len(failures)} video(s) could not be measured and are left out of the ranking.")
        return AnalyzeVideosResult(videos=len(files), analyzed=analyzed, cached=len(files) - len(todo), failed=len(failures),
                                   skipped_photos=skipped_photos, stopped=stopped, seconds=round(time.monotonic() - started, 2),
                                   failures=failures[:MAX_FAILURES_SHOWN], notes=notes)
    finally:
        CANCEL.clear()
        RANK_LOCK.release()


def _scored(ctx: AppContext, files: list[media.MediaFile], goal: goals.Goal) -> tuple[list[ScoredVideo], int]:
    fresh = _cached(ctx, files)
    out: list[ScoredVideo] = []
    for f in files:
        m = fresh.get(str(f.path))
        if m is None:
            continue
        r = video_scoring.score_video(m, goal.mix)
        out.append(ScoredVideo(path=str(f.path), name=f.path.name, score=r["score"], technical_score=r["technical_score"],
                               composition_score=r["composition_score"], crop_fit=r["crop_fit"], shake=r["shake"],
                               duration=m["duration"], width=m["width"], height=m["height"],
                               best_frame_seconds=r["best_frame_seconds"], frames=len(m["frames"]),
                               flags=r["flags"], reasons=r["reasons"]))
    out.sort(key=lambda v: (-v.score, v.path))
    return out, len(files) - len(out)


def _ranked(ctx, paths, recursive, order, top, min_score, measure_first, goal, progress):
    files, _ = _videos(paths, recursive)
    analysis = analyze_videos(ctx, paths, recursive, False, progress) if measure_first else None
    if analysis and analysis.stopped:
        raise RankError("Stopped before every video was measured. Videos measured so far are saved; run it again to continue.")
    scored, missing = _scored(ctx, files, goal)
    measured = len(scored)
    if min_score is not None:
        scored = [v for v in scored if v.score >= min_score]
    if order == "worst":
        scored = scored[::-1]
    if top is not None:
        scored = scored[:top]
    return scored, measured, missing, analysis


def best_videos(ctx: AppContext, paths: list[str], recursive: bool = True, order: str = "best", top: int | None = None,
                min_score: float | None = None, offset: int = 0, limit: int = 20, measure_first: bool = True,
                progress: ProgressFn | None = None, goal: str | None = None,
                weights: dict[str, float] | None = None) -> ListBestVideosResult:
    chosen, info = _goal(goal, weights)
    videos, measured, missing, analysis = _ranked(ctx, paths, recursive, order, top, min_score, measure_first, chosen, progress)
    page = videos[offset: offset + limit]
    notes: list[str] = []
    if missing and not measure_first:
        notes.append(f"{missing} video(s) have no score yet. Run rank-videos (or leave measuring on) first.")
    elif missing:
        notes.append(f"{missing} video(s) could not be measured and are not ranked.")
    if offset + len(page) < len(videos):
        notes.append(f"Showing {offset + 1}-{offset + len(page)} of {len(videos)}. Use offset={offset + len(page)} for the next page.")
    return ListBestVideosResult(goal=info, order=order, measured=measured, not_measured=missing, total=len(videos),
                                offset=offset, shown=len(page), videos=page, analysis=analysis, notes=notes)


def _target(out: Path, name: str, taken: set[str]) -> Path:
    stem, dot, ext = name.rpartition(".")
    stem, ext = (stem, "." + ext) if dot else (name, "")
    candidate, n = name, 2
    while candidate.casefold() in taken or os.path.lexists(to_long_path(out / candidate)):
        candidate = f"{stem} ({n}){ext}"
        n += 1
    taken.add(candidate.casefold())
    return out / candidate


def copy_best_videos(ctx: AppContext, paths: list[str], goal: str | None = None, weights: dict[str, float] | None = None,
                     top: int = 5, min_score: float | None = None, what: str = "videos", recursive: bool = True,
                     output_dir: str | None = None, dry_run: bool = True, confirm: bool = False,
                     measure_first: bool = True, progress: ProgressFn | None = None) -> CopyBestVideosResult:
    """Copy the best videos and/or their best frame (a JPEG) into a NEW folder as numbered files."""
    if what not in ("videos", "frames", "both"):
        raise RankError("what must be 'videos', 'frames' or 'both'.")
    if not dry_run and not confirm:
        raise RankError("Copying needs both dry_run=false AND confirm=true. Run with dry_run=true first to see the list, "
                        "then repeat with dry_run=false and confirm=true.")
    chosen, info = _goal(goal, weights)
    try:
        out, by_caller = resolve_output_dir(output_dir, ctx.settings.best_dir)
        with ctx.db.session() as conn:
            ensure_outside_library(conn, out)
    except OutputDirError as exc:
        raise RankError(str(exc)) from exc
    for text in paths:                                    # never write into the folders being ranked
        try:
            media_root = Path(text).expanduser()
        except RuntimeError:
            continue
        if media_root.is_dir() and media._is_inside(out, media_root.resolve()):
            raise RankError(f"The output folder {out} is inside the folder you are ranking ({media_root}). Choose a folder outside it.")
    tools = _tools(ctx) if what in ("frames", "both") else None
    videos, _, missing, _ = _ranked(ctx, paths, recursive, "best", top, min_score, measure_first, chosen, progress)
    if not videos:
        raise RankError("No video matches. Lower min_score, or measure the videos first.")
    notes: list[str] = []
    if missing:
        notes.append(f"{missing} video(s) could not be measured and are not considered.")
    taken: set[str] = set()
    items: list[CopiedVideo] = []
    total = 0
    for rank, v in enumerate(videos, start=1):
        base = Path(v.name)
        wanted = []
        if what in ("videos", "both"):
            wanted.append(("video", f"{rank:03d}_{v.name}"))
        if what in ("frames", "both"):
            wanted.append(("frame", f"{rank:03d}_{base.stem}_best-frame.jpg"))
        for kind, name in wanted:
            target = _target(out, name, taken)
            try:
                size = os.stat(to_long_path(Path(v.path))).st_size
            except OSError as exc:
                items.append(CopiedVideo(rank=rank, score=v.score, kind=kind, source=v.path, target=str(target), status="failed",
                                         reason=f"cannot read the original: {safe_text(exc)}"))
                continue
            items.append(CopiedVideo(rank=rank, score=v.score, kind=kind, source=v.path, target=str(target), status="planned"))
            total += size if kind == "video" else 0
    best_time = {v.path: v.best_frame_seconds for v in videos}
    if not dry_run:
        try:
            out.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RankError(f"Cannot create the folder {out}: {safe_text(exc)}") from exc
        total = 0
        for item in items:
            if item.status != "planned":
                continue
            target = Path(item.target)
            temp = target.with_name("." + target.name + ".part")
            try:
                if item.kind == "video":
                    shutil.copy2(to_long_path(Path(item.source)), to_long_path(temp))
                else:
                    video.best_frame_image(tools, Path(item.source), best_time[item.source], temp)
                if os.path.lexists(to_long_path(target)):
                    raise FileExistsError(str(target))
                os.replace(to_long_path(temp), to_long_path(target))
                item.status = "copied"
                total += os.stat(to_long_path(target)).st_size
            except Exception as exc:
                item.status, item.reason = "failed", safe_text(exc)
                try:
                    os.remove(to_long_path(temp))
                except OSError:
                    pass
    if dry_run:
        notes.append("Nothing was copied. Repeat with dry_run=false and confirm=true to copy. Originals are never changed or moved.")
    return CopyBestVideosResult(dry_run=dry_run, goal=info, what=what, output_dir=str(out), chosen_by_caller=by_caller,
                                selected=len(items), copied=sum(i.status == "copied" for i in items),
                                failed=sum(i.status == "failed" for i in items), bytes=total, items=items, notes=notes)
