"""system_* tools: check that the toolkit is set up, and set it up if not."""
from __future__ import annotations

import importlib.util
import json
import platform as py_platform  # Python's own module; ours is core.platform
import sys
from typing import Literal

import imagehash
import PIL
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from ...core.context import AppContext
from ...core.db import LATEST_VERSION
from ...core.ffmpeg import ffmpeg_status
from ...core.imaging import heic_support
from ...core.platform import format_bytes, free_disk_bytes

SERVER_VERSION = "0.1.0"
MIN_FREE_BYTES = 1024**3  # warn below 1 GB free

CheckStatus = Literal["ok", "missing", "problem", "optional"]


class SetupCheck(BaseModel):
    """One line of the setup report."""

    name: str
    status: CheckStatus = Field(description="ok, missing (bootstrap can fix it), problem, or optional")
    detail: str


class SetupReport(BaseModel):
    """What system_check_setup returns."""

    ready: bool = Field(description="True when nothing is missing and nothing is broken")
    needs_bootstrap: bool = Field(description="True when folders or the database must be created or upgraded")
    summary: str
    checks: list[SetupCheck]
    notes: list[str] = Field(default_factory=list)
    data_dir: str


class BootstrapResult(BaseModel):
    """What system_bootstrap returns."""

    actions: list[str] = Field(description="What was created or upgraded; empty if everything already existed")
    notes: list[str] = Field(default_factory=list)
    report: SetupReport


def build_report(ctx: AppContext) -> SetupReport:
    """Inspect the installation WITHOUT changing anything."""
    s = ctx.settings
    checks: list[SetupCheck] = [
        SetupCheck(name="Python", status="ok", detail=f"{py_platform.python_version()} on {sys.platform}")
    ]

    folders = [
        ("Data folder", s.data_dir), ("Cache folder", s.cache_dir), ("Log folder", s.log_dir),
        ("Reports folder", s.reports_dir), ("Thumbnails folder", s.thumbs_dir), ("Models folder", s.models_dir),
    ]
    folders_missing = False
    for label, path in folders:
        if path.is_dir():
            checks.append(SetupCheck(name=label, status="ok", detail=str(path)))
        else:
            folders_missing = True
            checks.append(SetupCheck(name=label, status="missing", detail=f"{path} does not exist yet"))

    db_needs_work = False
    if not s.db_path.exists():
        db_needs_work = True
        checks.append(SetupCheck(name="Database", status="missing", detail=f"{s.db_path} does not exist yet"))
    else:
        try:
            version = ctx.db.schema_version()
            with ctx.db.session() as conn:
                photos = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0] if version >= 1 else 0
            if version == LATEST_VERSION:
                checks.append(SetupCheck(name="Database", status="ok",
                                         detail=f"schema version {version}, {photos} photos indexed"))
            else:
                db_needs_work = True
                checks.append(SetupCheck(name="Database", status="missing",
                                         detail=f"schema version {version}, needs upgrade to {LATEST_VERSION}"))
        except Exception as exc:
            checks.append(SetupCheck(name="Database", status="problem", detail=f"cannot open it: {exc}"))

    checks.append(SetupCheck(name="Pillow (image reading)", status="ok", detail=f"version {PIL.__version__}"))
    checks.append(SetupCheck(name="imagehash (matching)", status="ok", detail=f"version {imagehash.__version__}"))
    heic_ok, heic_message = heic_support()
    checks.append(SetupCheck(name="HEIC/HEIF support", status="ok" if heic_ok else "problem", detail=heic_message))

    free = free_disk_bytes(s.data_dir)
    checks.append(SetupCheck(
        name="Free disk space", status="ok" if free >= MIN_FREE_BYTES else "problem",
        detail=f"{format_bytes(free)} free where the data folder lives",
    ))

    clip_status = "optional"
    if importlib.util.find_spec("onnxruntime") is None:
        clip_detail = ("Not installed. Only needed for method='clip'. Install it with: uv sync --extra clip. "
                       "Everything else works without it.")
    elif not s.clip_model_path.is_file():
        clip_detail = (f"onnxruntime is installed, but there is no model file at {s.clip_model_path}. "
                       "Download one (see docs/CLIP.md) or set PHOTOS_TOOLKIT_CLIP_MODEL.")
    else:
        clip_status = "ok"
        clip_detail = (f"onnxruntime is installed and the model file {s.clip_model_path.name} "
                       f"({format_bytes(s.clip_model_path.stat().st_size)}) is in place. "
                       "Run clip-check to test it.")
    checks.append(SetupCheck(name="CLIP (optional)", status=clip_status, detail=clip_detail))

    ffmpeg_ok, ffmpeg_detail = ffmpeg_status(s.ffmpeg)
    checks.append(SetupCheck(name="ffmpeg (video compression, optional)", status="ok" if ffmpeg_ok else "optional",
                             detail=ffmpeg_detail))

    broken = [c for c in checks if c.status in ("missing", "problem")]
    needs_bootstrap = folders_missing or db_needs_work
    if not broken:
        summary = "Everything is set up and working."
    elif needs_bootstrap:
        summary = "Some folders or the database are missing. Run system_bootstrap to create them."
    else:
        summary = "Setup has problems: " + "; ".join(f"{c.name}: {c.detail}" for c in broken)
    return SetupReport(
        ready=not broken, needs_bootstrap=needs_bootstrap, summary=summary, checks=checks,
        notes=["Videos are skipped in v1. Only JPEG, PNG, WEBP and HEIC/HEIF photos are read.",
               "The server never deletes, moves or modifies your original photos."],
        data_dir=str(s.data_dir),
    )


