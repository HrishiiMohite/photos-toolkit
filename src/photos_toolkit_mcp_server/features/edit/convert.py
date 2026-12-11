"""Converting photos to another format (for example iPhone HEIC to JPEG), always into NEW files.

The original is only read. Each picture is turned upright (the pixels are rotated, and the file's own
rotation note is reset so no program rotates it twice), and the camera data (EXIF: date, camera, GPS) and the
colour profile are copied across. The new file gets the original's file time, so it sorts the same way.
Nothing is written unless dry_run=false AND confirm=true.
"""
from __future__ import annotations

import errno
import os
from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageOps

from ...core.context import AppContext
from ...core.imaging import register_heif, to_rgb
from ...core.logging import safe_text
from ...core.outputs import OutputDirError, ensure_outside_library, resolve_output_dir
from ...core.platform import format_bytes, free_disk_bytes, resolve_user_path, safe_filename, to_long_path
from . import crop
from .fix_models import ConvertItem, ConvertPhotosResult
from .service import EDIT_LOCK, EditError, _inside, _key

MAX_ITEMS_SHOWN = 100
SOURCE_NAMES = {"HEIF": "heic", "HEIC": "heic", "JPEG": "jpeg", "PNG": "png", "WEBP": "webp"}
TARGETS = {"jpeg": ("JPEG", ".jpg"), "png": ("PNG", ".png"), "webp": ("WEBP", ".webp")}
ProgressFn = Callable[[int, int, str], None]


def _output_dir(ctx: AppContext, requested: str | None) -> tuple[Path, bool]:
    try:
        folder, chosen = resolve_output_dir(requested, ctx.settings.converted_dir)
        with ctx.db.session() as conn:
            ensure_outside_library(conn, folder)
    except OutputDirError as exc:
        raise EditError(str(exc)) from exc
    return folder, chosen


def convert_photos(
    ctx: AppContext, folder: str | None = None, from_formats: list[str] | None = None, target_format: str = "jpeg",
    quality: int = 92, output_dir: str | None = None, dry_run: bool = True, confirm: bool = False,
    progress: ProgressFn | None = None,
) -> ConvertPhotosResult:
    if not dry_run and not confirm:
        raise EditError(
            "Converting needs both dry_run=false AND confirm=true. Run with dry_run=true first to see exactly "
            "which files would be made, then repeat with dry_run=false and confirm=true."
        )
    target_format = (target_format or "").lower().replace("jpg", "jpeg")
    if target_format not in TARGETS:
        raise EditError("target_format must be 'jpeg', 'png' or 'webp'.")
    sources = {f.lower().replace("jpg", "jpeg").replace("heif", "heic") for f in (from_formats or ["heic"])}
    unknown = sources - {"heic", "jpeg", "png", "webp"}
    if unknown:
        raise EditError(f"from_formats can contain heic, jpeg, png, webp. Not understood: {sorted(unknown)}.")
    if not EDIT_LOCK.acquire(blocking=False):
        raise EditError("A screenshot, crop or conversion job is still running. Wait for it to finish, then try again.")
    try:
        return _convert(ctx, folder, sources, target_format, int(quality), output_dir, dry_run, progress)
    finally:
        EDIT_LOCK.release()


def _select(ctx: AppContext, folder: str | None, sources: set[str]) -> list:
    with ctx.db.session() as conn:
        rows = conn.execute("SELECT id, path, size, mtime_ns, format, width, height FROM photos ORDER BY path").fetchall()
    if not rows:
        raise EditError("The photo index is empty. Run library_scan_folder on a folder of photos first.")
    if folder:
        key = _key(str(resolve_user_path(folder)))
        rows = [r for r in rows if _inside(r["path"], key)]
        if not rows:
            raise EditError(f"No scanned photos are inside '{safe_text(folder)}'. Check the folder path, or run "
                            "library_scan_folder on it first.")
    return [r for r in rows if SOURCE_NAMES.get((r["format"] or "").upper()) in sources]


def _source_problem(row) -> str | None:
    try:
        info = os.stat(row["path"])
    except OSError:
        return "the original is no longer where the index says"
    if info.st_size != row["size"] or info.st_mtime_ns != row["mtime_ns"]:
        return "the original changed after it was scanned (scan the folder again)"
    return None


