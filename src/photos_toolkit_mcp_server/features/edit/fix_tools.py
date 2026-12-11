"""edit_* tools that fix photos: convert formats (later: rotate, fix dates). Every one writes NEW files only."""
from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ...core.context import AppContext
from . import convert, rotate
from .fix_models import ConvertPhotosResult, ListPhotosResult, PhotoTurn, RotatePhotosResult
from .service import EditError


def register_fix_tools(mcp: MCPServer, ctx: AppContext) -> None:
    """Add the fix-photos tools to the server."""

    @mcp.tool(
        name="edit_convert_photos",
        description=(
            "Convert scanned photos to another format as NEW files, for example iPhone HEIC to JPEG so any "
            "program can open them (run library_scan_folder first). The original photos are never changed "
            "and no existing file is ever overwritten: each result keeps the file name with the new "
            "extension (or 'name (2).jpg' if that name is taken) in a separate folder. from_formats is a "
            "list of heic, jpeg, png, webp (default ['heic']); target_format is jpeg (default), png or "
            "webp; folder (optional, full path) limits it to one scanned folder. Pictures are turned "
            "upright, and the camera data (date, camera, GPS) and colour profile are kept; the new file "
            "gets the original's file time. quality (70-100, default 92) applies to JPEG and WEBP; PNG is "
            "lossless. Transparent pictures turn white when made into JPEG. output_dir is the full path of "
            "the folder to write into; if omitted, PHOTOS_TOOLKIT_CONVERTED_DIR or the toolkit's own "
            "'converted' folder is used. A folder inside a scanned photo folder is refused. SAFE BY "
            "DEFAULT: dry_run defaults to true and only shows the plan. To write files you must pass "
            "dry_run=false AND confirm=true. Photos already in the target format, or changed since they "
            "were scanned, are skipped."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False),
    )
    async def edit_convert_photos(
        request: Context,
        folder: str | None = None,
        from_formats: list[str] | None = None,
        target_format: Literal["jpeg", "png", "webp"] = "jpeg",
        quality: Annotated[int, Field(ge=70, le=100)] = 92,
        output_dir: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
    ) -> ConvertPhotosResult:
        """Convert photos into new files in another format."""
        loop = asyncio.get_running_loop()

        def report(done: int, total: int, message: str) -> None:
            asyncio.run_coroutine_threadsafe(request.report_progress(done, total, message), loop)

        try:
            result = await asyncio.to_thread(
                convert.convert_photos, ctx, folder, from_formats, target_format, quality, output_dir,
                dry_run, confirm, report,
            )
        except EditError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result

    @mcp.tool(
        name="edit_list_photos",
        description=(
            "List scanned photos a page at a time, each with an id, size and a small upright picture, so you "
            "can choose which to turn with edit_rotate_photos. folder (optional, full path) limits it to one "
            "scanned folder. limit is 1-60 (default 24); offset starts the page. Read-only."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def edit_list_photos(
        folder: str | None = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=60)] = 24,
        thumbnail_size: Annotated[int, Field(ge=64, le=400)] = 160,
    ) -> ListPhotosResult:
        """List scanned photos with small pictures."""
        try:
            return await asyncio.to_thread(rotate.list_photos, ctx, folder, offset, limit, thumbnail_size)
        except EditError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="edit_rotate_photos",
        description=(
            "Turn photos as NEW files; the originals are never changed and no existing file is overwritten. "
            "Two ways: turns = a list of {photo_id, degrees} (degrees clockwise: 90, 180 or 270, counted from "
            "how the photo looks upright; ids come from edit_list_photos), and/or straighten=true, which finds "
            "photos that carry a 'turn me' note (EXIF orientation) and saves them with the pixels really turned "
            "so every program shows them upright (folder, optional full path, limits the search). JPEG files "
            "are saved again at quality 95; HEIC is saved as JPEG. Camera data and colour profile are kept and "
            "the new file gets the original's file time. output_dir is the full path of the folder to write "
            "into; if omitted, PHOTOS_TOOLKIT_CONVERTED_DIR or the toolkit's own 'converted' folder is used. A "
            "folder inside a scanned photo folder is refused. SAFE BY DEFAULT: dry_run defaults to true and "
            "only shows the plan. To write files you must pass dry_run=false AND confirm=true."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False),
    )
    async def edit_rotate_photos(
        request: Context,
        turns: list[PhotoTurn] | None = None,
        straighten: bool = False,
        folder: str | None = None,
        output_dir: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
    ) -> RotatePhotosResult:
        """Turn photos into new files."""
        loop = asyncio.get_running_loop()

        def report(done: int, total: int, message: str) -> None:
            asyncio.run_coroutine_threadsafe(request.report_progress(done, total, message), loop)

        try:
            result = await asyncio.to_thread(
                rotate.rotate_photos, ctx, turns, straighten, folder, output_dir, dry_run, confirm, report,
            )
        except EditError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result