def register(mcp: MCPServer, ctx: AppContext) -> None:
    """Add the system tools and resources to the server."""

    @mcp.tool(
        name="system_check_setup",
        description=(
            "Check whether photos-toolkit is installed and ready, without changing anything. "
            "Use this first in a new session, or when another tool fails unexpectedly. "
            "Returns a report with: ready (true/false), needs_bootstrap, a plain-language summary, "
            "and one check per item (folders, database, image libraries, HEIC support, disk space, "
            "optional CLIP)."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    def system_check_setup() -> SetupReport:
        """Report setup status."""
        return build_report(ctx)

    @mcp.tool(
        name="system_bootstrap",
        description=(
            "Create or repair the toolkit's own folders and database (data, cache, logs, reports, "
            "thumbnails, models) and upgrade the database schema if needed. Use it when "
            "system_check_setup says needs_bootstrap is true. It is safe to run repeatedly. "
            "It only writes inside the toolkit's own data folders, never to your photos, and it "
            "downloads nothing. Returns what was created and a fresh setup report."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    def system_bootstrap() -> BootstrapResult:
        """Create folders and the database."""
        s = ctx.settings
        actions: list[str] = []
        for label, path in [("data", s.data_dir), ("cache", s.cache_dir), ("log", s.log_dir),
                            ("reports", s.reports_dir), ("thumbnails", s.thumbs_dir), ("models", s.models_dir)]:
            if not path.is_dir():
                actions.append(f"Created {label} folder: {path}")
        s.ensure_dirs()
        before = ctx.db.schema_version() if s.db_path.exists() else None
        version = ctx.db.initialize()
        if before is None:
            actions.append(f"Created database (schema version {version}): {s.db_path}")
        elif before < version:
            actions.append(f"Upgraded database from version {before} to {version}")
        ctx.logger.info("system_bootstrap finished: %d action(s)", len(actions))
        return BootstrapResult(
            actions=actions,
            notes=["No optional model files are needed yet, so nothing was downloaded."],
            report=build_report(ctx),
        )

    @mcp.resource(
        "photo://system/diagnostics",
        name="system_diagnostics",
        description="Versions, operating system and folder locations. Attach this when reporting a problem.",
        mime_type="application/json",
    )
    def system_diagnostics() -> str:
        """Diagnostics as JSON text."""
        s = ctx.settings
        return json.dumps({
            "photos_toolkit": SERVER_VERSION,
            "python": py_platform.python_version(),
            "os": py_platform.platform(),
            "pillow": PIL.__version__,
            "imagehash": imagehash.__version__,
            "data_dir": str(s.data_dir),
            "cache_dir": str(s.cache_dir),
            "log_dir": str(s.log_dir),
            "database": str(s.db_path),
        }, indent=2)
