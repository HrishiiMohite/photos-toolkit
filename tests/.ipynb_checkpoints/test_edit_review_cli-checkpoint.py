"""E4: approve/reject/undo commands, the interactive `review` walk-through, and the Claude prompt."""
from __future__ import annotations

import asyncio
import base64
import io
from pathlib import Path

import pytest
from PIL import Image

from photos_toolkit_mcp_client import PhotosToolkitClient, cli
from photos_toolkit_mcp_client.commands import BY_NAME, CommandError, build_arguments, execute, parse_line
from photos_toolkit_mcp_client.formatting import format_result, strip_thumbnails
from photos_toolkit_mcp_client.review import run_review, side_by_side
from photos_toolkit_mcp_server.server import create_server

from screenshots import make_screenshot


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def phone(tmp_path):
    folder = tmp_path / "phone"
    folder.mkdir()
    make_screenshot("quote")[0].save(folder / "quote.jpg", quality=95)
    make_screenshot("photo", seed=5)[0].save(folder / "meme.jpg", quality=95)
    make_screenshot("story")[0].save(folder / "story.png")
    return folder


async def prepare(client, phone):
    await client.call_tool("library_scan_folder", {"path": str(phone)})
    return await client.call_tool("edit_find_screenshots", {"max_shown": 50})


class Script:
    """Stands in for the person at the keyboard: answers in order, and remembers every question."""

    def __init__(self, *answers: str) -> None:
        self.answers, self.questions, self.said, self.shown = list(answers), [], [], []

    def ask(self, question: str) -> str:
        self.questions.append(question)
        assert self.answers, f"asked more than expected: {question!r}"
        return self.answers.pop(0)

    def say(self, text: str) -> None:
        self.said.append(text)

    def show(self, path: Path) -> bool:
        assert path.is_file()
        with Image.open(path) as img:
            self.shown.append((path.name, img.size))
        return True

    @property
    def text(self) -> str:
        return "\n".join(self.said)


def go(phone, script, workdir=None):
    async def main():
        async with PhotosToolkitClient() as client:
            await prepare(client, phone)
            code = await run_review(client, ask=script.ask, say=script.say, show=script.show, workdir=workdir)
            listing = await client.call_tool("edit_list_proposals", {})
            return code, {p["name"]: p for p in listing["proposals"]}, listing["counts"]
    return run(main())


# ---------- the walk-through ----------

def test_review_decides_each_screenshot_then_crops_after_a_yes(phone, tmp_path):
    # order: the story (needs a check) first, then the two sure ones
    script = Script("2", "a", "r", "a", "y")
    code, by_name, counts = go(phone, script)
    assert code == 0 and counts == {"proposed": 0, "approved": 0, "rejected": 1, "applied": 2}
    story = by_name["story.png"]
    assert story["status"] == "applied" and story["chosen"] == 1 and story["output_path"]
    assert sum(p["status"] == "rejected" for p in by_name.values()) == 1
    assert len(script.shown) == 4                                                    # three screenshots, the story twice
    assert all(size[1] == 640 and size[0] > 640 for _, size in script.shown)          # screenshot and result side by side
    assert "3 screenshot(s) are waiting" in script.text and "PLAN (nothing written yet)" in script.text
    assert "This session: 2 approved, 1 rejected" in script.text
    assert Path(story["output_path"]).is_file()


def test_declining_the_final_question_writes_nothing(phone):
    script = Script("2", "a", "a", "a", "n")
    code, by_name, counts = go(phone, script)
    assert code == 0 and counts == {"proposed": 0, "approved": 3, "rejected": 0, "applied": 0}
    assert "Nothing was written" in script.text


def test_skip_help_unknown_and_quit_change_nothing(phone):
    script = Script("?", "xyz", "s", "9", "q")
    code, by_name, counts = go(phone, script)
    assert code == 0 and counts == {"proposed": 3, "approved": 0, "rejected": 0, "applied": 0}
    text = script.text
    assert "a = approve" in text and "did not understand" in text and "skipped (still waiting)" in text and "Stopped." in text


def test_you_can_type_your_own_box(phone):
    script = Script("b", "nonsense", "b", "0 400 720 1000", "a", "s", "s", "n")
    code, by_name, counts = go(phone, script)
    story = by_name["story.png"]
    assert story["status"] == "approved" and story["box_adjusted"] and story["box"] == [0, 400, 720, 1000]
    assert "needs four whole numbers" in script.text or "four whole numbers" in script.text


def test_a_box_that_sticks_out_is_explained_and_asked_again(phone):
    script = Script("b", "0 0 9999 100", "q")
    go(phone, script)
    assert "sticks out" in script.text


def test_nothing_waiting_says_what_to_do_next(phone):
    async def main():
        async with PhotosToolkitClient() as client:
            await prepare(client, phone)
            await client.call_tool("edit_update_proposal", {"all_sure": True})
            await client.call_tool("edit_update_proposal", {"proposal_ids": [p["proposal_id"] for p in (await client.call_tool("edit_list_proposals", {"status": "proposed"}))["proposals"]], "status": "rejected"})
            script = Script()
            code = await run_review(client, ask=script.ask, say=script.say, show=script.show)
            return code, script.text
    code, text = run(main())
    assert code == 0 and "Nothing is waiting" in text and "2 approved crop(s) are ready" in text


