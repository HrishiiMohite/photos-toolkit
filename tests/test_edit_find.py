"""edit_find_screenshots: the service, the database, the tool through a real server, and the client command."""
from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from photos_toolkit_mcp_client.commands import BY_NAME, build_arguments, parse_line
from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.core.db import MIGRATIONS, Database
from photos_toolkit_mcp_server.core.logging import shutdown_logging
from photos_toolkit_mcp_server.features.edit import service
from photos_toolkit_mcp_server.features.edit.service import EditError
from photos_toolkit_mcp_server.features.library.scanner import run_scan
from photos_toolkit_mcp_server.server import create_server

from screenshots import make_screenshot

QUOTE_NAME = "Screenshot_2026-08-29-18-53-29-123_com.instagram.android.jpg"


@pytest.fixture
def library(tmp_path):
    """A folder with one of everything the search has to sort out."""
    folder = tmp_path / "phone"
    folder.mkdir()
    make_screenshot("quote")[0].save(folder / QUOTE_NAME, quality=95)                # named, clear edges
    make_screenshot("photo", seed=5)[0].save(folder / "IMG_0001.jpg", quality=95)     # no name, found by shape
    make_screenshot("story")[0].save(folder / "story.png")                            # needs a check
    make_screenshot("same")[0].save(folder / "plain-card.jpg", quality=95)            # no picture to find
    noisy = Image.fromarray(np.random.default_rng(9).integers(0, 255, (2400, 1080, 3), dtype=np.uint8))
    noisy.save(folder / "tall-meme.jpg", quality=90)                                  # tall, but nothing to crop
    exif = Image.Exif()
    exif[0x010F], exif[0x0110] = "Acme", "Phone 9"
    noisy.save(folder / "tall-camera.jpg", quality=90, exif=exif)                     # camera data: never a screenshot
    Image.fromarray(np.random.default_rng(1).integers(0, 255, (720, 1600, 3), dtype=np.uint8)).save(folder / "wide.jpg")
    Image.fromarray(np.random.default_rng(2).integers(0, 255, (1600, 1200, 3), dtype=np.uint8)).save(folder / "portrait.jpg")
    note = Image.Exif()
    note.get_ifd(0x8769)[0x9286] = b"ASCII\x00\x00\x00Screenshot"
    make_screenshot("photo", size=(1000, 1600), seed=8)[0].save(folder / "noted.jpg", quality=95, exif=note)
    sub = folder / "copies"
    sub.mkdir()
    shutil.copyfile(folder / QUOTE_NAME, sub / "same-quote.jpg")                      # exact copy
    return folder


@pytest.fixture
def indexed(ctx, library):
    run_scan(ctx, str(library))
    return library


def by_name(result):
    return {p.name: p for p in result.proposals_shown}


def test_sorts_a_mixed_folder_correctly(ctx, indexed):
    result = service.find_screenshots(ctx, max_shown=50)
    found = by_name(result)
    assert QUOTE_NAME in found and found[QUOTE_NAME].confidence == "sure"
    assert found["IMG_0001.jpg"].confidence == "sure" and "tall like a phone screen" in found["IMG_0001.jpg"].reasons[0]
    assert found["story.png"].confidence == "check" and len(found["story.png"].candidates) >= 2
    assert "noted.jpg" in found and any("notes say" in r for r in found["noted.jpg"].reasons)
    for left_out in ("plain-card.jpg", "tall-meme.jpg", "tall-camera.jpg", "wide.jpg", "portrait.jpg", "same-quote.jpg"):
        assert left_out not in found
    assert result.skipped == {"landscape": 1, "not_screenshot_like": 1, "camera_photo": 1, "no_picture_found": 1,
                              "nothing_to_crop": 1, "duplicate_copy": 1}
    assert (result.proposals, result.sure, result.needs_check) == (4, 3, 1)
    assert result.screenshots_found == 7 and result.photos_examined == 10
    assert not result.truncated and result.shown == 4


def test_needs_check_proposals_come_first(ctx, indexed):
    names = [p.confidence for p in service.find_screenshots(ctx, max_shown=50).proposals_shown]
    assert names == sorted(names, key=lambda c: c == "sure")


