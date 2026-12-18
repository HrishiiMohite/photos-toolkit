"""rank_* tools."""
from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ...core.context import AppContext
from . import service, video_service
from .models import (AnalyzeResult, AnalyzeVideosResult, CopyBestResult, CopyBestVideosResult, ExplainResult, ListBestResult,
                     ListBestVideosResult, PeopleCheckResult, AestheticCheckResult, StopResult)
from .service import RankError


Goal = Literal["post_online", "keep_memories", "technical_only", "custom"]
GOALDOC = ("goal (default post_online): post_online, keep_memories, technical_only, or custom with weights (a map such as "
           '{"technical": 70, "composition": 30}; names technical, composition, aesthetic, cropfit, people; weights always mean custom). ')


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
            "with older maths are measured again; force=true measures everything again. people (default: automatic) also "
            "measures faces (eyes open, smiles, faces cut off) when the optional face model is set up; false never does, true "
            "demands it. aesthetic (default: automatic) adds the learned \"looks good\" score when the optional CLIP model and aesthetic head "
            "are set up (same on/off rules). Photos are only read, never changed. Use rank_stop_job to stop; what was measured so far is kept."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def rank_analyze_photos(request: Context, folder: str | None = None, force: bool = False,
                                  people: bool | None = None, aesthetic: bool | None = None) -> AnalyzeResult:
        """Measure photos and cache the numbers."""
        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.to_thread(service.analyze_photos, ctx, folder, force, progress_reporter(request, loop),
                                             None, None, people, aesthetic)
        except RankError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result

    @mcp.tool(
        name="rank_list_best_photos",
        description=(
            "Rank scanned photos (score 0-100: technical quality 60% = sharpness, exposure, noise, resolution, contrast; "
            "composition and colour 40% = subject, placement, balance, horizon, colour, clutter; people (eyes open, smiles, faces not cut off) "
            "count when the optional face model is set up; screenshots and document pages are capped low; the mix depends on goal) and list them with plain-words reasons. order='best' (default) lists the highest first, "
            "'worst' the lowest first (blurry, dark ones to look at). folder (optional, full path) limits it to one "
            "scanned folder. top keeps only the first N after sorting; min_score keeps scores at or above it; limit "
            "(1-200, default 20) and offset page through the list. measure_first (default true) first measures photos "
            "that have no measurement yet (only the app's own cache is written; photos are only read). "
            "goal (default post_online) says what \"best\" is for: post_online (technical 30, composition 15, learned aesthetic 25, crop fit 10, people 20), keep_memories (technical 35, composition 10, aesthetic 15, people 40), technical_only, or custom with weights (a map such as {\"technical\": 70, \"composition\": 30}; names technical, composition, aesthetic, cropfit, people; weights always mean custom). one_per_group=true lists only the best photo of each look-alike group from the last "
            "match run (find duplicates and similar photos first). This is a shortlist: it does not judge mood or a learned "
            "\"looks good\" score yet."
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
        goal: Goal = "post_online",
        weights: dict[str, float] | None = None,
        one_per_group: bool = False,
        thumbnail_size: Annotated[int, Field(ge=0, le=400)] = 0,
    ) -> ListBestResult:
        """Ranked list of photos. thumbnail_size > 0 adds a small picture to each (for screens that show a grid)."""
        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.to_thread(service.best_photos, ctx, folder, order, top, min_score, offset, limit,
                                             measure_first, progress_reporter(request, loop), goal, weights, one_per_group, thumbnail_size)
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
            "(the same folder gives the same scores). The photo is measured first if needed. goal (default post_online) says what \"best\" is for: post_online (technical 30, composition 15, learned aesthetic 25, crop fit 10, people 20), keep_memories (technical 35, composition 10, aesthetic 15, people 40), technical_only, or custom with weights (a map such as {\"technical\": 70, \"composition\": 30}; names technical, composition, aesthetic, cropfit, people; weights always mean custom). Read-only on photos."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def rank_explain_photo(request: Context, photo_id: int | None = None, path: str | None = None,
                                 folder: str | None = None, goal: Goal = "post_online",
                                 weights: dict[str, float] | None = None) -> ExplainResult:
        """Take one photo's score apart."""
        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.to_thread(service.explain_photo, ctx, photo_id, path, folder, progress_reporter(request, loop),
                                             goal, weights)
        except RankError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result

    @mcp.tool(
        name="rank_copy_best_photos",
        description=(
            "Copy the best photos into a NEW folder as numbered copies (001_name.jpg, 002_name.jpg ...), best first, "
            "for posting or sharing. Originals are never changed or moved, and an existing file is never overwritten. "
            "Selection works like rank_list_best_photos: folder, goal, weights, top (default 20), min_score and "
            "one_per_group (default true: one photo per look-alike group). goal (default post_online) says what \"best\" is for: post_online (technical 30, composition 15, learned aesthetic 25, crop fit 10, people 20), keep_memories (technical 35, composition 10, aesthetic 15, people 40), technical_only, or custom with weights (a map such as {\"technical\": 70, \"composition\": 30}; names technical, composition, aesthetic, cropfit, people; weights always mean custom). output_dir (full path; "
            "if omitted PHOTOS_TOOLKIT_BEST_DIR or the toolkit's own 'best' folder) must be outside every scanned photo "
            "folder. Nothing is copied unless dry_run=false AND confirm=true; the default dry run lists what would be copied."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False),
    )
    async def rank_copy_best_photos(
        request: Context,
        folder: str | None = None,
        goal: Goal = "post_online",
        weights: dict[str, float] | None = None,
        top: Annotated[int, Field(ge=1, le=1000)] = 20,
        min_score: Annotated[float | None, Field(ge=0, le=100)] = None,
        one_per_group: bool = True,
        output_dir: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
        measure_first: bool = True,
    ) -> CopyBestResult:
        """Copy the best photos to a new folder."""
        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.to_thread(service.copy_best_photos, ctx, folder, goal, weights, top, min_score, one_per_group,
                                             output_dir, dry_run, confirm, measure_first, progress_reporter(request, loop))
        except RankError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result

    @mcp.tool(
        name="rank_analyze_videos",
        description=(
            "Measure videos in folders or files on this computer (paths: full paths; videos need not be scanned) so ranking is "
            "instant afterwards. About 8 frames spread over each clip are judged like photos, and camera shake is measured. "
            "Needs ffmpeg. Only new or changed videos are measured again; force=true measures all again. recursive (default "
            "true) looks inside sub-folders. Videos are only read, never changed. Use rank_stop_job to stop."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def rank_analyze_videos(request: Context, paths: list[str], recursive: bool = True,
                                  force: bool = False) -> AnalyzeVideosResult:
        """Measure videos and cache the numbers."""
        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.to_thread(video_service.analyze_videos, ctx, paths, recursive, force, progress_reporter(request, loop))
        except RankError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result

    @mcp.tool(
        name="rank_list_best_videos",
        description=(
            "Rank the videos in folders or files (paths: full paths) from 0 to 100 and list them with plain-words reasons and "
            "the best moment of each. A video is judged on its better half of frames (technical quality, composition, crop fit "
            "per the goal), minus points for camera shake, a very short clip and black or dark stretches. order='best' (default) "
            "or 'worst'; top, min_score, limit (1-200, default 20) and offset filter and page; measure_first (default true) "
            "measures new videos first. "+GOALDOC+"Needs ffmpeg. Read-only on videos."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def rank_list_best_videos(
        request: Context,
        paths: list[str],
        recursive: bool = True,
        order: Literal["best", "worst"] = "best",
        top: Annotated[int | None, Field(ge=1, le=10000)] = None,
        min_score: Annotated[float | None, Field(ge=0, le=100)] = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=200)] = 20,
        measure_first: bool = True,
        goal: Goal = "post_online",
        weights: dict[str, float] | None = None,
    ) -> ListBestVideosResult:
        """Ranked list of videos."""
        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.to_thread(video_service.best_videos, ctx, paths, recursive, order, top, min_score, offset,
                                             limit, measure_first, progress_reporter(request, loop), goal, weights)
        except RankError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result

    @mcp.tool(
        name="rank_copy_best_videos",
        description=(
            "Copy the best videos, and/or the best frame of each as a full-size JPEG, into a NEW folder as numbered files "
            "(001_clip.mp4, 001_clip_best-frame.jpg ...). what='videos' (default), 'frames' or 'both'. Selection works like "
            "rank_list_best_videos: paths, top (default 5), min_score, "+GOALDOC+"output_dir (full path; default PHOTOS_TOOLKIT_BEST_DIR "
            "or the toolkit's own 'best' folder) must be outside every scanned photo folder and outside the folders being ranked. "
            "Originals are never changed or moved and existing files are never overwritten. Nothing is copied unless "
            "dry_run=false AND confirm=true; the default dry run lists what would be copied."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False),
    )
    async def rank_copy_best_videos(
        request: Context,
        paths: list[str],
        goal: Goal = "post_online",
        weights: dict[str, float] | None = None,
        top: Annotated[int, Field(ge=1, le=500)] = 5,
        min_score: Annotated[float | None, Field(ge=0, le=100)] = None,
        what: Literal["videos", "frames", "both"] = "videos",
        recursive: bool = True,
        output_dir: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
        measure_first: bool = True,
    ) -> CopyBestVideosResult:
        """Copy the best videos or their best frames to a new folder."""
        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.to_thread(video_service.copy_best_videos, ctx, paths, goal, weights, top, min_score, what,
                                             recursive, output_dir, dry_run, confirm, measure_first, progress_reporter(request, loop))
        except RankError as exc:
            raise ToolError(str(exc)) from exc
        await asyncio.sleep(0)
        return result

    @mcp.tool(
        name="rank_check_people",
        description=(
            "Check the optional face model used to judge people in photos (closed eyes, smiles, faces cut off): is the "
            "mediapipe package installed, is there a face_landmarker.task file (set with PHOTOS_TOOLKIT_FACE_MODEL, or "
            "named face_landmarker.task in the models folder), does it load. With path (full path of one photo) it also "
            "shows what the model sees in that photo. Nothing is downloaded or changed."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def rank_check_people(path: str | None = None) -> PeopleCheckResult:
        """Check the face model."""
        try:
            return await asyncio.to_thread(service.check_people, ctx, path)
        except RankError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="rank_check_aesthetic",
        description=(
            "Check the optional learned \"looks good\" score: is onnxruntime installed, is the CLIP image model in place (the one "
            "from clip-check), is there an aesthetic head file (PHOTOS_TOOLKIT_AESTHETIC_MODEL, or aesthetic-head.pth/.npz/.json in "
            "the models folder), do the two match. With path (full path of one photo) it also shows the score that photo gets. "
            "Nothing is downloaded or changed."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def rank_check_aesthetic(path: str | None = None) -> AestheticCheckResult:
        """Check the aesthetic score setup."""
        try:
            return await asyncio.to_thread(service.check_aesthetic, ctx, path)
        except RankError as exc:
            raise ToolError(str(exc)) from exc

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
