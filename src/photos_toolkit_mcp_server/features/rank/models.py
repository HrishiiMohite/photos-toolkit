"""Plain data shapes for ranking."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class TechnicalParts(BaseModel):
    """Each part is 0-100 (higher is better)."""

    sharpness: float
    exposure: float
    noise: float = Field(description="Grain and compression blocks; 100 = clean")
    resolution: float
    contrast: float


class CompositionParts(BaseModel):
    """Each part is 0-100 (higher is better)."""

    placement: float = Field(description="Subject on a thirds point, line or the centre")
    balance: float = Field(description="Visual weight spread left and right")
    subject: float = Field(description="The subject stands out (focus, depth of field, contrast)")
    horizon: float = Field(description="Level horizon and upright lines; 100 when there is none to judge")
    colour: float = Field(description="Vibrancy, harmony, no colour cast")
    clutter: float = Field(description="100 = calm background")


class ScoredPhoto(BaseModel):
    photo_id: int
    path: str
    name: str
    score: float = Field(description="0-100: technical 60% + composition 40%; screenshots and documents are capped low")
    technical_score: float
    composition_score: float
    parts: TechnicalParts
    composition: CompositionParts
    crop_fit: float = Field(default=70.0, description="0-100: does the subject survive a 4:5 or square crop")
    utility: str | None = Field(default=None, description="'screenshot' or 'document' for utility pictures, else null")
    people_score: float | None = Field(default=None, description="0-100 for the people in the picture (eyes open, smiles, faces not cut off); null when there are none or the face model is not set up")
    faces: int = Field(default=0, description="How many main faces were judged")
    aesthetic_score: float | None = Field(default=None, description="0-100 learned \"looks good\" score (CLIP + aesthetic head); null when the optional models are not set up")
    group_id: int | None = Field(default=None, description="Look-alike group (from match) this photo is in, when grouping is used")
    group_rivals: int = Field(default=0, description="How many look-alikes of this photo it beat (one_per_group)")
    flags: list[str] = Field(default_factory=list, description="Short problems, e.g. 'blurry', 'too dark'")
    reasons: list[str] = Field(default_factory=list, description="Plain-words sentences explaining the score")
    width: int
    height: int
    thumbnail: str | None = Field(default=None, description="Small upright picture as a data: URI (only when thumbnail_size is asked for)")


class GoalInfo(BaseModel):
    name: str = Field(description="post_online, keep_memories, technical_only or custom")
    label: str
    mix: dict[str, float] = Field(description="How much each group counts, in percent (technical, composition, cropfit)")


class AnalyzeResult(BaseModel):
    folder: str | None = None
    photos: int = Field(description="Photos in scope")
    analyzed: int = Field(description="Measured in this run")
    cached: int = Field(description="Already measured, unchanged, so skipped")
    failed: int
    stopped: bool = False
    seconds: float
    failures: list[str] = Field(default_factory=list, description="'name: reason' for photos that could not be read")
    notes: list[str] = Field(default_factory=list)


class ListBestResult(BaseModel):
    """Photos ranked by score. order='best' lists the highest first, 'worst' the lowest first."""

    folder: str | None = None
    goal: GoalInfo | None = None
    one_per_group: bool = False
    order: Literal["best", "worst"]
    measured: int = Field(description="Photos with a score")
    not_measured: int = Field(description="Photos that could not be measured (unreadable) or were not measured yet")
    total: int = Field(description="Photos that match the filters (after min_score and top)")
    offset: int
    shown: int
    photos: list[ScoredPhoto]
    analysis: AnalyzeResult | None = Field(default=None, description="What was measured first, when measure_first was used")
    notes: list[str] = Field(default_factory=list)


class ExplainResult(BaseModel):
    """One photo's score, taken apart."""

    photo: ScoredPhoto
    goal: GoalInfo | None = None
    rank: int = Field(description="Position among the photos in scope, 1 = best")
    of: int
    folder: str | None = None
    weights: dict[str, int] = Field(description="How much each part counts, in percent")
    measurements: dict[str, Any] = Field(description="The raw numbers behind the parts, by layer")
    lines: list[str] = Field(description="The explanation in plain words, ready to print")
    notes: list[str] = Field(default_factory=list)


