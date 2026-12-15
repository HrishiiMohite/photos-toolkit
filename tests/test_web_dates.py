"""F3: the 'Fix dates' card and fixing dates through the web API."""
from __future__ import annotations

import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photos_toolkit_mcp_server.core.imaging import read_exif_datetime
from photos_toolkit_user.app import STATIC_DIR, create_app

from conftest import make_base_image

H = {"X-Photos-Toolkit": "1"}


@pytest.fixture
def web():
    with TestClient(create_app(port=8765, extra_allowed_hosts={"testserver"})) as client:
        yield client


def run(web, command: str, **args) -> dict:
    response = web.post("/api/run", json={"command": command, "args": args}, headers=H)
    assert response.status_code == 202, response.text
    job_id, end = response.json()["job_id"], time.time() + 60
    while time.time() < end:
        job = web.get(f"/api/jobs/{job_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_page_has_the_dates_card():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for needed in ('id="datefind"', 'id="datelist"', 'id="dateplan"', 'id="datego" class="secondary" disabled',
                   'data-for="datefolder"', 'data-for="datedir"', 'id="datefiletime"'):
        assert needed in html
    assert ".innerHTML" not in html


def test_find_approve_preview_and_write(web, tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_base_image(1).resize((320, 240)).save(photos / "IMG_20240105_143022.jpg", quality=92)
    make_base_image(2).resize((320, 240)).save(photos / "IMG_0002.jpg", quality=92)
    assert run(web, "scan", folder=str(photos))["status"] == "done"

    found = run(web, "dates", folder=str(photos))["data"]
    assert [s["name"] for s in found["suggestions"]] == ["IMG_20240105_143022.jpg"]
    ident = found["suggestions"][0]["photo_id"]

    out = tmp_path / "fixed"
    plan = run(web, "fix-dates", dates=f"{ident}=2024-01-06 10:00:00", output_dir=str(out))
    assert plan["data"]["dry_run"] is True and not out.exists()
    done = run(web, "fix-dates", dates=f"{ident}=2024-01-06 10:00:00", output_dir=str(out), yes=True)
    assert done["data"]["written"] == 1
    assert read_exif_datetime(out / "IMG_20240105_143022.jpg").replace(tzinfo=None) == datetime(2024, 1, 6, 10, 0, 0)
    with Image.open(photos / "IMG_20240105_143022.jpg") as img:
        assert not img.getexif().get_ifd(0x8769).get(0x9003)          # the original still has no date


def test_a_bad_date_is_reported_not_crashed(web, tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_base_image(1).resize((320, 240)).save(photos / "a.jpg")
    run(web, "scan", folder=str(photos))
    ident = run(web, "dates", folder=str(photos), include_file_time=True)["data"]["suggestions"][0]["photo_id"]
    job = run(web, "fix-dates", dates=f"{ident}=tomorrow", output_dir=str(tmp_path / "o"))
    assert job["status"] == "error" and "not a date" in job["error"]
