"""Feature `edit`: changing photos, always by writing a NEW file and never touching an original.

Today it finds phone screenshots and proposes crops (edit_find_screenshots). See README.md in this folder
and docs/ADDING_A_FEATURE.md.
"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from ...core.context import AppContext
from .tools import register_tools


def register(mcp: MCPServer, ctx: AppContext) -> None:
    """Called once by the feature registry."""
    register_tools(mcp, ctx)