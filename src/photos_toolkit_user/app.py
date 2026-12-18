"""The local web app: one page that drives the photos-toolkit server.

It only talks to the toolkit through photos_toolkit_mcp_client (the same commands as the CLI), and
it listens on 127.0.0.1 only, so other computers cannot reach it. Because any web page you visit
could try to talk to a local server, every request is checked: the Host and Origin headers must be
this app's own, and every change (POST) must carry the header X-Photos-Toolkit: 1, which a
foreign web page cannot send.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import socket
import sys
import threading
import uuid
import webbrowser
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from photos_toolkit_mcp_client import PhotosToolkitClient, ToolCallError
from photos_toolkit_mcp_client.commands import BY_NAME, CommandError, discover, execute, parse_line
from photos_toolkit_mcp_client.formatting import format_result, strip_thumbnails

from .folders import FolderError, list_folder, make_folder

STATIC_DIR = Path(__file__).parent / "static"
DEFAULT_PORT = 8765
MAX_JOBS = 100
REPORT_TYPES = {"html": "text/html; charset=utf-8", "csv": "text/csv; charset=utf-8", "json": "application/json"}
PAGE_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'")
REPORT_CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"


def default_port() -> int:
    text = os.environ.get("PHOTOS_TOOLKIT_WEB_PORT", "").strip()
    if not text:
        return DEFAULT_PORT
    try:
        port = int(text)
    except ValueError:
        raise ValueError(f"PHOTOS_TOOLKIT_WEB_PORT must be a number, got {text!r}") from None
    if not 1024 <= port <= 65535:
        raise ValueError("PHOTOS_TOOLKIT_WEB_PORT must be between 1024 and 65535")
    return port


# ---------- background jobs (a scan can take minutes, so the page polls for progress) ----------

@dataclass
class Job:
    id: str
    command: str
    status: str = "running"            # running | done | error
    done: float = 0
    total: float | None = None
    message: str = ""
    data: dict | None = None
    text: str = ""
    error: str | None = None

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "command": self.command, "status": self.status, "done": self.done,
                "total": self.total, "message": self.message, "data": self.data, "text": self.text,
                "error": self.error}


class RunRequest(BaseModel):
    command: str
    args: dict[str, Any] = Field(default_factory=dict)


class LineRequest(BaseModel):
    line: str


class NewFolder(BaseModel):
    parent: str
    name: str


class CropUpdate(BaseModel):
    """A decision about crop proposals. Only records the decision; nothing is cropped."""

    proposal_ids: list[int] | None = None
    all_sure: bool = False
    status: str | None = None
    candidate: int | None = None
    box: list[int] | None = None


def _check_values(command: str, values: dict[str, Any]) -> None:
    cmd = BY_NAME.get(command)
    if cmd is None:
        raise CommandError(f"Unknown command '{command}'. Try: {', '.join(BY_NAME)}")
    missing = [p.name for p in cmd.params if p.required and values.get(p.dest) in (None, "")]
    if missing:
        raise CommandError(f"'{command}' needs: {', '.join(missing)}")


def create_app(port: int = DEFAULT_PORT, extra_allowed_hosts: set[str] | None = None,
               data_dir: str | None = None) -> FastAPI:
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}", *(extra_allowed_hosts or set())}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            client = await PhotosToolkitClient(data_dir=data_dir).__aenter__()
        except Exception as exc:
            raise RuntimeError(f"Could not start the photos-toolkit server: {exc!r}. "
                               "Try: photos-toolkit-client --verbose setup") from exc
        app.state.client = client
        app.state.jobs = OrderedDict()
        app.state.tasks = set()
        try:
            yield
        finally:
            await client.__aexit__(None, None, None)

    app = FastAPI(title="photos-toolkit", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host", "") not in allowed:
            return JSONResponse({"error": "Unexpected Host header. Open the app at http://127.0.0.1:%d" % port}, 403)
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] not in allowed:
            return JSONResponse({"error": "Requests from other web pages are not allowed."}, 403)
        if request.method not in ("GET", "HEAD") and request.headers.get("x-photos-toolkit") != "1":
            return JSONResponse({"error": "Missing X-Photos-Toolkit header."}, 403)
        return await call_next(request)

    def start_job(command: str, values: dict[str, Any]) -> Job:
        _check_values(command, values)
        jobs: OrderedDict[str, Job] = app.state.jobs
        job = Job(id=uuid.uuid4().hex[:12], command=command)
        jobs[job.id] = job
        while len(jobs) > MAX_JOBS:
            jobs.popitem(last=False)

        def progress(done: float, total: float | None, message: str | None) -> None:
            job.done, job.total = done, total
            job.message = message or job.message

        async def work() -> None:
            try:
                data = await execute(app.state.client, command, values, progress=progress)
                job.data, job.text = strip_thumbnails(data), format_result(command, data)
                job.status = "done"
            except (ToolCallError, CommandError) as exc:
                job.error, job.status = str(exc), "error"
            except Exception as exc:  # the server process died or the connection broke
                job.error = f"The toolkit server stopped responding ({exc!r}). Restart the web app."
                job.status = "error"

        task = asyncio.create_task(work())
        app.state.tasks.add(task)
        task.add_done_callback(app.state.tasks.discard)
        return job

    async def quick(command: str, values: dict[str, Any]) -> JSONResponse:
        try:
            _check_values(command, values)
            return JSONResponse(await execute(app.state.client, command, values))
        except (ToolCallError, CommandError) as exc:
            return JSONResponse({"error": str(exc)}, 400)

    # ---------- pages ----------

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html, headers={"Content-Security-Policy": PAGE_CSP, "Cache-Control": "no-store"})

    @app.get("/report/latest")
    async def latest_report():
        import json
        info = json.loads((await execute(app.state.client, "resource", {"uri": "photo://reports/latest"}))["text"])
        if not info.get("exists"):
            return JSONResponse({"error": info.get("message", "No report has been exported yet.")}, 404)
        path = Path(info["path"])  # recorded by the toolkit itself; the request cannot choose a path
        return FileResponse(path, media_type=REPORT_TYPES.get(info["format"], "application/octet-stream"),
                            headers={"Content-Security-Policy": REPORT_CSP, "Cache-Control": "no-store"})

    # ---------- API ----------

    @app.get("/api/info")
    async def info():
        found = await discover(app.state.client)
        return {"server": app.state.client.server_name, "version": app.state.client.server_version,
                "commands": [{"name": c.name, "help": c.help} for c in found.available],
                "unavailable": [c.name for c in found.unavailable],
                "other_tools": [t.name for t in found.uncovered]}

    @app.get("/api/status")
    async def status():
        return await quick("status", {})

    @app.get("/api/folders")
    async def folders(path: str = "", files: bool = False):
        return await asyncio.to_thread(list_folder, path, files)

    @app.post("/api/folders/new")
    async def folders_new(body: NewFolder):
        try:
            return await asyncio.to_thread(make_folder, body.parent, body.name)
        except FolderError as exc:
            return JSONResponse({"error": str(exc)}, 400)

    @app.get("/api/media")
    async def media_summary(path: str, recursive: bool = True):
        values: dict[str, Any] = {"path": path, "limit": 1}
        if not recursive:
            values["no_recursive"] = True
        return await quick("media", values)

    @app.post("/api/run", status_code=202)
    async def run(body: RunRequest):
        try:
            return {"job_id": start_job(body.command, body.args).id}
        except CommandError as exc:
            return JSONResponse({"error": str(exc)}, 400)

    @app.post("/api/command", status_code=202)
    async def command_box(body: LineRequest):
        try:
            name, values = parse_line(body.line)
            return {"job_id": start_job(name, values).id}
        except CommandError as exc:
            return JSONResponse({"error": str(exc)}, 400)

    @app.get("/api/jobs/{job_id}")
    async def job(job_id: str):
        found = app.state.jobs.get(job_id)
        if found is None:
            return JSONResponse({"error": "Unknown job."}, 404)
        return found.public()

    @app.get("/api/groups")
    async def groups(offset: int = 0, limit: int = 10, match_type: str = "any", include_album_copies: bool = False):
        return await quick("groups", {"offset": max(offset, 0), "limit": min(max(limit, 1), 50),
                                      "match_type": match_type, "include_album_copies": include_album_copies})

    @app.get("/api/groups/{group_id}/preview")
    async def preview(group_id: int, thumbnail_size: int = 160):
        return await quick("preview", {"group_id": group_id, "thumbnail_size": min(max(thumbnail_size, 64), 512)})

    # ---------- cropping screenshots: reading and deciding (finding and writing go through /api/run) ----------

    @app.get("/api/crops")
    async def crops(status: str | None = None, confidence: str | None = None, offset: int = 0, limit: int = 20):
        return await quick("proposals", {"status": status, "confidence": confidence,
                                         "offset": max(offset, 0), "limit": min(max(limit, 1), 100)})

    @app.get("/api/crops/{proposal_id}/preview")
    async def crop_preview(proposal_id: int, candidate: int | None = None, box: str | None = None,
                           max_side: int = 900, outline: bool = False):
        try:
            numbers = [int(part) for part in box.split(",")] if box else None
        except ValueError:
            return JSONResponse({"error": "box must be four whole numbers: left,top,right,bottom"}, 400)
        return await quick("crop-preview", {"proposal_id": proposal_id, "candidate": candidate, "box": numbers,
                                            "max_side": min(max(max_side, 128), 1200), "no_outline": not outline})

    @app.get("/api/photos")
    async def photos(folder: str = "", offset: int = 0, limit: int = 24):
        return await quick("photos", {"folder": folder or None, "offset": max(offset, 0), "limit": min(max(limit, 1), 60)})

    # ---------- best photos and videos: reading the ranking (measuring and copying go through /api/run) ----------

    def _best_values(goal: str, order: str, offset: int, limit: int) -> dict[str, Any]:
        return {"goal": goal if goal in ("post_online", "keep_memories", "technical_only") else "post_online",
                "worst": order == "worst", "offset": max(offset, 0),
                "limit": min(max(limit, 1), 60), "no_measure": True}

    @app.get("/api/best")
    async def best_photos(folder: str = "", goal: str = "post_online", order: str = "best", offset: int = 0, limit: int = 24):
        return await quick("best", {**_best_values(goal, order, offset, limit), "folder": folder or None, "thumbnail_size": 240})

    @app.get("/api/best-videos")
    async def best_videos(folder: str, goal: str = "post_online", order: str = "best", offset: int = 0, limit: int = 24):
        return await quick("best-videos", {**_best_values(goal, order, offset, limit), "paths": [folder]})

    @app.post("/api/crops/update")
    async def crops_update(body: CropUpdate):
        return await quick("update-proposal", {"ids": body.proposal_ids, "all_sure": body.all_sure,
                                               "status": body.status, "candidate": body.candidate, "box": body.box})

    return app


def _port_in_use(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="photos-toolkit-web", description="Open the photos-toolkit web page.")
    parser.add_argument("--port", type=int, help=f"Port to listen on (default {DEFAULT_PORT}, or PHOTOS_TOOLKIT_WEB_PORT)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the page in a browser")
    parser.add_argument("--data-dir", help="Use this folder for the toolkit's data")
    args = parser.parse_args(argv)
    try:
        port = args.port or default_port()
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if not 1024 <= port <= 65535:
        print("Error: the port must be between 1024 and 65535.", file=sys.stderr)
        return 2
    if _port_in_use(port):
        print(f"Error: port {port} is already in use (is photos-toolkit-web already running?). "
              f"Use --port, or set PHOTOS_TOOLKIT_WEB_PORT.", file=sys.stderr)
        return 1
    import uvicorn

    url = f"http://127.0.0.1:{port}"
    print(f"photos-toolkit is running at {url}  (press Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, args=(url,)).start()
    try:
        uvicorn.run(create_app(port, data_dir=args.data_dir), host="127.0.0.1", port=port, log_level="warning")
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
