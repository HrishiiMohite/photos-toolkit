"""F2: the 'Turn photos' card and turning through the web API."""
from __future__ import annotations

import time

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


def test_page_has_the_turn_card():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for needed in ('id="turnshow"', 'id="turngrid"', 'id="turnplan"', 'id="turnstraight"', 'data-for="turnfolder"',
                   'data-for="turndir"', 'id="turngo" class="secondary" disabled'):
        assert needed in html
    assert ".innerHTML" not in html


def test_list_then_turn_through_the_api(web, tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    for i in range(3):
        make_base_image(i + 1).resize((320, 240)).save(photos / f"p{i}.jpg", quality=92)
    assert run(web, "scan", folder=str(photos))["status"] == "done"

    page = web.get("/api/photos", params={"folder": str(photos), "limit": 2}).json()
    assert page["total"] == 3 and page["shown"] == 2 and page["photos"][0]["thumbnail"].startswith("data:image/")
    assert web.get("/api/photos", params={"limit": 2}, headers={"Host": "evil.example"}).status_code == 403

    out = tmp_path / "out"
    first = page["photos"][0]["id"]
    plan = run(web, "rotate", turns=f"{first}:90", output_dir=str(out))
    assert plan["data"]["dry_run"] is True and not out.exists()
    done = run(web, "rotate", turns=f"{first}:90", output_dir=str(out), yes=True)
    assert done["data"]["written"] == 1
    with Image.open(next(out.iterdir())) as img:
        assert img.size == (240, 320)
