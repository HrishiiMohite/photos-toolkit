"""Friendly commands and how they map to server tools.

This one table drives three things: the command-line parser, the command box in the web app, and
the help text. `discover()` asks the running server which tools it has, so the client still works
when features are added: any tool without a friendly command is reachable with
`call <tool_name> key=value ...`.
"""
from __future__ import annotations

import argparse
import shlex
import sys
from dataclasses import dataclass, field
from typing import Any, Callable

from .client import PhotosToolkitClient, ProgressCallback, ToolCallError, ToolInfo, parse_value

MODES = ("auto", "exact", "similar")
METHODS = ("phash", "dhash", "both")
MATCH_TYPES = ("any", "exact", "similar")


class CommandError(Exception):
    """The command line could not be understood. The message says how to fix it."""


@dataclass(frozen=True)
class Param:
    name: str                      # --max-distance on the command line, or a positional name
    tool_arg: str                  # argument name of the tool
    type: str = "str"              # str | int | float | ints | flag (sets True) | noflag (sets False)
    positional: bool = False
    required: bool = False
    choices: tuple[str, ...] | None = None
    help: str = ""

    @property
    def dest(self) -> str:
        return self.name.replace("-", "_")


@dataclass(frozen=True)
class Command:
    name: str
    tool: str | None               # None for commands the client answers itself
    help: str
    params: tuple[Param, ...] = ()
    asks_output_dir: str | None = None   # "albums", "reports", "crops", "converted" or "compressed": ask where to write, when run by a person
    adjust: Callable[[dict[str, Any]], dict[str, Any]] | None = field(default=None, compare=False)


def _albums_confirm(args: dict[str, Any]) -> dict[str, Any]:
    confirmed = bool(args.get("confirm"))
    return {**args, "confirm": confirmed, "dry_run": not confirmed}


def _convert_args(args: dict[str, Any]) -> dict[str, Any]:
    out = _albums_confirm(args)
    if isinstance(out.get("from_formats"), str):
        out["from_formats"] = [p.strip() for p in out["from_formats"].split(",") if p.strip()]
    return out


def _rotate_args(args: dict[str, Any]) -> dict[str, Any]:
    out = _albums_confirm(args)
    text = out.pop("turns", None)
    if text:
        turns = []
        for part in str(text).replace(" ", "").split(","):
            ident, _, degrees = part.partition(":")
            if not ident.isdigit() or degrees not in ("90", "180", "270"):
                raise CommandError(f"--turns must look like 12:90,15:270 (photo id, then 90, 180 or 270). Got '{part}'.")
            turns.append({"photo_id": int(ident), "degrees": int(degrees)})
        out["turns"] = turns
    return out


GOALS = ("post_online", "keep_memories", "technical_only", "custom")
WEIGHT_HELP = "Own mix instead of a goal, like technical=70,composition=30 (names: technical, composition, aesthetic, cropfit, people)"


def _goal_args(args: dict[str, Any]) -> dict[str, Any]:
    out = dict(args)
    if isinstance(out.get("goal"), str):
        out["goal"] = out["goal"].replace("-", "_")
    text = out.pop("weights", None)
    if text:
        weights: dict[str, float] = {}
        for part in str(text).split(","):
            name, _, value = part.strip().partition("=")
            try:
                weights[name.strip().lower()] = float(value)
            except ValueError:
                raise CommandError(f"--weights must look like technical=70,composition=30. Got '{part.strip()}'.") from None
        out["weights"] = weights
    return out


def _best_args(args: dict[str, Any]) -> dict[str, Any]:
    out = _goal_args(args)
    if out.get("order") is True:               # the --worst flag
        out["order"] = "worst"
    return out


def _copy_best_args(args: dict[str, Any]) -> dict[str, Any]:
    return _albums_confirm(_goal_args(args))


