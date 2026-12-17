"""A small wrapper around the official MCP client SDK.

It starts the photos-toolkit server as a child process (`python -m photos_toolkit_mcp_server`,
the same Python that runs this client) and talks to it over stdio.

    async with PhotosToolkitClient() as client:
        tools = await client.list_tools()
        result = await client.call_tool("library_get_status")
"""
from __future__ import annotations

import inspect
import json
import os
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any, Callable

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import MCPError

# Tools that can run for a long time get a long limit (seconds); everything else a short one.
LONG_TOOLS = {"library_scan_folder", "library_rehash_photos", "match_find_groups", "albums_create_local", "reports_export", "edit_find_screenshots", "edit_apply_crops", "edit_convert_photos", "edit_rotate_photos", "edit_suggest_dates", "edit_fix_dates", "compress_media", "rank_analyze_photos", "rank_list_best_photos", "rank_explain_photo", "rank_copy_best_photos", "rank_analyze_videos", "rank_list_best_videos", "rank_copy_best_videos"}
LONG_TIMEOUT = 6 * 3600
SHORT_TIMEOUT = 300

ProgressCallback = Callable[[float, float | None, str | None], Any]


class ToolCallError(Exception):
    """A tool or the server reported a problem. The message is meant for the person."""


@dataclass(frozen=True)
class ToolInfo:
    name: str
    description: str
    input_schema: dict
    read_only: bool = False

    @property
    def summary(self) -> str:
        """First sentence of the description."""
        text = " ".join(self.description.split())
        return text.split(". ")[0].rstrip(".") + "." if text else ""


class PhotosToolkitClient:
    """Start the server, call its tools and read its resources and prompts."""

    def __init__(self, *, data_dir: str | None = None, env: dict[str, str] | None = None,
                 verbose: bool = False, python: str | None = None) -> None:
        self._env = {**os.environ, **(env or {})}
        if data_dir:
            self._env["PHOTOS_TOOLKIT_DATA_DIR"] = data_dir
        self._verbose = verbose
        self._python = python or sys.executable
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self.server_name = ""
        self.server_version = ""

    # ---------- connection ----------

    async def __aenter__(self) -> "PhotosToolkitClient":
        stack = AsyncExitStack()
        try:
            params = StdioServerParameters(
                command=self._python, args=["-m", "photos_toolkit_mcp_server"], env=self._env,
            )
            errlog = sys.stderr if self._verbose else stack.enter_context(open(os.devnull, "w"))
            read, write = await stack.enter_async_context(stdio_client(params, errlog=errlog))
            session = await stack.enter_async_context(ClientSession(read, write))
            init = await session.initialize()
        except BaseException:
            await stack.aclose()
            raise
        self._stack, self._session = stack, session
        self.server_name = init.server_info.name
        self.server_version = init.server_info.version
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        if self._stack is not None:
            await self._stack.aclose()
        self._stack = self._session = None

    @property
    def session(self) -> ClientSession:
        if self._session is None:
            raise RuntimeError("The client is not connected. Use: async with PhotosToolkitClient() as client")
        return self._session

    # ---------- discovery ----------

    async def list_tools(self) -> list[ToolInfo]:
        result = await self.session.list_tools()
        return [
            ToolInfo(
                name=t.name, description=t.description or "", input_schema=dict(t.input_schema or {}),
                read_only=bool(t.annotations and t.annotations.read_only_hint),
            )
            for t in result.tools
        ]

    async def list_prompts(self) -> list[tuple[str, str]]:
        result = await self.session.list_prompts()
        return [(p.name, p.description or "") for p in result.prompts]

    async def list_resources(self) -> list[tuple[str, str]]:
        resources = await self.session.list_resources()
        templates = await self.session.list_resource_templates()
        return ([(str(r.uri), r.description or "") for r in resources.resources]
                + [(str(t.uri_template), t.description or "") for t in templates.resource_templates])

    # ---------- calls ----------

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None, *,
                        progress: ProgressCallback | None = None, timeout: float | None = None) -> dict[str, Any]:
        """Call a tool. Returns its structured result as a dict. Raises ToolCallError on any problem.

        Arguments that are None are left out, so the server's own defaults apply.
        """
        args = {k: v for k, v in (arguments or {}).items() if v is not None}
        limit = timeout or (LONG_TIMEOUT if name in LONG_TOOLS else SHORT_TIMEOUT)

        async def on_progress(done: float, total: float | None, message: str | None) -> None:
            if progress is not None:
                outcome = progress(done, total, message)
                if inspect.isawaitable(outcome):
                    await outcome

        try:
            result = await self.session.call_tool(
                name, args, read_timeout_seconds=limit, progress_callback=on_progress if progress else None
            )
        except MCPError as exc:
            raise ToolCallError(f"{name} did not finish: {exc}") from exc
        text = "\n".join(getattr(c, "text", "") for c in result.content if getattr(c, "text", None))
        if result.is_error:
            raise ToolCallError(_clean_error(text, name))
        if result.structured_content is not None:
            return dict(result.structured_content)
        return {"text": text}

    async def read_resource(self, uri: str) -> str:
        try:
            result = await self.session.read_resource(uri)
        except MCPError as exc:
            raise ToolCallError(f"Could not read {uri}: {exc}") from exc
        return "\n".join(getattr(c, "text", "") or "" for c in result.contents)

    async def get_prompt(self, name: str, arguments: dict[str, str] | None = None) -> str:
        try:
            result = await self.session.get_prompt(name, arguments or {})
        except MCPError as exc:
            raise ToolCallError(f"Could not get prompt {name}: {exc}") from exc
        return "\n\n".join(getattr(m.content, "text", "") for m in result.messages)


def _clean_error(text: str, tool: str) -> str:
    """Tool errors arrive as 'Error executing tool X: message'. Keep just the message."""
    prefix = f"Error executing tool {tool}:"
    message = text.strip()
    if message.startswith(prefix):
        message = message[len(prefix):].strip()
    return message or f"{tool} failed without a message."


def parse_value(text: str) -> Any:
    """For `key=value` arguments: numbers, true/false, null and JSON lists work; anything else is text."""
    try:
        return json.loads(text)
    except ValueError:
        return text
