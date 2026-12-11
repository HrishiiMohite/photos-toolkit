"""Feature `edit`: changing photos, always by writing a NEW file and never touching an original.

Finds phone screenshots, proposes crops, lets you approve or adjust them, and writes the approved crops as NEW files. See README.md in this folder
and docs/ADDING_A_FEATURE.md.
"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from ...core.context import AppContext
from .prompts import register_prompts
from .fix_tools import register_fix_tools
from .tools import register_tools


def register(mcp: MCPServer, ctx: AppContext) -> None:
    """Called once by the feature registry."""
    register_tools(mcp, ctx)
    register_fix_tools(mcp, ctx)
    register_prompts(mcp, ctx)
