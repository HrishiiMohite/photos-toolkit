"""A learned "does this look good" score: CLIP picture numbers run through a small aesthetic head.

The head (LAION's `sa_0_4_vit_b_32_linear.pth` for CLIP ViT-B/32) is ONE linear layer: 512 weights and a bias. It was trained on
photos that people rated, so `embedding . weights + bias` gives a score of roughly 1-10 (higher = people liked such pictures more).

Nothing here downloads anything. The head file is read WITHOUT PyTorch: .npz and .json are plain arrays, and a PyTorch .pth
file is opened with a locked-down reader that accepts only number arrays and refuses everything else.
"""
from __future__ import annotations

import hashlib
import json
import pickle
import threading
import zipfile
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from . import clip
from .config import Settings
from .platform import to_long_path

MIN_DIM, MAX_DIM = 16, 4096
KEY_SAMPLE = 1024 * 1024
CONVERT_HELP = (
    "If the .pth file cannot be read, convert it once with PyTorch (nothing is installed permanently):\n"
    "  uvx --with torch python -c \"import torch, numpy as np; s = torch.load('sa_0_4_vit_b_32_linear.pth', map_location='cpu'); "
    "np.savez('aesthetic-head.npz', weight=s['weight'].numpy().ravel(), bias=s['bias'].numpy().ravel())\"\n"
    "then point PHOTOS_TOOLKIT_AESTHETIC_MODEL at aesthetic-head.npz."
)
HEAD_HELP = ("Download the LAION aesthetic head for CLIP ViT-B/32 (sa_0_4_vit_b_32_linear.pth) yourself (see docs/AESTHETIC.md), then put it "
             "in the models folder as aesthetic-head.pth or set PHOTOS_TOOLKIT_AESTHETIC_MODEL to its full path.")


class AestheticError(Exception):
    """A problem with the aesthetic head or the model it needs. The message is written for the person."""


@dataclass(frozen=True)
class AestheticHead:
    weight: np.ndarray            # (dim,) float32
    bias: float
    key: str                      # fingerprint of the file

    @property
    def dim(self) -> int:
        return int(self.weight.shape[0])

    def score(self, embeddings: np.ndarray) -> np.ndarray:
        """Raw scores (one per row). Embeddings must already be scaled to length 1."""
        return np.asarray(embeddings, dtype=np.float32) @ self.weight + np.float32(self.bias)


# ---- reading a PyTorch .pth file without PyTorch -----------------------------------------------------------------------

_DTYPES = {"FloatStorage": np.float32, "DoubleStorage": np.float64, "HalfStorage": np.float16}


class _Storage:
    def __init__(self, name: str) -> None:
        self.dtype = np.dtype(_DTYPES[name])


def _rebuild_tensor(storage: np.ndarray, offset: int, size: tuple, stride: tuple, *_ignored: Any) -> np.ndarray:
    if not size:
        return np.array(storage[offset], dtype=np.float32)
    itemsize = storage.dtype.itemsize
    view = np.lib.stride_tricks.as_strided(storage[offset:], shape=tuple(size), strides=tuple(s * itemsize for s in stride))
    return np.array(view, dtype=np.float32)


class _SafeUnpickler(pickle.Unpickler):
    """Allows only: OrderedDict, PyTorch's tensor-rebuilding function and the float storage types. Everything else is refused."""

    def __init__(self, file, archive: zipfile.ZipFile, prefix: str) -> None:
        super().__init__(file)
        self._archive, self._prefix = archive, prefix

    def find_class(self, module: str, name: str):
        if (module, name) == ("collections", "OrderedDict"):
            return OrderedDict
        if module in ("torch._utils",) and name in ("_rebuild_tensor_v2", "_rebuild_tensor"):
            return _rebuild_tensor
        if module == "torch" and name in _DTYPES:
            return lambda _name=name: _Storage(_name)
        raise pickle.UnpicklingError(f"'{module}.{name}' is not allowed in a weights file")

    def persistent_load(self, pid):
        if not (isinstance(pid, tuple) and len(pid) >= 3 and pid[0] == "storage"):
            raise pickle.UnpicklingError("unexpected data in the weights file")
        kind, key = pid[1], str(pid[2])
        dtype = kind().dtype if callable(kind) else None
        if dtype is None:
            raise pickle.UnpicklingError("unknown number type in the weights file")
        return np.frombuffer(self._archive.read(f"{self._prefix}data/{key}"), dtype=dtype)


def read_torch_arrays(path: Path) -> dict[str, np.ndarray]:
    """{name: array} from a PyTorch .pth (zip format) file, never running code from it."""
    try:
        archive = zipfile.ZipFile(to_long_path(path))
    except zipfile.BadZipFile as exc:
        raise AestheticError(f"{path.name} is not in the PyTorch zip format this reader supports. " + CONVERT_HELP) from exc
    with archive:
        pkl = next((n for n in archive.namelist() if n.endswith("data.pkl")), None)
        if pkl is None:
            raise AestheticError(f"{path.name} does not look like a PyTorch weights file. " + CONVERT_HELP)
        try:
            with archive.open(pkl) as handle:
                data = _SafeUnpickler(handle, archive, pkl[: -len("data.pkl")]).load()
        except Exception as exc:
            raise AestheticError(f"{path.name} could not be read safely ({type(exc).__name__}: {str(exc)[:160]}). " + CONVERT_HELP) from exc
    if not isinstance(data, dict):
        raise AestheticError(f"{path.name} does not hold a plain set of weights. " + CONVERT_HELP)
    return {str(k): v for k, v in data.items() if isinstance(v, np.ndarray)}