def test_the_proposed_box_matches_the_picture(ctx, indexed):
    found = by_name(service.find_screenshots(ctx, max_shown=50))
    _, (top, bottom) = make_screenshot("quote")
    box = found[QUOTE_NAME].candidates[0]
    assert abs(box.top - (top + 1)) <= 2 and abs(box.bottom - (bottom - 1)) <= 2
    assert found[QUOTE_NAME].image_width == 720 and found[QUOTE_NAME].removed_fraction == pytest.approx(0.44, abs=0.02)


def test_nothing_is_written_and_no_original_changes(ctx, indexed):
    def snapshot():
        return {str(p.relative_to(indexed)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in indexed.rglob("*") if p.is_file()}
    before = snapshot()
    service.find_screenshots(ctx, max_shown=50)
    assert snapshot() == before                       # same files, same contents, no new files beside them
    assert not list(ctx.settings.thumbs_dir.glob("*"))  # not even thumbnails were made


def test_a_new_search_replaces_the_old_proposals(ctx, indexed):
    first = service.find_screenshots(ctx)
    second = service.find_screenshots(ctx)
    assert second.run_id > first.run_id
    with ctx.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM edit_runs").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM edit_proposals").fetchone()[0] == second.proposals


def test_the_folder_limits_the_search(ctx, indexed):
    phone_only = service.find_screenshots(ctx, folder=str(indexed / "copies"), max_shown=50)
    assert phone_only.photos_examined == 1 and phone_only.proposals == 1 and phone_only.shown == 1
    assert service.find_screenshots(ctx, folder=str(indexed)).photos_examined == 10


def test_the_folder_may_be_quoted_relative_or_the_root_of_the_drive(ctx, indexed, monkeypatch):
    assert service.find_screenshots(ctx, folder=f'"{indexed}"').photos_examined == 10          # pasted with quotes
    monkeypatch.chdir(indexed.parent)
    assert service.find_screenshots(ctx, folder=indexed.name).photos_examined == 10            # relative to where we are
    assert service.find_screenshots(ctx, folder=indexed.anchor).photos_examined == 10          # "/" or "C:\\"


def test_a_folder_that_was_never_scanned_is_explained(ctx, indexed, tmp_path):
    with pytest.raises(EditError, match="No scanned photos are inside"):
        service.find_screenshots(ctx, folder=str(tmp_path / "elsewhere"))


def test_a_folder_name_that_only_starts_the_same_does_not_match(ctx, indexed):
    with pytest.raises(EditError, match="No scanned photos"):
        service.find_screenshots(ctx, folder=str(indexed) + "-other")


def test_an_empty_index_is_explained(ctx):
    with pytest.raises(EditError, match="index is empty"):
        service.find_screenshots(ctx)


def test_thresholds(ctx, indexed):
    assert service.find_screenshots(ctx, min_score=1.2).proposals == 0
    strict = service.find_screenshots(ctx, min_removed=0.6)
    assert all(p.removed_fraction >= 0.6 for p in strict.proposals_shown) and strict.proposals < 4
    loose = service.find_screenshots(ctx, min_score=0.2, max_shown=50)
    assert loose.proposals >= 4


def test_max_shown_truncates_but_everything_is_saved(ctx, indexed):
    result = service.find_screenshots(ctx, max_shown=2)
    assert result.shown == 2 and result.truncated and result.proposals == 4


def test_progress_is_reported(ctx, indexed):
    calls = []
    service.find_screenshots(ctx, progress=lambda done, total, message: calls.append((done, total, message)))
    assert calls and calls[-1][0] == calls[-1][1] == 10 and "proposals so far" in calls[-1][2]


def test_a_second_search_at_the_same_time_is_refused(ctx, indexed):
    assert service.EDIT_LOCK.acquire(blocking=False)
    try:
        with pytest.raises(EditError, match="still running"):
            service.find_screenshots(ctx)
    finally:
        service.EDIT_LOCK.release()


def test_a_file_that_disappeared_or_broke_is_counted_not_fatal(ctx, indexed):
    (indexed / "IMG_0001.jpg").unlink()
    (indexed / "story.png").write_bytes(b"broken")
    result = service.find_screenshots(ctx, max_shown=50)
    assert "IMG_0001.jpg" not in by_name(result) and "story.png" not in by_name(result)
    assert result.skipped.get("file_missing") == 1 and result.skipped.get("unreadable") == 1
    assert result.proposals == 2


