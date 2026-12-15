"""rank_* tools."""
from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ...core.context import AppContext
from . import service
from .models import AnalyzeResult, ExplainResult, ListBestResult, StopResult
from .service import RankError


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    def progress_reporter(request: Context, loop):
        def report(done: int, total: int, message: str) -> None:
            asyncio.run_coroutine_threadsafe(request.report_progress(done, total, message), loop)
        return report

    @mcp.tool(
        name="rank_analyze_photos",
        description=(
            "Measure scanned photos: technical quality (sharpness, exposure, noise, resolution, contrast), composition and "
            "colour (subject, placement, horizon, colour harmony, clutter) and whether it is a screenshot or document page, and "
            "save the measurements, so ranking is instant afterwards. folder (optional, full path) limits it to one "
            "scanned folder; without it every scanned photo is measured. Only photos that are new, changed or measured "
            "with older maths are measured again; force=true measures everything again. Photos are only read, never "
            "changed. Use rank_stop_job to stop; what was measured so far is kept."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def rank_analyze_photos(request: Context, folder: str | None = None, force: bool = False) -> AnalyzeResult:
        """Measure photos and cache the numbers."""
        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.to_thread(service.analyze_photos, ctx, folder, force, progress_reporter(request, loop))
        except RankError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result

    @mcp.tool(
        name="rank_list_best_photos",
        description=(
            "Rank scanned photos (score 0-100: technical quality 60% = sharpness, exposure, noise, resolution, contrast; "
            "composition and colour 40% = subject, placement, balance, horizon, colour, clutter; screenshots and document "
            "pages are capped low) and list them with plain-words reasons. order='best' (default) lists the highest first, "
            "'worst' the lowest first (blurry, dark ones to look at). folder (optional, full path) limits it to one "
            "scanned folder. top keeps only the first N after sorting; min_score keeps scores at or above it; limit "
            "(1-200, default 20) and offset page through the list. measure_first (default true) first measures photos "
            "that have no measurement yet (only the app's own cache is written; photos are only read). This is a "
            "shortlist: it does not judge faces, expressions or mood yet."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def rank_list_best_photos(
        request: Context,
        folder: str | None = None,
        order: Literal["best", "worst"] = "best",
        top: Annotated[int | None, Field(ge=1)] = None,
        min_score: Annotated[float | None, Field(ge=0, le=100)] = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=200)] = 20,
        measure_first: bool = True,
    ) -> ListBestResult:
        """Ranked list of photos."""
        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.to_thread(service.best_photos, ctx, folder, order, top, min_score, offset, limit,
                                             measure_first, progress_reporter(request, loop))
        except RankError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result

    @mcp.tool(
        name="rank_explain_photo",
        description=(
            "Explain one photo's score: each part with its weight, the plain-words reasons, its place among the "
            "measured photos, and the raw numbers. Give photo_id (the number in lists) or path (full path). folder "
            "(optional) compares it only with photos inside that scanned folder, the same scope you used for the list "
            "(the same folder gives the same scores). The photo is measured first if needed. Read-only on photos."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def rank_explain_photo(request: Context, photo_id: int | None = None, path: str | None = None,
                                 folder: str | None = None) -> ExplainResult:
        """Take one photo's score apart."""
        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.to_thread(service.explain_photo, ctx, photo_id, path, folder, progress_reporter(request, loop))
        except RankError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result

    @mcp.tool(
        name="rank_stop_job",
        description=(
            "Stop a running rank_analyze_photos (or a measuring step of rank_list_best_photos) after the photos in "
            "progress. Measurements already made are kept. Does nothing when nothing is running."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def rank_stop_job() -> StopResult:
        """Stop the running analysis."""
        running = service.request_stop()
        return StopResult(running=running, message="Stopping. Photos measured so far are kept." if running else "No ranking job is running.")