def _fix_dates_args(args: dict[str, Any]) -> dict[str, Any]:
    out = _albums_confirm(args)
    text = out.pop("dates", None)
    if text:
        fixes = []
        for part in str(text).split(","):
            ident, _, date = part.strip().partition("=")
            if not ident.isdigit() or not date:
                raise CommandError(f"--dates must look like 12=2024-01-05T14:30:22,15=2023-12-31 (photo id = date). Got '{part}'.")
            fixes.append({"photo_id": int(ident), "date": date.strip()})
        out["dates"] = fixes
    return out


def _status(value: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    return lambda args: {**args, "status": value}


OUTPUT_DIR = Param("output-dir", "output_dir", help="Full path of the folder to write into (default: the toolkit's own folder)")

COMMANDS: tuple[Command, ...] = (
    Command("setup", "system_check_setup", "Check that everything the toolkit needs is in place."),
    Command("bootstrap", "system_bootstrap", "Create the toolkit's folders and database (safe to repeat)."),
    Command("scan", "library_scan_folder", "Read the photos of a folder into the index.", (
        Param("folder", "path", positional=True, required=True, help="Folder with photos: a plain folder or a Google Takeout export"),
        Param("limit", "limit", "int", help="Read at most this many new photos (try 50 first)"),
        Param("no-recursive", "recursive", "noflag", help="Do not look inside sub-folders"),
        Param("source", "source", choices=("auto", "takeout", "folder"), help="Force how the folder is read (default: auto)"),
    )),
    Command("rehash", "library_rehash_photos", "Add rotation fingerprints to photos scanned earlier (for rotation search).", (
        Param("limit", "limit", "int", help="Do at most this many photos (run again to continue)"),
    )),
    Command("status", "library_get_status", "Show what is in the photo index."),
    Command("find", "match_find_groups", "Find duplicate and look-alike photos.", (
        Param("mode", "mode", choices=MODES, help="auto (default), exact or similar"),
        Param("max-distance", "max_distance", "int", help="0-32, default 8: lower is stricter"),
        Param("method", "method", choices=METHODS, help="phash (default), dhash or both"),
        Param("include-album-copies", "include_album_copies", "flag", help="Also list Takeout album copies"),
        Param("max-groups", "max_groups", "int", help="How many groups to show (default 25)"),
        Param("rotations", "rotations", "flag", help="Also find copies that were turned 90, 180 or 270 degrees (slower)"),
    )),
    Command("clip-check", "match_check_clip_model", "Check that the CLIP model for AI-based matching is set up and works."),
    Command("groups", "match_list_groups", "Page through the groups of the latest search.", (
        Param("offset", "offset", "int"),
        Param("limit", "limit", "int"),
        Param("match-type", "match_type", choices=MATCH_TYPES),
        Param("include-album-copies", "include_album_copies", "flag"),
    )),
    Command("preview", "match_preview_group", "Show one group (thumbnails are not printed here).", (
        Param("group_id", "group_id", "int", positional=True, required=True, help="A group id from 'find' or 'groups'"),
        Param("thumbnail-size", "thumbnail_size", "int"),
        Param("max-members", "max_members", "int"),
    )),
    Command("savings", "match_estimate_savings", "Estimate the space duplicates take (nothing is deleted)."),
    Command("suggest-albums", "albums_suggest", "Suggest album folders for the groups. Creates nothing.", (
        OUTPUT_DIR,
        Param("match-type", "match_type", choices=MATCH_TYPES),
        Param("min-members", "min_members", "int"),
        Param("max-albums", "max_albums", "int"),
    ), asks_output_dir="albums"),
    Command("create-albums", "albums_create_local", "Create album folders (shows a plan first, then asks).", (
        OUTPUT_DIR,
        Param("group-ids", "group_ids", "ints", help="Only these groups (default: all)"),
        Param("match-type", "match_type", choices=MATCH_TYPES),
        Param("link-mode", "link_mode", choices=("auto", "symlink", "hardlink", "copy")),
        Param("yes", "confirm", "flag", help="Create the folders without asking"),
    ), asks_output_dir="albums", adjust=_albums_confirm),
    Command("report", "reports_export", "Write the results to an HTML, CSV or JSON file.", (
        Param("format", "format", positional=True, choices=("html", "csv", "json"), help="html (default), csv or json"),
        OUTPUT_DIR,
        Param("include-album-copies", "include_album_copies", "flag"),
        Param("no-thumbnails", "include_thumbnails", "noflag", help="Leave pictures out of the HTML report"),
        Param("max-groups", "max_groups", "int"),
    ), asks_output_dir="reports"),
    Command("find-screenshots", "edit_find_screenshots", "Find phone screenshots and propose crops. Crops nothing.", (
        Param("folder", "folder", positional=True, help="Only screenshots inside this folder (default: the whole index)"),
        Param("min-score", "min_score", "float", help="0-1.5, default 0.5: how screenshot-like a photo must be"),
        Param("min-removed", "min_removed", "float", help="0-0.95, default 0.08: least share of the image a crop must remove"),
        Param("max-shown", "max_shown", "int", help="How many proposals to show (default 25)"),
    )),
    Command("proposals", "edit_list_proposals", "List the crop proposals and what you decided about each.", (
        Param("status", "status", choices=("proposed", "approved", "rejected", "applied")),
        Param("confidence", "confidence", choices=("sure", "check")),
        Param("offset", "offset", "int"),
        Param("limit", "limit", "int"),
    )),
    Command("crop-preview", "edit_preview_crop", "Check one crop (the pictures are shown in the web app, not here).", (
        Param("proposal_id", "proposal_id", "int", positional=True, required=True, help="A proposal id from 'find-screenshots' or 'proposals'"),
        Param("candidate", "candidate", "int", help="Try alternative number N (1 = best guess)"),
        Param("box", "box", "ints", help="Try your own box: LEFT TOP RIGHT BOTTOM in pixels"),
        Param("max-side", "max_side", "int", help="Size of the pictures in pixels (128-1200)"),
        Param("no-outline", "outline", "noflag", help="Do not draw the red box on the 'before' picture"),
    )),
    Command("update-proposal", "edit_update_proposal", "Approve, reject or adjust proposals. Crops nothing.", (
        Param("ids", "proposal_ids", "ints", help="The proposal ids to change"),
        Param("all-sure", "all_sure", "flag", help="Approve every proposal with clear edges that is still waiting"),
        Param("status", "status", choices=("approved", "rejected", "proposed")),
        Param("candidate", "candidate", "int", help="Use alternative number N for ONE proposal (1 = best guess)"),
        Param("box", "box", "ints", help="Use your own box for ONE proposal: LEFT TOP RIGHT BOTTOM"),
    )),
    Command("crop", "edit_apply_crops", "Crop the approved screenshots into NEW files (shows a plan unless --yes).", (
        OUTPUT_DIR,
        Param("ids", "proposal_ids", "ints", help="Only these approved proposals (default: all approved)"),
        Param("yes", "confirm", "flag", help="Write the files (without it only the plan is shown)"),
    ), asks_output_dir="crops", adjust=_albums_confirm),
    Command("convert", "edit_convert_photos", "Convert photos (default: HEIC) to JPEG, PNG or WEBP as NEW files (plan unless --yes).", (
        Param("folder", "folder", help="Only photos inside this scanned folder"),
        Param("from", "from_formats", help="Formats to convert, comma separated: heic,jpeg,png,webp (default heic)"),
        Param("to", "target_format", choices=("jpeg", "png", "webp"), help="Format to make (default jpeg)"),
        Param("quality", "quality", "int", help="70-100 for JPEG and WEBP (default 92)"),
        OUTPUT_DIR,
        Param("yes", "confirm", "flag", help="Write the files (without it only the plan is shown)"),
    ), asks_output_dir="converted", adjust=_convert_args),
    Command("photos", "edit_list_photos", "List scanned photos with their ids, to choose which to turn.", (
        Param("folder", "folder", help="Only photos inside this scanned folder"),
        Param("offset", "offset", "int", help="Start at this photo (default 0)"),
        Param("limit", "limit", "int", help="How many to show, 1-60 (default 24)"),
    )),
    Command("rotate", "edit_rotate_photos", "Turn photos into NEW files (plan unless --yes). Use --turns or --straighten.", (
        Param("turns", "turns", help="Photo id and degrees clockwise, for example 12:90,15:270"),
        Param("straighten", "straighten", "flag", help="Also fix photos that carry a 'turn me' note"),
        Param("folder", "folder", help="With --straighten: only photos inside this scanned folder"),
        OUTPUT_DIR,
        Param("yes", "confirm", "flag", help="Write the files (without it only the plan is shown)"),
    ), asks_output_dir="converted", adjust=_rotate_args),
    Command("dates", "edit_suggest_dates", "Suggest dates for photos that have none (from the file name; read-only).", (
        Param("folder", "folder", help="Only photos inside this scanned folder"),
        Param("include-file-time", "include_file_time", "flag", help="Also make weak guesses from the file time"),
        Param("include-different", "include_different", "flag", help="Also list photos whose file name disagrees with their date"),
        Param("offset", "offset", "int"),
        Param("limit", "limit", "int", help="How many to show, 1-200 (default 60)"),
    )),
    Command("fix-dates", "edit_fix_dates", "Write dates into NEW copies (plan unless --yes). Use --dates or --use-file-names.", (
        Param("dates", "dates", help="Photo id = date, for example 12=2024-01-05T14:30:22,15=2023-12-31"),
        Param("use-file-names", "use_file_names", "flag", help="Use the date in the file name for every photo without a date"),
        Param("folder", "folder", help="With --use-file-names: only photos inside this scanned folder"),
        OUTPUT_DIR,
        Param("yes", "confirm", "flag", help="Write the files (without it only the plan is shown)"),
    ), asks_output_dir="converted", adjust=_fix_dates_args),
    Command("media", "compress_list_media", "List the photos and videos in a folder with their sizes.", (
        Param("path", "path", positional=True, required=True, help="Full path of a folder (or one file)"),
        Param("no-recursive", "recursive", "noflag", help="Do not look inside sub-folders"),
        Param("offset", "offset", "int"),
        Param("limit", "limit", "int", help="How many files to show, 1-200 (default 50)"),
    )),
    Command("compress", "compress_media", "Make photos smaller as NEW files (plan and estimate unless --yes).", (
        Param("paths", "paths", "strs", positional=True, required=True, help="Folders and/or photo files (full paths)"),
        Param("preset", "preset", choices=("gentle", "balanced", "strong"), help="gentle (quality 90), balanced (85, default), strong (75)"),
        Param("quality", "photo_quality", "int", help="Photo quality 60-95 (overrides the preset)"),
        Param("max-side", "max_side", "int", help="Also shrink pictures larger than this many pixels (at least 800)"),
        Param("min-saving", "min_saving_percent", "int", help="Skip files that would shrink by less than this percent (default 10)"),
        Param("include-heic", "include_heic", "flag", help="Also compress HEIC photos (skipped by default)"),
        Param("no-recursive", "recursive", "noflag", help="Do not look inside sub-folders"),
        Param("video-codec", "video_codec", choices=("same", "h264", "h265"), help="Video codec (default: keep the video's own)"),
        Param("video-crf", "video_crf", "int", help="Video quality 18-32, lower keeps more detail (overrides the preset)"),
        Param("video-max-height", "video_max_height", "int", help="Also shrink videos taller than this many pixels (at least 480)"),
        OUTPUT_DIR,
        Param("yes", "confirm", "flag", help="Write the files (without it only the plan is shown)"),
    ), asks_output_dir="compressed", adjust=_albums_confirm),
    Command("stop-compress", "compress_stop_job", "Stop a running compress job (finished files are kept)."),
    Command("rank", "rank_analyze_photos", "Measure the quality of scanned photos (needed once; ranking is then instant).", (
        Param("folder", "folder", positional=True, help="Only photos inside this scanned folder (default: all)"),
        Param("force", "force", "flag", help="Measure everything again"),
        Param("people", "people", "flag", help="Also judge people (eyes open, smiles); error if the face model is not set up"),
        Param("no-people", "people", "noflag", help="Do not judge people, even if the face model is set up"),
        Param("aesthetic", "aesthetic", "flag", help="Also use the learned 'looks good' score; error if its files are not set up"),
        Param("no-aesthetic", "aesthetic", "noflag", help="Do not use the learned 'looks good' score"),
    )),
    Command("aesthetic-check", "rank_check_aesthetic", "Check the optional learned 'looks good' score; --path tests one photo.", (
        Param("path", "path", help="Full path of one photo to see its score"),
    )),
    Command("people-check", "rank_check_people", "Check the optional face model (closed eyes, smiles); --path tests one photo.", (
        Param("path", "path", help="Full path of one photo with a person in it, to see what the model finds"),
    )),
    Command("best", "rank_list_best_photos", "Rank photos, best first, for a goal (measures first if needed).", (
        Param("folder", "folder", positional=True, help="Only photos inside this scanned folder (default: all)"),
        Param("worst", "order", "flag", help="Lowest scores first (blurry and dark photos to look at)"),
        Param("top", "top", "int", help="Keep only the first N"),
        Param("min-score", "min_score", "float", help="Only scores at or above this (0-100)"),
        Param("offset", "offset", "int"),
        Param("limit", "limit", "int", help="How many to show, 1-200 (default 20)"),
        Param("no-measure", "measure_first", "noflag", help="Do not measure new photos first"),
        Param("goal", "goal", choices=GOALS, help="What 'best' is for: post_online (default), keep_memories, technical_only"),
        Param("weights", "weights", help=WEIGHT_HELP),
        Param("one-per-group", "one_per_group", "flag", help="Only the best photo of each look-alike group (run 'find' first)"),
        Param("thumbnail-size", "thumbnail_size", "int", help="Add a small picture of this size to each photo (used by the web page)"),
    ), adjust=_best_args),
    Command("rank-videos", "rank_analyze_videos", "Measure videos (about 8 frames each, plus camera shake). Needs ffmpeg.", (
        Param("paths", "paths", "strs", positional=True, required=True, help="Folders and/or video files (full paths)"),
        Param("no-recursive", "recursive", "noflag", help="Do not look inside sub-folders"),
        Param("force", "force", "flag", help="Measure again even if unchanged"),
    )),
    Command("best-videos", "rank_list_best_videos", "Rank videos, best first, with the best moment of each.", (
        Param("paths", "paths", "strs", positional=True, required=True, help="Folders and/or video files (full paths)"),
        Param("no-recursive", "recursive", "noflag", help="Do not look inside sub-folders"),
        Param("worst", "order", "flag", help="Lowest scores first"),
        Param("top", "top", "int", help="Keep only the first N"),
        Param("min-score", "min_score", "float", help="Only scores at or above this (0-100)"),
        Param("offset", "offset", "int", help="Skip this many (to see the next page)"),
        Param("limit", "limit", "int", help="How many to show, 1-200 (default 20)"),
        Param("no-measure", "measure_first", "noflag", help="Do not measure new videos first"),
        Param("goal", "goal", choices=GOALS, help="What 'best' is for: post_online (default), keep_memories, technical_only"),
        Param("weights", "weights", help=WEIGHT_HELP),
    ), adjust=_best_args),
    Command("copy-best-videos", "rank_copy_best_videos", "Copy the best videos and/or their best frame into a NEW folder (plan unless --yes).", (
        Param("paths", "paths", "strs", positional=True, required=True, help="Folders and/or video files (full paths)"),
        Param("goal", "goal", choices=GOALS, help="What 'best' is for: post_online (default), keep_memories, technical_only"),
        Param("weights", "weights", help=WEIGHT_HELP),
        Param("top", "top", "int", help="How many to copy (default 5)"),
        Param("min-score", "min_score", "float", help="Only scores at or above this (0-100)"),
        Param("what", "what", choices=("videos", "frames", "both"), help="Copy the videos (default), their best frame as a JPEG, or both"),
        Param("no-recursive", "recursive", "noflag", help="Do not look inside sub-folders"),
        Param("no-measure", "measure_first", "noflag", help="Do not measure new videos first"),
        OUTPUT_DIR,
        Param("yes", "confirm", "flag", help="Copy the files (without it only the list is shown)"),
    ), asks_output_dir="best", adjust=_copy_best_args),
    Command("copy-best", "rank_copy_best_photos", "Copy the best photos into a NEW folder, numbered (plan unless --yes).", (
        Param("folder", "folder", positional=True, help="Only photos inside this scanned folder (default: all)"),
        Param("goal", "goal", choices=GOALS, help="What 'best' is for: post_online (default), keep_memories, technical_only"),
        Param("weights", "weights", help=WEIGHT_HELP),
        Param("top", "top", "int", help="How many to copy (default 20)"),
        Param("min-score", "min_score", "float", help="Only scores at or above this (0-100)"),
        Param("all-photos", "one_per_group", "noflag", help="Do not keep just one photo per look-alike group"),
        Param("no-measure", "measure_first", "noflag", help="Do not measure new photos first"),
        OUTPUT_DIR,
        Param("yes", "confirm", "flag", help="Copy the files (without it only the list is shown)"),
    ), asks_output_dir="best", adjust=_copy_best_args),
    Command("explain", "rank_explain_photo", "Explain one photo's score (give its id, or --path).", (
        Param("id", "photo_id", "int", positional=True, help="Photo id: the number shown in the lists"),
        Param("path", "path", help="Or the photo's full path"),
        Param("folder", "folder", help="Compare only with photos inside this scanned folder (use the same one as for 'best')"),
        Param("goal", "goal", choices=GOALS, help="Use the same goal as for 'best'"),
        Param("weights", "weights", help=WEIGHT_HELP),
    ), adjust=_goal_args),
    Command("stop-rank", "rank_stop_job", "Stop a running rank job (measurements so far are kept)."),
    Command("approve", "edit_update_proposal", "Approve crop proposals by id (or --all-sure). Crops nothing.", (
        Param("ids", "proposal_ids", "ints", positional=True, help="Proposal ids: the number after 'id' in the lists"),
        Param("all-sure", "all_sure", "flag", help="Approve every proposal with clear edges that is still waiting"),
        Param("candidate", "candidate", "int", help="Use alternative number N for ONE proposal (1 = best guess)"),
        Param("box", "box", "ints", help="Use your own box for ONE proposal: LEFT TOP RIGHT BOTTOM"),
    ), adjust=_status("approved")),
    Command("reject", "edit_update_proposal", "Reject crop proposals by id: they will not be cropped.", (
        Param("ids", "proposal_ids", "ints", positional=True, required=True, help="Proposal ids"),
    ), adjust=_status("rejected")),
    Command("undo", "edit_update_proposal", "Put proposals back to 'waiting' (undo an approve or reject).", (
        Param("ids", "proposal_ids", "ints", positional=True, required=True, help="Proposal ids"),
    ), adjust=_status("proposed")),
    Command("review", None, "Walk through the waiting proposals one by one: look, approve or adjust, then crop.", (
        Param("no-open", "no_open", "flag", help="Do not open the pictures; only print the details"),
    )),
    # ---- answered by the client itself ----
    Command("tools", None, "List the tools the server offers."),
    Command("prompts", None, "List the server's ready-made prompts."),
    Command("resources", None, "List the server's resources."),
    Command("prompt", None, "Print a prompt: prompt NAME [key=value ...].", (
        Param("name", "name", positional=True, required=True),
        Param("pairs", "pairs", "pairs", positional=True),
    )),
    Command("resource", None, "Read a resource: resource photo://library/stats", (
        Param("uri", "uri", positional=True, required=True),
    )),
    Command("call", None, "Call any tool: call TOOL [key=value ...] (values may be numbers, true/false or JSON).", (
        Param("tool", "tool", positional=True, required=True),
        Param("pairs", "pairs", "pairs", positional=True),
    )),
)
BY_NAME = {c.name: c for c in COMMANDS}
GLOBAL_KEYS = {"command", "json", "data_dir", "verbose", "no_input"}


# ---------- parsing ----------

class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # raise instead of exiting, so callers can show the message
        raise CommandError(f"{self.prog}: {message}")


def _add_global_options(parser: argparse.ArgumentParser, *, on_main: bool) -> None:
    """The global options work before or after the command. On sub-commands an option that was not typed
    must not overwrite the value from the main parser, hence SUPPRESS."""
    extra: dict[str, Any] = {} if on_main else {"default": argparse.SUPPRESS}
    parser.add_argument("--json", action="store_true", help="Print the raw result as JSON", **extra)
    parser.add_argument("--data-dir", help="Use this folder for the toolkit's data (default: the standard location)", **extra)
    parser.add_argument("--no-input", action="store_true", help="Never ask questions; use defaults", **extra)
    parser.add_argument("--verbose", action="store_true", help="Show the server's log messages", **extra)


def build_parser(allow_help: bool = True) -> argparse.ArgumentParser:
    parser = _Parser(prog="photos-toolkit-client", add_help=allow_help,
                     description="Find duplicate and look-alike photos. Run a command with -h for its options.")
    _add_global_options(parser, on_main=True)
    sub = parser.add_subparsers(dest="command", metavar="command", parser_class=_Parser)
    for cmd in COMMANDS:
        p = sub.add_parser(cmd.name, help=cmd.help, description=cmd.help, add_help=allow_help)
        _add_global_options(p, on_main=False)
        for prm in cmd.params:
            kw: dict[str, Any] = {"help": prm.help or None}
            if prm.positional:
                if prm.type in ("pairs", "ints", "strs"):
                    kw.update(nargs="+" if prm.required else "*")      # "+" makes argparse insist on at least one
                else:
                    kw.update(nargs=None if prm.required else "?")
                if prm.type in ("int", "float", "ints"):
                    kw["type"] = float if prm.type == "float" else int
                if prm.choices:
                    kw["choices"] = prm.choices
                p.add_argument(prm.dest, **kw)
            elif prm.type in ("flag", "noflag"):
                p.add_argument(f"--{prm.name}", dest=prm.dest, action="store_true", help=prm.help)
            elif prm.type == "ints":
                p.add_argument(f"--{prm.name}", dest=prm.dest, type=int, nargs="+", help=prm.help)
            elif prm.type == "strs":
                p.add_argument(f"--{prm.name}", dest=prm.dest, nargs="+", help=prm.help)
            else:
                if prm.type in ("int", "float"):
                    kw["type"] = int if prm.type == "int" else float
                if prm.choices:
                    kw["choices"] = prm.choices
                p.add_argument(f"--{prm.name}", dest=prm.dest, **kw)
    return parser


def parse_line(line: str) -> tuple[str, dict[str, Any]]:
    """Parse a typed command such as `find --mode similar --max-distance 6` (used by the web command box)."""
    windows = sys.platform.startswith("win")
    try:
        tokens = shlex.split(line, posix=not windows)
    except ValueError as exc:
        raise CommandError(f"Could not read the command: {exc}") from exc
    if windows:
        tokens = [t[1:-1] if len(t) > 1 and t[0] == t[-1] and t[0] in "\"'" else t for t in tokens]
    if not tokens:
        raise CommandError("Type a command, for example: find")
    ns = build_parser(allow_help=False).parse_args(tokens)
    if ns.command is None:
        raise CommandError("Type a command, for example: find")
    return ns.command, {k: v for k, v in vars(ns).items() if k not in GLOBAL_KEYS}


def build_arguments(cmd: Command, values: dict[str, Any]) -> dict[str, Any]:
    """Turn parsed values into the tool's arguments. Anything not given is left out (server defaults apply)."""
    args: dict[str, Any] = {}
    for prm in cmd.params:
        value = values.get(prm.dest)
        if value is None or value == []:
            continue
        if prm.type == "flag":
            if value:
                args[prm.tool_arg] = True
        elif prm.type == "noflag":
            if value:
                args[prm.tool_arg] = False
        else:
            args[prm.tool_arg] = value
    return cmd.adjust(args) if cmd.adjust else args


def pairs_to_arguments(pairs: list[str] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in pairs or []:
        if "=" not in item:
            raise CommandError(f"'{item}' should look like key=value, for example limit=50")
        key, _, value = item.partition("=")
        out[key.strip()] = parse_value(value)
    return out


# ---------- discovery ----------

@dataclass
class Discovery:
    tools: list[ToolInfo]
    available: list[Command]       # friendly commands whose tool the server has
    unavailable: list[Command]     # friendly commands the server cannot do (older or smaller server)
    uncovered: list[ToolInfo]      # server tools without a friendly command: use `call`


async def discover(client: PhotosToolkitClient) -> Discovery:
    tools = await client.list_tools()
    names = {t.name for t in tools}
    mapped = [c for c in COMMANDS if c.tool]
    covered = {c.tool for c in mapped}
    return Discovery(
        tools=tools,
        available=[c for c in mapped if c.tool in names],
        unavailable=[c for c in mapped if c.tool not in names],
        uncovered=[t for t in tools if t.name not in covered],
    )


# ---------- running ----------

async def execute(client: PhotosToolkitClient, name: str, values: dict[str, Any],
                  progress: ProgressCallback | None = None) -> dict[str, Any]:
    """Run one friendly command and return its result as a dict."""
    cmd = BY_NAME.get(name)
    if cmd is None:
        raise CommandError(f"Unknown command '{name}'. Commands: {', '.join(BY_NAME)}")
    if cmd.tool:
        return await client.call_tool(cmd.tool, build_arguments(cmd, values), progress=progress)
    if name == "tools":
        found = await discover(client)
        friendly = {c.tool: c.name for c in found.available}
        return {"tools": [{"name": t.name, "command": friendly.get(t.name), "summary": t.summary,
                           "read_only": t.read_only} for t in found.tools]}
    if name == "prompts":
        return {"prompts": [{"name": n, "description": d} for n, d in await client.list_prompts()]}
    if name == "resources":
        return {"resources": [{"uri": u, "description": d} for u, d in await client.list_resources()]}
    if name == "prompt":
        arguments = {k: str(v) for k, v in pairs_to_arguments(values.get("pairs")).items()}
        return {"text": await client.get_prompt(values["name"], arguments)}
    if name == "resource":
        return {"text": await client.read_resource(values["uri"])}
    if name == "review":
        raise CommandError("'review' asks you questions, so run it in a terminal: photos-toolkit-client review")
    if name == "call":
        return await client.call_tool(values["tool"], pairs_to_arguments(values.get("pairs")), progress=progress)
    raise CommandError(f"Command '{name}' is not implemented.")  # unreachable unless COMMANDS is edited badly


__all__ = ["COMMANDS", "BY_NAME", "Command", "CommandError", "Discovery", "Param", "ToolCallError",
           "build_arguments", "build_parser", "discover", "execute", "parse_line", "pairs_to_arguments"]
