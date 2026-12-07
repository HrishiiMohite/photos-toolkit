"""edit_* tools."""
from __future__ import annotations

import asyncio
from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ...core.context import AppContext
from . import service
from .identify import DEFAULT_MIN_SCORE
from .models import FindScreenshotsResult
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