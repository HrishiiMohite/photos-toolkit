"""Loading a CLIP image model (an .onnx file you downloaded yourself) and turning photos into embeddings.

An EMBEDDING is a list of numbers (for CLIP ViT-B/32: 512) that describes what a picture shows. Two photos
of the same scene have embeddings that point in nearly the same direction. We scale every embedding to length 1,
so the "cosine similarity" of two photos is simply the dot product of their embeddings (1.0 = same direction).

Nothing here downloads anything. `onnxruntime` (the optional `clip` extra) must be installed.
"""
from __future__ import annotations

import hashlib
import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .platform import to_long_path

DEFAULT_FILE_NAME = "clip-image.onnx"
DEFAULT_SIZE = 224
# What OpenAI's CLIP models were trained with (also used by the Hugging Face copies of them).
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
# Output names that hold the final, projected picture embedding, best first.
PREFERRED_OUTPUTS = ("image_embeds", "image_embedding", "image_features", "embeddings", "embedding", "output")
KEY_SAMPLE = 1024 * 1024


class ClipError(Exception):
    """A problem with the CLIP runtime or model file. The message is written for the person."""


@dataclass
class ClipModel:
    path: Path
    session: Any = field(repr=False)
    input_name: str = ""
    output_name: str = ""
    size: int = DEFAULT_SIZE
    fixed_batch: int | None = None      # a model exported for one picture at a time
    dim: int = 0
    key: str = ""                        # identifies this exact model file (changes if the file changes)
    runtime_version: str = ""
    notes: list[str] = field(default_factory=list)

    def embed(self, images: Sequence[Image.Image]) -> np.ndarray:
        """Embeddings (one row per image), each scaled to length 1."""
        if not images:
            return np.zeros((0, self.dim), dtype=np.float32)
        batch = np.stack([preprocess(img, self.size) for img in images])
        step = self.fixed_batch or len(batch)
        parts = []
        for start in range(0, len(batch), step):
            chunk = batch[start:start + step]
            out = self.session.run([self.output_name], {self.input_name: chunk})[0]
            parts.append(np.asarray(out, dtype=np.float32).reshape(len(chunk), -1))
        return normalize(np.concatenate(parts))


def normalize(vectors: np.ndarray) -> np.ndarray:
    """Scale each row to length 1 (a row of zeros stays zeros)."""
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return (vectors / np.where(norms == 0, 1, norms)).astype(np.float32)


def preprocess(img: Image.Image, size: int = DEFAULT_SIZE) -> np.ndarray:
    """CLIP's own recipe: shortest side to `size` (bicubic), centre crop `size` x `size`, normalise. Returns (3, size, size)."""
    img = img.convert("RGB")
    width, height = img.size
    scale = size / min(width, height)
    new_w, new_h = max(size, round(width * scale)), max(size, round(height * scale))
    img = img.resize((new_w, new_h), Image.Resampling.BICUBIC)
    left, top = (new_w - size) // 2, (new_h - size) // 2
    img = img.crop((left, top, left + size, top + size))
    arr = (np.asarray(img, dtype=np.float32) / 255.0 - MEAN) / STD
    return np.ascontiguousarray(arr.transpose(2, 0, 1))


def import_runtime():
    """Import onnxruntime, with a clear message when it is not installed."""
    try:
        import onnxruntime
    except ImportError as exc:
        raise ClipError(
            "CLIP matching needs the optional onnxruntime package, which is not installed. "
            "Install it with: uv sync --extra clip   (or: uv pip install onnxruntime)"
        ) from exc
    return onnxruntime


def model_key(path: Path) -> str:
    """A short fingerprint of the model file: its size plus its first and last megabyte."""
    size = path.stat().st_size
    digest = hashlib.sha256(str(size).encode())
    with open(to_long_path(path), "rb") as handle:
        digest.update(handle.read(KEY_SAMPLE))
        if size > KEY_SAMPLE:
            handle.seek(max(size - KEY_SAMPLE, KEY_SAMPLE))
            digest.update(handle.read(KEY_SAMPLE))
    return digest.hexdigest()[:16]