def _convert(ctx, folder, sources, target, quality, output_dir, dry_run, progress) -> ConvertPhotosResult:
    out_folder, chosen = _output_dir(ctx, output_dir)
    fmt, ext = TARGETS[target]
    rows = _select(ctx, folder, sources)
    reserved: set[str] = set()
    items: list[ConvertItem] = []
    jobs: list[tuple[object, ConvertItem]] = []
    for row in rows:
        source = Path(row["path"])
        kind = SOURCE_NAMES[(row["format"] or "").upper()]
        item = ConvertItem(name=source.name, source_path=str(source), source_format=kind, status="skipped")
        items.append(item)
        if kind == target:
            item.reason = f"already {target.upper()}"
            continue
        problem = _source_problem(row)
        if problem:
            item.reason = problem
            continue
        wanted = safe_filename(source.stem, max_length=100) + ext
        item.target_path, item.status = str(crop.free_target(out_folder, wanted, reserved)), "new"
        jobs.append((row, item))

    result = ConvertPhotosResult(
        dry_run=dry_run, output_dir=str(out_folder), output_dir_chosen_by_caller=chosen,
        target_format=target, quality=quality, planned=len(items), written=0, skipped=0, failed=0,
        items=items, items_shown=0, notes=[],
    )
    if not rows:
        result.notes.append("No scanned photos have the chosen source format(s): " + ", ".join(sorted(sources)) + ".")
    if dry_run:
        result.notes.append(f"Nothing was written. Would make {len(jobs)} new file(s) in {out_folder}. To do it, "
                            "repeat with dry_run=false and confirm=true. Originals are never changed.")
    else:
        _write_all(result, out_folder, jobs, fmt, quality, progress)
    result.skipped = sum(i.status == "skipped" for i in items)
    result.failed = sum(i.status == "failed" for i in items)
    result.written = sum(i.status == "written" for i in items)
    why = [i for i in items if i.status == "skipped" and not (i.reason or "").startswith("already")]
    if why:
        result.notes.append(f"{len(why)} skipped: " + "; ".join(f"{safe_text(i.name)}: {i.reason}" for i in why[:5])
                            + ("." if len(why) <= 5 else "; ..."))
    if len(items) > MAX_ITEMS_SHOWN:
        result.notes.append(f"Showing {MAX_ITEMS_SHOWN} of {len(items)} items.")
        result.items = items[:MAX_ITEMS_SHOWN]
    result.items_shown = len(result.items)
    return result


_TURN = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}


def _prepare(path: Path, fmt: str, turn: int = 0) -> tuple[Image.Image, dict]:
    """The upright picture and the save options (EXIF with rotation note reset, colour profile).

    `turn` is an extra clockwise turn in degrees (90, 180 or 270) applied after the picture is upright.
    """
    register_heif()
    with Image.open(to_long_path(path)) as img:
        img.load()
        icc = img.info.get("icc_profile")
        upright = ImageOps.exif_transpose(img)          # also rewrites the orientation note to "upright"
        exif = upright.getexif()
        for pointer in (0x8769, 0x8825):                 # camera details and GPS blocks are copied too
            try:
                exif.get_ifd(pointer)
            except Exception:
                pass
        exif_bytes = exif.tobytes() if len(exif) else b""
        has_alpha = upright.mode in ("RGBA", "LA") or (upright.mode == "P" and "transparency" in upright.info)
        picture = upright.convert("RGBA" if has_alpha else "RGB") if fmt != "JPEG" else to_rgb(upright)
        if turn:
            picture = picture.transpose(_TURN[turn])
        picture.load()
    options: dict = {}
    if exif_bytes:
        options["exif"] = exif_bytes
    if icc:
        options["icc_profile"] = icc
    return picture, options


def _write_one(row, item, fmt: str, quality: int, turn: int = 0) -> Path:
    """Write one new file at item.target_path (or the next free name). Used by convert and rotate."""
    picture, options = _prepare(Path(row["path"]), fmt, turn)
    if fmt == "JPEG":
        options.update(quality=quality, optimize=True)
    elif fmt == "WEBP":
        options.update(quality=quality, method=4)
    else:
        options.update(optimize=True)
    target = Path(item.target_path)
    for attempt in range(1, 1000):                      # opened with 'x': an existing file is never overwritten
        path = target if attempt == 1 else target.with_name(f"{target.stem} ({attempt}){target.suffix}")
        try:
            handle = open(to_long_path(path), "xb")
        except FileExistsError:
            continue
        try:
            with handle:
                picture.save(handle, format=fmt, **options)
        except BaseException:
            try:
                os.unlink(to_long_path(path))
            except OSError:
                pass
            raise
        with Image.open(to_long_path(path)) as check:   # read back what was written
            if check.size != picture.size:
                os.unlink(to_long_path(path))
                raise OSError("the file written has the wrong size")
        os.utime(to_long_path(path), ns=(row["mtime_ns"], row["mtime_ns"]))
        return path
    raise OSError(f"Could not find a free file name next to {target.name}")


def _write_all(result: ConvertPhotosResult, folder: Path, jobs, fmt: str, quality: int, progress) -> None:
    if not jobs:
        result.notes.append("There was nothing to write.")
        return
    need = sum(r["size"] for r, _ in jobs) * 2
    if free_disk_bytes(folder) < need:
        raise EditError(f"Not enough free disk space in {folder}: need about {format_bytes(int(need))}. "
                        "Choose another folder with output_dir.")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise EditError(f"Could not create the output folder {folder}: {exc}") from exc
    for number, (row, item) in enumerate(jobs, start=1):
        if progress:
            progress(number, len(jobs), f"Converting {number} of {len(jobs)}: {item.name}")
        try:
            written = _write_one(row, item, fmt, quality)
            item.target_path, item.status = str(written), "written"
            item.output_bytes = written.stat().st_size
        except OSError as exc:
            item.status, item.reason = "failed", safe_text(f"{type(exc).__name__}: {exc}")
            if exc.errno == errno.ENOSPC:
                result.notes.append("The disk is full, so the rest was not attempted.")
                break
        except Exception as exc:                          # a corrupt picture must not stop the others
            item.status, item.reason = "failed", safe_text(f"{type(exc).__name__}: {exc}")
    done = sum(i.status == "written" for i in result.items)
    total = sum(i.output_bytes or 0 for i in result.items)
    result.notes.append(f"Wrote {done} new file(s) ({format_bytes(total)}) to {folder}. The originals were not changed.")
