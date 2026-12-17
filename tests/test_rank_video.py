"""R5: ranking videos (needs ffmpeg; skipped when it is not installed)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from PIL import ImageFilter

from photos_toolkit_mcp_client.commands import BY_NAME, build_arguments
from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.core import ffmpeg as ff
from photos_toolkit_mcp_server.features.rank import video, video_scoring, video_service
from photos_toolkit_mcp_server.features.rank.service import RankError

from test_rank_technical import detailed

TOOLS = ff.find_tools()
pytestmark = pytest.mark.skipif(TOOLS is None, reason="ffmpeg and ffprobe are not installed")
FILTERS = {
    "steady": "crop=640:360:200:150",
    "pan": "crop=640:360:'100+60*t':150",
    "shaky": "crop=640:360:'200+14*sin(t*37)':'150+10*sin(t*29+1)'",
}


def make(path: Path, scene: Path, vf: str, seconds: float = 4) -> Path:
    subprocess.run([TOOLS.ffmpeg, "-v", "error", "-y", "-loop", "1", "-framerate", "30", "-i", str(scene), "-t", str(seconds),
                    "-vf", vf + ",format=yuv420p", "-c:v", "libx264", "-crf", "14", str(path)], check=True, capture_output=True)
    return path


@pytest.fixture(scope="module")
def scenes(tmp_path_factory):
    d = tmp_path_factory.mktemp("scenes")
    detailed(3).resize((1200, 800)).save(d / "sharp.png")
    detailed(3).resize((1200, 800)).filter(ImageFilter.GaussianBlur(7)).save(d / "soft.png")
    return d


@pytest.fixture
def clips(tmp_path, scenes):
    folder = tmp_path / "clips"
    folder.mkdir()
    make(folder / "steady.mp4", scenes / "sharp.png", FILTERS["steady"])
    make(folder / "shaky.mp4", scenes / "sharp.png", FILTERS["shaky"])
    make(folder / "soft.mp4", scenes / "soft.png", FILTERS["steady"])
    make(folder / "blip.mp4", scenes / "sharp.png", FILTERS["steady"], seconds=0.8)
    (folder / "photo.jpg").write_bytes(b"not a video")
    return folder


def test_sample_times_spread_over_the_clip():
    assert video.sample_times(0.3) == [0.15]
    times = video.sample_times(60)
    assert len(times) == 8 and times[0] < 10 and times[-1] > 50


def test_shake_separates_steady_pan_and_shaky(tmp_path, scenes):
    values = {name: video.measure_video(TOOLS, make(tmp_path / f"{name}.mp4", scenes / "sharp.png", vf))["shake"]
              for name, vf in FILTERS.items()}
    assert values["steady"] == pytest.approx(0, abs=0.1)
    assert values["pan"] < video_scoring.SHAKE_FREE                    # a smooth pan is not shake
    assert values["shaky"] > video_scoring.SHAKE_BAD
    assert video_scoring.shake_penalty(values["pan"]) == 0 and video_scoring.shake_penalty(values["shaky"]) > 25


def test_ranking_orders_steady_sharp_above_shaky_soft_and_short(ctx, clips):
    result = video_service.best_videos(ctx, [str(clips)])
    names = [v.name for v in result.videos]
    assert result.measured == 4 and names[0] == "steady.mp4" and result.analysis.analyzed == 4
    assert result.analysis.skipped_photos == 1
    by = {v.name: v for v in result.videos}
    assert by["steady.mp4"].score > by["shaky.mp4"].score + 15 and "shaky" in by["shaky.mp4"].flags
    assert by["steady.mp4"].score > by["soft.mp4"].score + 5 and "soft" in by["soft.mp4"].flags
    assert "very short" in by["blip.mp4"].flags and by["steady.mp4"].score > by["blip.mp4"].score + 8
    assert 0 < by["steady.mp4"].best_frame_seconds < 4 and by["steady.mp4"].frames == 8


def test_second_run_uses_the_saved_measurements_and_force_redoes_them(ctx, clips):
    first = video_service.analyze_videos(ctx, [str(clips)])
    again = video_service.analyze_videos(ctx, [str(clips)])
    assert (first.analyzed, again.analyzed, again.cached) == (4, 0, 4)
    assert video_service.analyze_videos(ctx, [str(clips)], force=True).analyzed == 4
    (clips / "steady.mp4").touch()
    import os
    os.utime(clips / "steady.mp4", ns=(1_500_000_000_000_000_000,) * 2)
    assert video_service.analyze_videos(ctx, [str(clips)]).analyzed == 1       # changed file is measured again


def test_goals_apply_to_videos(ctx, clips):
    video_service.analyze_videos(ctx, [str(clips)])
    a = video_service.best_videos(ctx, [str(clips)], goal="technical_only", measure_first=False).videos
    b = video_service.best_videos(ctx, [str(clips)], goal="post_online", measure_first=False).videos
    assert {v.name: v.score for v in a} != {v.name: v.score for v in b}
    worst = video_service.best_videos(ctx, [str(clips)], order="worst", top=1, measure_first=False)
    assert worst.videos[0].name in ("blip.mp4", "shaky.mp4", "soft.mp4")


def test_unreadable_video_is_reported_not_fatal(ctx, clips):
    (clips / "broken.mp4").write_bytes(b"\x00" * 2000)
    result = video_service.analyze_videos(ctx, [str(clips)])
    assert result.failed == 1 and result.analyzed == 4 and "broken.mp4" in result.failures[0]


def test_errors_are_plain(ctx, tmp_path):
    with pytest.raises(RankError, match="No videos found"):
        video_service.analyze_videos(ctx, [str(tmp_path)])
    with pytest.raises(RankError, match="does not exist"):
        video_service.analyze_videos(ctx, [str(tmp_path / "nope")])


def test_copy_best_videos_and_frames(ctx, clips, tmp_path):
    out = tmp_path / "picks"
    plan = video_service.copy_best_videos(ctx, [str(clips)], top=2, what="both", output_dir=str(out))
    assert plan.dry_run and plan.selected == 4 and not out.exists()
    with pytest.raises(RankError, match="dry_run=false AND confirm=true"):
        video_service.copy_best_videos(ctx, [str(clips)], output_dir=str(out), dry_run=False)
    done = video_service.copy_best_videos(ctx, [str(clips)], top=2, what="both", output_dir=str(out), dry_run=False, confirm=True)
    assert done.copied == 4 and done.failed == 0
    names = sorted(p.name for p in out.iterdir())
    assert names[0].startswith("001_") and any(n.endswith("_best-frame.jpg") for n in names) and not any(n.startswith(".") for n in names)
    from PIL import Image
    frame = next(p for p in out.iterdir() if p.name.endswith(".jpg"))
    assert Image.open(frame).size == (640, 360)                                # a full-size picture, not a thumbnail
    video_item = next(i for i in done.items if i.kind == "video")
    assert Path(video_item.target).read_bytes() == Path(video_item.source).read_bytes()
    again = video_service.copy_best_videos(ctx, [str(clips)], top=2, what="videos", output_dir=str(out), dry_run=False, confirm=True)
    assert again.copied == 2 and any("(2)" in p.name for p in out.iterdir())   # never overwrites


def test_copy_refuses_output_inside_the_ranked_folder(ctx, clips):
    with pytest.raises(RankError, match="inside the folder you are ranking"):
        video_service.copy_best_videos(ctx, [str(clips)], output_dir=str(clips / "best"))


def test_commands_and_formatting(ctx, clips, tmp_path):
    args = build_arguments(BY_NAME["copy-best-videos"], {"paths": [str(clips)], "what": "both"})
    assert args["dry_run"] is True and args["what"] == "both" and BY_NAME["copy-best-videos"].asks_output_dir == "best"
    ranked = video_service.best_videos(ctx, [str(clips)])
    text = format_result("best-videos", ranked.model_dump())
    assert "steady.mp4" in text and "best moment" in text and "Goal: Post online" in text
    plan = video_service.copy_best_videos(ctx, [str(clips)], top=1, what="frames", output_dir=str(tmp_path / "o"))
    assert "best frame of" in format_result("copy-best-videos", plan.model_dump())
    assert "measured" in format_result("rank-videos", video_service.analyze_videos(ctx, [str(clips)]).model_dump())


def test_missing_ffmpeg_is_explained(ctx, clips, monkeypatch):
    monkeypatch.setattr(video_service, "find_tools", lambda configured=None: None)
    with pytest.raises(RankError, match="ffmpeg was not found"):
        video_service.analyze_videos(ctx, [str(clips)])