def test_a_library_without_screenshots_says_how_to_loosen_the_search(ctx, make_library):
    run_scan(ctx, str(make_library(["original", "resized"])))
    result = service.find_screenshots(ctx)
    assert result.proposals == 0 and "none has a picture to crop out" in result.message
    assert any("Lower min_score" in n for n in result.notes)


# ---------- database ----------

def test_migration_4_creates_the_tables_on_a_new_database(ctx):
    assert len(MIGRATIONS) >= 4 and "CREATE TABLE edit_proposals" in MIGRATIONS[3]
    with ctx.db.session() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"edit_runs", "edit_proposals"} <= names


def test_a_version_3_database_upgrades_without_losing_anything(tmp_path):
    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    for version in range(1, 4):
        conn.executescript(f"BEGIN;\n{MIGRATIONS[version - 1]}\nPRAGMA user_version = {version};\nCOMMIT;")
    conn.execute("INSERT INTO photos (path, size, mtime_ns, sha256, phash, dhash, width, height, format, scanned_at) "
                 "VALUES ('/a.jpg', 1, 1, 'x', 'p', 'd', 10, 20, 'JPEG', 'now')")
    conn.commit()
    conn.close()
    db = Database(path)
    assert db.initialize() == len(MIGRATIONS)
    with db.session() as c:
        assert c.execute("SELECT COUNT(*) FROM photos").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM edit_proposals").fetchone()[0] == 0


def test_forgetting_a_photo_removes_its_proposals(ctx, indexed):
    service.find_screenshots(ctx)
    with ctx.db.session() as conn:
        photo_id = conn.execute("SELECT photo_id FROM edit_proposals LIMIT 1").fetchone()[0]
        conn.execute("DELETE FROM photos WHERE id = ?", (photo_id,))
        assert conn.execute("SELECT COUNT(*) FROM edit_proposals WHERE photo_id = ?", (photo_id,)).fetchone()[0] == 0


# ---------- through a real server, and the client ----------

def test_through_the_server(ctx, indexed):
    server = create_server()
    try:
        tool = {t.name: t for t in asyncio.run(server.list_tools())}["edit_find_screenshots"]
        assert "ONLY PROPOSES" in tool.description
        out = asyncio.run(server.call_tool("edit_find_screenshots", {"max_shown": 3})).structured_content
        assert out["proposals"] == 4 and out["shown"] == 3 and out["truncated"] is True
        first = out["proposals_shown"][0]
        assert first["confidence"] == "check" and first["candidates"][0]["top"] > 0
        with pytest.raises(Exception, match="No scanned photos"):
            asyncio.run(server.call_tool("edit_find_screenshots", {"folder": str(indexed) + "-nope"}))
        with pytest.raises(Exception):
            asyncio.run(server.call_tool("edit_find_screenshots", {"min_score": 9}))
    finally:
        shutdown_logging()


def test_the_client_command_is_defined_and_parses_numbers():
    cmd = BY_NAME["find-screenshots"]
    assert cmd.tool == "edit_find_screenshots"
    name, values = parse_line("find-screenshots /tmp/x --min-score 0.4 --min-removed 0.1 --max-shown 5")
    assert name == "find-screenshots"
    assert build_arguments(cmd, values) == {"folder": "/tmp/x", "min_score": 0.4, "min_removed": 0.1, "max_shown": 5}
    assert build_arguments(cmd, parse_line("find-screenshots")[1]) == {}


def test_the_result_is_readable_as_text(ctx, indexed):
    data = json.loads(service.find_screenshots(ctx, max_shown=50).model_dump_json())
    text = format_result("find-screenshots", data)
    assert "CHECK  story.png" in text and "alternative #2" in text and "sure   IMG_0001.jpg" in text
    assert "cuts away" in text and "Nothing was cropped" in text
    assert "Showing" not in text
    short = json.loads(service.find_screenshots(ctx, max_shown=1).model_dump_json())
    assert "Showing 1 of 4" in format_result("find-screenshots", short)