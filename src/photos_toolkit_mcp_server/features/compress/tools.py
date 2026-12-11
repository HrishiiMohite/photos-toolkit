"""compress_* tools."""
from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ...core.context import AppContext
from . import service
from .models import CompressResult, ListMediaResult
from .presets import DEFAULT_MIN_QUALITY_DB, DEFAULT_MIN_SAVING_PERCENT
from .service import CompressError


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(
        name="compress_list_media",
        description=(
            "List the photos and videos in a folder (or check one file) with their sizes and totals, so you can "
            "decide what to compress. path is a full path. Works straight from the disk; no scan is needed. "
            "recursive (default true) includes sub-folders. Read-only."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def compress_list_media(
        path: str,
        recursive: bool = True,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> ListMediaResult:
        """List photos and videos with sizes."""
        try:
            return await asyncio.to_thread(service.list_media, ctx, path, recursive, offset, limit)
        except CompressError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="compress_media",
        description=(
            "Make photos smaller as NEW files. paths is a list of full paths: folders (everything inside, "
            "sub-folders too unless recursive=false) and/or single photo files. The new files go to output_dir "
            "(full path; if omitted PHOTOS_TOOLKIT_COMPRESSED_DIR or the toolkit's own 'compressed' folder), "
            "copying the folder structure. The originals are NEVER changed, moved or deleted and no existing "
            "file is overwritten; the person deletes originals themselves after checking. Photos keep their "
            "format, camera data (EXIF), colour profile and rotation note. preset is gentle (quality 90), "
            "balanced (85, default) or strong (75); photo_quality (60-95) overrides it. max_side (at least 800) "
            "optionally shrinks pictures larger than that many pixels. A photo that would be less than "
            "min_saving_percent (default 10) smaller, or whose picture would visibly change (similarity below "
            "min_quality_db, default 33 dB), is skipped. PNG is repacked losslessly. HEIC is skipped unless "
            "include_heic=true. Videos are listed but not compressed yet. SAFE BY DEFAULT: dry_run defaults to "
            "true and only shows the plan with an estimate made from sample photos. To write files you must "
            "pass dry_run=false AND confirm=true. A folder inside a scanned photo folder, or inside a folder "
            "being compressed, is refused as output_dir."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False),
    )
    async def compress_media(
        request: Context,
        paths: list[str],
        preset: Literal["gentle", "balanced", "strong"] = "balanced",
        photo_quality: Annotated[int | None, Field(ge=60, le=95)] = None,
        max_side: Annotated[int | None, Field(ge=800)] = None,
        min_saving_percent: Annotated[int, Field(ge=0, le=90)] = DEFAULT_MIN_SAVING_PERCENT,
        min_quality_db: Annotated[float, Field(ge=20, le=60)] = DEFAULT_MIN_QUALITY_DB,
        include_heic: bool = False,
        recursive: bool = True,
        output_dir: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
    ) -> CompressResult:
        """Compress photos into new files."""
        loop = asyncio.get_running_loop()

        def report(done: int, total: int, message: str) -> None:
            asyncio.run_coroutine_threadsafe(request.report_progress(done, total, message), loop)

        try:
            result = await asyncio.to_thread(
                service.compress_media, ctx, paths, preset, photo_quality, max_side, min_saving_percent, min_quality_db,
                include_heic, recursive, output_dir, dry_run, confirm, report)
        except CompressError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result
