"""P1: every scanned photo also gets fingerprints of its 90/180/270 degree turns; `rehash` fills old ones in."""
from __future__ import annotations

import asyncio
import logging
import os

import pytest
from conftest import make_base_image
from PIL import Image

from photos_toolkit_mcp_client.commands import BY_NAME
from photos_toolkit_mcp_server.core.config import get_settings
from photos_toolkit_mcp_server.core.context import AppContext
from photos_toolkit_mcp_server.core.db import Database
from photos_toolkit_mcp_server.core.hashing import (
    compute_perceptual_hashes, compute_rotated_hashes, fingerprint_file, hamming_hex,
)
from photos_toolkit_mcp_server.features.library import store
from photos_toolkit_mcp_server.features.library.rehash import run_rehash
from photos_toolkit_mcp_server.features.library.scanner import SCAN_LOCK, ScanBusyError, run_scan
from photos_toolkit_mcp_server.features.library.tools import get_status
from photos_toolkit_mcp_server.server import create_server


@pytest.fixture
def ctx():
    settings = get_settings()
    settings.ensure_dirs()
    db = Database(settings.db_path)
    db.initialize()
    return AppContext(settings=settings, db=db, logger=logging.getLogger("photos_toolkit.test"))


def save(folder, name, img, **options):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    img.save(path, **options)
    return path


def rows(ctx):
    with ctx.db.session() as conn:
        return conn.execute("SELECT * FROM photos ORDER BY path").fetchall()


def test_a_rotated_copy_has_its_hash_among_the_original_rotation_hashes():
    base = make_base_image(seed=3)
    rotated = base.transpose(Image.Transpose.ROTATE_90)            # the copy was turned 90 degrees counter-clockwise
    original_rot = compute_rotated_hashes(base)
    copy_plain, _ = compute_perceptual_hashes(rotated)
    # The ORIGINAL turned by 90 looks like the copy; so does the copy turned by 270 look like the original.
    assert hamming_hex(original_rot.phash[0], copy_plain) <= 2
    assert hamming_hex(compute_rotated_hashes(rotated).phash[2], compute_perceptual_hashes(base)[0]) <= 2
    # Without rotation the two are far apart (that is the problem this feature solves).
    assert hamming_hex(compute_perceptual_hashes(base)[0], copy_plain) > 8


def test_scan_stores_six_rotation_hashes_and_status_has_none_missing(tmp_path, ctx):
    save(tmp_path / "p", "a.jpg", make_base_image(1), quality=95)
    result = run_scan(ctx, str(tmp_path / "p"))
    assert result.scanned == 1
    row = rows(ctx)[0]
    for name in ("phash_r90", "phash_r180", "phash_r270", "dhash_r90", "dhash_r180", "dhash_r270"):
        assert row[name] and len(row[name]) == 16
    assert get_status(ctx).without_rotation_hashes == 0
    assert not any("rotation fingerprints" in n for n in result.notes)


def _strip(ctx):
    with ctx.db.session() as conn:
        conn.execute("UPDATE photos SET phash_r90 = NULL, phash_r180 = NULL, phash_r270 = NULL, "
                     "dhash_r90 = NULL, dhash_r180 = NULL, dhash_r270 = NULL")


def test_old_photos_are_reported_and_rehash_fills_them_in(tmp_path, ctx):
    folder = tmp_path / "p"
    for i in range(3):
        save(folder, f"{i}.jpg", make_base_image(i + 1), quality=95)
    run_scan(ctx, str(folder))
    before = {r["path"]: r["phash_r90"] for r in rows(ctx)}
    _strip(ctx)

    status = get_status(ctx)
    assert status.without_rotation_hashes == 3 and any("rehash" in n for n in status.notes)
    again = run_scan(ctx, str(folder))                               # unchanged photos are not re-read ...
    assert again.scanned == 0 and any("rehash" in n for n in again.notes)   # ... so the scan points to rehash

    result = run_rehash(ctx)
    assert (result.missing_before, result.updated, result.remaining) == (3, 3, 0)
    assert {r["path"]: r["phash_r90"] for r in rows(ctx)} == before   # same values as a fresh scan gives
    assert run_rehash(ctx).updated == 0 and get_status(ctx).without_rotation_hashes == 0


def test_rehash_limit_is_resumable(tmp_path, ctx):
    folder = tmp_path / "p"
    for i in range(3):
        save(folder, f"{i}.jpg", make_base_image(i + 1), quality=95)
    run_scan(ctx, str(folder))
    _strip(ctx)
    first = run_rehash(ctx, limit=2)
    assert (first.updated, first.remaining) == (2, 1) and any("again" in n for n in first.notes)
    assert run_rehash(ctx).remaining == 0
    with pytest.raises(ValueError):
        run_rehash(ctx, limit=0)


def test_rehash_skips_photos_that_changed_and_survives_missing_files(tmp_path, ctx):
    folder = tmp_path / "p"
    changed = save(folder, "changed.jpg", make_base_image(1), quality=95)
    gone = save(folder, "gone.jpg", make_base_image(2), quality=95)
    save(folder, "fine.jpg", make_base_image(3), quality=95)
    run_scan(ctx, str(folder))
    _strip(ctx)
    save(folder, "changed.jpg", make_base_image(9), quality=95)       # different picture, same name
    os.utime(changed, (1_000_000, 1_000_000))
    gone.unlink()

    result = run_rehash(ctx)
    assert (result.updated, result.skipped_changed, result.failed) == (1, 1, 1)
    assert result.remaining == 2 and any("scan" in n for n in result.notes)
    done = {os.path.basename(r["path"]): r["phash_r90"] for r in rows(ctx)}
    assert done["fine.jpg"] and done["changed.jpg"] is None           # never mix old and new pictures


def test_rehash_refuses_to_run_during_a_scan(ctx):
    assert SCAN_LOCK.acquire(blocking=False)
    try:
        with pytest.raises(ScanBusyError):
            run_rehash(ctx)
    finally:
        SCAN_LOCK.release()


def test_fingerprint_file_includes_rotations_and_exif_turned_photos_match_their_upright_copy(tmp_path):
    base = make_base_image(4)
    plain = save(tmp_path, "plain.jpg", base, quality=98)
    exif = Image.Exif()
    exif[0x0112] = 6                                                  # "turn me clockwise when showing"
    turned = save(tmp_path, "turned.jpg", base.transpose(Image.Transpose.ROTATE_90), quality=98, exif=exif.tobytes())
    a, b = fingerprint_file(plain), fingerprint_file(turned)
    assert a.rotated is not None and len(a.rotated.phash) == 3
    assert hamming_hex(a.phash, b.phash) <= 4                         # EXIF is already applied before hashing


def test_the_tool_and_command_exist_and_the_tool_works_through_the_server(tmp_path, ctx):
    folder = tmp_path / "p"
    save(folder, "a.jpg", make_base_image(1), quality=95)
    run_scan(ctx, str(folder))
    _strip(ctx)
    server = create_server()
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert "library_rehash_photos" in names and BY_NAME["rehash"].tool == "library_rehash_photos"
    out = asyncio.run(server.call_tool("library_rehash_photos", {})).structured_content
    assert out["updated"] == 1 and out["remaining"] == 0
    assert asyncio.run(server.call_tool("library_get_status", {})).structured_content["without_rotation_hashes"] == 0
