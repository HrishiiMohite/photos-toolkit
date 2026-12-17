"""R7: the learned "looks good" score. The CLIP model is replaced by a stand-in that answers by picture width; the head-file
reader is tested on files built by hand in PyTorch's format. `aesthetic-check` is how you test your own real files."""
from __future__ import annotations

import json
import pickle
import struct
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from photos_toolkit_mcp_client.commands import BY_NAME, build_arguments
from photos_toolkit_mcp_client.formatting import format_result
from photos_toolkit_mcp_server.core import aesthetic as runtime
from photos_toolkit_mcp_server.features.library.scanner import run_scan
from photos_toolkit_mcp_server.features.rank import goals, scoring, service
from photos_toolkit_mcp_server.features.rank.service import RankError

from test_rank_technical import detailed

# ---- a weights file shaped like PyTorch's .pth (zip + pickle), built without PyTorch ------------------------------------


def _s(text: str) -> bytes:
    raw = text.encode()
    return b"X" + struct.pack("<I", len(raw)) + raw


def _i(n: int) -> bytes:
    return b"K" + bytes([n]) if n < 256 else b"M" + struct.pack("<H", n)


def _tensor(key: str, shape: tuple, stride: tuple, numel: int) -> bytes:
    storage = b"(" + _s("storage") + b"ctorch\nFloatStorage\n" + _s(key) + _s("cpu") + _i(numel) + b"tQ"
    dims = lambda t: b"".join(_i(v) for v in t) + (b"\x85" if len(t) == 1 else b"\x86")        # noqa: E731
    return (b"ctorch._utils\n_rebuild_tensor_v2\n(" + storage + _i(0) + dims(shape) + dims(stride) + b"\x89"
            + b"ccollections\nOrderedDict\n)R" + b"tR")


def torch_style_pth(path: Path, weight: np.ndarray, bias: float, extra: bytes = b"") -> Path:
    pkl = (b"\x80\x02ccollections\nOrderedDict\n)R(" + _s("weight") + _tensor("0", (1, len(weight)), (len(weight), 1), len(weight))
           + _s("bias") + _tensor("1", (1,), (1,), 1) + b"u" + extra + b".")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("archive/data.pkl", pkl)
        z.writestr("archive/data/0", np.asarray(weight, dtype="<f4").tobytes())
        z.writestr("archive/data/1", np.asarray([bias], dtype="<f4").tobytes())
        z.writestr("archive/version", b"3\n")
    return path


WEIGHT = np.linspace(-1, 1, 512).astype(np.float32)


def test_head_reads_pth_npz_and_json_the_same(tmp_path):
    pth = runtime.load_head(torch_style_pth(tmp_path / "h.pth", WEIGHT, 3.25))
    np.savez(tmp_path / "h.npz", weight=WEIGHT, bias=np.float32(3.25))
    (tmp_path / "h.json").write_text(json.dumps({"weight": WEIGHT.tolist(), "bias": 3.25}))
    for other in (runtime.load_head(tmp_path / "h.npz"), runtime.load_head(tmp_path / "h.json")):
        assert np.allclose(other.weight, pth.weight) and other.bias == pytest.approx(pth.bias) and other.dim == 512
    assert pth.bias == pytest.approx(3.25) and np.allclose(pth.weight, WEIGHT)
    unit = np.zeros((1, 512), dtype=np.float32)
    unit[0, 511] = 1.0
    assert runtime.AestheticHead(pth.weight, pth.bias, "k").score(unit)[0] == pytest.approx(1.0 + 3.25)
    other_file = torch_style_pth(tmp_path / "other.pth", WEIGHT * 2, 3.25)
    assert runtime.load_head(other_file).key != pth.key


def test_a_weights_file_cannot_run_code(tmp_path):
    marker = tmp_path / "pwned.txt"

    class Evil:
        def __reduce__(self):
            import os
            return os.system, (f"echo hacked > {marker}",)

    path = tmp_path / "evil.pth"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("archive/data.pkl", pickle.dumps({"weight": Evil()}))
    with pytest.raises(runtime.AestheticError, match="could not be read safely"):
        runtime.load_head(path)
    assert not marker.exists()


def test_bad_head_files_are_explained(tmp_path):
    with pytest.raises(runtime.AestheticError, match="no aesthetic head file"):
        runtime.load_head(tmp_path / "missing.pth")
    (tmp_path / "x.txt").write_text("hi")
    with pytest.raises(runtime.AestheticError, match=".pth, .npz or .json"):
        runtime.load_head(tmp_path / "x.txt")
    (tmp_path / "plain.pth").write_bytes(b"not a zip at all")
    with pytest.raises(runtime.AestheticError, match="uvx --with torch"):
        runtime.load_head(tmp_path / "plain.pth")
    np.savez(tmp_path / "mlp.npz", **{"a.weight": np.ones((8, 512)), "b.weight": np.ones((1, 8))})
    with pytest.raises(runtime.AestheticError, match="single linear-layer"):
        runtime.load_head(tmp_path / "mlp.npz")
    np.savez(tmp_path / "tiny.npz", weight=np.ones(3), bias=0.0)
    with pytest.raises(runtime.AestheticError, match="one row of weights"):
        runtime.load_head(tmp_path / "tiny.npz")


