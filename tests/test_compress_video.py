"""C2: compressing videos (needs ffmpeg; these tests are skipped when it is not installed)."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.core import ffmpeg as ff
from photos_toolkit_mcp_server.features.compress import service, video
from photos_toolkit_mcp_server.features.compress.service import CompressError

TOOLS = ff.find_tools()
pytestmark = pytest.mark.skipif(TOOLS is None, reason="ffmpeg and ffprobe are not installed")
FILE_TIME_NS = 1_400_000_000_000_000_000


def make_video(path: Path, seconds: int = 3, size: str = "640x360", codec: str = "libx264", crf: int = 12, extra: list[str] | None = None,
               audio: bool = True, x265: str = "") -> Path:
    cmd = [TOOLS.ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=duration={seconds}:size={size}:rate=30"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    cmd += ["-c:v", codec, "-crf", str(crf), "-pix_fmt", "yuv420p"]
    if codec == "libx265":
        cmd += ["-tag:v", "hvc1", "-x265-params", "log-level=error" + (":" + x265 if x265 else "")]
    if audio:
        cmd += ["-c:a", "aac", "-shortest"]
    cmd += (extra or []) + [str(path)]
    subprocess.run(cmd, check=True, capture_output=True)
    os.utime(path, ns=(FILE_TIME_NS, FILE_TIME_NS))
    return path


def info(path: Path) -> ff.VideoInfo:
    return ff.probe(TOOLS, path)


def tags(path: Path) -> dict:
    import json
    out = subprocess.run([TOOLS.ffprobe, "-v", "error", "-print_format", "json", "-show_format", str(path)], capture_output=True, text=True)
    return json.loads(out.stdout)["format"].get("tags", {})


@pytest.fixture
def clips(tmp_path):
    folder = tmp_path / "clips"
    folder.mkdir()
    make_video(folder / "trip.mp4", extra=["-metadata", "creation_time=2021-03-04T05:06:07Z", "-metadata", "location=+12.3456+078.9012/"])
    return folder


def test_setup_check_sees_ffmpeg():
    ok, text = ff.ffmpeg_status()
    assert ok and "ffmpeg version" in text


def test_dry_run_estimates_with_a_sample_and_a_time(ctx, clips):
    before = {p.name: p.read_bytes() for p in clips.iterdir()}
    plan = service.compress_media(ctx, [str(clips)])
    assert plan.dry_run and not ctx.settings.compressed_dir.exists()
    item = plan.items[0]
    assert item.status == "new" and item.kind == "video" and "H.264" in item.detail and item.duration_seconds == pytest.approx(3, abs=0.5)
    assert plan.estimates[0].format == "VIDEO H.264" and plan.estimates[0].average_saving_percent > 10
    assert plan.estimated_minutes is not None and plan.ffmpeg
    assert item.estimated_bytes < item.source_bytes
    assert {p.name: p.read_bytes() for p in clips.iterdir()} == before


def test_video_is_compressed_into_a_new_file_keeping_details(ctx, clips):
    source = clips / "trip.mp4"
    original = source.read_bytes()
    result = service.compress_media(ctx, [str(clips)], dry_run=False, confirm=True)
    out = ctx.settings.compressed_dir / "clips" / "trip.mp4"
    assert result.written == 1 and out.is_file() and out.stat().st_size < source.stat().st_size
    new, old = info(out), info(source)
    assert new.codec == "h264" and new.audio_codec == "aac" and (new.width, new.height) == (old.width, old.height)
    assert new.duration == pytest.approx(old.duration, abs=0.3)
    assert tags(out).get("creation_time", "").startswith("2021-03-04") and "12.3456" in tags(out).get("location", "")
    assert out.stat().st_mtime_ns == FILE_TIME_NS
    assert source.read_bytes() == original
    assert not list(out.parent.glob(".*.part*"))                      # no leftovers
    assert result.items[0].saved_percent > 10


def test_hevc_stays_hevc_and_can_be_changed(ctx, tmp_path):
    folder = tmp_path / "h"
    folder.mkdir()
    make_video(folder / "a.mp4", codec="libx265", crf=18)
    same = service.compress_media(ctx, [str(folder)], output_dir=str(tmp_path / "o1"), dry_run=False, confirm=True, video_crf=28)
    assert info(tmp_path / "o1" / "h" / "a.mp4").codec == "hevc" and same.items[0].status in ("written", "skipped")
    forced = service.compress_media(ctx, [str(folder)], output_dir=str(tmp_path / "o2"), dry_run=False, confirm=True,
                                    video_codec="h264", min_saving_percent=0)
    assert info(tmp_path / "o2" / "h" / "a.mp4").codec == "h264" and forced.written == 1


def test_hlg_ten_bit_stays_ten_bit_and_pq_is_skipped(ctx, tmp_path):
    folder = tmp_path / "hdr"
    folder.mkdir()
    # The colour tags are written into the HEVC stream itself (x265 parameters), so every ffmpeg build produces the same files.
    make_video(folder / "hlg.mp4", codec="libx265", crf=14, extra=["-pix_fmt", "yuv420p10le"],
               x265="colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc")
    make_video(folder / "pq.mp4", codec="libx265", crf=14, extra=["-pix_fmt", "yuv420p10le"],
               x265="colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc")
    if info(folder / "pq.mp4").color_transfer != "smpte2084" or info(folder / "hlg.mp4").color_transfer != "arib-std-b67":
        pytest.skip("this ffmpeg build cannot make colour-tagged test videos, so the HDR check cannot run here")
    result = service.compress_media(ctx, [str(folder)], dry_run=False, confirm=True, min_saving_percent=0)
    by = {i.name: i for i in result.items}
    assert by["pq.mp4"].status == "skipped" and "HDR10" in by["pq.mp4"].reason
    assert by["hlg.mp4"].status == "written"
    new = info(ctx.settings.compressed_dir / "hdr" / "hlg.mp4")
    assert new.bit_depth == 10 and new.color_transfer == "arib-std-b67" and new.codec == "hevc"


def test_not_worth_it_and_live_photo_and_unreadable_and_height(ctx, tmp_path):
    folder = tmp_path / "mix"
    folder.mkdir()
    make_video(folder / "small.mp4", codec="libx264", crf=40)                           # already tiny
    make_video(folder / "IMG_1.MOV", seconds=2)
    Image.new("RGB", (40, 30)).save(folder / "IMG_1.jpg")                                # its photo: a Live Photo pair
    (folder / "broken.mp4").write_bytes(b"this is not a video")
    make_video(folder / "tall.mp4", size="1280x720", crf=14)
    result = service.compress_media(ctx, [str(folder)], dry_run=False, confirm=True, video_max_height=480)
    by = {i.name: i for i in result.items}
    assert by["small.mp4"].status == "skipped" and "left alone" in by["small.mp4"].reason
    assert by["IMG_1.MOV"].status == "skipped" and "Live Photo" in by["IMG_1.MOV"].reason
    assert by["broken.mp4"].status == "skipped" and "could not be read" in by["broken.mp4"].reason
    assert by["tall.mp4"].status == "written"
    assert info(ctx.settings.compressed_dir / "mix" / "tall.mp4").height == 480
    assert not (ctx.settings.compressed_dir / "mix" / "small.mp4").exists()


def test_mkv_becomes_mp4_and_rerun_skips(ctx, tmp_path):
    folder = tmp_path / "k"
    folder.mkdir()
    make_video(folder / "movie.mkv")
    first = service.compress_media(ctx, [str(folder)], dry_run=False, confirm=True)
    assert (ctx.settings.compressed_dir / "k" / "movie.mp4").is_file() and first.written == 1
    again = service.compress_media(ctx, [str(folder)], dry_run=False, confirm=True)
    assert again.written == 0 and "already exists" in again.items[0].reason


def test_stop_keeps_finished_and_cleans_up(ctx, tmp_path):
    folder = tmp_path / "s"
    folder.mkdir()
    for name in ("a.mp4", "b.mp4"):
        make_video(folder / name, seconds=4)
    seen = []

    def progress(done, total, message):
        seen.append(message)
        if message.startswith("Compressing 1 of 2"):
            assert service.request_stop() is True

    result = service.compress_media(ctx, [str(folder)], dry_run=False, confirm=True, progress=progress)
    assert result.stopped and result.written == 0 and all(i.status == "skipped" for i in result.items)
    assert not list((ctx.settings.compressed_dir).rglob("*.part*"))
    assert service.request_stop() is False
    again = service.compress_media(ctx, [str(folder)], dry_run=False, confirm=True)      # a new job starts clean
    assert again.written == 2 and not again.stopped


def test_missing_ffmpeg_is_explained_and_photos_still_work(ctx, clips, monkeypatch):
    big = Image.new("RGB", (900, 700))
    big.putdata([(x * 7 % 256, y * 3 % 256, (x + y) % 256) for y in range(700) for x in range(900)])
    big.save(clips / "p.jpg", quality=98)
    monkeypatch.setattr(service, "find_tools", lambda configured=None: None)
    result = service.compress_media(ctx, [str(clips)], dry_run=False, confirm=True)
    by = {i.name: i for i in result.items}
    assert by["trip.mp4"].status == "skipped" and "ffmpeg was not found" in by["trip.mp4"].reason and "brew install ffmpeg" in by["trip.mp4"].reason
    assert by["p.jpg"].status == "written"
    assert any("ffmpeg is missing" in n for n in result.notes)


def test_validation_and_text(ctx, clips):
    with pytest.raises(CompressError, match="video_crf"):
        service.compress_media(ctx, [str(clips)], video_crf=5)
    with pytest.raises(CompressError, match="video_max_height"):
        service.compress_media(ctx, [str(clips)], video_max_height=100)
    with pytest.raises(CompressError, match="video_codec"):
        service.compress_media(ctx, [str(clips)], video_codec="vp9")
    text = format_result("compress", service.compress_media(ctx, [str(clips)]).model_dump())
    assert text.startswith("PLAN (nothing written yet)") and "H.264" in text and "ffmpeg:" in text and "minute" in text
