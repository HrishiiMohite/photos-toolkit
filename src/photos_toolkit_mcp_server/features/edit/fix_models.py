"""Result shapes for the 'fix photos' tools (convert formats; later rotate and fix dates)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ConvertItem(BaseModel):
    name: str
    source_path: str
    source_format: str = Field(description="heic, jpeg, png or webp")
    target_path: str | None = None
    status: Literal["new", "skipped", "written", "failed"]
    reason: str | None = None
    output_bytes: int | None = None


class ConvertPhotosResult(BaseModel):
    """What edit_convert_photos returns. With dry_run=true nothing was written."""

    dry_run: bool
    output_dir: str
    output_dir_chosen_by_caller: bool
    target_format: str
    quality: int
    planned: int = Field(description="Photos considered")
    written: int
    skipped: int
    failed: int
    items: list[ConvertItem]
    items_shown: int
    notes: list[str] = Field(default_factory=list)
