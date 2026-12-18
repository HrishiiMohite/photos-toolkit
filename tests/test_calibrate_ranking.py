"""R9: the calibration script runs end to end on made-up photos and writes its report."""
from __future__ import annotations

import csv
import importlib.util
import shutil
import sys
from pathlib import Path

import pytest
from PIL import ImageFilter

from test_rank_technical import detailed

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "calibrate_ranking.py"


def load_script():
    spec = importlib.util.spec_from_file_location("calibrate_ranking", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_helpers():
    m = load_script()
    assert m.percentile([1, 2, 3, 4, 5], 50) == 3 and m.percentile([], 50) is None
    rows = [(90, 2), (80, 2), (40, 0), (30, 0), (60, 1), (70, 1)]
    a = m.agreement(rows)
    assert a["pairs_right"] == 1.0 and a["good_in_top_third"] == 1.0 and a["bad_in_bottom_third"] == 1.0
    assert m.agreement([(1, 2), (2, 0)])["pairs_right"] == 0.0
    assert m.match_label({"a.jpg": 2}, "/x/y/a.jpg") == 2 and m.match_label({"a.jpg": 2}, "/x/ba.jpg") is None


def test_labels_can_come_from_good_ok_bad_folders(tmp_path):
    m = load_script()
    for name, files in {"good": ["a.jpg"], "ok": ["b.jpg"], "bad": ["c.jpg", "d.jpg"]}.items():
        (tmp_path / name).mkdir()
        for f in files:
            (tmp_path / name / f).write_bytes(b"x")
    assert m.read_labels(tmp_path) == {"a.jpg": 2, "b.jpg": 1, "c.jpg": 0, "d.jpg": 0}


def test_script_writes_a_report_and_checks_labels(tmp_path, monkeypatch):
    m = load_script()
    photos = tmp_path / "mine"
    photos.mkdir()
    for n in range(1, 5):
        detailed(n).save(photos / f"sharp{n}.jpg", quality=92)
    for n in range(5, 9):
        detailed(n).filter(ImageFilter.GaussianBlur(7)).save(photos / f"blurry{n}.jpg", quality=92)
    labels = tmp_path / "labels.csv"
    labels.write_text("file,label\n" + "".join(f"sharp{n}.jpg,good\n" for n in range(1, 5))
                      + "".join(f"blurry{n}.jpg,bad\n" for n in range(5, 9)), encoding="utf-8")
    out = tmp_path / "report"
    monkeypatch.setattr(sys, "argv", ["calibrate_ranking.py", str(photos), "--labels", str(labels), "--out", str(out), "--no-videos"])
    monkeypatch.setenv("PHOTOS_TOOLKIT_DATA_DIR", str(tmp_path / "ignored"))
    assert m.main() == 0
    rows = list(csv.DictReader((out / "photos.csv").open(encoding="utf-8")))
    assert len(rows) == 8 and {r["my_label"] for r in rows} == {"good", "bad"}
    text = (out / "summary.md").read_text(encoding="utf-8")
    assert "Ranking check on your photos" in text and "Agreement with your own labels" in text
    assert "pairs" in text and "100%" in text                      # sharp photos beat blurry ones in every pair
    assert len(list(photos.iterdir())) == 8                          # nothing was added to the photo folder


def test_script_refuses_a_report_folder_inside_the_photos(tmp_path, monkeypatch, capsys):
    m = load_script()
    photos = tmp_path / "mine"
    photos.mkdir()
    monkeypatch.setattr(sys, "argv", ["calibrate_ranking.py", str(photos), "--out", str(photos / "report")])
    assert m.main() == 2 and "separate" in capsys.readouterr().out


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")
def test_script_includes_videos(tmp_path, monkeypatch):
    import subprocess
    m = load_script()
    photos = tmp_path / "mine"
    photos.mkdir()
    detailed(1).save(photos / "a.jpg", quality=92)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10:duration=3",
                    "-pix_fmt", "yuv420p", str(photos / "v.mp4")], check=True)
    out = tmp_path / "report"
    monkeypatch.setattr(sys, "argv", ["calibrate_ranking.py", str(photos), "--out", str(out)])
    monkeypatch.setenv("PHOTOS_TOOLKIT_DATA_DIR", str(tmp_path / "ignored"))
    assert m.main() == 0
    assert (out / "videos.csv").exists() and "Camera shake" in (out / "summary.md").read_text(encoding="utf-8")
