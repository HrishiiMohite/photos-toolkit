"""E5: the 'Crop screenshots' card and its API (decisions are saved at once; nothing is written without confirm)."""
from __future__ import annotations

import base64
import hashlib
import io
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photos_toolkit_user.app import create_app

from screenshots import make_screenshot

H = {"X-Photos-Toolkit": "1"}


@pytest.fixture
def web():
    app = create_app(port=8765, extra_allowed_hosts={"testserver"})
    with TestClient(app) as client:
        yield client


@pytest.fixture
def phone(tmp_path):
    folder = tmp_path / "phone"
    folder.mkdir()
    make_screenshot("quote")[0].save(folder / "quote.jpg", quality=95)
    make_screenshot("photo", seed=5)[0].save(folder / "meme.jpg", quality=95)
    make_screenshot("story")[0].save(folder / "story.png")
    return folder


def finish(web, job_id: str, timeout: float = 60) -> dict:
    end = time.time() + timeout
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


@pytest.fixture
def found(web, phone):
    assert run(web, "scan", folder=str(phone))["status"] == "done"
    job = run(web, "find-screenshots", max_shown=1)
    assert job["status"] == "done" and job["data"]["proposals"] == 3
    return {p["name"]: p for p in web.get("/api/crops").json()["proposals"]}


def update(web, **body):
    return web.post("/api/crops/update", json=body, headers=H)


def snapshot(folder: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file()}


# ---------- the page ----------

