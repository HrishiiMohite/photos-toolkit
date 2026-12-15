"""Plain data shapes for ranking."""
from __future__ import annotations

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
