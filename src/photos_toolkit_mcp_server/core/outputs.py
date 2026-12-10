"""Choosing and checking the folder where the toolkit writes things (albums, reports).

Order of choice: 1) the `output_dir` the caller passes (tool argument, CLI flag, web form),
2) the environment variable (PHOTOS_TOOLKIT_ALBUMS_DIR or PHOTOS_TOOLKIT_REPORTS_DIR),
3) a folder inside the toolkit's own data folder.
"""
from __future__ import annotations

import os
import sqlite3
import unicodedata
from pathlib import Path

from .platform import resolve_user_path


class OutputDirError(ValueError):
    """The chosen folder cannot be used. The message says why and what to do."""


def resolve_output_dir(requested: str | None, default: Path) -> tuple[Path, bool]:
    """Return (folder, chosen_by_caller). Nothing is created here."""
    if requested is None or not requested.strip():
        return default, False
    text = requested.strip().strip("\"'")
    if not os.path.isabs(os.path.expanduser(text)):
        raise OutputDirError(
            f"output_dir must be a full path, for example ~/Pictures/albums or "
            f"C:\\Users\\you\\Pictures\\albums (a path starting with ~ is fine). Got: {requested!r}"
        )
    path = resolve_user_path(requested)
    if path == path.parent:
        raise OutputDirError("Choose a folder, not the top of a drive.")
    if path.exists() and not path.is_dir():
        raise OutputDirError(f"{path} is a file, not a folder. Choose a folder path.")
    return path, True


def _key(path: Path) -> str:
    return unicodedata.normalize("NFC", os.path.normcase(str(path))).casefold()


def ensure_outside_library(conn: sqlite3.Connection, folder: Path) -> None:
    """Refuse a folder inside a scanned photo folder: the next scan would index the new files."""
    out = _key(folder)
    for row in conn.execute("SELECT DISTINCT folder FROM scans"):
        root = _key(Path(row["folder"])).rstrip(os.sep)
        if out == root or out.startswith(root + os.sep):
            raise OutputDirError(
                f"{folder} is inside a photo folder you scanned ({row['folder']}). New files there would "
                "be picked up as photos by the next scan. Choose a folder outside it."
            )
