"""R6: the people layer. The face model is replaced by a stand-in that answers by picture width, so these tests need
neither mediapipe nor a model file; `people-check` is how you test the real model on your own photo."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from photos_toolkit_mcp_client.commands import BY_NAME, build_arguments
from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.core import faces as face_runtime
from photos_toolkit_mcp_server.core.faces import Face
from photos_toolkit_mcp_server.features.library.scanner import run_scan
from photos_toolkit_mcp_server.features.rank import goals, scoring, service
from photos_toolkit_mcp_server.features.rank.service import RankError

from test_rank_technical import detailed

GOOD = Face((0.3, 0.2, 0.5, 0.5), blink=0.05, smile=0.6, jaw_open=0.1)
BLINK = Face((0.3, 0.2, 0.5, 0.5), blink=0.9, smile=0.1, jaw_open=0.1)
EDGE = Face((-0.05, 0.2, 0.15, 0.5), blink=0.05, smile=0.6, jaw_open=0.1)
FACES_BY_WIDTH = {600: [GOOD], 601: [BLINK], 602: [EDGE], 603: []}


class FakeBackend:
    def __init__(self):
        self.calls = 0

    def detect(self, rgb):
        self.calls += 1
        return list(FACES_BY_WIDTH.get(rgb.shape[1], []))


@pytest.fixture
def folder(tmp_path, ctx):
    path = tmp_path / "party"
    path.mkdir()
    for width in FACES_BY_WIDTH:
        detailed(5).resize((width, 450)).save(path / f"w{width}.jpg", quality=92)
    run_scan(ctx, str(path))
    return path


@pytest.fixture
def fake_model(monkeypatch):
    backend = FakeBackend()
    monkeypatch.setattr(face_runtime, "availability", lambda settings: (True, "ok"))
    monkeypatch.setattr(face_runtime, "load_backend", lambda path, max_faces=10: backend)
    return backend


def face(**kw):
    return {"box": [0.3, 0.2, 0.5, 0.5], "area": 0.06, "blink": 0.05, "smile": 0.1, "jaw": 0.1, **kw}


def test_open_eyes_and_smile_beat_closed_eyes_and_cut_off_faces():
    good = scoring.people_result({"faces": [face(smile=0.6)]})
    blink = scoring.people_result({"faces": [face(blink=0.9)]})
    edge = scoring.people_result({"faces": [face(box=[-0.05, 0.2, 0.15, 0.5])]})
    assert good[0] > blink[0] + 30 and good[0] > edge[0] + 10
    assert "eyes closed" in blink[1] and "face cut off" in edge[1] and "Smiling." in good[2]
    assert scoring.people_result({"faces": []})[0] is None


def test_one_closed_eye_pair_in_a_group_shows_and_bystanders_do_not_count():
    group = {"faces": [face(), face(), face(blink=0.95)]}
    score, flags, reasons, count = scoring.people_result(group)
    assert count == 3 and "eyes closed" in flags and "1 of 3 people" in " ".join(reasons)
    assert score < scoring.people_result({"faces": [face(), face(), face()]})[0] - 15
    far = {"faces": [face(), face(area=0.002, blink=0.95), face(area=0.01, blink=0.95)]}     # tiny and much smaller faces
    assert scoring.people_result(far)[3] == 1 and "eyes closed" not in scoring.people_result(far)[1]


def test_people_layer_is_added_to_ranking(ctx, folder, fake_model):
    result = service.analyze_photos(ctx, str(folder))
    assert result.analyzed == 4 and fake_model.calls == 4
    by = {p.name: p for p in service.best_photos(ctx, str(folder)).photos}
    assert by["w600.jpg"].people_score > by["w601.jpg"].people_score + 30 and "eyes closed" in by["w601.jpg"].flags
    assert "face cut off" in by["w602.jpg"].flags and by["w603.jpg"].people_score is None and by["w603.jpg"].faces == 0
    assert by["w600.jpg"].faces == 1
    # a photo without people is not punished: it is scored on the other groups alone
    no_people = goals.resolve_goal(weights={"technical": 30, "composition": 40, "cropfit": 10})
    plain = {p.name: p for p in service.score_photos(ctx, str(folder), weights={"technical": 30, "composition": 40, "cropfit": 10})[0]}
    assert by["w603.jpg"].score == plain["w603.jpg"].score and no_people.name == "custom"
    assert by["w601.jpg"].score < plain["w601.jpg"].score                           # closed eyes pull the score down


def test_people_goal_weights(ctx, folder, fake_model):
    service.analyze_photos(ctx, str(folder))
    only_people = {p.name: p for p in service.score_photos(ctx, str(folder), weights={"people": 1})[0]}
    assert only_people["w600.jpg"].score == only_people["w600.jpg"].people_score
    keep = {p.name: p for p in service.score_photos(ctx, str(folder), goal="keep_memories")[0]}
    post = {p.name: p for p in service.score_photos(ctx, str(folder), goal="post_online")[0]}
    assert keep["w601.jpg"].score != post["w601.jpg"].score
    for name in ("post_online", "keep_memories"):
        assert sum(goals.resolve_goal(name).mix.values()) == pytest.approx(100, abs=0.2) and "people" in goals.resolve_goal(name).mix


def test_people_can_be_added_later_without_measuring_the_rest_again(ctx, folder, monkeypatch):
    monkeypatch.setattr(face_runtime, "availability", lambda settings: (False, "No face model."))
    first = service.analyze_photos(ctx, str(folder))
    assert first.analyzed == 4 and any("People" in n and "not judged" in n for n in first.notes)
    backend = FakeBackend()
    monkeypatch.setattr(face_runtime, "availability", lambda settings: (True, "ok"))
    monkeypatch.setattr(face_runtime, "load_backend", lambda path, max_faces=10: backend)
    second = service.analyze_photos(ctx, str(folder))
    assert second.analyzed == 4 and backend.calls == 4
    with ctx.db.session() as conn:
        counts = {r["layer"]: r["n"] for r in conn.execute("SELECT layer, COUNT(*) n FROM photo_quality GROUP BY layer")}
    assert counts == {"technical": 4, "composition": 4, "utility": 4, "people": 4}
    assert service.analyze_photos(ctx, str(folder)).cached == 4 and backend.calls == 4


def test_people_off_and_people_required(ctx, folder, fake_model, monkeypatch):
    off = service.analyze_photos(ctx, str(folder), people=False)
    assert fake_model.calls == 0 and any("people layer is off" in n for n in off.notes)
    assert all(p.people_score is None for p in service.best_photos(ctx, str(folder), measure_first=False).photos)
    monkeypatch.setattr(face_runtime, "availability", lambda settings: (False, "There is no face model file at X."))
    with pytest.raises(RankError, match="no face model file"):
        service.analyze_photos(ctx, str(folder), people=True)


def test_without_the_model_everything_still_works(ctx, folder):
    assert not face_runtime.availability(ctx.settings)[0] or not ctx.settings.face_model_path.is_file()
    result = service.best_photos(ctx, str(folder))
    assert result.measured == 4 and all(p.people_score is None for p in result.photos)


def test_faces_from_a_mediapipe_result():
    point = lambda x, y: SimpleNamespace(x=x, y=y)                                          # noqa: E731
    cat = lambda name, score: SimpleNamespace(category_name=name, score=score)               # noqa: E731
    result = SimpleNamespace(
        face_landmarks=[[point(0.2, 0.1), point(0.4, 0.5), point(0.3, 0.3)]],
        face_blendshapes=[[cat("eyeBlinkLeft", 0.1), cat("eyeBlinkRight", 0.8), cat("mouthSmileLeft", 0.4),
                           cat("mouthSmileRight", 0.6), cat("jawOpen", 0.2)]])
    [one] = face_runtime.faces_from_result(result)
    assert one.box == (0.2, 0.1, 0.4, 0.5) and one.blink == 0.8 and one.smile == pytest.approx(0.5) and one.jaw_open == 0.2
    assert face_runtime.faces_from_result(SimpleNamespace(face_landmarks=[], face_blendshapes=[])) == []


def test_check_people_explains_what_is_missing(ctx):
    result = service.check_people(ctx)
    if not face_runtime.package_installed():
        assert "mediapipe" in result.detail
    else:
        assert not result.model_found and "face_landmarker.task" in result.detail
    assert result.works is False and result.model_source == "models folder (default name)"
    assert "Not ready" in format_result("people-check", result.model_dump())


def test_check_people_on_a_photo(ctx, folder, fake_model):
    result = service.check_people(ctx, str(folder / "w600.jpg"))
    assert result.works and len(result.faces) == 1 and result.faces[0]["smile"] == 0.6
    text = format_result("people-check", result.model_dump())
    assert text.startswith("OK:") and "face 1" in text and "smile 0.60" in text
    assert "no face" not in service.check_people(ctx, str(folder / "w603.jpg")).detail
    with pytest.raises(RankError, match="not a file"):
        service.check_people(ctx, str(folder / "nope.jpg"))


def test_commands(ctx):
    assert build_arguments(BY_NAME["rank"], {"no_people": True})["people"] is False
    assert build_arguments(BY_NAME["rank"], {"people": True})["people"] is True
    assert "people" not in build_arguments(BY_NAME["rank"], {})
    assert BY_NAME["people-check"].tool == "rank_check_people"
    assert build_arguments(BY_NAME["best"], {"weights": "people=1,technical=1"})["weights"] == {"people": 1.0, "technical": 1.0}


# conftest.py clears the environment variable for each test, so the real value is read once, when this file loads.
REAL_FACE = __import__("os").environ.get("PHOTOS_TOOLKIT_FACE_MODEL")


@pytest.mark.skipif(not (face_runtime.package_installed() and REAL_FACE),
                    reason="set PHOTOS_TOOLKIT_FACE_MODEL to a face_landmarker.task file (and install mediapipe) to test the real model")
def test_the_real_model_loads_and_runs():
    import os
    from pathlib import Path
    import numpy as np
    backend = face_runtime.load_backend(Path(REAL_FACE).expanduser())
    assert backend.detect(np.zeros((96, 96, 3), dtype=np.uint8)) == []
