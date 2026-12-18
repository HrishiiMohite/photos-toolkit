"""compress_media: plan and write smaller COPIES of photos and videos.

Rules: originals are only read; every result is a NEW file in the output folder (the folder structure is copied);
an existing file is never overwritten (a rerun skips what is already there); a file that would not get at least
`min_saving_percent` smaller, or whose picture would visibly change, is skipped and nothing is written for it.
Nothing is written unless dry_run=false AND confirm=true. A running job can be stopped; finished files are kept.
"""
from __future__ import annotations

import os
import threading
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from ...core.context import AppContext
from ...core.ffmpeg import INSTALL_HELP, Tools, VideoInfo, find_tools, probe
from ...core.logging import safe_text
from ...core.outputs import OutputDirError, ensure_outside_library, resolve_output_dir
from ...core.platform import format_bytes, free_disk_bytes, safe_filename, to_long_path
from ..edit.service import EDIT_LOCK
from . import media, photo, video
from .media import MediaError, MediaFile
from .models import CompressItem, CompressResult, FormatEstimate, ListMediaResult, MediaEntry
from .photo import PhotoSkip
from .presets import (DEFAULT_MIN_QUALITY_DB, DEFAULT_MIN_SAVING_PERCENT, DEFAULT_PRESET, MIN_SIDE,
                      PHOTO_QUALITY_RANGE, PRESETS)
from .video import Cancelled, VideoError, VideoPlan

MAX_ITEMS_SHOWN = 100
SAMPLE_SIZE = 8
VIDEO_SAMPLES = 3
CRF_RANGE = (18, 32)
MIN_VIDEO_HEIGHT = 480
CANNOT_COMPRESS = "Cannot compress. Please select lower compression values."
CANNOT_COMPRESS_HELP = ("At these settings the new files would not be smaller (or the picture would visibly change), so nothing "
                        "is made. Choose a stronger setting: a lower photo quality number, a higher video CRF number, a smaller "
                        "maximum size, or a lower 'minimum saving'. A file that is already well compressed may not shrink at all.")
HEIC_SKIP = ("HEIC is already efficient, and saving it again can drop HDR detail. "
             "Tick 'include HEIC' (include_heic=true) to compress it anyway")
ProgressFn = Callable[[int, int, str], None]
CANCEL = threading.Event()


class CompressError(Exception):
    """Something the person can fix. The message says what and how."""


def request_stop() -> bool:
    """Ask a running compress job to stop after the current step. Returns True when a job is running."""
    running = EDIT_LOCK.locked()
    if running:
        CANCEL.set()
    return running


def _output_dir(ctx: AppContext, requested: str | None) -> tuple[Path, bool]:
    try:
        folder, chosen = resolve_output_dir(requested, ctx.settings.compressed_dir)
        with ctx.db.session() as conn:
            ensure_outside_library(conn, folder)
    except OutputDirError as exc:
        raise CompressError(str(exc)) from exc
    return folder, chosen


def list_media(ctx: AppContext, path: str, recursive: bool = True, offset: int = 0, limit: int = 50) -> ListMediaResult:
    """Photos and videos in a folder (or one file) with their sizes, to decide what to compress."""
    try:
        files, ignored = media.collect([path], recursive)
    except MediaError as exc:
        raise CompressError(str(exc)) from exc
    photos = [f for f in files if f.kind == "photo"]
    videos = [f for f in files if f.kind == "video"]
    page = files[offset: offset + limit]
    notes = []
    if offset + len(page) < len(files):
        notes.append(f"Showing {offset + 1}-{offset + len(page)} of {len(files)}. Use offset={offset + len(page)} for the next page.")
    return ListMediaResult(
        path=path, is_folder=Path(os.path.expanduser(path)).is_dir(), recursive=recursive,
        photo_count=len(photos), photo_bytes=sum(f.size for f in photos),
        video_count=len(videos), video_bytes=sum(f.size for f in videos), other_files_ignored=ignored,
        total=len(files), offset=offset, shown=len(page),
        files=[MediaEntry(name=f.path.name, path=str(f.path), relative_path=f.relative, kind=f.kind, size_bytes=f.size) for f in page],
        notes=notes)


def _target(out: Path, f: MediaFile) -> Path:
    parts = [safe_filename(p, max_length=120) for p in f.relative.split("/")]
    target = out.joinpath(safe_filename(f.root.name or "folder", max_length=120), *parts) if f.root_is_folder else out.joinpath(*parts)
    if f.kind == "video":
        target = target.with_suffix(video.target_suffix(f.path))
    return target