def _dimension(value: Any) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


def load_model(path: Path) -> ClipModel:
    """Open the model file, check that it is a CLIP image encoder, and test it with one blank picture."""
    runtime = import_runtime()
    if not path.exists():
        raise ClipError(
            f"There is no CLIP model file at {path}. Download a CLIP image encoder (.onnx), then either put it "
            f"there or set PHOTOS_TOOLKIT_CLIP_MODEL to its full path. See docs/CLIP.md."
        )
    if not path.is_file():
        raise ClipError(f"{path} is a folder, not a file. Point PHOTOS_TOOLKIT_CLIP_MODEL at the .onnx file itself.")
    if path.stat().st_size == 0:
        raise ClipError(f"The model file {path.name} is empty. The download probably failed: download it again.")

    options = runtime.SessionOptions()
    options.log_severity_level = 3          # only real errors, and never on stdout
    try:
        session = runtime.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
    except Exception as exc:
        raise ClipError(
            f"{path.name} could not be opened as an ONNX model ({type(exc).__name__}: {str(exc)[:200]}). "
            "The file may be damaged or only partly downloaded: download it again."
        ) from exc

    inputs = session.get_inputs()
    if len(inputs) != 1:
        names = ", ".join(i.name for i in inputs)
        hint = " It looks like the TEXT model: you need the IMAGE (vision) model." if any(
            "input_ids" in i.name or "attention" in i.name for i in inputs) else ""
        raise ClipError(f"{path.name} takes {len(inputs)} inputs ({names}), but a CLIP image encoder takes just one "
                        f"(the picture).{hint}")
    only = inputs[0]
    shape = list(only.shape)
    if len(shape) != 4 or _dimension(shape[1]) not in (3, None) or only.type != "tensor(float)":
        raise ClipError(
            f"{path.name} does not look like a CLIP image encoder. It must take one float picture of shape "
            f"[batch, 3, height, width], but its input '{only.name}' is {only.type} with shape {shape}. "
            "(A float16 model is not supported: use the normal or the quantized 'uint8'/'int8' file.)"
        )
    height, width = _dimension(shape[2]), _dimension(shape[3])
    if height is not None and width is not None and height != width:
        raise ClipError(f"{path.name} expects {width}x{height} pictures; only square inputs are supported.")
    size = height or width or DEFAULT_SIZE
    fixed_batch = _dimension(shape[0])

    notes: list[str] = []
    outputs = session.get_outputs()
    by_name = {o.name: o for o in outputs}
    chosen = next((by_name[n] for n in PREFERRED_OUTPUTS if n in by_name), None)
    if chosen is None:
        flat = [o for o in outputs if len(o.shape) == 2]
        if not flat:
            raise ClipError(f"{path.name} has no output that holds one list of numbers per picture "
                            f"(its outputs: {', '.join(f'{o.name} {list(o.shape)}' for o in outputs)}).")
        chosen = flat[0]
        notes.append(f"Used the output '{chosen.name}' as the embedding (no output has a standard name). "
                     "If similar photos do not group well, check that this is the final picture embedding.")

    model = ClipModel(
        path=path, session=session, input_name=only.name, output_name=chosen.name, size=size,
        fixed_batch=fixed_batch, key=model_key(path), runtime_version=str(runtime.__version__), notes=notes,
    )
    try:
        probe = model.embed([Image.new("RGB", (size, size), (127, 127, 127))])
    except Exception as exc:
        raise ClipError(f"{path.name} failed on a test picture ({type(exc).__name__}: {str(exc)[:200]}).") from exc
    if probe.ndim != 2 or probe.shape[1] < 2 or not np.isfinite(probe).all():
        raise ClipError(f"{path.name} gave unusable numbers for a test picture (shape {probe.shape}).")
    model.dim = int(probe.shape[1])
    return model


def runtime_version() -> str | None:
    """Version of onnxruntime if it is installed, else None."""
    try:
        import onnxruntime
    except ImportError:
        return None
    return str(onnxruntime.__version__)


def describe_size(path: Path) -> int:
    return os.stat(to_long_path(path)).st_size
