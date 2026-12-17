"""Finding faces, closed eyes and smiles with a MediaPipe "Face Landmarker" model file you downloaded yourself.

The model returns, for every face, 478 landmark points and "blendshapes": numbers from 0 to 1 that say how closed each eye is
(eyeBlinkLeft/Right), how much the mouth smiles (mouthSmileLeft/Right) and how wide the jaw is open (jawOpen).

Nothing here downloads anything. The optional `people` extra (the `mediapipe` package) must be installed.
"""
from __future__ import annotations

import importlib.util
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from .config import Settings
from .platform import to_long_path

INSTALL_HELP = "Install the optional package with: uv sync --extra people   (or: pip install mediapipe)."
MODEL_HELP = ("Download face_landmarker.task yourself (see docs/PEOPLE.md), then put it in the models folder or set "
              "PHOTOS_TOOLKIT_FACE_MODEL to its full path.")


class FacesError(Exception):
    """A problem with the face runtime or model file. The message is written for the person."""


@dataclass(frozen=True)
class Face:
    box: tuple[float, float, float, float]   # x0, y0, x1, y1 as shares of the picture; outside 0..1 when the face is cut off
    blink: float                              # 0 = eyes open ... 1 = closed (the more closed of the two eyes)
    smile: float                              # 0 = no smile ... 1 = broad smile
    jaw_open: float                           # 0 = mouth closed ... 1 = wide open


class FaceBackend(Protocol):
    def detect(self, rgb: np.ndarray) -> list[Face]:
        """Faces in an RGB uint8 picture."""


def package_installed() -> bool:
    return importlib.util.find_spec("mediapipe") is not None


def availability(settings: Settings) -> tuple[bool, str]:
    """(usable, one sentence). Cheap: does not load the model."""
    if not package_installed():
        return False, "The mediapipe package is not installed. " + INSTALL_HELP
    path = settings.face_model_path
    if not path.is_file():
        return False, f"There is no face model file at {path}. " + MODEL_HELP
    return True, f"mediapipe is installed and the model file {path.name} is in place."


def _score(categories: Any, name: str) -> float:
    for c in categories or []:
        if getattr(c, "category_name", None) == name:
            return float(getattr(c, "score", 0.0))
    return 0.0


def faces_from_result(result: Any) -> list[Face]:
    """Turn a MediaPipe FaceLandmarkerResult into Face objects."""
    out: list[Face] = []
    landmarks = getattr(result, "face_landmarks", None) or []
    shapes = getattr(result, "face_blendshapes", None) or []
    for i, points in enumerate(landmarks):
        xs = [float(p.x) for p in points]
        ys = [float(p.y) for p in points]
        if not xs:
            continue
        cats = shapes[i] if i < len(shapes) else []
        out.append(Face(
            box=(min(xs), min(ys), max(xs), max(ys)),
            blink=max(_score(cats, "eyeBlinkLeft"), _score(cats, "eyeBlinkRight")),
            smile=(_score(cats, "mouthSmileLeft") + _score(cats, "mouthSmileRight")) / 2,
            jaw_open=_score(cats, "jawOpen")))
    return out


class MediaPipeBackend:
    def __init__(self, path: Path, max_faces: int = 10) -> None:
        try:
            import mediapipe as mp
            from mediapipe.tasks import python as tasks
            from mediapipe.tasks.python import vision
        except ImportError as exc:
            raise FacesError("The mediapipe package is not installed. " + INSTALL_HELP) from exc
        if not path.is_file():
            raise FacesError(f"There is no face model file at {path}. " + MODEL_HELP)
        try:
            options = vision.FaceLandmarkerOptions(
                base_options=tasks.BaseOptions(model_asset_buffer=Path(to_long_path(path)).read_bytes()),
                running_mode=vision.RunningMode.IMAGE, num_faces=max_faces, output_face_blendshapes=True)
            self._landmarker = vision.FaceLandmarker.create_from_options(options)
        except Exception as exc:
            raise FacesError(f"The model file {path.name} could not be loaded ({exc}). Is it the MediaPipe "
                             "face_landmarker.task file? " + MODEL_HELP) from exc
        self._mp = mp
        self._lock = threading.Lock()              # one picture at a time: the landmarker is not made for threads

    def detect(self, rgb: np.ndarray) -> list[Face]:
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb, dtype=np.uint8))
        with self._lock:
            return faces_from_result(self._landmarker.detect(image))


def load_backend(path: Path, max_faces: int = 10) -> FaceBackend:
    """The face detector for the model file at `path`. Raises FacesError with a plain message."""
    return MediaPipeBackend(path, max_faces)
