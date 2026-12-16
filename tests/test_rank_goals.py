"""R4: goals, crop fit, one best photo per look-alike group, and copying the best photos."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageFilter

from photos_toolkit_mcp_client.commands import BY_NAME, CommandError, build_arguments
from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.features.library.scanner import run_scan
from photos_toolkit_mcp_server.features.match import service as match_service
from photos_toolkit_mcp_server.features.rank import goals, scoring, service
from photos_toolkit_mcp_server.features.rank.service import RankError

from test_rank_technical import detailed


def test_presets_add_up_to_100_and_default_is_post_online():
    for name in ("post_online", "keep_memories", "technical_only"):
        assert sum(goals.resolve_goal(name).mix.values()) == pytest.approx(100, abs=0.2)
    assert goals.resolve_goal().name == "post_online"
    assert goals.resolve_goal("keep-memories").name == "keep_memories"
    custom = goals.resolve_goal("whatever", {"technical": 3, "composition": 1})
    assert custom.name == "custom" and custom.mix == {"technical": 75.0, "composition": 25.0}


def test_crop_fit_prefers_a_subject_that_survives_a_square_crop():
    centred = {"concentration": 0.5, "subject_box": [0.4, 0.3, 0.6, 0.7]}
    wide_edges = {"concentration": 0.5, "subject_box": [0.02, 0.3, 0.98, 0.7]}       # spreads across a wide picture
    assert scoring.crop_fit(centred, 1600, 900) == 100
    assert scoring.crop_fit(wide_edges, 1600, 900) < 60
    assert scoring.crop_fit({"concentration": 0.05, "subject_box": [0, 0, 1, 1]}, 1600, 900) == 70      # no clear subject


def test_combined_score_uses_the_goal_mix_and_still_caps_utility():
    assert scoring.combined_score(80, 40, None, {"technical": 100}) == 80
    assert scoring.combined_score(80, 40, None, {"technical": 50, "composition": 50}) == 60
    assert scoring.combined_score(80, 40, None, {"technical": 50, "cropfit": 50}, cropfit=100) == 90
    assert scoring.combined_score(95, 95, "screenshot", {"technical": 100}) == scoring.UTILITY_CAP


@pytest.fixture
def twins(tmp_path, ctx):
    """Two sharp look-alikes (one blurred copy of the same picture), plus two different pictures."""
    folder = tmp_path / "burst"
    folder.mkdir()
    base = detailed(1)
    base.save(folder / "a_sharp.jpg", quality=92)
    base.filter(ImageFilter.GaussianBlur(4)).save(folder / "a_soft.jpg", quality=92)
    detailed(7).save(folder / "b.jpg", quality=92)
    detailed(8).save(folder / "c.jpg", quality=92)
    run_scan(ctx, str(folder))
    return folder


def test_one_per_group_needs_a_match_run(ctx, twins):
    with pytest.raises(RankError, match="look-alike"):
        service.best_photos(ctx, str(twins), one_per_group=True)


def test_one_per_group_keeps_the_best_of_each_group(ctx, twins):
    match_service.find_groups(ctx, mode="similar", max_distance=12)
    everything = service.best_photos(ctx, str(twins))
    grouped = service.best_photos(ctx, str(twins), one_per_group=True)
    names = [p.name for p in grouped.photos]
    assert everything.total == 4 and grouped.total == 3
    assert "a_sharp.jpg" in names and "a_soft.jpg" not in names
    winner = next(p for p in grouped.photos if p.name == "a_sharp.jpg")
    assert winner.group_rivals == 1 and winner.group_id is not None
    assert any("hidden" in n for n in grouped.notes)
    assert "best of 2 look-alikes" in format_result("best", grouped.model_dump())


def test_copy_best_plans_then_copies_numbered_files(ctx, twins, tmp_path):
    out = tmp_path / "picks"
    plan = service.copy_best_photos(ctx, str(twins), top=2, one_per_group=False, output_dir=str(out))
    assert plan.dry_run and plan.copied == 0 and not out.exists() and [i.status for i in plan.items] == ["planned"] * 2
    with pytest.raises(RankError, match="dry_run=false AND confirm=true"):
        service.copy_best_photos(ctx, str(twins), output_dir=str(out), dry_run=False)
    done = service.copy_best_photos(ctx, str(twins), top=2, one_per_group=False, output_dir=str(out), dry_run=False, confirm=True)
    assert done.copied == 2 and done.failed == 0
    files = sorted(p.name for p in out.iterdir())
    assert files[0].startswith("001_") and files[1].startswith("002_") and not any(f.startswith(".") for f in files)
    for item in done.items:                                                   # same bytes, original untouched
        assert Path(item.target).read_bytes() == Path(item.source).read_bytes() and Path(item.source).exists()
    again = service.copy_best_photos(ctx, str(twins), top=2, one_per_group=False, output_dir=str(out), dry_run=False, confirm=True)
    assert again.copied == 2 and len(list(out.iterdir())) == 4 and any("(2)" in p.name for p in out.iterdir())   # never overwrites


def test_copy_best_refuses_a_folder_inside_the_photos_and_uses_the_default(ctx, twins):
    with pytest.raises(RankError, match="inside a photo folder"):
        service.copy_best_photos(ctx, str(twins), output_dir=str(twins / "best"))
    plan = service.copy_best_photos(ctx, str(twins), top=1)
    assert any("No look-alike search" in n for n in plan.notes)                 # default grouping is lenient without a match run
    assert plan.output_dir == str(ctx.settings.best_dir) and not plan.chosen_by_caller and not ctx.settings.best_dir.exists()
    with pytest.raises(RankError, match="No photo matches"):
        service.copy_best_photos(ctx, str(twins), min_score=100)


def test_copy_best_reports_an_unreadable_original(ctx, twins, tmp_path):
    service.analyze_photos(ctx, str(twins))
    (twins / "b.jpg").unlink()
    plan = service.copy_best_photos(ctx, str(twins), top=4, one_per_group=False, output_dir=str(tmp_path / "o"), measure_first=False)
    assert [i.status for i in plan.items].count("failed") == 1


def test_client_commands_for_goals_and_copy():
    args = build_arguments(BY_NAME["best"], {"folder": "/x", "goal": "keep-memories", "weights": None, "one_per_group": True})
    assert args["goal"] == "keep_memories" and args["one_per_group"] is True
    args = build_arguments(BY_NAME["best"], {"folder": "/x", "weights": "technical=70, composition=30"})
    assert args["weights"] == {"technical": 70.0, "composition": 30.0}
    with pytest.raises(CommandError, match="technical=70"):
        build_arguments(BY_NAME["best"], {"weights": "technical"})
    copy = build_arguments(BY_NAME["copy-best"], {"folder": "/x", "top": 5, "all_photos": True})
    assert copy["dry_run"] is True and copy["confirm"] is False and copy["one_per_group"] is False
    yes = build_arguments(BY_NAME["copy-best"], {"folder": "/x", "yes": True})
    assert yes["dry_run"] is False and yes["confirm"] is True
    assert BY_NAME["copy-best"].tool == "rank_copy_best_photos" and BY_NAME["copy-best"].asks_output_dir == "best"


def test_copy_formatting(ctx, twins, tmp_path):
    plan = service.copy_best_photos(ctx, str(twins), top=2, one_per_group=False, output_dir=str(tmp_path / "o"))
    text = format_result("copy-best", plan.model_dump())
    assert "PLAN (nothing copied yet)" in text and "would copy" in text and "--yes" in text and "Goal: Post online" in text