class StopResult(BaseModel):
    running: bool
    message: str


class CopiedPhoto(BaseModel):
    rank: int
    photo_id: int
    score: float
    source: str
    target: str
    status: Literal["planned", "copied", "failed"]
    reason: str | None = None


class CopyBestResult(BaseModel):
    """The best photos copied (never moved) into a new folder. Originals are not touched."""

    dry_run: bool
    goal: GoalInfo
    one_per_group: bool
    output_dir: str
    chosen_by_caller: bool
    selected: int
    copied: int
    failed: int
    bytes: int = Field(description="Total size of the files copied or to be copied")
    items: list[CopiedPhoto]
    notes: list[str] = Field(default_factory=list)


class ScoredVideo(BaseModel):
    path: str
    name: str
    score: float = Field(description="0-100: the better half of sampled frames, minus shake, very short and dark/black stretches")
    technical_score: float
    composition_score: float
    crop_fit: float
    shake: float | None = Field(default=None, description="Camera jitter in percent of the frame width per frame; null when not measurable")
    duration: float = Field(description="Seconds")
    width: int
    height: int
    best_frame_seconds: float = Field(description="The best-looking moment")
    frames: int = Field(description="How many frames were measured")
    flags: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class AnalyzeVideosResult(BaseModel):
    videos: int = Field(description="Videos found")
    analyzed: int
    cached: int
    failed: int
    skipped_photos: int = Field(default=0, description="Photos found in the chosen folders and ignored here")
    stopped: bool = False
    seconds: float
    failures: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ListBestVideosResult(BaseModel):
    goal: GoalInfo | None = None
    order: Literal["best", "worst"]
    measured: int
    not_measured: int
    total: int
    offset: int
    shown: int
    videos: list[ScoredVideo]
    analysis: AnalyzeVideosResult | None = None
    notes: list[str] = Field(default_factory=list)


class CopiedVideo(BaseModel):
    rank: int
    score: float
    kind: Literal["video", "frame"]
    source: str
    target: str
    status: Literal["planned", "copied", "failed"]
    reason: str | None = None


class CopyBestVideosResult(BaseModel):
    """The best videos (and/or their best frame as a JPEG) copied into a new folder. Originals are not touched."""

    dry_run: bool
    goal: GoalInfo
    what: Literal["videos", "frames", "both"]
    output_dir: str
    chosen_by_caller: bool
    selected: int
    copied: int
    failed: int
    bytes: int
    items: list[CopiedVideo]
    notes: list[str] = Field(default_factory=list)


class PeopleCheckResult(BaseModel):
    """What rank_check_people returns: is the optional face model ready, and what does it see in one photo."""

    package_installed: bool
    model_path: str
    model_found: bool
    model_source: str = Field(description="'PHOTOS_TOOLKIT_FACE_MODEL' or 'models folder (default name)'")
    works: bool = Field(description="True when the model loaded and ran")
    detail: str
    path: str | None = Field(default=None, description="The photo that was tested, if any")
    faces: list[dict] = Field(default_factory=list, description="Per face: box, blink, smile, jaw (as the model sees them)")
    notes: list[str] = Field(default_factory=list)


class AestheticCheckResult(BaseModel):
    """What rank_check_aesthetic returns: are the CLIP model and the aesthetic head ready, and what score does one photo get."""

    runtime_installed: bool
    clip_model_path: str
    clip_model_found: bool
    head_path: str
    head_found: bool
    head_source: str = Field(description="'PHOTOS_TOOLKIT_AESTHETIC_MODEL' or 'models folder (default name)'")
    works: bool
    detail: str
    path: str | None = None
    raw_score: float | None = Field(default=None, description="The head's own number for the tested photo (about 1-10)")
    score: float | None = Field(default=None, description="The 0-100 score that ranking would use")
    notes: list[str] = Field(default_factory=list)
