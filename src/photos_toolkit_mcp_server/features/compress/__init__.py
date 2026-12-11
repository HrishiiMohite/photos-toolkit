"""Feature `compress`: making photos (and, in the next stage, videos) smaller as NEW files.

Pick a folder or single files, choose how strong the compression is, see a plan with an estimate, then confirm.
The originals are never changed, moved or deleted, and no existing file is overwritten. See docs/COMPRESS.md and
docs/ADDING_A_FEATURE.md.
"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from ...core.context import AppContext
from .tools import register_tools


def register(mcp: MCPServer, ctx: AppContext) -> None:
    """Called once by the feature registry."""
    register_tools(mcp, ctx)
