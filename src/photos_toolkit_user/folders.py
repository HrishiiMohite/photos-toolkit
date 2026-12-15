"""Read-only folder browsing for the web page's "Browse..." button.

It only lists folder names (never file names or contents), skips hidden folders, and never
changes anything. The web app listens on 127.0.0.1 only, so only this computer can use it.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".3gp", ".webm", ".mts", ".m2ts"}   # same list as the compress tool
MAX_FILES = 500
MAX_FOLDERS = 1000


def _home() -> Path:
    return Path.home()


def places() -> list[dict[str, str]]:
    """Handy starting points that exist on this computer."""
    found = [{"name": "Home", "path": str(_home())}]
    for name in ("Pictures", "Desktop", "Documents", "Downloads"):
        p = _home() / name
        if p.is_dir():
            found.append({"name": name, "path": str(p)})
    if hasattr(os, "listdrives"):  # Windows, Python 3.12+
        try:
            for drive in os.listdrives():
                found.append({"name": drive.rstrip("\\"), "path": drive})
        except OSError:
            pass
    for root in ("/Volumes", "/media", "/mnt"):
        p = Path(root)
        if p.is_dir():
            found.append({"name": root, "path": root})
    return found


def _nearest_existing(p: Path) -> Path:
    while not p.exists() and p.parent != p:
        p = p.parent
    return p if p.exists() else _home()


def list_folder(path_text: str | None, files: bool = False) -> dict[str, Any]:
    """List the sub-folders of a folder (and, with files=True, its photos and videos). Never raises for bad user input; explains in `note`."""
    note = None
    text = (path_text or "").strip()
    if not text:
        target = _home()
    else:
        raw = Path(os.path.expanduser(text))
        if not raw.is_absolute():
            target, note = _home(), "That is not a full path, so showing your home folder."
        elif not raw.exists():
            target = _nearest_existing(raw)
            note = "That folder does not exist, so showing the closest one that does."
        else:
            target = raw
    if target.is_file():
        target = target.parent
    try:
        target = target.resolve()
    except OSError:
        pass

    folders: list[dict[str, str]] = []
    photos_here = 0
    videos_here = 0
    media_files: list[dict[str, Any]] = []
    readable = True
    truncated = False
    try:
        with os.scandir(target) as it:
            for entry in it:
                try:
                    if entry.is_dir(follow_symlinks=True):
                        if not entry.name.startswith("."):
                            folders.append({"name": entry.name, "path": str(Path(target, entry.name))})
                    else:
                        suffix = os.path.splitext(entry.name)[1].lower()
                        kind = "photo" if suffix in PHOTO_SUFFIXES else "video" if suffix in VIDEO_SUFFIXES else None
                        if kind is None or entry.name.startswith("."):
                            continue
                        photos_here += kind == "photo"
                        videos_here += kind == "video"
                        if files:
                            media_files.append({"name": entry.name, "path": str(Path(target, entry.name)), "kind": kind,
                                                "size": entry.stat().st_size})
                except OSError:
                    continue
    except OSError:
        readable = False
        note = note or "This folder cannot be opened (no permission)."
    folders.sort(key=lambda f: f["name"].lower())
    if len(folders) > MAX_FOLDERS:
        folders, truncated = folders[:MAX_FOLDERS], True
    media_files.sort(key=lambda m: m["name"].lower())
    files_truncated = len(media_files) > MAX_FILES
    parent = str(target.parent) if target.parent != target else None
    return {"path": str(target), "parent": parent, "folders": folders, "photos_here": photos_here,
            "videos_here": videos_here, "files": media_files[:MAX_FILES], "files_truncated": files_truncated,
            "places": places(), "separator": os.sep, "note": note, "readable": readable,
            "truncated": truncated}


class FolderError(Exception):
    """A new folder could not be made; the message says why in plain words."""


_BAD_NAME_CHARS = set('/\\:*?"<>|')


def make_folder(parent_text: str, name: str) -> dict[str, Any]:
    """Create one new, empty folder called `name` inside an existing folder. Returns the listing of the new folder."""
    parent = Path(os.path.expanduser((parent_text or "").strip()))
    if not parent.is_absolute() or not parent.is_dir():
        raise FolderError("Open the folder where the new one should go first.")
    clean = (name or "").strip()
    if not clean or clean in {".", ".."}:
        raise FolderError("Type a name for the new folder.")
    if len(clean) > 100:
        raise FolderError("That name is too long (100 characters at most).")
    if any(c in _BAD_NAME_CHARS or ord(c) < 32 for c in clean) or clean.endswith("."):
        raise FolderError('A folder name cannot contain / \\ : * ? " < > | or end with a dot.')
    target = parent / clean
    try:
        target.mkdir()
    except FileExistsError:
        raise FolderError(f"'{clean}' already exists here.") from None
    except PermissionError:
        raise FolderError("You do not have permission to create a folder here.") from None
    except OSError as exc:
        raise FolderError(f"Could not create the folder: {exc.strerror or exc}") from None
    return list_folder(str(target))
