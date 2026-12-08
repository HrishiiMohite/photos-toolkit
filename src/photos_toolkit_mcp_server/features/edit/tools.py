"""edit_* tools."""
from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ...core.context import AppContext
from . import apply, review, service
from .identify import DEFAULT_MIN_SCORE
from .models import (
    ApplyCropsResult, FindScreenshotsResult, ListProposalsResult, PreviewCropResult, UpdateProposalsResult,
)
from .service import DEFAULT_MIN_REMOVED, EditError


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    """Add the edit tools to the server."""

    @mcp.tool(
        name="edit_find_screenshots",
        description=(
            "Find phone SCREENSHOTS in the scanned library (run library_scan_folder first) and suggest how "
            "to crop each one down to its picture, removing the status bar, app header, buttons and "
            "navigation bars. Typical use: Instagram posts, stories and memes saved as screenshots. A photo "
            "is judged to be a screenshot from its file name, a tall phone-screen shape and the absence of "
            "camera data; camera photos are never touched. Each proposal has a best crop box (left, top, "
            "right, bottom in pixels) and sometimes alternatives; confidence 'sure' means the picture has "
            "clear edges, 'check' means a person should look first. folder is optional: the full path of a "
            "folder to limit the search to. min_score (default 0.5) is how screenshot-like a photo must be; "
            "lower it to include more, raise it to be stricter. min_removed (default 0.08) is the smallest "
            "share of the image a crop must cut away. This tool ONLY PROPOSES: it crops nothing, writes no "
            "image files and never changes an original. Saves the proposals (replacing the previous search) "
            "and returns a summary with the first max_shown proposals, those needing a check first."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def edit_find_screenshots(
        request: Context,
        folder: str | None = None,
        min_score: Annotated[float, Field(ge=0.0, le=1.5)] = DEFAULT_MIN_SCORE,
        min_removed: Annotated[float, Field(ge=0.0, le=0.95)] = DEFAULT_MIN_REMOVED,
        max_shown: Annotated[int, Field(ge=1, le=500)] = 25,
    ) -> FindScreenshotsResult:
        """Find screenshots and save crop proposals."""
        loop = asyncio.get_running_loop()

        def report(done: int, total: int, message: str) -> None:
            asyncio.run_coroutine_threadsafe(request.report_progress(done, total, message), loop)

        try:
            result = await asyncio.to_thread(
                service.find_screenshots, ctx, folder, min_score, min_removed, max_shown, report
            )
        except EditError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)  # let the last progress message go out before the result
        return result

    @mcp.tool(
        name="edit_list_proposals",
        description=(
            "List the crop proposals saved by the latest edit_find_screenshots, with their status: 'proposed' "
            "(waiting for a decision), 'approved' (will be cropped by edit_apply_crops), 'rejected' or "
            "'applied' (the cropped copy has been written). Each shows the box that will be used "
            "([left, top, right, bottom] pixels), its alternatives and whether you adjusted the box. Filter "
            "with status or confidence ('sure' or 'check'); page with offset and limit. Read-only."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def edit_list_proposals(
        status: Literal["proposed", "approved", "rejected", "applied"] | None = None,
        confidence: Literal["sure", "check"] | None = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=200)] = 25,
    ) -> ListProposalsResult:
        """List saved crop proposals."""
        try:
            return await asyncio.to_thread(review.list_proposals, ctx, status, confidence, offset, limit)
        except EditError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="edit_preview_crop",
        description=(
            "Show what a crop would look like, without writing any file: returns a small picture of the "
            "screenshot with the crop outlined in red ('before') and the cropped result ('after'), as base64 "
            "JPEG data URIs. By default it previews the box currently selected for the proposal. To try "
            "something else give candidate (1 = the best guess, 2 and up = the alternatives) or box "
            "([left, top, right, bottom] pixels, right and bottom exclusive). outline=false returns the "
            "'before' picture without the red outline. Read-only: nothing is saved and nothing is changed."
            "and nothing is changed."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def edit_preview_crop(
        proposal_id: int,
        candidate: Annotated[int | None, Field(ge=1, le=10)] = None,
        box: Annotated[list[int] | None, Field(min_length=4, max_length=4)] = None,
        max_side: Annotated[int, Field(ge=128, le=1200)] = 480,
        outline: bool = True,
    ) -> PreviewCropResult:
        """Preview a crop."""
        try:
            return await asyncio.to_thread(review.preview_crop, ctx, proposal_id, candidate, box, max_side, outline)
        except EditError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="edit_update_proposal",
        description=(
            "Approve, reject or adjust crop proposals. This only records your decision in the toolkit's own "
            "database: it crops nothing and never touches a photo. Give proposal_ids (a list) or all_sure=true "
            "to approve every proposal with clear edges that is still waiting. status is 'approved', "
            "'rejected' or 'proposed' (undo). To change the crop of ONE screenshot give candidate (1 = best "
            "guess, 2 and up = alternatives) or box ([left, top, right, bottom] pixels, right and bottom "
            "exclusive, at least 32 pixels each way); preview it first with edit_preview_crop. Applied "
            "proposals cannot be changed. Only approved proposals are cropped by edit_apply_crops."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def edit_update_proposal(
        proposal_ids: list[int] | None = None,
        all_sure: bool = False,
        status: Literal["proposed", "approved", "rejected"] | None = None,
        candidate: Annotated[int | None, Field(ge=1, le=10)] = None,
        box: Annotated[list[int] | None, Field(min_length=4, max_length=4)] = None,
    ) -> UpdateProposalsResult:
        """Approve, reject or adjust proposals."""
        try:
            return await asyncio.to_thread(review.update_proposals, ctx, proposal_ids, all_sure, status, candidate, box)
        except EditError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="edit_apply_crops",
        description=(
            "Crop the APPROVED screenshots into NEW files. The original photos are never changed and no "
            "existing file is ever overwritten: each result is saved as '<name>-cropped.<ext>' (or "
            "'<name>-cropped (2).<ext>' if that name is taken) in a separate folder. output_dir is the full "
            "path of that folder; if omitted, PHOTOS_TOOLKIT_CROPS_DIR or the toolkit's own 'crops' folder "
            "is used. A folder inside a scanned photo folder is refused. SAFE BY DEFAULT: dry_run defaults to "
            "true and only shows the plan. To write files you must pass dry_run=false AND confirm=true. "
            "proposal_ids limits it to some approved proposals (default: all approved). JPEG is saved at "
            "quality 95, PNG and WEBP without loss; HEIC becomes JPEG. A screenshot whose file changed since "
            "it was proposed is skipped."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False),
    )
    async def edit_apply_crops(
        request: Context,
        proposal_ids: list[int] | None = None,
        output_dir: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
    ) -> ApplyCropsResult:
        """Write the approved crops as new files."""
        loop = asyncio.get_running_loop()

        def report(done: int, total: int, message: str) -> None:
            asyncio.run_coroutine_threadsafe(request.report_progress(done, total, message), loop)

        try:
            result = await asyncio.to_thread(apply.apply_crops, ctx, proposal_ids, output_dir, dry_run, confirm, report)
        except EditError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result