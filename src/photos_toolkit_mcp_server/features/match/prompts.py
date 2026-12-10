"""match prompts: reusable instructions an AI client can offer to the person."""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from ...core.context import AppContext


def register_prompts(mcp: MCPServer, ctx: AppContext) -> None:
    """Add the match prompts to the server."""

    @mcp.prompt(
        name="match_review_groups",
        description="Walk through groups of duplicate or similar photos one by one and recommend what to keep.",
    )
    def match_review_groups(match_type: str = "any") -> str:
        """Prompt text for reviewing match groups."""
        kind = "" if match_type == "any" else f" Only look at {match_type} groups."
        return (
            "Help me review my duplicate and similar photos using the photos-toolkit tools.\n"
            "1. Call library_get_status. If the library is empty, ask me for my Takeout folder and run "
            "library_scan_folder (try limit=50 first).\n"
            "2. Call match_find_groups with mode='auto' and tell me in plain words what it found, "
            "including whether it fell back to the similar search.\n"
            "3. Call match_estimate_savings and tell me how much space is involved."
            f"{kind}\n"
            "4. Go through the groups biggest savings first. For each, call match_preview_group, compare the "
            "thumbnails, and recommend which photo to keep and why (resolution, file size, date, whether it "
            "is an '-edited' copy). Say clearly when a similar group looks like different shots rather than "
            "copies, for example a burst.\n"
            "5. Work through at most five groups, then ask me whether to continue.\n"
            "6. If I say some photos may have been rotated (for example by a messaging app or a scanner), "
            "run library_get_status; if it says photos lack rotation fingerprints, run library_rehash_photos "
            "first. Then search again with match_find_groups mode='similar' and rotations=true. A member with "
            "rotation_degrees other than 0 is a turned copy: tell me how many degrees to turn it "
            "counter-clockwise to match the keeper, and remind me that a rotation search gives more "
            "false matches, so we should look at each group.\n"
            "Rules: you cannot delete anything and nothing here deletes anything. I will clean up Google "
            "Photos by hand in the app, so give me file names and dates I can search for."
        )