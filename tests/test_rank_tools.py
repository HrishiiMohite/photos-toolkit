"""R2: rank tools, client commands, formatting and docs."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from PIL import ImageFilter

from photos_toolkit_mcp_client.client import PhotosToolkitClient
from photos_toolkit_mcp_client.commands import BY_NAME, build_arguments
from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.features.library.scanner import run_scan
from photos_toolkit_mcp_server.features.rank import service
from photos_toolkit_mcp_server.features.rank.service import RankError

from test_rank_technical import detailed

ROOT = Path(__file__).resolve().parents[1]


def make_folder(tmp_path, count: int = 5) -> Path:
    folder = tmp_path / "shoot"
    folder.mkdir()
    for i in range(count):
        img = detailed(i + 1)
        if i == 1:
            img = img.filter(ImageFilter.GaussianBlur(6))
        if i == 2:
            img = img.point(lambda v: int(v * 0.2))
        img.save(folder / f"p{i}.jpg", quality=92)
    return folder


@pytest.fixture
def folder(tmp_path, ctx):
    path = make_folder(tmp_path)
    run_scan(ctx, str(path))
    return path


def test_best_measures_first_and_lists_best_first(ctx, folder):
    result = service.best_photos(ctx, str(folder))
    assert result.measured == 5 and result.analysis.analyzed == 5 and result.total == 5 and result.order == "best"
    names = [p.name for p in result.photos]
    assert names[-2:] == ["p2.jpg", "p1.jpg"] or set(names[-2:]) == {"p1.jpg", "p2.jpg"}
    assert [p.score for p in result.photos] == sorted((p.score for p in result.photos), reverse=True)
    again = service.best_photos(ctx, str(folder))
    assert again.analysis.analyzed == 0 and again.analysis.cached == 5


def test_worst_top_min_score_and_paging(ctx, folder):
    worst = service.best_photos(ctx, str(folder), order="worst", top=2)
    assert {p.name for p in worst.photos} == {"p1.jpg", "p2.jpg"} and worst.total == 2
    good = service.best_photos(ctx, str(folder), min_score=60)
    assert all(p.score >= 60 for p in good.photos) and good.total < 5
    page = service.best_photos(ctx, str(folder), limit=2, offset=2)
    assert page.shown == 2 and page.offset == 2 and any("offset=4" in n for n in page.notes)
    assert service.best_photos(ctx, str(folder), limit=2).photos[0].name == service.best_photos(ctx, str(folder)).photos[0].name


def test_no_measure_reports_unmeasured_photos(ctx, folder):
    result = service.best_photos(ctx, str(folder), measure_first=False)
    assert result.measured == 0 and result.not_measured == 5 and any("no score yet" in n for n in result.notes)


def test_explain_a_photo(ctx, folder):
    listing = service.best_photos(ctx, str(folder))
    blurry = next(p for p in listing.photos if p.name == "p1.jpg")
    explained = service.explain_photo(ctx, photo_id=blurry.photo_id, folder=str(folder))
    assert explained.photo.name == "p1.jpg" and explained.rank == listing.photos.index(blurry) + 1 and explained.of == 5
    text = "\n".join(explained.lines)
    assert "sharpness" in text and "counts 40%" in text and "Blurry" in text
    by_path = service.explain_photo(ctx, path=str(folder / "p1.jpg"), folder=str(folder))
    assert by_path.photo.photo_id == blurry.photo_id


def test_explain_measures_just_that_photo(ctx, folder):
    one = service.explain_photo(ctx, path=str(folder / "p0.jpg"))
    assert one.of == 1 and one.rank == 1
    assert service.analyze_photos(ctx, str(folder)).cached == 1


def test_explain_errors_are_clear(ctx, folder):
    with pytest.raises(RankError, match="Say which photo"):
        service.explain_photo(ctx)
    with pytest.raises(RankError, match="not in the index"):
        service.explain_photo(ctx, photo_id=99999)
    other = folder.parent / "other"
    other.mkdir()
    detailed(20).save(other / "x.jpg", quality=92)
    run_scan(ctx, str(other))
    with pytest.raises(RankError, match="not inside the folder"):
        service.explain_photo(ctx, path=str(folder / "p0.jpg"), folder=str(other))


def test_commands_and_formatting():
    args = build_arguments(BY_NAME["best"], {"folder": "/x", "worst": True, "no_measure": True, "top": 5, "min_score": 60.0})
    assert args == {"folder": "/x", "order": "worst", "top": 5, "min_score": 60.0, "measure_first": False}
    assert build_arguments(BY_NAME["best"], {"folder": "/x"}) == {"folder": "/x"}
    assert BY_NAME["rank"].tool == "rank_analyze_photos" and BY_NAME["explain"].tool == "rank_explain_photo"
    assert BY_NAME["stop-rank"].tool == "rank_stop_job"
    part = {"sharpness": 90, "exposure": 80, "noise": 70, "resolution": 60, "contrast": 50}
    comp = {"placement": 80, "balance": 70, "subject": 60, "horizon": 100, "colour": 90, "clutter": 95}
    listing = {"order": "best", "total": 1, "measured": 1, "not_measured": 0, "offset": 0, "shown": 1, "notes": ["n1"],
               "photos": [{"photo_id": 7, "name": "a.jpg", "score": 81.5, "parts": part, "composition": comp, "flags": ["soft"]}]}
    text = format_result("best", listing)
    assert "  1.  81.5  id 7" in text and "[soft]" in text and "explain ID" in text and text.count("n1") == 1
    assert "Measured 3 photo(s)" in format_result("rank", {"analyzed": 3, "seconds": 0.5, "cached": 1, "failed": 0, "stopped": False, "failures": []})


def test_tools_are_registered_and_work_through_the_real_client(tmp_path):
    folder = make_folder(tmp_path, 3)

    async def go():
        async with PhotosToolkitClient() as client:
            names = {t.name for t in await client.list_tools()}
            assert {"rank_analyze_photos", "rank_list_best_photos", "rank_explain_photo", "rank_stop_job"} <= names
            await client.call_tool("library_scan_folder", {"path": str(folder)})
            measured = await client.call_tool("rank_analyze_photos", {"folder": str(folder)})
            assert measured["analyzed"] == 3
            listing = await client.call_tool("rank_list_best_photos", {"folder": str(folder), "order": "worst", "limit": 2})
            assert listing["total"] == 3 and len(listing["photos"]) == 2
            one = await client.call_tool("rank_explain_photo", {"photo_id": listing["photos"][0]["photo_id"], "folder": str(folder)})
            assert one["rank"] == 3 and one["lines"]
            assert (await client.call_tool("rank_stop_job"))["running"] is False
    asyncio.run(go())


def test_the_rank_guide_exists_is_linked_and_uses_real_commands():
    guide = (ROOT / "docs" / "RANK.md").read_text(encoding="utf-8")
    for name in ("rank", "best", "explain", "stop-rank"):
        assert name in BY_NAME and name in guide
    assert "docs/RANK.md" in (ROOT / "README.md").read_text(encoding="utf-8")
