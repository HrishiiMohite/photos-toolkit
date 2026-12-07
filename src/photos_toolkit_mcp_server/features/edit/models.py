"""Pydantic models for the edit feature."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class CropCandidate(BaseModel):
    """One suggested crop rectangle. Pixels count from the top-left corner; right and bottom are exclusive,
    so the cropped picture is (right - left) wide and (bottom - top) high."""

    left: int = Field(ge=0)
    top: int = Field(ge=0)
    right: int = Field(gt=0)
    bottom: int = Field(gt=0)
    confidence: Literal["sure", "check"] = Field(
        description="sure = the picture has clear edges. check = something next to it might be part of the picture, so a person should look."
    )
    reason: str = Field(description="One plain sentence saying why")

    @property
    def box(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.right, self.bottom)

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def removed_fraction(self, image_width: int, image_height: int) -> float:
        """How much of the image this crop would cut away (0 = nothing, 0.5 = half)."""
        return 1.0 - (self.width * self.height) / float(image_width * image_height)


class ScreenshotProposal(BaseModel):
    """A screenshot with its suggested crops. Nothing has been cropped or written."""

    proposal_id: int = Field(description="Use this id to refer to the proposal in later calls")
    photo_id: int
    path: str = Field(description="Full path of the original screenshot (it is never changed)")
    name: str
    image_width: int
    image_height: int
    screenshot_score: float = Field(description="0 to about 1.5: how sure we are that it is a screenshot")
    reasons: list[str] = Field(description="Why it was judged to be a screenshot")
    confidence: Literal["sure", "check"] = Field(description="Confidence of the first (best) candidate")
    removed_fraction: float = Field(description="Share of the image the first candidate cuts away (0.4 = 40%)")
    candidates: list[CropCandidate] = Field(description="Best guess first, then alternatives")
    status: str = Field(description="proposed, approved, rejected or applied")
    chosen: int = Field(default=0, description="Index (0 = first) of the candidate that is selected")
    box: list[int] = Field(
        default_factory=list,
        description="The crop that will be used, as [left, top, right, bottom]: your own box if you set one, else the selected candidate",
    )
    box_adjusted: bool = Field(default=False, description="True if box is your own, not one of the candidates")
    output_path: str | None = Field(default=None, description="Where the cropped copy was written (status applied)")

class FindScreenshotsResult(BaseModel):
    """What edit_find_screenshots returns."""

    run_id: int
    created_at: datetime
    folder: str | None = Field(description="The folder the search was limited to, or null for the whole index")
    photos_examined: int
    screenshots_found: int = Field(description="Photos that look like phone screenshots")
    proposals: int = Field(description="Screenshots with a worthwhile crop suggestion (saved)")
    sure: int = Field(description="Proposals whose picture has clear edges")
    needs_check: int = Field(description="Proposals a person should look at before approving")
    skipped: dict[str, int] = Field(description="Photos not proposed, counted by reason")
    proposals_shown: list[ScreenshotProposal]
    shown: int
    truncated: bool = Field(description="True if more proposals were saved than shown")
    message: str
    notes: list[str] = Field(default_factory=list)

class ListProposalsResult(BaseModel):
    """What edit_list_proposals returns."""

    run_id: int
    created_at: datetime
    folder: str | None
    total: int = Field(description="Proposals matching the filter")
    counts: dict[str, int] = Field(description="All proposals of this run by status")
    offset: int
    shown: int
    truncated: bool
    proposals: list[ScreenshotProposal]
    notes: list[str] = Field(default_factory=list)


class PreviewCropResult(BaseModel):
    """What edit_preview_crop returns: the screenshot with the crop outlined, and the cropped result."""

    proposal_id: int
    name: str
    image_width: int
    image_height: int
    box: list[int] = Field(description="[left, top, right, bottom] that was previewed")
    crop_width: int
    crop_height: int
    removed_fraction: float
    before: str = Field(description="Small JPEG (data URI) of the screenshot with the crop outlined in red")
    after: str = Field(description="Small JPEG (data URI) of what the cropped picture will look like")
    notes: list[str] = Field(default_factory=list)


class UpdateProposalsResult(BaseModel):
    """What edit_update_proposal returns."""

    updated: list[ScreenshotProposal]
    counts: dict[str, int] = Field(description="All proposals of this run by status, after the change")
    notes: list[str] = Field(default_factory=list)


class CropPlanItem(BaseModel):
    """One approved screenshot in an apply plan or result."""

    proposal_id: int
    name: str
    source_path: str
    box: list[int]
    target_path: str | None = Field(description="The new file (null if it cannot be made)")
    status: Literal["new", "written", "skipped", "failed"]
    reason: str | None = Field(default=None, description="Why it was skipped or failed")
    output_bytes: int | None = None


class ApplyCropsResult(BaseModel):
    """What edit_apply_crops returns. With dry_run=true nothing was written."""

    dry_run: bool
    output_dir: str
    output_dir_chosen_by_caller: bool
    planned: int = Field(description="Approved crops considered")
    written: int
    skipped: int
    failed: int
    items: list[CropPlanItem]
    items_shown: int
    notes: list[str] = Field(default_factory=list)