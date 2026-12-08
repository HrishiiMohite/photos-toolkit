"""`photos-toolkit-client review`: look at the waiting crop proposals one by one and decide.

For each screenshot a picture is opened with the screenshot (the crop outlined in red) on the left and the
cropped result on the right. You answer one letter. Nothing is cropped until the very end, and only after a
plan has been shown and you said yes. The function takes its input and output as arguments so it can be tested.
"""
from __future__ import annotations

import base64
import io
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PIL import Image

from .client import PhotosToolkitClient, ToolCallError
from .formatting import format_result

HELP = ("  a = approve   r = reject   s = skip for now   2, 3... = use that alternative (1 = best guess)\n"
        "  b = type your own box   p = show the picture again   q = stop here   ? = this help")


def side_by_side(before_uri: str, after_uri: str, height: int = 640) -> Image.Image:
    """One picture: the screenshot with the crop outlined, then the cropped result."""
    def decode(uri: str) -> Image.Image:
        return Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))).convert("RGB")
    pictures = []
    for img in (decode(before_uri), decode(after_uri)):
        scale = height / img.height
        pictures.append(img.resize((max(1, round(img.width * scale)), height), Image.Resampling.LANCZOS))
    gap = 24
    canvas = Image.new("RGB", (sum(p.width for p in pictures) + gap, height), (40, 40, 40))
    x = 0
    for p in pictures:
        canvas.paste(p, (x, 0))
        x += p.width + gap
    return canvas


