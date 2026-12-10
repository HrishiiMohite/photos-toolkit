"""The end-to-end demo from docs/DEMO.md, run for real through the command line."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from photos_toolkit_mcp_client import cli

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "make_demo_photos.py"


def load_script():
    spec = importlib.util.spec_from_file_location("make_demo_photos", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cli_run(capsys, *argv: str):
    code = cli.main(["--no-input", *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_demo_photos_have_no_byte_identical_copies(tmp_path):
    import hashlib
    made = load_script().make(tmp_path / "photos")
    assert len(made) == 11
    assert len({hashlib.sha256(p.read_bytes()).hexdigest() for p in made}) == 11


def test_demo_script_refuses_a_folder_that_is_not_empty(tmp_path, capsys):
    (tmp_path / "x.txt").write_text("hi")
    assert load_script().main([str(tmp_path)]) == 1
    assert "not empty" in capsys.readouterr().err


def test_demo_end_to_end_auto_falls_back_to_similar_and_writes_a_report(tmp_path, capsys):
    photos, reports, albums = tmp_path / "photos", tmp_path / "reports", tmp_path / "albums"
    load_script().make(photos)

    code, out, _ = cli_run(capsys, "scan", str(photos))
    assert code == 0 and "11 read" in out and "plain folder" in out

    code, out, _ = cli_run(capsys, "find")
    assert code == 0
    assert "No exact duplicates were found" in out and "continued with a similar-photo search" in out
    assert "2 group(s): 0 exact, 2 similar" in out
    assert "KEEP  beach-original.jpg" in out and "KEEP  hills-original.png" in out

    code, out, _ = cli_run(capsys, "report", "--output-dir", str(reports))
    assert code == 0
    html_files = list(reports.glob("*.html"))
    assert len(html_files) == 1 and "beach-original.jpg" in html_files[0].read_text(encoding="utf-8")

    code, out, _ = cli_run(capsys, "create-albums", "--output-dir", str(albums))
    assert code == 0 and "PLAN (nothing created yet)" in out
    assert not albums.exists() or not any(albums.iterdir())
    assert len(list(photos.iterdir())) == 11          # the originals are untouched


SHOTS_SCRIPT = SCRIPT.parent / "make_demo_screenshots.py"


def load_shots_script():
    spec = importlib.util.spec_from_file_location("make_demo_screenshots", SHOTS_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_demo_screenshots_script_refuses_a_folder_that_is_not_empty(tmp_path, capsys):
    (tmp_path / "x.txt").write_text("hi")
    assert load_shots_script().main([str(tmp_path)]) == 1
    assert "not empty" in capsys.readouterr().err


def test_demo_screenshots_end_to_end_crops_only_the_approved_screenshots(tmp_path, capsys):
    import hashlib
    from PIL import Image

    shots, crops = tmp_path / "shots", tmp_path / "crops"
    made = load_shots_script().make(shots)
    assert len(made) == 6
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in made}

    assert cli_run(capsys, "scan", str(shots))[0] == 0
    code, out, _ = cli_run(capsys, "find-screenshots", str(shots))
    assert code == 0 and "4 look like screenshots" in out
    assert "Proposed crops for 3 (2 with clear edges, 1 to check)" in out

    code, out, _ = cli_run(capsys, "approve", "--all-sure")
    assert code == 0 and "2 approved" in out

    code, out, _ = cli_run(capsys, "crop", "--output-dir", str(crops))          # dry run
    assert code == 0 and "PLAN (nothing written yet)" in out
    assert not crops.exists() or not any(crops.iterdir())

    code, out, _ = cli_run(capsys, "crop", "--output-dir", str(crops), "--yes")
    assert code == 0 and "Wrote 2 file(s)" in out
    names = sorted(p.name for p in crops.iterdir())
    assert names == ["Screenshot_2026-01-05-quote-cropped.jpg", "Screenshot_2026-01-06-meme-cropped.jpg"]
    for p in crops.iterdir():
        with Image.open(p) as img:
            assert img.size == (720, 898)

    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in shots.iterdir()} == before   # originals untouched


def test_demo_photos_can_include_a_turned_copy_that_only_the_rotation_search_pairs(tmp_path, capsys):
    photos = tmp_path / "photos"
    made = load_script().make(photos, with_turned_copy=True)
    assert len(made) == 12 and (photos / "single-1-turned.jpg").is_file()
    assert len(load_script().make(tmp_path / "plain")) == 11               # the default is unchanged

    assert cli_run(capsys, "scan", str(photos))[0] == 0
    code, out, _ = cli_run(capsys, "find", "--mode", "similar")
    assert code == 0 and "2 group(s)" in out and "single-1-turned" not in out
    code, out, _ = cli_run(capsys, "find", "--mode", "similar", "--rotations")
    assert code == 0 and "3 group(s)" in out and "turn 90 degrees counter-clockwise to match" in out