def _format_name(path: Path) -> str:
    return {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP", ".heic": "HEIC", ".heif": "HEIC"}.get(
        path.suffix.lower(), "VIDEO" if media.kind_of(path) == "video" else (path.suffix.upper().lstrip(".") or "?"))


def _clock(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def compress_media(
    ctx: AppContext, paths: list[str], preset: str = DEFAULT_PRESET, photo_quality: int | None = None,
    max_side: int | None = None, min_saving_percent: int = DEFAULT_MIN_SAVING_PERCENT,
    min_quality_db: float = DEFAULT_MIN_QUALITY_DB, include_heic: bool = False, recursive: bool = True,
    output_dir: str | None = None, dry_run: bool = True, confirm: bool = False, progress: ProgressFn | None = None,
    video_codec: str = "same", video_crf: int | None = None, video_max_height: int | None = None,
) -> CompressResult:
    if not dry_run and not confirm:
        raise CompressError("Compressing needs both dry_run=false AND confirm=true. Run with dry_run=true first to see "
                            "the plan and the estimate, then repeat with dry_run=false and confirm=true.")
    if preset not in PRESETS:
        raise CompressError(f"preset must be one of: {', '.join(PRESETS)}.")
    low, high = PHOTO_QUALITY_RANGE
    quality = PRESETS[preset].photo_quality if photo_quality is None else photo_quality
    if not low <= quality <= high:
        raise CompressError(f"photo_quality must be between {low} and {high}.")
    if max_side is not None and max_side < MIN_SIDE:
        raise CompressError(f"max_side must be at least {MIN_SIDE} pixels (or leave it out to keep the size).")
    if video_codec not in ("same", "h264", "h265"):
        raise CompressError("video_codec must be 'same', 'h264' or 'h265'.")
    if video_crf is not None and not CRF_RANGE[0] <= video_crf <= CRF_RANGE[1]:
        raise CompressError(f"video_crf must be between {CRF_RANGE[0]} and {CRF_RANGE[1]} (lower keeps more detail).")
    if video_max_height is not None and video_max_height < MIN_VIDEO_HEIGHT:
        raise CompressError(f"video_max_height must be at least {MIN_VIDEO_HEIGHT} pixels (or leave it out to keep the size).")
    if not EDIT_LOCK.acquire(blocking=False):
        raise CompressError("Another job (crop, convert, turn or compress) is still running. Wait for it to finish, then try again.")
    CANCEL.clear()
    try:
        opts = dict(preset=preset, quality=quality, max_side=max_side, min_saving=min_saving_percent, min_db=min_quality_db,
                    include_heic=include_heic, recursive=recursive, codec=video_codec, crf=video_crf, height=video_max_height)
        return _run(ctx, paths, opts, output_dir, dry_run, progress)
    finally:
        EDIT_LOCK.release()
        CANCEL.clear()


def _sample_photos(entries, quality, max_side, progress) -> dict[str, tuple[int, int, float]]:
    by_format: dict[str, list] = defaultdict(list)
    for f, item in entries:
        by_format[item.source_format].append((f, item))
    out: dict[str, tuple[int, int, float]] = {}
    for fmt, group in by_format.items():
        group = sorted(group, key=lambda e: e[0].size)
        step = max(len(group) // SAMPLE_SIZE, 1)
        picks = group[::step][:SAMPLE_SIZE]
        ratios = []
        for number, (f, item) in enumerate(picks, start=1):
            if progress:
                progress(number, len(picks), f"Estimating {fmt}: {number} of {len(picks)}")
            try:
                ratios.append(min(len(photo.compress_photo(f.path, quality, max_side).data) / max(f.size, 1), 1.0))
            except Exception:
                ratios.append(1.0)
        out[fmt] = (len(group), len(picks), sum(ratios) / len(ratios))
    return out


def _sample_videos(tools: Tools, entries, jobs, progress) -> tuple[dict[str, tuple[int, int, float]], float | None]:
    """Compress a short piece of a few videos. Returns the savings per codec group and the encoding speed (video seconds per second)."""
    by_group: dict[str, list] = defaultdict(list)
    for f, item in entries:
        by_group[jobs[item.source_path][1].label].append((f, item))
    out: dict[str, tuple[int, int, float]] = {}
    speeds: list[float] = []
    for label, group in by_group.items():
        group = sorted(group, key=lambda e: e[0].size)
        step = max(len(group) // VIDEO_SAMPLES, 1)
        picks = group[::step][:VIDEO_SAMPLES]
        ratios = []
        for number, (f, item) in enumerate(picks, start=1):
            if progress:
                progress(number, len(picks), f"Estimating {label} video: {number} of {len(picks)}")
            info, plan = jobs[item.source_path]
            try:
                ratio, speed = video.sample_ratio(tools, f.path, info, plan)
                ratios.append(ratio)
                speeds.append(speed)
            except Exception:
                ratios.append(1.0)
        out[f"VIDEO {label}"] = (len(group), len(picks), sum(ratios) / len(ratios))
    return out, (sum(speeds) / len(speeds) if speeds else None)


def _prepare_videos(ctx, files_items, opts, ffmpeg_state: dict) -> dict:
    """Probe every video, decide what to do with it. Fills item.reason/detail. Returns source_path -> (info, plan) for those to compress."""
    jobs: dict[str, tuple[VideoInfo, VideoPlan]] = {}
    tools = find_tools(ctx.settings.ffmpeg)
    ffmpeg_state["tools"] = tools
    for f, item in files_items:
        if tools is None:
            item.reason = "ffmpeg was not found. " + INSTALL_HELP
            continue
        try:
            info = probe(tools, f.path)
        except ValueError as exc:
            item.reason = safe_text(str(exc))
            continue
        item.duration_seconds = round(info.duration, 1)
        why = video.skip_reason(f.path, info)
        if why:
            item.reason = why
            continue
        plan = video.choose(info, opts["preset"], opts["codec"], opts["crf"], opts["height"])
        size = f"{info.width}x{info.height}" + (f" -> {plan.max_height}p" if plan.max_height else "")
        source_codec = {"h264": "H.264", "hevc": "H.265"}.get(info.codec, info.codec.upper())
        item.detail = (f"{source_codec} {size}, {_clock(info.duration)} -> {plan.label}"
                       + (" 10-bit" if plan.pix_fmt.endswith("10le") else "") + f", quality {plan.crf}")
        jobs[item.source_path] = (info, plan)
    return jobs


def _run(ctx, paths, opts, output_dir, dry_run, progress):
    out_folder, chosen = _output_dir(ctx, output_dir)
    try:
        files, ignored = media.collect(paths, opts["recursive"], exclude=out_folder)
    except MediaError as exc:
        raise CompressError(str(exc)) from exc
    if not files:
        raise CompressError("No photos or videos were found there." + (f" ({ignored} other files were ignored.)" if ignored else ""))

    pairs = []
    for f in files:
        item = CompressItem(name=f.path.name, source_path=str(f.path), kind=f.kind, source_format=_format_name(f.path),
                            source_bytes=f.size, status="skipped")
        pairs.append((f, item))
    items = [i for _, i in pairs]

    ffmpeg_state: dict = {}
    jobs = _prepare_videos(ctx, [(f, i) for f, i in pairs if f.kind == "video"], opts, ffmpeg_state)
    reserved: set[str] = set()
    todo: list[tuple[MediaFile, CompressItem]] = []
    for f, item in pairs:
        if f.kind == "video" and item.source_path not in jobs:
            continue
        if f.kind == "photo" and item.source_format == "HEIC" and not opts["include_heic"]:
            item.reason = HEIC_SKIP
            continue
        target = _target(out_folder, f)
        if str(target).casefold() in reserved:
            n = 2
            while str(target.with_name(f"{target.stem} ({n}){target.suffix}")).casefold() in reserved:
                n += 1
            target = target.with_name(f"{target.stem} ({n}){target.suffix}")
        elif os.path.lexists(to_long_path(target)):
            item.reason = "already exists in the output folder (a rerun never overwrites)"
            continue
        reserved.add(str(target).casefold())
        item.target_path, item.status = str(target), "new"
        todo.append((f, item))

    notes: list[str] = []
    estimates: list[FormatEstimate] = []
    minutes = None
    stopped = False
    min_saving = opts["min_saving"]
    if dry_run:
        ratios: dict[str, float] = {}
        photos_todo = [(f, i) for f, i in todo if f.kind == "photo"]
        videos_todo = [(f, i) for f, i in todo if f.kind == "video"]
        samples = _sample_photos(photos_todo, opts["quality"], opts["max_side"], progress)
        speed = None
        if videos_todo and ffmpeg_state.get("tools"):
            vsamples, speed = _sample_videos(ffmpeg_state["tools"], videos_todo, jobs, progress)
            samples.update(vsamples)
        for fmt, (count, sampled, ratio) in samples.items():
            ratios[fmt] = ratio
            estimates.append(FormatEstimate(format=fmt, files=count, sampled=sampled, average_saving_percent=round((1 - ratio) * 100, 1)))
        for f, item in todo:
            key = item.source_format if f.kind == "photo" else f"VIDEO {jobs[item.source_path][1].label}"
            ratio = ratios.get(key, 1.0)
            item.estimated_bytes = int(f.size * ratio)
            item.saved_percent = round((1 - ratio) * 100, 1)
            if (1 - ratio) * 100 < min_saving:
                item.status = "skipped"
                item.reason = (f"would come out about {abs(item.saved_percent):g}% bigger, so it would be skipped"
                               if item.saved_percent < 0 else
                               f"would only be about {item.saved_percent:g}% smaller, so it would be skipped")
        videos_todo = [(f, i) for f, i in videos_todo if i.status == "new"]
        if speed and videos_todo:
            minutes = round(sum(i.duration_seconds or 0 for _, i in videos_todo) / speed / 60, 1)
            how_long = "less than a minute" if minutes < 1 else f"about {minutes:g} minute(s)"
            notes.append(f"Videos take the longest: {how_long} for {len(videos_todo)} video(s) on this computer "
                         "(measured on short samples; it can be quite different). You can stop at any time; finished files are kept.")
        notes.append("This is an estimate from a few sample files of each kind; nothing was written. To do it, repeat with "
                     "dry_run=false and confirm=true. Originals are never changed or moved.")
    else:
        stopped = _write_all(out_folder, todo, jobs, ffmpeg_state.get("tools"), opts, progress, notes)

    would = [i for i in items if i.status in ("new", "written")]
    source_total = sum(i.source_bytes for i in would)
    result_total = sum((i.output_bytes if i.output_bytes is not None else i.estimated_bytes) or i.source_bytes for i in would)
    result = CompressResult(
        dry_run=dry_run, output_dir=str(out_folder), output_dir_chosen_by_caller=chosen, preset=opts["preset"],
        photo_quality=opts["quality"], min_saving_percent=min_saving, min_quality_db=opts["min_db"], max_side=opts["max_side"],
        video_codec=opts["codec"], video_crf=opts["crf"], video_max_height=opts["height"],
        ffmpeg=ffmpeg_state["tools"].ffmpeg if ffmpeg_state.get("tools") else None, estimated_minutes=minutes, stopped=stopped,
        planned=len(items), written=sum(i.status == "written" for i in items), skipped=sum(i.status == "skipped" for i in items),
        failed=sum(i.status == "failed" for i in items), source_bytes=source_total, result_bytes=result_total,
        saved_bytes=max(source_total - result_total, 0),
        saved_percent=round((1 - result_total / source_total) * 100, 1) if source_total else 0.0,
        estimates=estimates, items=items, items_shown=0, notes=notes)
    result.to_make = len(would)
    if todo and not would and not stopped and not result.failed:
        result.cannot_compress = True
        result.message = CANNOT_COMPRESS
        result.notes.insert(0, CANNOT_COMPRESS_HELP)
    if any(i.reason == HEIC_SKIP for i in items):
        result.notes.append(f"HEIC photos were left out. {HEIC_SKIP}.")
    if any(i.kind == "video" and (i.reason or "").startswith("ffmpeg was not found") for i in items):
        result.notes.append("Videos were left out because ffmpeg is missing. " + INSTALL_HELP)
    if ignored:
        result.notes.append(f"{ignored} other file(s) (not photos or videos) were ignored.")
    if len(items) > MAX_ITEMS_SHOWN:
        result.notes.append(f"Showing {MAX_ITEMS_SHOWN} of {len(items)} items; the totals count all of them.")
        result.items = items[:MAX_ITEMS_SHOWN]
    result.items_shown = len(result.items)
    return result


def _too_small(saved: float) -> str:
    if saved < 0:
        return f"the new file came out about {abs(saved):.0f}% bigger, so it was left alone"
    return f"only {saved:.0f}% smaller, so it was left alone"


def _place(temp: Path, target: Path) -> None:
    """Move a finished temporary file to its final name, never over an existing file."""
    if os.path.lexists(to_long_path(target)):
        raise FileExistsError(str(target))
    os.replace(temp, target)


def _write_photo(f: MediaFile, item: CompressItem, opts) -> None:
    result = photo.compress_photo(f.path, opts["quality"], opts["max_side"])
    saved = (1 - len(result.data) / max(f.size, 1)) * 100
    item.similarity_db = None if result.similarity_db is None else round(result.similarity_db, 1)
    item.similarity_label = photo.similarity_label(result.similarity_db)
    if result.similarity_db is not None and result.similarity_db < opts["min_db"]:
        item.status, item.reason = "skipped", (f"would visibly change the picture (similarity {result.similarity_db:.1f} dB, "
                                               f"minimum {opts['min_db']:g}). Try a gentler preset")
        return
    if saved < opts["min_saving"]:
        item.status, item.reason = "skipped", _too_small(saved)
        return
    target = Path(item.target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.stem}.{os.getpid()}.part{target.suffix}")
    try:
        temp.write_bytes(result.data)
        os.utime(to_long_path(temp), ns=(f.path.stat().st_atime_ns, f.path.stat().st_mtime_ns))
        _place(temp, target)
    finally:
        if temp.exists():
            temp.unlink()
    item.status, item.output_bytes, item.saved_percent = "written", len(result.data), round(saved, 1)


def _write_video(tools: Tools, f: MediaFile, item: CompressItem, jobs, opts, report) -> None:
    info, plan = jobs[item.source_path]
    target = Path(item.target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.stem}.{os.getpid()}.part{target.suffix}")
    try:
        video.compress_video(tools, f.path, temp, info, plan, report, CANCEL)
        size = temp.stat().st_size
        saved = (1 - size / max(f.size, 1)) * 100
        if saved < opts["min_saving"]:
            item.status, item.reason = "skipped", _too_small(saved)
            return
        os.utime(to_long_path(temp), ns=(f.path.stat().st_atime_ns, f.path.stat().st_mtime_ns))
        _place(temp, target)
        item.status, item.output_bytes, item.saved_percent = "written", size, round(saved, 1)
    finally:
        if temp.exists():
            temp.unlink()


def _write_all(folder: Path, todo, jobs, tools, opts, progress, notes) -> bool:
    """Returns True when the person stopped the job."""
    if not todo:
        notes.append("There was nothing to write.")
        return False
    need = max(sum(f.size for f, _ in todo), 1)
    if free_disk_bytes(folder) < need:
        raise CompressError(f"Not enough free disk space in {folder}: up to {format_bytes(need)} may be needed. "
                            "Choose another folder with output_dir.")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CompressError(f"Could not create the output folder {folder}: {exc}") from exc
    stopped = False
    for number, (f, item) in enumerate(todo, start=1):
        if stopped or CANCEL.is_set():
            stopped = True
            item.status, item.reason = "skipped", "stopped before this one"
            continue
        label = f"Compressing {number} of {len(todo)}: {item.name}"
        if progress:
            progress(number - 1, len(todo), label)

        def report(fraction: float, number=number, label=label) -> None:
            if progress:
                progress(number - 1, len(todo), f"{label} ({int(fraction * 100)}%)")

        try:
            if f.kind == "video":
                _write_video(tools, f, item, jobs, opts, report)
            else:
                _write_photo(f, item, opts)
        except Cancelled:
            stopped = True
            item.status, item.reason = "skipped", "stopped while working on this one; nothing was kept for it"
        except PhotoSkip as exc:
            item.status, item.reason = "skipped", safe_text(str(exc))
        except FileExistsError:
            item.status, item.reason = "skipped", "already exists in the output folder (a rerun never overwrites)"
        except Exception as exc:                       # one bad file must not stop the others
            item.status, item.reason = "failed", safe_text(f"{type(exc).__name__}: {exc}")
    done = [i for _, i in todo if i.status == "written"]
    notes.append(f"Wrote {len(done)} new file(s) to {folder}. The originals were not changed. "
                 "Delete the originals yourself only after you have checked the new files.")
    if stopped:
        notes.append("You stopped the job. Finished files were kept. Run the same command again to continue: files already made are skipped.")
    return stopped
