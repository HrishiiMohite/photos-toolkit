"""F1: the 'Fix photos' panel and converting through the web API."""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photos_toolkit_user.app import STATIC_DIR, create_app

from conftest import make_base_image

H = {"X-Photos-Toolkit": "1"}


@pytest.fixture
def web():
    with TestClient(create_app(port=8765, extra_allowed_hosts={"testserver"})) as client:
        yield client


def finish(web, job_id: str) -> dict:
    end = time.time() + 60
    while time.time() < end:
        job = web.get(f"/api/jobs/{job_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def run(web, command: str, **args) -> dict:
    response = web.post("/api/run", json={"command": command, "args": args}, headers=H)
    assert response.status_code == 202, response.text
    return finish(web, response.json()["job_id"])


def test_page_has_the_fix_panel():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'data-panel="fix"' in html and 'id="p-fix"' in html and 'id="h-fix"' in html
    for field in ("fixfolder", "fixdir"):
        assert f'data-for="{field}"' in html
    for needed in ('id="cvplan"', 'id="cvgo"', 'class="cvfrom"', 'id="cvto"', 'id="cvquality"'):
        assert needed in html
    assert 'id="cvgo" class="secondary" disabled' in html          # cannot write before a preview


def test_preview_then_convert_through_the_api(web, tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_base_image(1).resize((320, 240)).save(photos / "a.png")
    make_base_image(2).resize((320, 240)).save(photos / "b.webp")
    assert run(web, "scan", folder=str(photos))["status"] == "done"
    out = tmp_path / "out"

    plan = run(web, "convert", **{"from": "png,webp"}, to="jpeg", quality=90, output_dir=str(out))
    assert plan["status"] == "done" and plan["data"]["dry_run"] is True
    assert [i["status"] for i in plan["data"]["items"]] == ["new", "new"] and not out.exists()
    assert plan["text"].startswith("PLAN (nothing written yet)")

    done = run(web, "convert", **{"from": "png,webp"}, to="jpeg", quality=90, output_dir=str(out), yes=True)
    assert done["data"]["written"] == 2 and done["data"]["dry_run"] is False
    assert sorted(p.name for p in out.iterdir()) == ["a.jpg", "b.jpg"]
    with Image.open(out / "a.jpg") as img:
        assert img.format == "JPEG"
