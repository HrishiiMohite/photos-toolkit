"""R8: the Best photos step in the web page and its API."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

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
    job_id, end = response.json()["job_id"], time.time() + 120
    while time.time() < end:
        job = web.get(f"/api/jobs/{job_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.1)
    raise AssertionError("job did not finish")


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "trip"
    root.mkdir()
    for seed in (1, 2, 3):
        make_base_image(seed).resize((900, 700)).save(root / f"p{seed}.jpg", quality=92)
    return root


def test_page_has_the_best_step():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for needle in ('id="p-best"', 'data-panel="best"', 'id="bestgo"', "/api/best?", "/api/best-videos?", "copy-best"):
        assert needle in html
    assert '"best"' in html.split("const PANELS")[1].split("\n")[0]


def test_measure_list_with_pictures_and_copy(web, folder, tmp_path):
    assert run(web, "scan", folder=str(folder))["status"] == "done"
    assert run(web, "rank", folder=str(folder))["status"] == "done"
    best = web.get("/api/best", params={"folder": str(folder), "goal": "keep_memories"}).json()
    assert best["total"] == 3 and len(best["photos"]) == 3
    assert all(p["thumbnail"].startswith("data:image/") for p in best["photos"])
    scores = [p["score"] for p in best["photos"]]
    assert scores == sorted(scores, reverse=True)
    worst = web.get("/api/best", params={"folder": str(folder), "order": "worst"}).json()
    assert [p["score"] for p in worst["photos"]] == sorted(p["score"] for p in worst["photos"])
    page = web.get("/api/best", params={"folder": str(folder), "offset": 2, "limit": 24}).json()
    assert page["shown"] == 1
    out = tmp_path / "picks"
    plan = run(web, "copy-best", folder=str(folder), top=2, output_dir=str(out), no_measure=True)
    assert plan["status"] == "done" and plan["data"]["dry_run"] is True and not out.exists()
    done = run(web, "copy-best", folder=str(folder), top=2, output_dir=str(out), no_measure=True, yes=True)
    assert done["data"]["copied"] == 2 and len(list(out.glob("00*_*.jpg"))) == 2
    assert len(list(folder.glob("*.jpg"))) == 3


def test_best_api_checks_the_request(web):
    assert web.get("/api/best", headers={"Host": "evil.example"}).status_code == 403
    r = web.get("/api/best", params={"folder": "/definitely/not/scanned"})
    assert r.status_code == 400 and "error" in r.json()


def test_videos_are_ranked_through_the_api(web, tmp_path):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    root = tmp_path / "clips"
    root.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10:duration=3",
                    "-pix_fmt", "yuv420p", str(root / "a.mp4")], check=True)
    assert run(web, "rank-videos", paths=[str(root)])["status"] == "done"
    d = web.get("/api/best-videos", params={"folder": str(root)}).json()
    assert d["total"] == 1 and d["videos"][0]["name"] == "a.mp4" and 0 <= d["videos"][0]["score"] <= 100
    plan = run(web, "copy-best-videos", paths=[str(root)], top=1, output_dir=str(tmp_path / "v"), no_measure=True)
    assert plan["status"] == "done" and plan["data"]["dry_run"] is True
