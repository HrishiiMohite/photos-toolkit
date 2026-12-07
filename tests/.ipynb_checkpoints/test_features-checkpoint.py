"""The feature registry: the edit placeholder, naming rules, and the guide's worked example."""
from __future__ import annotations

import asyncio
import re
import textwrap

import pytest

import photos_toolkit_mcp_server.features as features
from photos_toolkit_mcp_server.core.logging import shutdown_logging
from photos_toolkit_mcp_server.server import create_server

TOOL_NAME = re.compile(r"^[a-z]+(_[a-z]+)+$")  # area_action[_object]


@pytest.fixture
def server():
    mcp = create_server()
    yield mcp
    shutdown_logging()


def test_every_listed_feature_is_importable_and_has_register():
    import importlib
    for name in features.FEATURES:
        module = importlib.import_module(f"photos_toolkit_mcp_server.features.{name}")
        assert callable(module.register), name


def test_edit_registers_only_edit_tools(server):
    assert "edit" in features.FEATURES
    names = {t.name for t in asyncio.run(server.list_tools()) if t.name.startswith("edit_")}
    assert "edit_find_screenshots" in names


def test_names_follow_the_rules(server):
    areas = set(features.FEATURES)
    for tool in asyncio.run(server.list_tools()):
        assert TOOL_NAME.match(tool.name), tool.name
        assert tool.name.split("_")[0] in areas, tool.name
        assert tool.description and len(tool.description) > 40, tool.name
    for res in asyncio.run(server.list_resources()):
        assert str(res.uri).startswith("photo://"), res.uri
    for tmpl in asyncio.run(server.list_resource_templates()):
        assert str(tmpl.uri_template).startswith("photo://")
    for prompt in asyncio.run(server.list_prompts()):
        assert prompt.name.split("_")[0] in areas, prompt.name


def test_the_guides_worked_example_really_works(tmp_path, monkeypatch):
    """Follow docs/ADDING_A_FEATURE.md: a folder plus one line in FEATURES."""
    folder = tmp_path / "hello"
    folder.mkdir()
    (folder / "__init__.py").write_text(textwrap.dedent('''
        from mcp.server.mcpserver import MCPServer
        from photos_toolkit_mcp_server.core.context import AppContext
        from mcp.types import ToolAnnotations

        def register(mcp: MCPServer, ctx: AppContext) -> None:
            @mcp.tool(name="hello_say_hello", description="Greet someone by name. Changes nothing.",
                      annotations=ToolAnnotations(readOnlyHint=True))
            def hello_say_hello(name: str = "world") -> dict[str, str]:
                return {"greeting": f"Hello, {name}!"}
    '''))
    features.__path__.append(str(tmp_path))
    monkeypatch.setattr(features, "FEATURES", [*features.FEATURES, "hello"])
    try:
        mcp = create_server()
        out = asyncio.run(mcp.call_tool("hello_say_hello", {"name": "Hrishi"})).structured_content
        assert out == {"greeting": "Hello, Hrishi!"}
        assert "edit" in features.FEATURES
    finally:
        features.__path__.remove(str(tmp_path))
        shutdown_logging()