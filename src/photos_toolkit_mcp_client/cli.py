"""The command line: photos-toolkit-client COMMAND [options]. Run it with -h to see the commands."""
from __future__ import annotations

import asyncio
import sys
from typing import Any

from .client import PhotosToolkitClient, ToolCallError
from .commands import BY_NAME, GLOBAL_KEYS, CommandError, build_parser, execute
from .formatting import format_result, to_json
from .review import open_in_viewer, run_review


class ProgressPrinter:
    """Shows scan progress on stderr: one updating line in a terminal, a line per 10% otherwise."""

    def __init__(self) -> None:
        self._tty = sys.stderr.isatty()
        self._wrote_inline = False
        self._last_decile = -1

    def __call__(self, done: float, total: float | None, message: str | None) -> None:
        text = message or f"{done:.0f}" + (f" of {total:.0f}" if total else "")
        if self._tty:
            sys.stderr.write("\r" + text[:78].ljust(78))
            sys.stderr.flush()
            self._wrote_inline = True
        elif total:
            decile = int(10 * done / total)
            if decile != self._last_decile:
                self._last_decile = decile
                print(text, file=sys.stderr, flush=True)

    def finish(self) -> None:
        if self._wrote_inline:
            sys.stderr.write("\r" + " " * 78 + "\r")
            sys.stderr.flush()


def ask(question: str) -> str:
    """Ask on the console. Returns '' if the person just presses Enter."""
    try:
        return input(question).strip()
    except EOFError:
        return ""


def ask_yes_no(question: str) -> bool:
    return ask(question + " [y/N] ").lower() in ("y", "yes")


def ask_output_dir(kind: str) -> str | None:
    label = {"albums": "album folders", "crops": "cropped copies", "converted": "converted copies", "compressed": "compressed copies", "best": "best-photo copies"}.get(kind, "reports")
    answer = ask(f"Folder for the {label} (full path, Enter = the toolkit's own folder): ").strip("\"'")
    return answer or None


async def _create_albums(client: PhotosToolkitClient, values: dict[str, Any], ns: Any, interactive: bool) -> int:
    """Always show the plan first; create only after a yes (or --yes)."""
    wants_yes = bool(values.get("yes"))
    plan = await execute(client, "create-albums", {**values, "yes": False})
    print(to_json(plan) if ns.json else format_result("create-albums", plan))
    if plan["albums_planned"] == 0:
        return 0
    if not wants_yes:
        if not interactive:
            print("\nNothing was created. Run again with --yes to create these folders.")
            return 0
        if not ask_yes_no(f"\nCreate these {plan['albums_planned']} album folder(s)?"):
            print("Cancelled. Nothing was created.")
            return 0
    done = await execute(client, "create-albums", {**values, "yes": True})
    print(to_json(done) if ns.json else "\n" + format_result("create-albums", done))
    return 0 if not done["files_failed"] else 1


async def _run(ns: Any) -> int:
    values = {k: v for k, v in vars(ns).items() if k not in GLOBAL_KEYS}
    cmd = BY_NAME[ns.command]
    interactive = sys.stdin.isatty() and sys.stdout.isatty() and not ns.no_input and not ns.json
    if cmd.asks_output_dir and values.get("output_dir") is None and interactive:
        values["output_dir"] = ask_output_dir(cmd.asks_output_dir)
    progress = None if ns.json else ProgressPrinter()
    try:
        async with PhotosToolkitClient(data_dir=ns.data_dir, verbose=ns.verbose) as client:
            try:
                if cmd.name == "review":
                    if not interactive:
                        print("Error: 'review' asks you questions, so run it in a terminal "
                              "(without --json or --no-input).", file=sys.stderr)
                        return 2
                    return await run_review(client, ask=ask, show=None if values.get("no_open") else open_in_viewer)
                if cmd.name == "create-albums":
                    return await _create_albums(client, values, ns, interactive)
                data = await execute(client, cmd.name, values, progress=progress)
            finally:
                if progress is not None:
                    progress.finish()
            print(to_json(data) if ns.json else format_result(cmd.name, data))
            return 0
    except (ToolCallError, CommandError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # the server could not start or died: say what to try
        print(f"Could not talk to the photos-toolkit server: {exc!r}\n"
              "Try: photos-toolkit-client --verbose setup", file=sys.stderr)
        return 1


def _make_output_safe() -> None:
    """A Windows console (or a pipe) may not be able to show every character, such as a letter with an
    accent in a file name. Show a ? instead of crashing."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass  # not a real text stream (for example when tests capture the output)


def main(argv: list[str] | None = None) -> int:
    _make_output_safe()
    parser = build_parser()
    try:
        ns = parser.parse_args(argv)
    except CommandError as exc:
        print(f"{exc}\nRun with -h for help.", file=sys.stderr)
        return 2
    if ns.command is None:
        parser.print_help()
        return 0
    try:
        return asyncio.run(_run(ns))
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