def _from_arrays(arrays: dict[str, np.ndarray], name: str) -> tuple[np.ndarray, float]:
    weights = {k: v for k, v in arrays.items() if k.endswith("weight")}
    biases = {k: v for k, v in arrays.items() if k.endswith("bias")}
    if len(weights) != 1:
        raise AestheticError(f"{name} holds {len(weights)} weight layers. Only the single linear-layer heads are supported "
                             "(for ViT-B/32: sa_0_4_vit_b_32_linear.pth), not multi-layer (MLP) heads.")
    weight = np.asarray(next(iter(weights.values())), dtype=np.float32)
    if weight.ndim == 2 and weight.shape[0] == 1:
        weight = weight[0]
    if weight.ndim != 1 or not MIN_DIM <= weight.shape[0] <= MAX_DIM or not np.isfinite(weight).all():
        raise AestheticError(f"{name} does not hold one row of weights (found shape {list(weight.shape)}).")
    bias = float(np.asarray(next(iter(biases.values()))).ravel()[0]) if biases else 0.0
    if not np.isfinite(bias):
        raise AestheticError(f"{name} has an unusable bias value.")
    return weight, bias


def head_key(path: Path) -> str:
    size = path.stat().st_size
    digest = hashlib.sha256(str(size).encode())
    with open(to_long_path(path), "rb") as handle:
        digest.update(handle.read(KEY_SAMPLE))
    return digest.hexdigest()[:16]


def load_head(path: Path) -> AestheticHead:
    """Read the aesthetic head (.pth, .npz or .json). Raises AestheticError with a plain message."""
    if not path.exists():
        raise AestheticError(f"There is no aesthetic head file at {path}. " + HEAD_HELP)
    if not path.is_file() or path.stat().st_size == 0:
        raise AestheticError(f"{path} is not a usable file (empty, or a folder). " + HEAD_HELP)
    suffix = path.suffix.lower()
    try:
        if suffix == ".npz":
            with np.load(to_long_path(path), allow_pickle=False) as data:
                arrays = {k: np.asarray(data[k]) for k in data.files}
        elif suffix == ".json":
            raw = json.loads(Path(to_long_path(path)).read_text(encoding="utf-8"))
            arrays = {"weight": np.asarray(raw["weight"], dtype=np.float32), "bias": np.asarray(raw.get("bias", 0.0), dtype=np.float32)}
        elif suffix in (".pth", ".pt", ".bin"):
            arrays = read_torch_arrays(path)
        else:
            raise AestheticError(f"{path.name}: use a .pth, .npz or .json file.")
    except AestheticError:
        raise
    except Exception as exc:
        raise AestheticError(f"{path.name} could not be read ({type(exc).__name__}: {str(exc)[:160]}). " + CONVERT_HELP) from exc
    weight, bias = _from_arrays(arrays, path.name)
    return AestheticHead(weight=weight, bias=bias, key=head_key(path))


# ---- the two files working together ----------------------------------------------------------------------------------

def availability(settings: Settings) -> tuple[bool, str]:
    """(usable, one sentence). Cheap: does not load either model."""
    if clip.runtime_version() is None:
        return False, "onnxruntime is not installed (uv sync --extra clip)."
    if not settings.clip_model_path.is_file():
        return False, f"There is no CLIP model file at {settings.clip_model_path} (see docs/CLIP.md)."
    if not settings.aesthetic_head_path.is_file():
        return False, f"There is no aesthetic head file at {settings.aesthetic_head_path}. " + HEAD_HELP
    return True, "onnxruntime, the CLIP model and the aesthetic head are in place."


def current_key(settings: Settings) -> str | None:
    """Fingerprint of the CLIP file + head file now in place (None when not usable). Saved scores are valid only for this key."""
    if not availability(settings)[0]:
        return None
    try:
        return f"{clip.model_key(settings.clip_model_path)}+{head_key(settings.aesthetic_head_path)}"
    except OSError:
        return None


class AestheticBackend:
    def __init__(self, model: clip.ClipModel, head: AestheticHead) -> None:
        if model.dim != head.dim:
            raise AestheticError(f"The aesthetic head expects {head.dim} numbers per picture, but the CLIP model gives {model.dim}. "
                                 "Use the head made for the same CLIP model (ViT-B/32 with the ViT-B/32 head).")
        self.model, self.head = model, head
        self.key = f"{model.key}+{head.key}"
        self._lock = threading.Lock()

    def raw_score(self, image: Image.Image) -> float:
        with self._lock:
            embedding = self.model.embed([image])
        return float(self.head.score(embedding)[0])


def load_backend(settings: Settings) -> AestheticBackend:
    """Open the CLIP image model and the aesthetic head. Raises AestheticError with a plain message."""
    head = load_head(settings.aesthetic_head_path)
    try:
        model = clip.load_model(settings.clip_model_path)
    except clip.ClipError as exc:
        raise AestheticError(str(exc)) from exc
    return AestheticBackend(model, head)
