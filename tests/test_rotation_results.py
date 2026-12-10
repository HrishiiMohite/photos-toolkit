"""P3: turned copies are marked in the report, the CSV and JSON, the web page, the prompt and the guides."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import time
from pathlib import Path

import pytest
from conftest import make_base_image
from fastapi.testclient import TestClient
from PIL import Image

from photos_toolkit_mcp_server.server import create_server
from photos_toolkit_user.app import create_app

H = {"X-Photos-Toolkit": "1"}


@pytest.fixture
def folder(tmp_path):
    out = tmp_path / "photos"
    out.mkdir()
    base = make_base_image(seed=31)
    base.save(out / "upright.png")
    base.transpose(Image.Transpose.ROTATE_90).save(out / "turned.png")
    make_base_image(seed=32).save(out / "alone.png")
    return out


@pytest.fixture
def server(folder):
    srv = create_server()
    asyncio.run(srv.call_tool("library_scan_folder", {"path": str(folder)}))
    return srv


def call(server, name, args):
    return asyncio.run(server.call_tool(name, args)).structured_content


def export(server, tmp_path, fmt):
    out = call(server, "reports_export", {"format": fmt, "output_dir": str(tmp_path / f"r-{fmt}")})
    return Path(out["path"]).read_text(encoding="utf-8")


def test_report_shows_the_turned_copy_in_html_csv_and_json(server, tmp_path):
    call(server, "match_find_groups", {"mode": "similar", "rotations": True})
    html = export(server, tmp_path, "html")
    assert "turned copy" in html and "counter-clockwise to match the keeper" in html
    assert "also looked for copies that were turned" in html

    rows = list(csv.DictReader(io.StringIO(export(server, tmp_path, "csv"))))
    assert sorted(r["turn_degrees_to_match"] for r in rows) == ["0", "270"] or \
        sorted(r["turn_degrees_to_match"] for r in rows) == ["0", "90"]

    doc = json.loads(export(server, tmp_path, "json"))
    assert doc["search"]["rotations"] is True
    assert sorted(m["rotation_degrees"] for m in doc["groups"][0]["members"]) in ([0, 90], [0, 270])


def test_a_normal_report_has_no_turn_marks(server, tmp_path):
    call(server, "match_find_groups", {"mode": "similar"})              # finds nothing: no groups to mark
    html = export(server, tmp_path, "html")
    assert "turned copy" not in html and "also looked for copies that were turned" not in html
    assert json.loads(export(server, tmp_path, "json"))["search"]["rotations"] is False


def test_preview_and_the_command_line_text_name_the_turn(server, capsys):
    from photos_toolkit_mcp_client.formatting import format_result

    found = call(server, "match_find_groups", {"mode": "similar", "rotations": True})
    gid = found["groups"][0]["group_id"]
    preview = call(server, "match_preview_group", {"group_id": gid})
    assert "counter-clockwise to match" in format_result("preview", preview)


def test_the_review_prompt_explains_rotation_searches(server):
    prompts = {p.name: p for p in asyncio.run(server.list_prompts())}
    text = asyncio.run(server.get_prompt("match_review_groups", {}))
    body = " ".join(m.content.text for m in text.messages)
    assert "rotations=true" in body and "library_rehash_photos" in body and "rotation_degrees" in body
    assert "match_review_groups" in prompts


# ---------------- the web page ----------------

@pytest.fixture
def web():
    with TestClient(create_app(port=8765, extra_allowed_hosts={"testserver"})) as client:
        yield client


def run(web, command, **args):
    response = web.post("/api/run", json={"command": command, "args": args}, headers=H)
    assert response.status_code == 202, response.text
    end = time.time() + 60
    while time.time() < end:
        job = web.get(f"/api/jobs/{response.json()['job_id']}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_the_page_has_the_checkbox_and_shows_turned_members(web):
    html = web.get("/").text
    assert 'id="rotations" type="checkbox"' in html
    assert 'rotations: $("rotations").checked' in html
    assert "counter-clockwise to match the keeper" in html
    assert ".innerHTML" not in html and "eval(" not in html


def test_the_page_flow_finds_turned_copies_over_http(web, folder):
    assert run(web, "scan", folder=str(folder))["status"] == "done"
    plain = run(web, "find", mode="similar", max_groups=1)
    assert plain["data"]["groups_total"] == 0
    turned = run(web, "find", mode="similar", max_groups=1, rotations=True)
    assert turned["data"]["groups_total"] == 1 and turned["data"]["rotations"] is True
    group = web.get("/api/groups?offset=0&limit=10").json()["groups"][0]
    assert group["has_rotated_members"] and any(m["rotation_degrees"] for m in group["members"])
    typed = web.post("/api/command", json={"line": "find --mode similar --rotations"}, headers=H)
    assert typed.status_code == 202


def test_rehash_is_available_in_the_page_command_box(web):
    names = {c["name"] for c in web.get("/api/info").json()["commands"]}
    assert "rehash" in names