def test_head_and_clip_model_must_match():
    head = runtime.AestheticHead(np.ones(768, dtype=np.float32), 0.0, "h")
    with pytest.raises(runtime.AestheticError, match="768 numbers.*512"):
        runtime.AestheticBackend(SimpleNamespace(dim=512, key="m"), head)


# ---- scoring ------------------------------------------------------------------------------------------------------------

def test_aesthetic_score_mapping_and_relative_blend():
    assert scoring.aesthetic_score(scoring.AES_LOW - 1) == 0 and scoring.aesthetic_score(scoring.AES_HIGH + 1) == 100
    assert scoring.aesthetic_score(5.5) == pytest.approx(50)
    crowd = [4 + i * 0.1 for i in range(30)]
    assert scoring.aesthetic_score(6.9, crowd) > scoring.aesthetic_score(4.2, crowd) + 40      # judged against the folder
    assert scoring.aesthetic_score(5.5, crowd[:5]) == pytest.approx(50)                          # too few photos: absolute only


def test_without_a_learned_score_the_share_goes_to_composition():
    post = goals.resolve_goal("post_online").mix
    same_as_before = scoring.combined_score(70, 60, None, post, 80, None, None)
    old_mix = {"technical": 30, "composition": 40, "cropfit": 10, "people": 0}
    assert same_as_before == scoring.combined_score(70, 60, None, old_mix, 80, None, None)
    assert scoring.combined_score(70, 60, None, post, 80, None, 100) > same_as_before
    for name in ("post_online", "keep_memories"):
        mix = goals.resolve_goal(name).mix
        assert sum(mix.values()) == pytest.approx(100, abs=0.2) and "aesthetic" in mix
    assert goals.resolve_goal(weights={"aesthetic": 1}).mix == {"aesthetic": 100.0}


# ---- ranking with the (stand-in) model ----------------------------------------------------------------------------------

RAW_BY_WIDTH = {600: 6.8, 601: 4.3, 602: 5.5}


class FakeAes:
    def __init__(self, key="k1"):
        self.key = key
        self.calls = 0
        self.model = SimpleNamespace(path=Path("clip-image.onnx"), dim=512, key="m")

    def raw_score(self, image):
        self.calls += 1
        return RAW_BY_WIDTH[image.size[0]]


@pytest.fixture
def folder(tmp_path, ctx):
    path = tmp_path / "set"
    path.mkdir()
    for width in RAW_BY_WIDTH:
        detailed(5).resize((width, 450)).save(path / f"w{width}.jpg", quality=92)
    run_scan(ctx, str(path))
    return path


@pytest.fixture
def fake_models(monkeypatch):
    state = SimpleNamespace(backend=FakeAes("k1"))
    monkeypatch.setattr(runtime, "availability", lambda settings: (True, "ok"))
    monkeypatch.setattr(runtime, "current_key", lambda settings: state.backend.key)
    monkeypatch.setattr(runtime, "load_backend", lambda settings: state.backend)
    return state


def test_learned_score_changes_the_ranking_and_shows_in_reasons(ctx, folder, fake_models):
    result = service.analyze_photos(ctx, str(folder))
    assert result.analyzed == 3 and fake_models.backend.calls == 3
    by = {p.name: p for p in service.best_photos(ctx, str(folder)).photos}
    assert by["w600.jpg"].aesthetic_score > by["w601.jpg"].aesthetic_score + 60
    assert "The learned aesthetic score rates it highly." in by["w600.jpg"].reasons
    assert "The learned aesthetic score rates it low." in by["w601.jpg"].reasons
    only = {p.name: p for p in service.score_photos(ctx, str(folder), weights={"aesthetic": 1})[0]}
    assert only["w600.jpg"].score == only["w600.jpg"].aesthetic_score