def test_a_viewer_that_cannot_open_prints_the_file_name(phone):
    script = Script("q")
    script.show = lambda path: False
    go(phone, script)
    assert "open this file yourself" in script.text and "review-" in script.text


def test_side_by_side_joins_two_pictures():
    def uri(size, colour):
        buf = io.BytesIO()
        Image.new("RGB", size, colour).save(buf, format="JPEG")
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    joined = side_by_side(uri((200, 400), (200, 0, 0)), uri((100, 100), (0, 0, 200)), height=300)
    assert joined.size == (150 + 300 + 24, 300)


# ---------- short commands ----------

def test_approve_reject_and_undo_become_status_changes():
    def args(line):
        name, values = parse_line(line)
        return build_arguments(BY_NAME[name], values)
    assert args("approve 8 9") == {"proposal_ids": [8, 9], "status": "approved"}
    assert args("approve --all-sure") == {"all_sure": True, "status": "approved"}
    assert args("approve 8 --candidate 2") == {"proposal_ids": [8], "candidate": 2, "status": "approved"}
    assert args("approve 8 --box 0 380 720 1050") == {"proposal_ids": [8], "box": [0, 380, 720, 1050], "status": "approved"}
    assert args("reject 3") == {"proposal_ids": [3], "status": "rejected"}
    assert args("undo 3 4") == {"proposal_ids": [3, 4], "status": "proposed"}
    with pytest.raises(CommandError):
        parse_line("reject")


def test_review_cannot_run_from_the_web_command_box():
    async def main():
        async with PhotosToolkitClient() as client:
            await execute(client, "review", {})
    with pytest.raises(CommandError, match="terminal"):
        run(main())


def test_review_refuses_to_run_without_a_terminal(capsys):
    code = cli.main(["review"])
    assert code == 2 and "terminal" in capsys.readouterr().err


def test_the_whole_flow_with_short_commands(phone, tmp_path, capsys):
    def cli_run(*argv):
        code = cli.main(["--no-input", *argv])
        out = capsys.readouterr()
        return code, out.out, out.err
    assert cli_run("scan", str(phone))[0] == 0
    code, out, _ = cli_run("find-screenshots")
    assert code == 0 and "id " in out and "[" not in out.split("Next:")[0].splitlines()[2] and "Next: 'review'" in out
    code, out, _ = cli_run("proposals", "--confidence", "check")
    story_id = int(out.split("id ")[1].split()[0])
    code, out, _ = cli_run("approve", "--all-sure")
    assert code == 0 and "Updated 2 proposal(s)" in out and not out.lstrip().startswith("{")      # readable text, not JSON
    assert cli_run("approve", str(story_id), "--candidate", "2")[0] == 0
    code, out, _ = cli_run("proposals", "--status", "approved")
    assert out.count("approved") >= 3 and "waiting" in out
    assert cli_run("reject", str(story_id))[0] == 0
    assert cli_run("undo", str(story_id))[0] == 0
    assert cli_run("approve", str(story_id))[0] == 0
    target = tmp_path / "out"
    code, out, _ = cli_run("crop", "--output-dir", str(target))
    assert "PLAN (nothing written yet)" in out and not target.exists()
    code, out, _ = cli_run("crop", "--output-dir", str(target), "--yes")
    assert code == 0 and len(list(target.iterdir())) == 3
    code, _, err = cli_run("approve", "999999")
    assert code == 1 and "not found" in err


# ---------- formatting and the prompt ----------

def test_pictures_never_flood_the_json_output():
    data = {"before": "data:image/jpeg;base64," + "A" * 5000, "items": [{"after": "data:image/jpeg;base64,BBBB"}], "name": "x"}
    cleaned = strip_thumbnails(data)
    assert cleaned["before"] == "[thumbnail omitted]" and cleaned["items"][0]["after"] == "[thumbnail omitted]" and cleaned["name"] == "x"


def test_lists_say_id_so_the_number_is_easy_to_find():
    proposal = {"proposal_id": 8, "status": "proposed", "confidence": "check", "name": "Photo4.jpg", "image_width": 720,
                "image_height": 1600, "box": [0, 489, 720, 1049], "box_adjusted": False, "candidates": [1, 2], "output_path": None}
    text = format_result("proposals", {"total": 1, "counts": {"proposed": 1, "approved": 0, "rejected": 0, "applied": 0}, "proposals": [proposal]})
    assert "id 8  proposed" in text and "[8]" not in text


def test_the_claude_prompt_walks_through_the_safe_steps():
    server = create_server()
    prompts = {p.name: p for p in asyncio.run(server.list_prompts())}
    assert "edit_crop_screenshots" in prompts
    text = asyncio.run(server.get_prompt("edit_crop_screenshots", {"folder": "/pics/phone", "output_dir": "/pics/cropped"})).messages[0].content.text
    for needed in ("edit_find_screenshots", "edit_preview_crop", "edit_update_proposal", "edit_apply_crops",
                   "dry_run=true", "dry_run=false and confirm=true", "/pics/phone", "/pics/cropped", "never changed"):
        assert needed in text, needed
    plain = asyncio.run(server.get_prompt("edit_crop_screenshots", {})).messages[0].content.text
    assert "Ask me which folder" in plain
