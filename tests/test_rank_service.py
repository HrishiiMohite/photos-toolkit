"""R1: measuring scanned photos, caching the measurements, and scoring them."""
from __future__ import annotations

import os

import pytest
from PIL import ImageFilter

from photos_toolkit_mcp_server.core.db import Database
from photos_toolkit_mcp_server.features.library.scanner import run_scan
from photos_toolkit_mcp_server.features.rank import service
from photos_toolkit_mcp_server.features.rank.service import RankError

from test_rank_technical import detailed


@pytest.fixture
def library(tmp_path, ctx):
    folder = tmp_path / "trip"
    (folder / "sub").mkdir(parents=True)
    detailed(1).save(folder / "sharp.jpg", quality=92)
    detailed(2).filter(ImageFilter.GaussianBlur(6)).save(folder / "blurry.jpg", quality=92)
    detailed(3).point(lambda v: int(v * 0.2)).save(folder / "dark.jpg", quality=92)
    detailed(4, (500, 375)).save(folder / "sub" / "small.jpg", quality=92)
    run_scan(ctx, str(folder))
    return folder


def test_migration_8_creates_the_quality_table(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    db.initialize()
    with db.session() as conn:
        columns = {r["name"]: r["pk"] for r in conn.execute("PRAGMA table_info(photo_quality)")}
    assert set(columns) == {"photo_id", "layer", "algo_version", "file_size", "file_mtime_ns", "metrics", "analyzed_at"}
    assert columns["photo_id"] == 1 and columns["layer"] == 2         # one row per photo AND layer


def test_analyze_then_rank_orders_good_above_bad(ctx, library):
    seen = []
    result = service.analyze_photos(ctx, str(library), progress=lambda d, t, m: seen.append((d, t)))
    assert (result.photos, result.analyzed, result.cached, result.failed) == (4, 4, 0, 0)
    assert seen[-1] == (4, 4)
    scored, missing = service.score_photos(ctx, str(library))
    assert missing == 0 and [p.name for p in scored][0] == "sharp.jpg"
    by_name = {p.name: p for p in scored}
    assert by_name["sharp.jpg"].score > by_name["blurry.jpg"].score + 10
    assert by_name["sharp.jpg"].score > by_name["dark.jpg"].score + 2
    technical, _ = service.score_photos(ctx, str(library), goal="technical_only")
    by_tech = {p.name: p for p in technical}
    assert by_tech["sharp.jpg"].score > by_tech["dark.jpg"].score + 8
    assert by_name["sharp.jpg"].score > by_name["small.jpg"].score
    assert "too dark" in by_name["dark.jpg"].flags and any(f.startswith("blurry") for f in by_name["blurry.jpg"].flags)
    assert "very small" in by_name["small.jpg"].flags and by_name["sharp.jpg"].reasons
    assert [p.score for p in scored] == sorted((p.score for p in scored), reverse=True)


def test_second_run_uses_the_cache_and_changed_files_are_measured_again(ctx, library):
    service.analyze_photos(ctx, str(library))
    again = service.analyze_photos(ctx, str(library))
    assert (again.analyzed, again.cached) == (0, 4)
    changed = library / "sharp.jpg"
    detailed(9).save(changed, quality=80)
    run_scan(ctx, str(library))
    third = service.analyze_photos(ctx, str(library))
    assert (third.analyzed, third.cached) == (1, 3)
    forced = service.analyze_photos(ctx, str(library), force=True)
    assert forced.analyzed == 4


def test_new_algorithm_version_is_measured_again(ctx, library, monkeypatch):
    service.analyze_photos(ctx, str(library))
    monkeypatch.setitem(service.scoring.LAYER_VERSIONS, "composition", service.scoring.LAYER_VERSIONS["composition"] + 1)
    assert service.analyze_photos(ctx, str(library)).analyzed == 4
    # only the composition layer was redone
    with ctx.db.session() as conn:
        counts = {r["layer"]: r["n"] for r in conn.execute("SELECT layer, COUNT(*) n FROM photo_quality GROUP BY layer")}
    assert counts == {"technical": 4, "composition": 4, "utility": 4}


def test_unmeasured_photos_are_counted_not_guessed(ctx, library):
    scored, missing = service.score_photos(ctx, str(library))
    assert scored == [] and missing == 4


def test_folder_scope(ctx, library):
    result = service.analyze_photos(ctx, str(library / "sub"))
    assert result.photos == 1
    scored, missing = service.score_photos(ctx, str(library))
    assert [p.name for p in scored] == ["small.jpg"] and missing == 3
    with pytest.raises(RankError, match="No scanned photos"):
        service.analyze_photos(ctx, str(library / "nowhere"))


def test_empty_index_has_a_clear_message(ctx):
    with pytest.raises(RankError, match="index is empty"):
        service.analyze_photos(ctx)


def test_a_broken_file_is_reported_and_the_rest_continue(ctx, library):
    (library / "broken.jpg").write_bytes(b"not a picture")
    run_scan(ctx, str(library))
    with ctx.db.session() as conn:      # pretend the scan accepted it (scan itself skips unreadable files)
        conn.execute("INSERT INTO photos (path,size,mtime_ns,sha256,phash,dhash,width,height,format,scanned_at) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (str(library / "broken.jpg"), 13, os.stat(library / "broken.jpg").st_mtime_ns, "x", "0", "0", 100, 100, "JPEG", "now"))
    result = service.analyze_photos(ctx, str(library))
    assert result.analyzed == 4 and result.failed == 1 and result.failures[0].startswith("broken.jpg")


def test_stop_keeps_what_was_measured(ctx, library):
    def stop_after_first(done, total, message):
        if done == 1:
            service.request_stop()
    result = service.analyze_photos(ctx, str(library), progress=stop_after_first, workers=1)
    assert result.stopped and 1 <= result.analyzed < 4
    rest = service.analyze_photos(ctx, str(library))
    assert rest.analyzed + rest.cached == 4 and not rest.stopped


def test_only_one_analysis_at_a_time(ctx, library):
    assert service.RANK_LOCK.acquire(blocking=False)
    try:
        assert service.request_stop() is True
        with pytest.raises(RankError, match="already running"):
            service.analyze_photos(ctx, str(library))
    finally:
        service.RANK_LOCK.release()
        service.CANCEL.clear()


def test_goals_change_the_order_inputs_not_the_measurements(ctx, library):
    service.analyze_photos(ctx, str(library))
    post, _ = service.score_photos(ctx, str(library), goal="post_online")
    keep, _ = service.score_photos(ctx, str(library), goal="keep_memories")
    custom, _ = service.score_photos(ctx, str(library), weights={"technical": 1, "composition": 0})
    only, _ = service.score_photos(ctx, str(library), goal="technical_only")
    assert {p.name: p.score for p in custom} == {p.name: p.score for p in only}
    assert {p.name: p.score for p in post} != {p.name: p.score for p in keep}
    with ctx.db.session() as conn:                     # one set of measurements serves every goal
        assert conn.execute("SELECT COUNT(*) FROM photo_quality").fetchone()[0] == 12


def test_bad_goals_are_explained(ctx, library):
    with pytest.raises(RankError, match="Unknown goal"):
        service.score_photos(ctx, str(library), goal="viral")
    with pytest.raises(RankError, match="needs weights"):
        service.score_photos(ctx, str(library), goal="custom")
    with pytest.raises(RankError, match="Unknown weight"):
        service.score_photos(ctx, str(library), weights={"vibes": 3})
    with pytest.raises(RankError, match="negative"):
        service.score_photos(ctx, str(library), weights={"technical": 0})
