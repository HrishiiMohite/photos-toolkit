"""The feature registry.

To add a feature: create a folder here with an __init__.py that exposes
register(mcp, ctx), then add the folder's name to FEATURES below. That is all.
"""
from __future__ import annotations

import importlib

from mcp.server.mcpserver import MCPServer

from ..core.context import AppContext

# Order matters only for the log output. One name per feature folder.
FEATURES: list[str] = [
    "system",
    "library",
    "match",
    "albums",
    "reports",
    "edit",
    "compress",
    "rank",
]


def register_all(mcp: MCPServer, ctx: AppContext) -> list[str]:
    """Import every listed feature and let it register its tools, resources and prompts."""
    registered: list[str] = []
    for name in FEATURES:
        module = importlib.import_module(f"{__package__}.{name}")
        module.register(mcp, ctx)
        ctx.logger.info("Registered feature: %s", name)
        registered.append(name)
    return registered