def open_in_viewer(path: Path) -> bool:
    """Open a picture in the computer's normal viewer. Returns False if that was not possible."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))                                       # type: ignore[attr-defined]
        else:
            tool = "open" if sys.platform == "darwin" else "xdg-open"
            if shutil.which(tool) is None:
                return False
            subprocess.Popen([tool, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def _describe(p: dict, number: int, total: int) -> list[str]:
    box = p["box"]
    cut = 1 - (box[2] - box[0]) * (box[3] - box[1]) / (p["image_width"] * p["image_height"])
    lines = [f"--- {number} of {total}:  {p['name']}  ({p['image_width']}x{p['image_height']})  id {p['proposal_id']} ---",
             f"  {'Clear edges (sure)' if p['confidence'] == 'sure' else 'CHECK: please look closely'}. "
             f"Crop rows {box[1]}-{box[3]}, columns {box[0]}-{box[2]}, cuts away {cut:.0%}"
             f"{' (your own box)' if p['box_adjusted'] else ''}"]
    if len(p["candidates"]) > 1:
        chosen = p["chosen"] + 1 if not p["box_adjusted"] else None
        for i, c in enumerate(p["candidates"], start=1):
            mark = "  <- selected" if i == chosen else ""
            lines.append(f"    {i}. rows {c['top']}-{c['bottom']}{mark}")
    return lines


async def run_review(
    client: PhotosToolkitClient, *, ask: Callable[[str], str], say: Callable[[str], None] = print,
    show: Callable[[Path], bool] | None = open_in_viewer, workdir: Path | None = None,
) -> int:
    """Returns 0 when finished normally, 1 if some crops failed."""
    listing = await client.call_tool("edit_list_proposals", {"status": "proposed", "limit": 200})
    waiting = listing["proposals"]
    if not waiting:
        counts = listing["counts"]
        say("Nothing is waiting for a decision. " + (
            f"{counts['approved']} approved crop(s) are ready: run 'crop' to write them." if counts["approved"]
            else "Run 'find-screenshots' first if you have not yet."))
        return 0
    say(f"{len(waiting)} screenshot(s) are waiting. I will open each one as: screenshot with the crop outlined in red "
        "on the left, the result on the right.\n" + HELP + "\nNothing is cropped until the end, after you confirm.\n")

    own_dir = workdir is None
    folder = workdir or Path(tempfile.mkdtemp(prefix="photos-toolkit-review-"))
    approved = rejected = 0
    try:
        for number, proposal in enumerate(waiting, start=1):
            pid = proposal["proposal_id"]
            current = proposal
            showing = True
            while True:
                if showing:
                    for line in _describe(current, number, len(waiting)):
                        say(line)
                    await _show_picture(client, pid, current, folder, show, say)
                showing = False
                answer = ask("  Your choice [a/r/s/2.../b/p/q/?]: ").strip().lower()
                if answer in ("a", "approve", "y", "yes"):
                    await client.call_tool("edit_update_proposal", {"proposal_ids": [pid], "status": "approved"})
                    approved += 1
                    say("  approved.\n")
                    break
                if answer in ("r", "reject", "n", "no"):
                    await client.call_tool("edit_update_proposal", {"proposal_ids": [pid], "status": "rejected"})
                    rejected += 1
                    say("  rejected.\n")
                    break
                if answer in ("s", "skip", ""):
                    say("  skipped (still waiting).\n")
                    break
                if answer in ("q", "quit"):
                    say("Stopped. Decisions so far are saved.")
                    return await _finish(client, approved, rejected, ask, say)
                if answer in ("?", "h", "help"):
                    say(HELP)
                    continue
                if answer in ("p", "picture"):
                    await _show_picture(client, pid, current, folder, show, say)
                    continue
                if answer.isdigit() and 1 <= int(answer) <= len(current["candidates"]):
                    try:
                        data = await client.call_tool("edit_update_proposal", {"proposal_ids": [pid], "candidate": int(answer)})
                    except ToolCallError as exc:
                        say(f"  {exc}")
                        continue
                    current, showing = data["updated"][0], True
                    continue
                if answer in ("b", "box"):
                    box = _read_box(ask(f"  Box as LEFT TOP RIGHT BOTTOM in pixels (picture is {proposal['image_width']}x{proposal['image_height']}): "))
                    if box is None:
                        say("  That needs four whole numbers, for example: 0 380 720 1050")
                        continue
                    try:
                        data = await client.call_tool("edit_update_proposal", {"proposal_ids": [pid], "box": box})
                    except ToolCallError as exc:
                        say(f"  {exc}")
                        continue
                    current, showing = data["updated"][0], True
                    continue
                say("  I did not understand that. Type ? for help.")
        return await _finish(client, approved, rejected, ask, say)
    finally:
        if own_dir:
            shutil.rmtree(folder, ignore_errors=True)


def _read_box(text: str) -> list[int] | None:
    parts = text.replace(",", " ").split()
    if len(parts) != 4 or not all(p.lstrip("-").isdigit() for p in parts):
        return None
    return [int(p) for p in parts]


async def _show_picture(client, pid: int, proposal: dict, folder: Path, show, say) -> None:
    try:
        preview = await client.call_tool("edit_preview_crop", {"proposal_id": pid, "box": proposal["box"]}
                                         if proposal["box_adjusted"] else {"proposal_id": pid, "candidate": proposal["chosen"] + 1})
    except ToolCallError as exc:
        say(f"  (no picture: {exc})")
        return
    path = folder / f"review-{pid}.jpg"
    side_by_side(preview["before"], preview["after"]).save(path, quality=88)
    if show is None:
        return
    if not show(path):
        say(f"  (could not open a viewer; open this file yourself: {path})")


async def _finish(client, approved: int, rejected: int, ask, say) -> int:
    counts = (await client.call_tool("edit_list_proposals", {"limit": 1}))["counts"]
    say(f"\nThis session: {approved} approved, {rejected} rejected. "
        f"Overall: {counts['approved']} approved, {counts['proposed']} waiting, {counts['rejected']} rejected, {counts['applied']} cropped.")
    if not counts["approved"]:
        return 0
    plan = await client.call_tool("edit_apply_crops", {})
    say("\n" + format_result("crop", plan))
    if plan["output_dir_chosen_by_caller"] is False:
        say("(To use another folder, answer 'n' and run: crop --output-dir /full/path --yes)")
    if ask(f"\nWrite these {sum(i['status'] == 'new' for i in plan['items'])} new file(s) now? [y/N] ").strip().lower() not in ("y", "yes"):
        say("Nothing was written. Run 'crop' later to see the plan again.")
        return 0
    done = await client.call_tool("edit_apply_crops", {"dry_run": False, "confirm": True})
    say("\n" + format_result("crop", done))
    return 1 if done["failed"] else 0