def test_the_page_has_the_card_and_it_is_safe_by_default(web):
    html = web.get("/").text
    assert "Crop screenshots" in html and 'id="cropfind"' in html and 'id="croplist"' in html
    assert 'id="cropdry" type="checkbox" checked' in html                      # dry run is ON by default
    assert 'id="cropconfirm" class="secondary" disabled' in html               # and Confirm is disabled
    assert "Crop this screenshot" in html and "Fine-adjust the box" in html and "Use my box" in html
    assert "Approve all with clear edges" in html and 'id="cropdir"' in html
    for risky in (".innerHTML", ".outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert risky not in html.replace("// Build DOM nodes without innerHTML", ""), risky
    assert "https://" not in html and "src=\"http" not in html                   # nothing loaded from outside
    assert "cropped screenshots are new files" in html


# ---------- reading ----------

def test_before_any_search_the_list_explains_itself(web):
    response = web.get("/api/crops")
    assert response.status_code == 400 and "edit_find_screenshots" in response.json()["error"]


def test_the_list_pages_and_filters(web, found):
    everything = web.get("/api/crops").json()
    assert everything["total"] == 3 and everything["counts"]["proposed"] == 3
    assert everything["proposals"][0]["confidence"] == "check"
    assert web.get("/api/crops?confidence=sure").json()["total"] == 2
    assert web.get("/api/crops?limit=1&offset=1").json()["shown"] == 1
    assert web.get("/api/crops?limit=5000").json()["shown"] == 3                   # clamped, not an error
    assert web.get("/api/crops?status=nonsense").status_code == 400


def test_preview_gives_a_clean_picture_for_the_page_to_draw_on(web, found):
    quote = found["quote.jpg"]
    clean = web.get(f"/api/crops/{quote['proposal_id']}/preview").json()
    outlined = web.get(f"/api/crops/{quote['proposal_id']}/preview?outline=true").json()
    assert clean["box"] == quote["box"] and clean["before"].startswith("data:image/jpeg;base64,")
    assert clean["before"] != outlined["before"] and clean["after"] == outlined["after"]
    picture = Image.open(io.BytesIO(base64.b64decode(clean["before"].split(",", 1)[1])))
    assert max(picture.size) == 900


def test_preview_can_try_a_candidate_or_a_box_and_rejects_bad_input(web, found):
    story = found["story.png"]
    alt = web.get(f"/api/crops/{story['proposal_id']}/preview?candidate=2").json()
    assert alt["box"] != story["box"]
    mine = web.get(f"/api/crops/{story['proposal_id']}/preview?box=0,300,720,900").json()
    assert mine["box"] == [0, 300, 720, 900]
    assert web.get(f"/api/crops/{story['proposal_id']}/preview?box=1,2,x,4").status_code == 400
    assert web.get(f"/api/crops/{story['proposal_id']}/preview?box=0,0,9999,900").status_code == 400
    assert web.get("/api/crops/999999/preview").status_code == 400


# ---------- deciding ----------

def test_decisions_are_saved_at_once_and_cropping_still_needs_confirm(web, found, phone, tmp_path):
    before = snapshot(phone)
    approved = update(web, all_sure=True).json()
    assert {p["name"] for p in approved["updated"]} == {"quote.jpg", "meme.jpg"} and approved["counts"]["approved"] == 2
    story = found["story.png"]["proposal_id"]
    chosen = update(web, proposal_ids=[story], candidate=2, status="approved").json()["updated"][0]
    assert chosen["chosen"] == 1 and chosen["status"] == "approved"
    own = update(web, proposal_ids=[found["quote.jpg"]["proposal_id"]], box=[0, 250, 720, 1000]).json()["updated"][0]
    assert own["box"] == [0, 250, 720, 1000] and own["box_adjusted"] and own["status"] == "approved"
    assert update(web, proposal_ids=[story], status="rejected").json()["counts"]["rejected"] == 1
    assert update(web, proposal_ids=[story], status="proposed").json()["counts"]["proposed"] == 1
    assert not (tmp_path / "out").exists() and snapshot(phone) == before          # nothing written, nothing changed


def test_wrong_decisions_are_explained(web, found):
    assert "not found" in update(web, proposal_ids=[999999], status="approved").json()["error"]
    assert update(web, status="approved").status_code == 400
    assert update(web, proposal_ids=[1], status="applied").status_code == 400
    assert "sticks out" in update(web, proposal_ids=[found["quote.jpg"]["proposal_id"]], box=[0, 0, 5000, 100]).json()["error"]
    assert update(web, proposal_ids=[1], candidate=1, box=[0, 0, 100, 100]).status_code == 400


def test_decisions_need_the_safety_header_and_the_right_host(web, found):
    assert web.post("/api/crops/update", json={"all_sure": True}).status_code == 403
    assert web.post("/api/crops/update", json={"all_sure": True}, headers={**H, "Origin": "http://evil.example"}).status_code == 403
    assert web.get("/api/crops", headers={"Host": "evil.example"}).status_code == 403
    assert web.get("/api/crops").json()["counts"]["approved"] == 0                 # none of the refused calls changed anything


# ---------- writing ----------

def test_the_whole_flow_over_http(web, found, phone, tmp_path):
    before = snapshot(phone)
    update(web, all_sure=True)
    update(web, proposal_ids=[found["story.png"]["proposal_id"]], candidate=2, status="approved")
    target = tmp_path / "cropped copies"
    plan = run(web, "crop", output_dir=str(target))
    assert plan["status"] == "done" and plan["data"]["dry_run"] is True and plan["data"]["planned"] == 3
    assert "PLAN (nothing written yet)" in plan["text"] and not target.exists()
    done = run(web, "crop", output_dir=str(target), yes=True)
    assert done["status"] == "done" and done["data"]["written"] == 3 and len(list(target.iterdir())) == 3
    assert snapshot(phone) == before                                              # screenshots untouched
    after = web.get("/api/crops?status=applied").json()
    assert after["total"] == 3 and all(p["output_path"] for p in after["proposals"])
    assert update(web, proposal_ids=[found["quote.jpg"]["proposal_id"]], status="proposed").status_code == 400   # applied: locked
    again = run(web, "crop", output_dir=str(target))
    assert again["status"] == "error" and "Nothing is approved yet" in again["error"]


def test_the_output_folder_cannot_be_inside_the_scanned_photos(web, found, phone):
    update(web, all_sure=True)
    job = run(web, "crop", output_dir=str(phone / "crops"), yes=True)
    assert job["status"] == "error" and "inside a photo folder you scanned" in job["error"]
    assert not (phone / "crops").exists()


def test_the_command_box_also_understands_the_new_commands(web, found):
    response = web.post("/api/command", json={"line": "approve --all-sure"}, headers=H)
    job = finish(web, response.json()["job_id"])
    assert job["status"] == "done" and "Updated 2 proposal(s)" in job["text"]
    listing = finish(web, web.post("/api/command", json={"line": "proposals --status approved"}, headers=H).json()["job_id"])
    assert "id " in listing["text"] and "approved" in listing["text"]
    preview = finish(web, web.post("/api/command", json={"line": f"crop-preview {found['quote.jpg']['proposal_id']}"}, headers=H).json()["job_id"])
    assert preview["status"] == "done" and "data:image" not in str(preview["data"]) and "cuts away" in preview["text"]
