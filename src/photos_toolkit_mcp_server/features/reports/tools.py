"""reports_* tools."""
from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ...core.context import AppContext
from . import service
from .models import ExportResult
from .service import ReportError


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    """Add the reports tools to the server."""

    @mcp.tool(
        name="reports_export",
        description=(
            "Write the latest match_find_groups results to a report FILE on this computer. format='html' "
            "(default) is a page to open in a browser, with thumbnails side by side, the suggested keeper "
            "highlighted and the reclaimable space; 'csv' opens in Excel/Sheets (one row per photo); 'json' "
            "is for programs. output_dir is optional: the full path of the folder to write into (for "
            "example ~/Documents/photo-reports or C:\\Users\\me\\Documents\\reports); if omitted, PHOTOS_TOOLKIT_REPORTS_DIR or the "
            "toolkit's own reports folder is used. Creates a new file every time and never overwrites. "
            "Changes no photos. Returns the file path and totals."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False),
    )
    async def reports_export(
        format: Literal["csv", "json", "html"] = "html",
        output_dir: str | None = None,
        include_album_copies: bool = False,
        include_thumbnails: bool = True,
        thumbnail_size: Annotated[int, Field(ge=64, le=400)] = 140,
        max_groups: Annotated[int, Field(ge=1, le=100000)] = 500,
    ) -> ExportResult:
        """Export a report file."""
        try:
            return await asyncio.to_thread(
                service.export, ctx, format, output_dir, include_album_copies, include_thumbnails,
                thumbnail_size, max_groups,
            )
        except ReportError as exc:
            raise ToolError(str(exc)) from exc
