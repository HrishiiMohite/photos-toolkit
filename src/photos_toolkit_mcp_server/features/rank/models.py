"""Plain data shapes for ranking."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class TechnicalParts(BaseModel):
    """Each part is 0-100 (higher is better)."""

    sharpness: float
    exposure: float
    noise: float = Field(description="Grain and compression blocks; 100 = clean")
    resolution: float
    contrast: float


class ScoredPhoto(BaseModel):
    photo_id: int
    path: str
    name: str
    score: float = Field(description="0-100, technical layer only for now")
    parts: TechnicalParts
    flags: list[str] = Field(default_factory=list, description="Short problems, e.g. 'blurry', 'too dark'")
    reasons: list[str] = Field(default_factory=list, description="Plain-words sentences explaining the score")
    width: int
    height: int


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
    rank: int = Field(description="Position among the photos in scope, 1 = best")
    of: int
    folder: str | None = None
    weights: dict[str, int] = Field(description="How much each part counts, in percent")
    measurements: dict[str, float | None] = Field(description="The raw numbers behind the parts")
    lines: list[str] = Field(description="The explanation in plain words, ready to print")
    notes: list[str] = Field(default_factory=list)


class StopResult(BaseModel):
    running: bool
    message: str
