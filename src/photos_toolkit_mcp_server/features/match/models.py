"""Pydantic models for the match feature (tool inputs are plain arguments; these are the outputs)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

MatchType = Literal["exact", "similar"]


class MatchMember(BaseModel):
    """One photo inside a group."""

    photo_id: int
    path: str
    file_name: str
    size: int = Field(description="File size in bytes")
    width: int
    height: int
    taken_at: datetime | None = None
    is_edited: bool = Field(False, description="True for Google's '-edited' copies")
    is_keeper: bool = Field(description="True for the suggested keeper (best resolution, then size, then earliest date)")
    distance_to_keeper: int = Field(description="Bits that differ from the keeper's hash (0 = identical look)")
    similarity: float = Field(description="1.0 = identical, lower = less alike (1 - distance/64)")
    rotation_degrees: int = Field(
        0, description="0 = matches as it is. 90, 180 or 270: turning this photo that many degrees "
                       "counter-clockwise makes it look like the keeper (found by a rotation search)")


class MatchGroup(BaseModel):
    """Photos that match each other. The keeper is only a SUGGESTION; nothing is ever deleted."""

    group_id: int
    match_type: MatchType = Field(description="exact = byte-identical files, similar = look alike")
    score: float = Field(description="Similarity of the least similar member to the keeper: 1.0 = identical")
    max_distance: int
    has_rotated_members: bool = Field(False, description="True when some member only matches after being turned")
    album_copy: bool = Field(False, description="True for Takeout album copies: the same Google Photos item stored twice")
    keeper_photo_id: int
    member_count: int
    reclaimable_files: int = Field(description="Files that could go if only the keeper stayed")
    reclaimable_bytes: int
    members: list[MatchMember]


class FindGroupsResult(BaseModel):
    """What match_find_groups returns."""

    run_id: int
    mode_requested: str
    mode_used: MatchType = Field(description="Which search produced the groups")
    method: str
    max_distance: int
    rotations: bool = Field(False, description="True when the search also tried the photos turned 90/180/270 degrees")
    fallback_used: bool = Field(description="True when auto mode found no exact duplicates and searched for similar photos")
    message: str = Field(description="Plain-language summary of what happened")
    photos_considered: int
    groups_total: int
    exact_groups: int
    similar_groups: int
    album_copy_groups_found: int = Field(description="Sets of Takeout album copies (hidden unless include_album_copies=true)")
    reclaimable_files: int
    reclaimable_bytes: int
    groups_returned: int
    groups: list[MatchGroup] = Field(description="Largest savings first. Use match_list_groups for the rest.")
    notes: list[str] = Field(default_factory=list)
    elapsed_seconds: float = 0.0


class ListGroupsResult(BaseModel):
    """What match_list_groups returns: a page of the latest saved results."""

    run_id: int | None = None
    created_at: datetime | None = None
    groups_total: int = 0
    offset: int = 0
    groups_returned: int = 0
    groups: list[MatchGroup] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class PreviewMember(MatchMember):
    thumbnail: str | None = Field(None, description="Small JPEG as a data: URI (base64), ready for an <img> tag")
    thumbnail_error: str | None = None


class PreviewResult(BaseModel):
    """What match_preview_group returns."""

    group_id: int
    match_type: MatchType
    score: float
    album_copy: bool
    keeper_photo_id: int
    member_count: int
    members_previewed: int
    members: list[PreviewMember]
    notes: list[str] = Field(default_factory=list)


class SavingsPart(BaseModel):
    groups: int = 0
    files: int = 0
    bytes: int = 0


class SavingsEstimate(BaseModel):
    """What match_estimate_savings returns. Information only: nothing is deleted."""

    run_id: int
    created_at: datetime
    files_removable: int
    bytes_reclaimable: int
    gigabytes_reclaimable: float
    readable: str
    exact: SavingsPart
    similar: SavingsPart
    album_copy_groups_excluded: int = 0
    notes: list[str] = Field(default_factory=list)


class ClipModelInfo(BaseModel):
    """What match_check_clip_model returns."""

    ready: bool = Field(description="True when CLIP matching can be used: runtime installed and the model works")
    runtime_installed: bool
    runtime_version: str | None = None
    model_path: str = Field(description="Where the toolkit looks for (or found) the model file")
    model_source: str = Field(description="'PHOTOS_TOOLKIT_CLIP_MODEL' or 'models folder (default name)'")
    model_found: bool = False
    model_size_bytes: int | None = None
    input_name: str | None = None
    picture_size: int | None = Field(None, description="Pixels per side the model expects (usually 224)")
    output_name: str | None = None
    embedding_size: int | None = Field(None, description="Numbers per photo (512 for ViT-B/32)")
    model_key: str | None = Field(None, description="Identifies this exact file; stored embeddings are tied to it")
    problem: str | None = Field(None, description="Plain-language reason when ready is false")
    notes: list[str] = Field(default_factory=list)
