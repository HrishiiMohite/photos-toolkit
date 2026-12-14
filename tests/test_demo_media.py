"""C4: the demo-media script makes files the compressor can shrink."""
from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("make_demo_media", ROOT / "scripts" / "make_demo_media.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_demo_media_makes_photos_and_an_optional_video(tmp_path):
    made = _load().make(tmp_path / "demo")
    names = sorted(p.name for p in made)
    assert names[:2] == ["IMG_0001.jpg", "IMG_0002.jpg"] and "drawing.png" in names
    assert ("clip.mp4" in names) == bool(shutil.which("ffmpeg"))
    assert all(p.stat().st_size > 10_000 for p in made)


def test_demo_media_without_video(tmp_path):
    assert not any(p.suffix == ".mp4" for p in _load().make(tmp_path / "demo", with_video=False))
