"""Finding the photos and videos to compress, straight from the disk (no scan needed)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from ...core.platform import resolve_user_path

PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".3gp", ".webm", ".mts", ".m2ts"}
MAX_FILES = 50_000


class MediaError(ValueError):
    """The selection cannot be used. The message says why and what to do."""


@dataclass(frozen=True)
class MediaFile:
    path: Path
    kind: str            # "photo" or "video"
    size: int
    root: Path           # the folder it was found in, or its own folder when picked by itself
    relative: str        # path below `root`, with "/" separators
    root_is_folder: bool


def kind_of(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix in PHOTO_SUFFIXES:
        return "photo"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    return None


def _norm(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _is_inside(path: Path, folder: Path) -> bool:
    a, b = _norm(path), _norm(folder)
    return a == b or a.startswith(b.rstrip(os.sep) + os.sep)


def collect(paths: list[str], recursive: bool = True, exclude: Path | None = None) -> tuple[list[MediaFile], int]:
    """Photos and videos in the chosen files and folders (sorted, no duplicates) and how many other files were ignored."""
    if not paths:
        raise MediaError("Choose at least one folder or file to compress.")
    found: dict[str, MediaFile] = {}
    ignored = 0
    for text in paths:
        path = resolve_user_path(text)
        if not path.exists():
            raise MediaError(f"'{text}' does not exist. Check the path (it must be a full path).")
        if path.is_file():
            kind = kind_of(path)
            if kind is None:
                raise MediaError(f"'{path.name}' is not a photo or video the toolkit can compress "
                                 f"(photos: {', '.join(sorted(PHOTO_SUFFIXES))}; videos: {', '.join(sorted(VIDEO_SUFFIXES))}).")
            found.setdefault(_norm(path), MediaFile(path, kind, path.stat().st_size, path.parent, path.name, False))
            continue
        if exclude is not None and _is_inside(exclude, path):
            raise MediaError(f"The output folder {exclude} is inside the folder you chose to compress ({path}). "
                             "Choose an output folder outside it, so the new files are never compressed again.")
        for current, dirs, files in os.walk(path):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and (recursive or False))
            if exclude is not None:
                dirs[:] = [d for d in dirs if not _is_inside(Path(current, d), exclude)]
            for name in sorted(files):
                if name.startswith("."):
                    continue
                full = Path(current, name)
                kind = kind_of(full)
                if kind is None:
                    ignored += 1
                    continue
                try:
                    size = full.stat().st_size
                except OSError:
                    continue
                relative = full.relative_to(path).as_posix()
                found.setdefault(_norm(full), MediaFile(full, kind, size, path, relative, True))
            if len(found) > MAX_FILES:
                raise MediaError(f"More than {MAX_FILES} files. Choose a smaller folder, or do it in several runs.")
    if exclude is not None and any(_is_inside(f.path, exclude) for f in found.values()):
        raise MediaError(f"A chosen file is inside the output folder {exclude}. Choose a different output folder.")
    return sorted(found.values(), key=lambda f: _norm(f.path)), ignored
