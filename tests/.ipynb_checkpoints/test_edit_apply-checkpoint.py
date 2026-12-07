"""E3: listing, previewing, approving and applying crop proposals (review.py, apply.py, crop.py, the tools, the client)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import sqlite3
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from photos_toolkit_mcp_client.commands import BY_NAME, build_arguments, parse_line
from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.core.config import Settings
from photos_toolkit_mcp_server.core.db import MIGRATIONS, Database
from photos_toolkit_mcp_server.core.logging import shutdown_logging
from photos_toolkit_mcp_server.features.edit import apply, crop, review, service
from photos_toolkit_mcp_server.features.edit.service import EditError
from photos_toolkit_mcp_server.features.library.scanner import run_scan
from photos_toolkit_mcp_server.server import create_server

from screenshots import make_screenshot


@pytest.fixture
def phone(tmp_path):
    """Three screenshots: two with clear edges, one (a story) that needs a check."""
    folder = tmp_path / "phone"
    folder.mkdir()
    make_screenshot("quote")[0].save(folder / "quote.jpg", quality=95)
    make_screenshot("photo", seed=5)[0].save(folder / "meme.jpg", quality=95)
    make_screenshot("story")[0].save(folder / "story.png")
    return folder


@pytest.fixture
def found(ctx, phone):
    """The library is scanned and proposals exist. Returns {file name: proposal}."""
    run_scan(ctx, str(phone))
    result = service.find_screenshots(ctx, max_shown=50)
    return {p.name: p for p in result.proposals_shown}


def snapshot(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file()}


def approve_all(ctx):
    return review.update_proposals(ctx, all_sure=True)


def decode(data_uri: str) -> Image.Image:
    assert data_uri.startswith("data:image/jpeg;base64,")
    return Image.open(io.BytesIO(base64.b64decode(data_uri.split(",", 1)[1])))


# ---------- crop.py ----------

@pytest.mark.parametrize("box,words", [
    ([0, 0, 100], "four numbers"), (["a", 0, 100, 100], "whole numbers"),
    ([-1, 0, 100, 100], "sticks out"), ([0, 0, 721, 100], "sticks out"), ([0, 0, 100, 1601], "sticks out"),
    ([10, 10, 20, 500], "at least 32"), ([10, 500, 300, 400], "at least 32"),
    ([0, 0, 720, 1600], "whole picture"),
])
def test_bad_boxes_are_explained(box, words):
    with pytest.raises(crop.BoxError, match=words):
        crop.check_box(box, 720, 1600)


def test_a_good_box_comes_back_as_four_ints():
    assert crop.check_box([10.0, 20, 300, 400], 720, 1600) == (10, 20, 300, 400)


@pytest.mark.parametrize("name,expected", [
    ("a.jpg", ("JPEG", ".jpg")), ("a.JPEG", ("JPEG", ".jpeg")), ("a.png", ("PNG", ".png")),
    ("a.webp", ("WEBP", ".webp")), ("a.heic", ("JPEG", ".jpg")), ("a.heif", ("JPEG", ".jpg")),
])
def test_the_output_type_follows_the_source(name, expected):
    assert crop.output_format(Path(name)) == expected


def test_the_new_name_never_collides(tmp_path):
    (tmp_path / "a-cropped.jpg").write_bytes(b"x")
    reserved: set[str] = set()
    assert crop.free_target(tmp_path, "a-cropped.jpg", reserved).name == "a-cropped (2).jpg"      # taken on disk
    assert crop.free_target(tmp_path, "a-cropped.jpg", reserved).name == "a-cropped (3).jpg"      # taken in this plan
    assert crop.free_target(tmp_path, "b.jpg", reserved).name == "b.jpg"
    assert crop.free_target(tmp_path, "B.JPG", reserved).name == "B (2).JPG"                      # Windows and macOS ignore case


def test_write_new_file_never_overwrites(tmp_path):
    target = tmp_path / "x.png"
    target.write_bytes(b"precious")
    written = crop.write_new_file(Image.new("RGB", (40, 40), (9, 9, 9)), target, "PNG")
    assert target.read_bytes() == b"precious" and written.name == "x (2).png" and written.exists()


def test_a_failed_save_leaves_no_half_written_file(tmp_path):
    class Broken:
        def save(self, handle, **kw):
            handle.write(b"half")
            raise OSError("disk exploded")
    with pytest.raises(OSError):
        crop.write_new_file(Broken(), tmp_path / "x.jpg", "JPEG")
    assert not list(tmp_path.iterdir())


# ---------- listing ----------

def test_listing_before_any_search_says_what_to_do(ctx):
    with pytest.raises(EditError, match="Run edit_find_screenshots first"):
        review.list_proposals(ctx)


def test_listing_shows_status_counts_and_filters(ctx, found):
    everything = review.list_proposals(ctx)
    assert everything.total == 3 and everything.counts == {"proposed": 3, "approved": 0, "rejected": 0, "applied": 0}
    assert [p.confidence for p in everything.proposals] == ["check", "sure", "sure"]
    assert review.list_proposals(ctx, confidence="check").total == 1
    assert review.list_proposals(ctx, status="approved").total == 0
    assert "No proposals match" in review.list_proposals(ctx, status="approved").notes[0]


def test_listing_pages(ctx, found):
    page = review.list_proposals(ctx, limit=2)
    assert page.shown == 2 and page.truncated and any("offset=2" in n for n in page.notes)
    rest = review.list_proposals(ctx, offset=2, limit=2)
    assert rest.shown == 1 and not rest.truncated
    assert {p.proposal_id for p in page.proposals}.isdisjoint(p.proposal_id for p in rest.proposals)


def test_a_proposal_shows_the_box_that_will_be_used(ctx, found):
    quote = found["quote.jpg"]
    assert quote.box == [quote.candidates[0].left, quote.candidates[0].top, quote.candidates[0].right, quote.candidates[0].bottom]
    assert quote.chosen == 0 and quote.box_adjusted is False and quote.output_path is None


# ---------- approving and adjusting ----------

def test_all_sure_approves_only_the_sure_ones(ctx, found):
    result = approve_all(ctx)
    assert {p.name for p in result.updated} == {"quote.jpg", "meme.jpg"}
    assert result.counts == {"proposed": 1, "approved": 2, "rejected": 0, "applied": 0}
    assert review.list_proposals(ctx, status="proposed").proposals[0].name == "story.png"
    assert approve_all(ctx).updated == []                          # nothing left to approve: harmless


def test_approve_reject_and_undo_by_id(ctx, found):
    story = found["story.png"].proposal_id
    assert review.update_proposals(ctx, [story], status="approved").updated[0].status == "approved"
    assert any("marked 'check'" in n for n in review.update_proposals(ctx, [story], status="approved").notes)
    assert review.update_proposals(ctx, [story], status="rejected").counts["rejected"] == 1
    assert review.update_proposals(ctx, [story], status="proposed").counts["proposed"] == 3


def test_choosing_an_alternative_changes_the_box(ctx, found):
    story = found["story.png"]
    assert len(story.candidates) >= 2
    updated = review.update_proposals(ctx, [story.proposal_id], candidate=2, status="approved").updated[0]
    second = story.candidates[1]
    assert updated.chosen == 1 and updated.box == [second.left, second.top, second.right, second.bottom]
    assert updated.box_adjusted is False and updated.status == "approved"
    back = review.update_proposals(ctx, [story.proposal_id], candidate=1).updated[0]
    assert back.chosen == 0 and back.box == story.box and back.status == "approved"        # status untouched


def test_your_own_box_wins_until_you_pick_a_candidate(ctx, found):
    pid = found["quote.jpg"].proposal_id
    mine = review.update_proposals(ctx, [pid], box=[0, 200, 720, 1100]).updated[0]
    assert mine.box == [0, 200, 720, 1100] and mine.box_adjusted and mine.status == "proposed"
    reset = review.update_proposals(ctx, [pid], candidate=1).updated[0]
    assert reset.box_adjusted is False and reset.box == found["quote.jpg"].box


@pytest.mark.parametrize("kwargs,words", [
    ({}, "Say which proposals"),
    ({"proposal_ids": [1], "all_sure": True}, "not both"),
    ({"proposal_ids": [1]}, "Nothing to change"),
    ({"proposal_ids": [1], "status": "applied"}, "status must be one of"),
    ({"proposal_ids": [999999], "status": "approved"}, "not found"),
    ({"proposal_ids": [1], "candidate": 1, "box": [0, 0, 100, 100]}, "either candidate or box"),
    ({"all_sure": True, "candidate": 2}, "exactly one proposal id"),
])
def test_wrong_requests_are_explained(ctx, found, kwargs, words):
    with pytest.raises(EditError, match=words):
        review.update_proposals(ctx, **kwargs)


def test_wrong_candidate_numbers_and_boxes_are_explained(ctx, found):
    pid = found["quote.jpg"].proposal_id
    with pytest.raises(EditError, match="candidate must be 1 to"):
        review.update_proposals(ctx, [pid], candidate=7)
    for bad in ([0, 0, 800, 900], [0, 0, 20, 20], [0, 0, 720, 1600]):
        with pytest.raises(EditError):
            review.update_proposals(ctx, [pid], box=bad)
    with pytest.raises(EditError, match="one proposal id"):
        review.update_proposals(ctx, [pid, found["meme.jpg"].proposal_id], box=[0, 100, 720, 900])


def test_changing_two_proposals_at_once_is_all_or_nothing(ctx, found):
    with pytest.raises(EditError, match="not found"):
        review.update_proposals(ctx, [found["quote.jpg"].proposal_id, 999999], status="approved")
    assert review.list_proposals(ctx).counts["approved"] == 0


# ---------- preview ----------

def test_preview_shows_before_and_after_without_writing(ctx, found, phone):
    before_files = snapshot(phone)
    p = found["quote.jpg"]
    out = review.preview_crop(ctx, p.proposal_id, max_side=400)
    assert out.box == p.box and (out.crop_width, out.crop_height) == (p.box[2] - p.box[0], p.box[3] - p.box[1])
    before, after = decode(out.before), decode(out.after)
    assert max(before.size) == 400 and before.size[1] > before.size[0]
    assert abs(after.size[0] / after.size[1] - out.crop_width / out.crop_height) < 0.02
    arr = np.asarray(before).astype(int)
    assert ((arr[:, :, 0] > 200) & (arr[:, :, 1] < 90) & (arr[:, :, 2] < 90)).sum() > 100       # the red outline is there
    assert snapshot(phone) == before_files and not ctx.settings.crops_dir.exists()


def test_preview_can_try_an_alternative_or_a_box(ctx, found):
    story = found["story.png"]
    alt = review.preview_crop(ctx, story.proposal_id, candidate=2)
    assert alt.box == [story.candidates[1].left, story.candidates[1].top, story.candidates[1].right, story.candidates[1].bottom]
    mine = review.preview_crop(ctx, story.proposal_id, box=[10, 300, 700, 1200])
    assert mine.box == [10, 300, 700, 1200] and mine.removed_fraction == pytest.approx(1 - 690 * 900 / (720 * 1600), abs=0.001)
    with pytest.raises(EditError, match="either candidate or box"):
        review.preview_crop(ctx, story.proposal_id, candidate=1, box=[0, 0, 100, 100])
    with pytest.raises(EditError, match="sticks out"):
        review.preview_crop(ctx, story.proposal_id, box=[0, 0, 9999, 100])
    with pytest.raises(EditError, match="not found"):
        review.preview_crop(ctx, 999999)


def test_preview_refuses_a_picture_that_changed_size(ctx, found, phone):
    Image.new("RGB", (300, 700), (1, 2, 3)).save(phone / "quote.jpg")
    with pytest.raises(EditError, match="changed after the proposal"):
        review.preview_crop(ctx, found["quote.jpg"].proposal_id)


# ---------- applying ----------

def test_the_default_is_a_dry_run_that_writes_nothing(ctx, found, phone):
    approve_all(ctx)
    before = snapshot(phone)
    plan = apply.apply_crops(ctx)
    assert plan.dry_run and plan.planned == 2 and plan.written == 0
    assert [i.status for i in plan.items] == ["new", "new"] and all(Path(i.target_path).parent == ctx.settings.crops_dir for i in plan.items)
    assert not ctx.settings.crops_dir.exists() and snapshot(phone) == before
    assert any("Nothing was written" in n for n in plan.notes)
    assert review.list_proposals(ctx, status="applied").total == 0


def test_writing_needs_confirm_as_well_as_dry_run_false(ctx, found):
    approve_all(ctx)
    with pytest.raises(EditError, match="dry_run=false AND confirm=true"):
        apply.apply_crops(ctx, dry_run=False)
    assert not ctx.settings.crops_dir.exists()


def test_confirmed_crops_are_new_files_of_the_right_size_and_the_originals_are_untouched(ctx, found, phone):
    approve_all(ctx)
    before = snapshot(phone)
    result = apply.apply_crops(ctx, dry_run=False, confirm=True)
    assert result.written == 2 and result.failed == 0 and result.skipped == 0 and not result.dry_run
    assert snapshot(phone) == before                                        # not one original byte changed, no new file beside them
    for item in result.items:
        box = found[item.name].box
        with Image.open(item.target_path) as img:
            assert img.size == (box[2] - box[0], box[3] - box[1]) and img.format == "JPEG"
        assert Path(item.target_path).name == f"{Path(item.name).stem}-cropped.jpg" and item.output_bytes > 0
    after = review.list_proposals(ctx, status="applied")
    assert after.total == 2 and {p.output_path for p in after.proposals} == {i.target_path for i in result.items}


def test_the_crop_holds_the_picture_pixels(ctx, found, phone):
    p = found["quote.jpg"]
    approve_all(ctx)
    apply.apply_crops(ctx, dry_run=False, confirm=True)
    mine = np.asarray(Image.open(ctx.settings.crops_dir / "quote-cropped.jpg")).astype(int)
    theirs = np.asarray(Image.open(phone / "quote.jpg").convert("RGB").crop(tuple(p.box))).astype(int)
    assert mine.shape == theirs.shape and np.abs(mine - theirs).mean() < 2.5          # only JPEG re-compression differs


def test_a_second_apply_has_nothing_to_do(ctx, found):
    approve_all(ctx)
    apply.apply_crops(ctx, dry_run=False, confirm=True)
    with pytest.raises(EditError, match="Nothing is approved yet"):
        apply.apply_crops(ctx, dry_run=False, confirm=True)
    again = apply.apply_crops(ctx, proposal_ids=[found["quote.jpg"].proposal_id])        # asking for an applied one by id
    assert again.items[0].status == "skipped" and "already cropped" in again.items[0].reason
    assert len(list(ctx.settings.crops_dir.iterdir())) == 2


def test_only_approved_proposals_can_be_named(ctx, found):
    with pytest.raises(EditError, match="not approved"):
        apply.apply_crops(ctx, proposal_ids=[found["story.png"].proposal_id])
    with pytest.raises(EditError, match="not found"):
        apply.apply_crops(ctx, proposal_ids=[999999])


def test_proposal_ids_limit_what_is_cropped(ctx, found):
    approve_all(ctx)
    only = found["meme.jpg"].proposal_id
    result = apply.apply_crops(ctx, proposal_ids=[only], dry_run=False, confirm=True)
    assert result.written == 1 and [p.name for p in review.list_proposals(ctx, status="approved").proposals] == ["quote.jpg"]


def test_an_adjusted_box_is_what_gets_cropped(ctx, found):
    story = found["story.png"]
    review.update_proposals(ctx, [story.proposal_id], box=[0, 400, 720, 1000], status="approved")
    result = apply.apply_crops(ctx, dry_run=False, confirm=True)
    with Image.open(result.items[0].target_path) as img:
        assert img.size == (720, 600) and img.format == "PNG"


def test_an_existing_file_is_never_overwritten(ctx, found):
    approve_all(ctx)
    ctx.settings.crops_dir.mkdir(parents=True)
    (ctx.settings.crops_dir / "quote-cropped.jpg").write_bytes(b"my own file")
    result = apply.apply_crops(ctx, dry_run=False, confirm=True)
    assert (ctx.settings.crops_dir / "quote-cropped.jpg").read_bytes() == b"my own file"
    assert (ctx.settings.crops_dir / "quote-cropped (2).jpg").is_file()
    assert {Path(i.target_path).name for i in result.items} == {"quote-cropped (2).jpg", "meme-cropped.jpg"}


def test_same_names_from_different_folders_get_different_files(ctx, phone, tmp_path):
    other = tmp_path / "second"
    other.mkdir()
    make_screenshot("photo", seed=3)[0].save(other / "quote.jpg", quality=95)
    run_scan(ctx, str(phone))
    run_scan(ctx, str(other))
    service.find_screenshots(ctx)
    approve_all(ctx)
    result = apply.apply_crops(ctx, dry_run=False, confirm=True)
    names = sorted(Path(i.target_path).name for i in result.items)
    assert names.count("quote-cropped.jpg") == 1 and "quote-cropped (2).jpg" in names and len(set(names)) == len(names)


def test_png_and_webp_are_saved_without_loss_and_heic_becomes_jpeg(ctx, tmp_path):
    folder = tmp_path / "formats"
    folder.mkdir()
    img = make_screenshot("quote")[0]
    img.save(folder / "a.png")
    img.save(folder / "b.webp", lossless=True)
    run_scan(ctx, str(folder))
    service.find_screenshots(ctx)
    approve_all(ctx)
    result = apply.apply_crops(ctx, dry_run=False, confirm=True)
    # a.png and b.webp are the same picture, but different files: the second is not an "exact copy" because the bytes differ
    assert result.written == 2
    for item in result.items:
        box = item.box
        expected = np.asarray(img.crop(tuple(box)))
        with Image.open(item.target_path) as out:
            assert out.format in ("PNG", "WEBP") and np.array_equal(np.asarray(out.convert("RGB")), expected)
    assert crop.output_format(Path("shot.HEIC")) == ("JPEG", ".jpg")


def test_a_changed_original_is_skipped_not_cropped(ctx, found, phone):
    approve_all(ctx)
    make_screenshot("quote", seed=77)[0].save(phone / "quote.jpg", quality=95)          # the file was edited after the proposal
    (phone / "meme.jpg").unlink()
    result = apply.apply_crops(ctx, dry_run=False, confirm=True)
    reasons = {i.name: i.reason for i in result.items}
    assert result.written == 0 and result.skipped == 2
    assert "changed after the proposal" in reasons["quote.jpg"] and "no longer where" in reasons["meme.jpg"]
    assert not ctx.settings.crops_dir.exists() or not list(ctx.settings.crops_dir.iterdir())
    assert any("2 skipped" in n for n in result.notes)
    assert review.list_proposals(ctx, status="approved").total == 2                     # still waiting, not marked applied


def test_one_bad_file_does_not_stop_the_others(ctx, found, phone, monkeypatch):
    approve_all(ctx)
    real = apply.load_image
    def flaky(path, *a, **kw):
        if Path(path).name == "quote.jpg":
            raise apply.ImageReadError("Cannot read image 'quote.jpg': broken")
        return real(path, *a, **kw)
    monkeypatch.setattr(apply, "load_image", flaky)
    result = apply.apply_crops(ctx, dry_run=False, confirm=True)
    status = {i.name: i.status for i in result.items}
    assert status == {"quote.jpg": "failed", "meme.jpg": "written"} and result.failed == 1 and result.written == 1
    assert review.list_proposals(ctx, status="applied").total == 1


def test_a_full_disk_stops_the_rest(ctx, found, monkeypatch):
    approve_all(ctx)
    def full(*a, **kw):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(apply.crop, "write_new_file", full)
    result = apply.apply_crops(ctx, dry_run=False, confirm=True)
    assert result.failed == 1 and result.written == 0 and any("disk is full" in n for n in result.notes)


def test_progress_is_reported(ctx, found):
    approve_all(ctx)
    calls = []
    apply.apply_crops(ctx, dry_run=False, confirm=True, progress=lambda d, t, m: calls.append((d, t, m)))
    assert [c[:2] for c in calls] == [(1, 2), (2, 2)] and "Cropping 2 of 2" in calls[-1][2]


def test_a_second_job_at_the_same_time_is_refused(ctx, found):
    approve_all(ctx)
    assert service.EDIT_LOCK.acquire(blocking=False)
    try:
        with pytest.raises(EditError, match="still running"):
            apply.apply_crops(ctx)
        with pytest.raises(EditError, match="still running"):
            review.update_proposals(ctx, all_sure=True)
    finally:
        service.EDIT_LOCK.release()


# ---------- where the files go ----------

def test_the_default_folder_and_the_setting(ctx, tmp_path, monkeypatch):
    assert ctx.settings.crops_dir == ctx.settings.data_dir / "crops"
    monkeypatch.setenv("PHOTOS_TOOLKIT_CROPS_DIR", str(tmp_path / "from-env"))
    assert Settings.from_env().crops_dir == (tmp_path / "from-env").resolve()


def test_you_can_choose_the_folder(ctx, found, tmp_path):
    approve_all(ctx)
    mine = tmp_path / "my crops"
    plan = apply.apply_crops(ctx, output_dir=str(mine))
    assert plan.output_dir == str(mine) and plan.output_dir_chosen_by_caller and not mine.exists()
    apply.apply_crops(ctx, output_dir=f'"{mine}"', dry_run=False, confirm=True)         # pasted with quotes
    assert len(list(mine.iterdir())) == 2


def test_a_folder_inside_the_scanned_photos_is_refused(ctx, found, phone):
    approve_all(ctx)
    with pytest.raises(EditError, match="inside a photo folder you scanned"):
        apply.apply_crops(ctx, output_dir=str(phone / "crops"), dry_run=False, confirm=True)
    assert not (phone / "crops").exists()
    with pytest.raises(EditError, match="full path"):
        apply.apply_crops(ctx, output_dir="relative/folder")


# ---------- database ----------

def test_migration_5_adds_the_output_columns_to_a_version_4_database(tmp_path):
    path = tmp_path / "v4.sqlite3"
    conn = sqlite3.connect(path)
    for version in range(1, 5):
        conn.executescript(f"BEGIN;\n{MIGRATIONS[version - 1]}\nPRAGMA user_version = {version};\nCOMMIT;")
    conn.execute("INSERT INTO photos (path, size, mtime_ns, sha256, phash, dhash, width, height, format, scanned_at) "
                 "VALUES ('/a.jpg', 1, 1, 'x', 'p', 'd', 10, 20, 'JPEG', 'now')")
    conn.execute("INSERT INTO edit_runs VALUES (1, 'now', NULL, 0.5, 0.08, 1, 1, 1, 1, 0, '{}')")
    conn.execute("INSERT INTO edit_proposals (run_id, photo_id, file_size, file_mtime_ns, image_width, image_height, "
                 "screenshot_score, reasons, confidence, removed_fraction, candidates) VALUES (1, 1, 1, 1, 10, 20, 0.5, '[]', 'sure', 0.5, '[]')")
    conn.commit()
    conn.close()
    db = Database(path)
    assert db.initialize() == len(MIGRATIONS) >= 5
    with db.session() as c:
        row = c.execute("SELECT status, output_path, applied_at FROM edit_proposals").fetchone()
        assert tuple(row) == ("proposed", None, None)


# ---------- through a real server ----------

def call(server, name, args=None):
    return asyncio.run(server.call_tool(name, args or {})).structured_content


def test_the_whole_flow_through_the_server(ctx, found, phone):
    server = create_server()
    try:
        tools = {t.name: t for t in asyncio.run(server.list_tools())}
        assert {"edit_list_proposals", "edit_preview_crop", "edit_update_proposal", "edit_apply_crops"} <= set(tools)
        assert tools["edit_list_proposals"].annotations.read_only_hint and tools["edit_preview_crop"].annotations.read_only_hint
        assert not tools["edit_apply_crops"].annotations.read_only_hint and "dry_run defaults to true" in tools["edit_apply_crops"].description
        listing = call(server, "edit_list_proposals", {"confidence": "check"})
        story = listing["proposals"][0]
        assert listing["total"] == 1 and story["name"] == "story.png"
        preview = call(server, "edit_preview_crop", {"proposal_id": story["proposal_id"], "candidate": 2, "max_side": 300})
        assert preview["before"].startswith("data:image/jpeg;base64,") and preview["box"] == [
            story["candidates"][1]["left"], story["candidates"][1]["top"], story["candidates"][1]["right"], story["candidates"][1]["bottom"]]
        call(server, "edit_update_proposal", {"all_sure": True})
        call(server, "edit_update_proposal", {"proposal_ids": [story["proposal_id"]], "candidate": 2, "status": "approved"})
        plan = call(server, "edit_apply_crops")                                          # no arguments: must be a dry run
        assert plan["dry_run"] is True and plan["planned"] == 3 and not Path(plan["output_dir"]).exists()
        with pytest.raises(Exception, match="dry_run=false AND confirm=true"):
            call(server, "edit_apply_crops", {"dry_run": False})
        done = call(server, "edit_apply_crops", {"dry_run": False, "confirm": True})
        assert done["written"] == 3 and len(list(Path(done["output_dir"]).iterdir())) == 3
        with pytest.raises(Exception, match="Nothing is approved yet"):
            call(server, "edit_apply_crops", {"dry_run": False, "confirm": True})
        with pytest.raises(Exception):
            call(server, "edit_update_proposal", {"proposal_ids": [1], "status": "applied"})        # rejected by the schema
        with pytest.raises(Exception):
            call(server, "edit_preview_crop", {"proposal_id": 1, "box": [1, 2, 3]})
    finally:
        shutdown_logging()


# ---------- the client ----------

def test_client_commands_parse_into_tool_arguments():
    name, values = parse_line("update-proposal --ids 3 4 --status approved")
    assert build_arguments(BY_NAME[name], values) == {"proposal_ids": [3, 4], "status": "approved"}
    name, values = parse_line("update-proposal --ids 3 --box 0 200 720 1100")
    assert build_arguments(BY_NAME[name], values) == {"proposal_ids": [3], "box": [0, 200, 720, 1100]}
    assert build_arguments(BY_NAME["update-proposal"], parse_line("update-proposal --all-sure")[1]) == {"all_sure": True}
    assert build_arguments(BY_NAME["crop-preview"], parse_line("crop-preview 7 --candidate 2")[1]) == {"proposal_id": 7, "candidate": 2}
    assert build_arguments(BY_NAME["proposals"], parse_line("proposals --status approved --limit 5")[1]) == {"status": "approved", "limit": 5}


def test_crop_is_a_dry_run_unless_you_say_yes():
    cmd = BY_NAME["crop"]
    plain = build_arguments(cmd, parse_line("crop")[1])
    assert plain == {"confirm": False, "dry_run": True}
    yes = build_arguments(cmd, parse_line("crop --yes --ids 1 2 --output-dir /tmp/out")[1])
    assert yes == {"confirm": True, "dry_run": False, "proposal_ids": [1, 2], "output_dir": "/tmp/out"}


def test_results_are_readable_text(ctx, found):
    def run(command, result):
        return format_result(command, json.loads(result.model_dump_json()))
    text = run("proposals", review.list_proposals(ctx))
    assert "3 proposal(s)" in text and "3 waiting" in text and "CHECK  story.png" in text and "alternative(s)" in text
    text = run("update-proposal", review.update_proposals(ctx, [found["quote.jpg"].proposal_id], box=[0, 200, 720, 1100], status="approved"))
    assert "YOUR BOX" in text and "approved" in text and "1 approved" in text
    plan = run("crop", apply.apply_crops(ctx))
    assert "PLAN (nothing written yet)" in plan and "--yes" in plan and "quote-cropped.jpg" in plan
    done = run("crop", apply.apply_crops(ctx, dry_run=False, confirm=True))
    assert "Wrote 1 file(s)" in done and "written" in done
    assert "cropped copy:" in run("proposals", review.list_proposals(ctx, status="applied"))