def test_adding_or_changing_the_model_recomputes_only_that_layer(ctx, folder, monkeypatch, fake_models):
    monkeypatch.setattr(runtime, "availability", lambda settings: (False, "No head."))
    first = service.analyze_photos(ctx, str(folder))
    assert first.analyzed == 3 and any("learned" in n and "not used" in n for n in first.notes)
    monkeypatch.setattr(runtime, "availability", lambda settings: (True, "ok"))
    assert service.analyze_photos(ctx, str(folder)).analyzed == 3 and fake_models.backend.calls == 3
    assert service.analyze_photos(ctx, str(folder)).cached == 3 and fake_models.backend.calls == 3
    with ctx.db.session() as conn:
        counts = {r["layer"]: r["n"] for r in conn.execute("SELECT layer, COUNT(*) n FROM photo_quality GROUP BY layer")}
    assert counts == {"technical": 3, "composition": 3, "utility": 3, "aesthetic": 3}
    fake_models.backend = FakeAes("k2")                                       # a different model file is put in place
    old = service.score_photos(ctx, str(folder))[0]
    assert all(p.aesthetic_score is None for p in old)                         # scores from the old files are not used
    again = service.analyze_photos(ctx, str(folder))
    assert again.analyzed == 3 and fake_models.backend.calls == 3 and again.cached == 0
    assert all(p.aesthetic_score is not None for p in service.score_photos(ctx, str(folder))[0])
    with ctx.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM photo_quality").fetchone()[0] == 12


def test_scores_from_another_model_are_not_used(ctx, folder, fake_models):
    service.analyze_photos(ctx, str(folder))
    fake_models.backend = FakeAes("other")
    assert all(p.aesthetic_score is None for p in service.score_photos(ctx, str(folder))[0])


def test_off_and_required(ctx, folder, fake_models, monkeypatch):
    off = service.analyze_photos(ctx, str(folder), aesthetic=False)
    assert fake_models.backend.calls == 0 and any("it is off" in n for n in off.notes)
    monkeypatch.setattr(runtime, "availability", lambda settings: (False, "There is no aesthetic head file at X."))
    with pytest.raises(RankError, match="no aesthetic head file"):
        service.analyze_photos(ctx, str(folder), aesthetic=True)


def test_everything_still_works_without_the_files(ctx, folder):
    result = service.best_photos(ctx, str(folder))
    assert result.measured == 3 and all(p.aesthetic_score is None for p in result.photos)


def test_check_aesthetic(ctx, folder, fake_models, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(runtime, "availability", lambda settings: (False, "There is no CLIP model file at Z (see docs/CLIP.md)."))
        bad = service.check_aesthetic(ctx)
        assert not bad.works and "CLIP model file" in bad.detail and "Not ready" in format_result("aesthetic-check", bad.model_dump())
    good = service.check_aesthetic(ctx, str(folder / "w600.jpg"))
    assert good.works and good.raw_score == 6.8 and good.score == pytest.approx(scoring.aesthetic_score(6.8))
    text = format_result("aesthetic-check", good.model_dump())
    assert text.startswith("OK:") and "raw score 6.80" in text
    with pytest.raises(RankError, match="not a file"):
        service.check_aesthetic(ctx, str(folder / "nope.jpg"))


def test_real_availability_explains_what_is_missing(ctx):
    ready, why = runtime.availability(ctx.settings)
    assert not ready and ("onnxruntime" in why or "CLIP model file" in why)
    assert runtime.current_key(ctx.settings) is None


def test_commands():
    assert build_arguments(BY_NAME["rank"], {"no_aesthetic": True})["aesthetic"] is False
    assert build_arguments(BY_NAME["rank"], {"aesthetic": True})["aesthetic"] is True
    assert "aesthetic" not in build_arguments(BY_NAME["rank"], {})
    assert BY_NAME["aesthetic-check"].tool == "rank_check_aesthetic"
    assert build_arguments(BY_NAME["best"], {"weights": "aesthetic=2,technical=1"})["weights"] == {"aesthetic": 2.0, "technical": 1.0}


# The test fixtures in conftest.py clear PHOTOS_TOOLKIT_CLIP_MODEL for every test, so the real value is read here,
# when this file is loaded, and handed to the test explicitly.
REAL_CLIP = __import__("os").environ.get("PHOTOS_TOOLKIT_CLIP_MODEL")
REAL_HEAD = __import__("os").environ.get("PHOTOS_TOOLKIT_AESTHETIC_MODEL")


@pytest.mark.skipif(not (REAL_CLIP and REAL_HEAD),
                    reason="set PHOTOS_TOOLKIT_CLIP_MODEL and PHOTOS_TOOLKIT_AESTHETIC_MODEL to test your real files")
def test_your_real_files_load_and_score_a_picture(monkeypatch):
    from PIL import Image
    from photos_toolkit_mcp_server.core.config import Settings
    monkeypatch.setenv("PHOTOS_TOOLKIT_CLIP_MODEL", REAL_CLIP)
    monkeypatch.setenv("PHOTOS_TOOLKIT_AESTHETIC_MODEL", REAL_HEAD)
    backend = runtime.load_backend(Settings.from_env())
    raw = backend.raw_score(Image.fromarray((np.random.default_rng(1).random((300, 400, 3)) * 255).astype("uint8")))
    assert np.isfinite(raw) and -5 < raw < 20
