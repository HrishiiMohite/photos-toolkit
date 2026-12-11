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


class PhotoTurn(BaseModel):
    """One photo to turn: its id (from edit_list_photos) and degrees clockwise."""

    photo_id: int
    degrees: Literal[90, 180, 270]


class PhotoTile(BaseModel):
    id: int
    name: str
    path: str
    width: int | None = None
    height: int | None = None
    format: str | None = None
    thumbnail: str | None = Field(default=None, description="Small upright picture as a data: URI")
    thumbnail_error: str | None = None


class ListPhotosResult(BaseModel):
    total: int
    offset: int
    shown: int
    folder: str | None = None
    photos: list[PhotoTile]
    notes: list[str] = Field(default_factory=list)


class RotateItem(BaseModel):
    photo_id: int
    name: str
    source_path: str
    degrees: int = Field(description="Extra turn clockwise; 0 means only the 'turn me' note is applied")
    why: Literal["asked", "turn-me note"]
    target_path: str | None = None
    status: Literal["new", "skipped", "written", "failed"]
    reason: str | None = None
    output_bytes: int | None = None


class RotatePhotosResult(BaseModel):
    """What edit_rotate_photos returns. With dry_run=true nothing was written."""

    dry_run: bool
    output_dir: str
    output_dir_chosen_by_caller: bool
    quality: int
    planned: int
    written: int
    skipped: int
    failed: int
    items: list[RotateItem]
    items_shown: int
    notes: list[str] = Field(default_factory=list)
