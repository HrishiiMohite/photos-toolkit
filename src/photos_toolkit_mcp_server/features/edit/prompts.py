"""edit prompts."""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from ...core.context import AppContext


def register_prompts(mcp: MCPServer, ctx: AppContext) -> None:
    """Add the edit prompts to the server."""

    @mcp.prompt(
        name="edit_crop_screenshots",
        description=(
            "Find phone screenshots (Instagram posts, stories, memes), review the suggested crops with me, and "
            "write the approved ones as new cropped copies. Nothing is cropped until I approve."
        ),
    )
    def edit_crop_screenshots(folder: str = "", output_dir: str = "") -> str:
        """Prompt text for the screenshot cropping workflow."""
        scope = (f"Only look inside this folder: {folder}." if folder
                 else "Look through the whole library (or ask me for a folder if the library is large).")
        where = (f"Write the cropped copies to: {output_dir}." if output_dir
                 else "Ask me which folder the cropped copies should go in (a full path), or offer the default.")
        return (
            "Help me crop my phone screenshots down to their picture (removing the status bar, app header, "
            "buttons and navigation bars) using the photos-toolkit tools.\n"
            "1. If the photos are not indexed yet, call library_scan_folder on the folder I name.\n"
            f"2. {scope} Call edit_find_screenshots and summarise it in plain words: how many screenshots, how "
            "many have clear edges ('sure') and how many need a look ('check').\n"
            "3. For every 'check' proposal call edit_preview_crop and describe what the crop keeps and cuts; offer "
            "the alternatives (edit_preview_crop with candidate=2 and up) and ask me which one I want. Never "
            "approve a 'check' proposal without my answer.\n"
            "4. Ask whether I want to approve all the 'sure' ones. If yes, call edit_update_proposal with all_sure=true. "
            "Use edit_update_proposal with proposal_ids to approve, reject or adjust single proposals "
            "(candidate=N to pick an alternative, box=[left, top, right, bottom] for my own crop). Proposal ids "
            "change every time edit_find_screenshots runs, so always read them from the latest result.\n"
            f"5. {where} Call edit_apply_crops with dry_run=true and show me which new files would be made.\n"
            "6. Only if I clearly agree, call edit_apply_crops again with dry_run=false and confirm=true.\n"
            "7. Tell me what was written and where. The original screenshots are never changed and no file is "
            "overwritten."
        )