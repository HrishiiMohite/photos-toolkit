"""Feature `rank`: finding the best photos (and, in later stages, videos) in a folder.

A photo gets a score from 0 to 100 made of layers: technical quality (sharpness, exposure, noise, resolution),
later composition and colour, people, and a learned aesthetic score. Every part is explainable in plain words.
Nothing here changes, moves or deletes a photo. See docs/RANK.md (added in the next stage).
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from ...core.context import AppContext
from .tools import register_tools


def register(mcp: MCPServer, ctx: AppContext) -> None:
    """Called once by the feature registry."""
    register_tools(mcp, ctx)
