"""albums_* tools: suggest and build local album folders from match results."""
from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ...core.context import AppContext
from . import service
from .models import CreateResult, SuggestResult
from .service import AlbumError

OUTPUT_DIR_HELP = (
    "output_dir is optional: the full path of the folder where album folders go (for example "
    "~/Pictures/photos-toolkit-albums or C:\\Users\\me\\Pictures\\albums). If omitted, the PHOTOS_TOOLKIT_ALBUMS_DIR setting is used, "
    "otherwise a folder inside the toolkit's data folder. It cannot be inside a folder that was scanned."
)


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    """Add the albums tools to the server."""

    @mcp.tool(
        name="albums_suggest",
        description=(
            "Suggest local album folders built from the latest match_find_groups results: one album per "
            "group of duplicate or look-alike photos, named like 'Similar 0003 - IMG_1234'. Shows which "
            "photos each album would hold and where the folders would be. Creates NOTHING. "
            + OUTPUT_DIR_HELP
        ),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    def albums_suggest(
        output_dir: str | None = None,
        match_type: Literal["any", "exact", "similar"] = "any",
        min_members: Annotated[int, Field(ge=2, le=100)] = 2,
        max_albums: Annotated[int, Field(ge=1, le=500)] = 50,
    ) -> SuggestResult:
        """Plan albums without creating anything."""
        try:
            return service.suggest(ctx, output_dir, match_type, min_members, max_albums)
        except AlbumError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="albums_create_local",
        description=(
            "Create album folders on this computer from match groups. Each album holds links (or copies) "
            "of the photos in one group; the ORIGINAL photos are never moved, changed or deleted, and "
            "existing files are never overwritten. SAFE BY DEFAULT: dry_run=true only shows the plan. To "
            "really create folders you must pass BOTH dry_run=false AND confirm=true, so always show the "
            "dry-run plan to the person and get their agreement first. link_mode 'auto' tries symbolic "
            "links, then hard links, then copies. group_ids limits it to specific groups (default: all). "
            + OUTPUT_DIR_HELP
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def albums_create_local(
        output_dir: str | None = None,
        group_ids: list[int] | None = None,
        match_type: Literal["any", "exact", "similar"] = "any",
        dry_run: bool = True,
        confirm: bool = False,
        link_mode: Literal["auto", "symlink", "hardlink", "copy"] = "auto",
        max_albums_shown: Annotated[int, Field(ge=1, le=500)] = 50,
    ) -> CreateResult:
        """Create (or preview) album folders."""
        try:
            return await asyncio.to_thread(
                service.create_local, ctx, output_dir, group_ids, match_type, dry_run, confirm, link_mode, max_albums_shown
            )
        except AlbumError as exc:
            raise ToolError(str(exc)) from exc
