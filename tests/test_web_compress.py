"""C3: the Compress step in the web page and its API."""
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
    job_id, end = response.json()["job_id"], time.time() + 90
    while time.time() < end:
        job = web.get(f"/api/jobs/{job_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.1)
    raise AssertionError("job did not finish")


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "trip"
    (root / "day2").mkdir(parents=True)
    for i, folder in enumerate([root, root, root / "day2"]):
        make_base_image(i + 1).resize((900, 700)).save(folder / f"p{i}.jpg", quality=97)
    (root / "notes.txt").write_text("not media")
    return root


def test_page_has_the_compress_step():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for needed in ('data-panel="compress"', 'id="p-compress"', 'id="h-compress"', 'id="compaddfolder"', 'id="compaddfiles"',
                   'id="compplan"', 'id="compgo" class="secondary" disabled', 'id="compstop"', 'data-for="compdir"',
                   'name="compstrength"', 'id="pickerfiles"'):
        assert needed in html
    assert ".innerHTML" not in html and "eval(" not in html


def test_folder_picker_can_list_media_files(web, library):
    plain = web.get("/api/folders", params={"path": str(library)}).json()
    assert plain["files"] == [] and plain["photos_here"] == 2
    withfiles = web.get("/api/folders", params={"path": str(library), "files": "1"}).json()
    assert [f["name"] for f in withfiles["files"]] == ["p0.jpg", "p1.jpg"]
    assert all(f["kind"] == "photo" and f["size"] > 0 for f in withfiles["files"])
    assert "notes.txt" not in str(withfiles["files"])


def test_media_summary_counts_a_folder(web, library):
    deep = web.get("/api/media", params={"path": str(library)}).json()
    assert deep["photo_count"] == 3 and deep["video_count"] == 0
    flat = web.get("/api/media", params={"path": str(library), "recursive": "false"}).json()
    assert flat["photo_count"] == 2
    assert web.get("/api/media", params={"path": str(library)}, headers={"Host": "evil.example"}).status_code == 403
    assert web.get("/api/media", params={"path": str(library / "missing")}).status_code == 400


def test_estimate_then_compress_through_the_api(web, library, tmp_path):
    out = tmp_path / "small"
    args = dict(paths=[str(library)], preset="strong", output_dir=str(out))
    plan = run(web, "compress", **args)
    assert plan["status"] == "done" and plan["data"]["dry_run"] is True and not out.exists()
    assert plan["data"]["planned"] == 3
    done = run(web, "compress", yes=True, **args)
    assert done["data"]["written"] == 3 and done["data"]["result_bytes"] < done["data"]["source_bytes"]
    assert len(list(out.rglob("*.jpg"))) == 3
    assert (library / "p0.jpg").stat().st_size > 0  # the originals are still there


def test_no_subfolders_flag_reaches_the_tool(web, library, tmp_path):
    plan = run(web, "compress", paths=[str(library)], no_recursive=True, output_dir=str(tmp_path / "o"))
    assert plan["data"]["planned"] == 2


def test_stop_command_is_available_while_idle(web):
    job = run(web, "stop-compress")
    assert job["status"] == "done"


def test_web_shows_cannot_compress_when_nothing_would_shrink(web, library, tmp_path):
    plan = run(web, "compress", paths=[str(library)], min_saving=90, output_dir=str(tmp_path / "o"))
    d = plan["data"]
    assert d["cannot_compress"] and d["to_make"] == 0 and d["message"].startswith("Cannot compress")
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert "d.cannot_compress" in html and "d.to_make" in html
