"""W1: the folder browser behind the 'Browse...' buttons, and the page having no personal paths."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from photos_toolkit_user import folders
from photos_toolkit_user.app import STATIC_DIR, create_app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def web():
    with TestClient(create_app(port=8765, extra_allowed_hosts={"testserver"})) as client:
        yield client


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "Beta").mkdir()
    (tmp_path / "alpha").mkdir()
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "a.jpg").write_bytes(b"x")
    (tmp_path / "b.HEIC").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("x")
    return tmp_path


def test_lists_folders_only_sorted_without_hidden(tree):
    out = folders.list_folder(str(tree))
    assert [f["name"] for f in out["folders"]] == ["alpha", "Beta"]
    assert out["photos_here"] == 2
    assert out["parent"] == str(tree.resolve().parent)
    assert out["readable"] is True and out["note"] is None


def test_empty_means_home_and_relative_is_explained(monkeypatch, tree):
    monkeypatch.setattr(folders, "_home", lambda: tree)
    assert folders.list_folder("")["path"] == str(tree.resolve())
    out = folders.list_folder("some/relative")
    assert out["path"] == str(tree.resolve()) and "full path" in out["note"]


def test_missing_folder_falls_back_to_nearest_parent(tree):
    out = folders.list_folder(str(tree / "nope" / "deeper"))
    assert out["path"] == str(tree.resolve()) and "does not exist" in out["note"]


def test_a_file_path_shows_its_folder(tree):
    assert folders.list_folder(str(tree / "a.jpg"))["path"] == str(tree.resolve())


def test_root_has_no_parent():
    assert folders.list_folder(str(Path("/").resolve()))["parent"] is None


def test_places_lists_home(monkeypatch, tree):
    monkeypatch.setattr(folders, "_home", lambda: tree)
    assert folders.places()[0] == {"name": "Home", "path": str(tree)}


def test_endpoint_and_guard(web, tree):
    ok = web.get("/api/folders", params={"path": str(tree)})
    assert ok.status_code == 200 and ok.json()["photos_here"] == 2
    bad = web.get("/api/folders", params={"path": str(tree)}, headers={"Host": "evil.example"})
    assert bad.status_code == 403
    assert web.get("/api/folders", headers={"Origin": "http://evil.example"}).status_code == 403


def test_page_has_browse_for_every_folder_field():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for field in ("folder", "cropfolder", "cropdir", "albumdir", "repdir"):
        assert f'data-for="{field}"' in html
    assert '<dialog id="picker"' in html
    assert html.count('class="frame') >= 5


def test_no_personal_paths_anywhere():
    def visible(f: Path) -> bool:  # skip hidden folders such as .ipynb_checkpoints or .venv
        return not any(part.startswith(".") for part in f.relative_to(ROOT).parts)

    files = [f for f in list((ROOT / "src").rglob("*.py")) + list((ROOT / "src").rglob("*.html")) if visible(f)]
    files.append(ROOT / "docs" / "USER_GUIDE.md")
    assert files
    for f in files:
        assert "/Users/" not in f.read_text(encoding="utf-8"), f
