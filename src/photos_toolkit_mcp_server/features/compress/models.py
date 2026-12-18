"""Result shapes for the compress tools."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MediaEntry(BaseModel):
    name: str
    path: str
    relative_path: str
    kind: Literal["photo", "video"]
    size_bytes: int


class ListMediaResult(BaseModel):
    """What compress_list_media returns."""

    path: str
    is_folder: bool
    recursive: bool
    photo_count: int
    photo_bytes: int
    video_count: int
    video_bytes: int
    other_files_ignored: int
    total: int
    offset: int
    shown: int
    files: list[MediaEntry]
    notes: list[str] = Field(default_factory=list)


class CompressItem(BaseModel):
    name: str
    source_path: str
    kind: Literal["photo", "video"]
    source_format: str
    source_bytes: int
    target_path: str | None = None
    status: Literal["new", "skipped", "written", "failed"]
    reason: str | None = None
    estimated_bytes: int | None = Field(default=None, description="Dry run: expected size of the new file")
    output_bytes: int | None = None
    saved_percent: float | None = None
    similarity_db: float | None = Field(default=None, description="Photos: how close the result is to the original (higher is closer)")
    similarity_label: str | None = None
    detail: str | None = Field(default=None, description="Videos: what is in the file and what it becomes")
    duration_seconds: float | None = None


class FormatEstimate(BaseModel):
    format: str
    files: int
    sampled: int
    average_saving_percent: float


class CompressResult(BaseModel):
    """What compress_media returns. With dry_run=true nothing was written."""

    dry_run: bool
    output_dir: str
    output_dir_chosen_by_caller: bool
    preset: str
    photo_quality: int
    min_saving_percent: int
    min_quality_db: float
    max_side: int | None = None
    video_codec: str = "same"
    video_crf: int | None = None
    video_max_height: int | None = None
    ffmpeg: str | None = Field(default=None, description="The ffmpeg used for videos, when there are videos")
    estimated_minutes: float | None = Field(default=None, description="Dry run: about how long the videos will take")
    stopped: bool = False
    planned: int
    written: int
    skipped: int
    failed: int
    source_bytes: int = Field(description="Total size of the files that are (or would be) compressed")
    result_bytes: int = Field(description="Size of the new files (dry run: the estimate)")
    saved_bytes: int
    saved_percent: float
    estimates: list[FormatEstimate] = Field(default_factory=list)
    to_make: int = Field(default=0, description="Files that would be made (dry run) or were made (a real run)")
    cannot_compress: bool = Field(default=False, description="True when files were checked but none could be made smaller at these settings")
    message: str | None = Field(default=None, description="A short, clear message for the person when cannot_compress is true")
    items: list[CompressItem]
    items_shown: int
    notes: list[str] = Field(default_factory=list)
