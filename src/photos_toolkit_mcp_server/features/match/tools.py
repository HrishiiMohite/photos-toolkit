"""match_* tools: find exact and similar photos, look at them, estimate savings."""
from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ...core.context import AppContext
from . import service
from .models import ClipModelInfo, FindGroupsResult, ListGroupsResult, PreviewResult, SavingsEstimate
from .service import MatchError


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    """Add the match tools to the server."""

    @mcp.tool(
        name="match_find_groups",
        description=(
            "Find groups of duplicate or look-alike photos in the scanned library (run library_scan_folder "
            "first). mode='exact' groups byte-identical files. mode='similar' groups photos that LOOK alike "
            "(resized, re-compressed, slightly cropped, converted between JPEG/PNG/WEBP/HEIC, bursts). "
            "mode='auto' (default) runs the exact search first and, only if it finds no exact duplicates, "
            "continues with the similar search and says so. max_distance (0-32, default 8) is how many of "
            "64 hash bits may differ: lower is stricter, higher finds more but with more false positives. "
            "method: 'phash' (default), 'dhash', or 'both' (must pass both, fewer false positives). "
            "Each group has a match_type, a score (1.0 = identical), its members, and a suggested keeper "
            "(highest resolution, then largest file, then earliest date). The keeper is only a suggestion: "
            "nothing is ever deleted. Takeout album copies (same file in a year folder and an album) are "
            "hidden by default. rotations=true also looks for copies that were turned 90, 180 or 270 degrees "
            "(slower, more candidates; run library_rehash_photos first for photos scanned earlier); a member "
            "that only matches after being turned has rotation_degrees set. Returns a summary and the first max_groups groups, biggest savings first; "
            "use match_list_groups for more."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def match_find_groups(
        mode: Literal["auto", "exact", "similar"] = "auto",
        max_distance: Annotated[int, Field(ge=0, le=32)] = 8,
        method: Literal["phash", "dhash", "both", "clip"] = "phash",
        include_album_copies: bool = False,
        max_groups: Annotated[int, Field(ge=1, le=500)] = 25,
        rotations: bool = False,
    ) -> FindGroupsResult:
        """Search for duplicate and similar photos and save the groups."""
        try:
            return await asyncio.to_thread(
                service.find_groups, ctx, mode, max_distance, method, include_album_copies, max_groups, rotations
            )
        except MatchError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="match_list_groups",
        description=(
            "Page through the groups saved by the latest match_find_groups run, without searching again. "
            "Use it to see more than the first page, or to list only exact or only similar groups. "
            "Groups are ordered by reclaimable space, biggest first. Returns groups_total and a page of groups."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    def match_list_groups(
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=200)] = 25,
        match_type: Literal["any", "exact", "similar"] = "any",
        include_album_copies: bool = False,
    ) -> ListGroupsResult:
        """List saved groups."""
        return service.list_groups(ctx, offset, limit, match_type, include_album_copies)

    @mcp.tool(
        name="match_preview_group",
        description=(
            "Look at one group of matching photos: metadata for every member (size, resolution, date, "
            "distance to the keeper) plus a small base64 JPEG thumbnail of each, so the photos can be "
            "compared side by side. Use it after match_find_groups, with a group_id from its results. "
            "Changes nothing."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    def match_preview_group(
        group_id: int,
        thumbnail_size: Annotated[int, Field(ge=64, le=512)] = 160,
        max_members: Annotated[int, Field(ge=1, le=50)] = 12,
    ) -> PreviewResult:
        """Preview one group with thumbnails."""
        try:
            return service.preview_group(ctx, group_id, thumbnail_size, max_members)
        except MatchError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="match_estimate_savings",
        description=(
            "Estimate how many files and how much space (bytes and GB) would be freed if only the suggested "
            "keeper of each group stayed, based on the latest match_find_groups results. Information only: "
            "nothing is deleted or changed. Takeout album copies are never counted. Returns totals, a split "
            "between exact and similar groups, and notes."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    def match_estimate_savings() -> SavingsEstimate:
        """Estimate reclaimable space."""
        try:
            return service.estimate_savings(ctx)
        except MatchError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="match_check_clip_model",
        description=(
            "Check whether CLIP matching (method='clip') can be used: is the optional onnxruntime package "
            "installed, is there a CLIP image-encoder model file (set with PHOTOS_TOOLKIT_CLIP_MODEL, or named "
            "clip-image.onnx in the toolkit's models folder), and does it work on a test picture? Returns "
            "ready (true/false), the model's details (picture size, numbers per photo) and, when not ready, a "
            "plain-language problem that says what to do. The toolkit never downloads the model itself: you "
            "download it once (see docs/CLIP.md). Changes nothing."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def match_check_clip_model() -> ClipModelInfo:
        """Test the CLIP model setup."""
        return await asyncio.to_thread(service.check_clip, ctx)

