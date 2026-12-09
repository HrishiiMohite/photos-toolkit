"""P2: the rotation search finds copies that were turned 90, 180 or 270 degrees."""
from __future__ import annotations

import asyncio
import logging

import pytest
from conftest import make_base_image
from PIL import Image

from photos_toolkit_mcp_client import cli
from photos_toolkit_mcp_client.commands import BY_NAME, build_arguments
from photos_toolkit_mcp_server.core.config import get_settings
from photos_toolkit_mcp_server.core.context import AppContext
from photos_toolkit_mcp_server.core.db import MIGRATIONS, Database
from photos_toolkit_mcp_server.features.library.scanner import run_scan
from photos_toolkit_mcp_server.features.match import service
from photos_toolkit_mcp_server.features.match.engine import Candidate, group_similar
from photos_toolkit_mcp_server.server import create_server

A, FAR = 0x0123456789ABCDEF, 0xFEDCBA9876543210


def cand(i, phash, dhash=None, rot=None, drot=None, size=1000):
    drot = rot if drot is None else drot          # a photo with rotation fingerprints has both kinds
    return Candidate(photo_id=i, path=f"/p/{i}.jpg", size=size, width=100, height=100,
                     taken_at=None, sha256=f"sha{i}", phash=phash, dhash=phash if dhash is None else dhash,
                     phash_rot=rot, dhash_rot=drot)


# ---------------- engine ----------------

def test_without_the_flag_a_turned_copy_is_not_found():
    items = [cand(1, A, rot=(FAR, FAR, FAR)), cand(2, FAR, rot=(A, FAR, FAR))]
    assert group_similar(items, 8, "phash") == []


@pytest.mark.parametrize("turn_index, degrees", [(0, 90), (1, 180), (2, 270)])
def test_a_turned_copy_is_found_and_the_turn_is_recorded(turn_index, degrees):
    rotated = [FAR, FAR, FAR]
    rotated[turn_index] = A ^ 0b11                     # turned by `degrees` it differs from photo 1 by 2 bits
    items = [cand(1, A, rot=(FAR, FAR, FAR)), cand(2, FAR, rot=tuple(rotated))]
    (group,) = group_similar(items, 8, "phash", rotations=True)
    assert [m.photo_id for m in group.members] == [1, 2]
    assert group.distances == [0, 2] and group.rotations == [0, degrees]


def test_the_closest_version_wins_and_ties_prefer_no_turn():
    items = [cand(1, A, rot=(FAR, FAR, FAR)),
             cand(2, A ^ 0b1, rot=(A, FAR, FAR)),            # as it is: 1 bit. turned 90: 0 bits -> turned is closer
             cand(3, A ^ 0b11, rot=(A ^ 0b11, FAR, FAR))]    # tie (2 and 2) -> no turn
    (group,) = group_similar(items, 8, "phash", rotations=True)
    assert group.rotations == [0, 90, 0] and group.distances == [0, 0, 2]


def test_photos_without_rotation_fingerprints_only_match_as_they_are():
    items = [cand(1, A, rot=(FAR, FAR, FAR)), cand(2, FAR, rot=None)]
    assert group_similar(items, 8, "phash", rotations=True) == []
    items = [cand(1, A, rot=(FAR, FAR, FAR)), cand(2, A ^ 1, rot=None)]
    (group,) = group_similar(items, 8, "phash", rotations=True)
    assert group.rotations == [0, 0]


def test_both_methods_must_agree_for_a_turned_match():
    items = [cand(1, A, dhash=A, rot=(FAR, FAR, FAR), drot=(FAR, FAR, FAR)),
             cand(2, FAR, dhash=FAR, rot=(A, FAR, FAR), drot=(FAR, FAR, FAR))]       # phash fits, dhash does not
    assert group_similar(items, 8, "both", rotations=True) == []
    items[1] = cand(2, FAR, dhash=FAR, rot=(A, FAR, FAR), drot=(A ^ 0b111, FAR, FAR))
    (group,) = group_similar(items, 8, "both", rotations=True)
    assert group.rotations == [0, 90] and group.distances == [0, 3]


def test_dhash_method_uses_the_rotated_dhash():
    items = [cand(1, FAR, dhash=A, rot=(FAR, FAR, FAR), drot=(FAR, FAR, FAR)),
             cand(2, A, dhash=FAR, rot=(A, A, A), drot=(FAR, A ^ 1, FAR))]
    (group,) = group_similar(items, 8, "dhash", rotations=True)
    assert group.rotations == [0, 180] and group.distances == [0, 1]


def test_a_photo_joins_only_one_group_even_if_it_matches_by_several_turns():
    items = [cand(1, A, rot=(FAR, FAR, FAR)), cand(2, FAR, rot=(A, A, A)), cand(3, A ^ 1, rot=(FAR, FAR, FAR))]
    groups = group_similar(items, 8, "phash", rotations=True)
    assert len(groups) == 1 and sorted(m.photo_id for m in groups[0].members) == [1, 2, 3]


# ---------------- end to end with real files ----------------

@pytest.fixture
def ctx():
    settings = get_settings()
    settings.ensure_dirs()
    db = Database(settings.db_path)
    db.initialize()
    return AppContext(settings=settings, db=db, logger=logging.getLogger("photos_toolkit.test"))


@pytest.fixture
def folder(tmp_path):
    out = tmp_path / "photos"
    out.mkdir()
    base = make_base_image(seed=21)
    base.save(out / "upright.png")
    base.transpose(Image.Transpose.ROTATE_90).save(out / "turned-90.png")          # turned 90 counter-clockwise
    other = make_base_image(seed=22)
    other.save(out / "other.png")
    other.transpose(Image.Transpose.ROTATE_180).save(out / "other-180.png")
    make_base_image(seed=23).save(out / "alone.png")
    return out


def names(group):
    return {m.file_name: m for m in group.members}


def test_default_search_misses_turned_copies_and_the_rotation_search_finds_them(folder, ctx):
    run_scan(ctx, str(folder))
    plain = service.find_groups(ctx, mode="similar")
    assert plain.groups_total == 0 and plain.rotations is False

    result = service.find_groups(ctx, mode="similar", rotations=True)
    assert result.rotations is True and result.groups_total == 2
    by_files = {frozenset(m.file_name for m in g.members): g for g in result.groups}
    pair90 = by_files[frozenset({"upright.png", "turned-90.png"})]
    pair180 = by_files[frozenset({"other.png", "other-180.png"})]
    assert pair90.has_rotated_members and pair180.has_rotated_members
    for group, original, copy, original_to_copy in ((pair90, "upright.png", "turned-90.png", 90),
                                                    (pair180, "other.png", "other-180.png", 180)):
        members = names(group)
        keeper = next(m for m in group.members if m.is_keeper)
        other = next(m for m in group.members if not m.is_keeper)
        assert keeper.rotation_degrees == 0
        # The copy is the original turned by `original_to_copy`; to look like the original again it must be
        # turned by the rest of a full circle. And the reverse when the copy is the keeper.
        expected = (360 - original_to_copy) % 360 if other.file_name == copy else original_to_copy
        assert other.rotation_degrees == expected, (group.group_id, members.keys())
        assert other.distance_to_keeper <= 4
    assert any("Rotation search" in n for n in result.notes)
    assert not any("no rotation fingerprints" in n for n in result.notes)


def test_results_are_saved_and_listed_with_their_turns(folder, ctx):
    run_scan(ctx, str(folder))
    service.find_groups(ctx, mode="similar", rotations=True)
    listed = service.list_groups(ctx)
    assert listed.groups_total == 2
    assert all(any(m.rotation_degrees for m in g.members) for g in listed.groups)
    preview = service.preview_group(ctx, listed.groups[0].group_id)
    assert any(m.rotation_degrees for m in preview.members)


def test_a_search_without_rotations_clears_the_old_turn_information(folder, ctx):
    run_scan(ctx, str(folder))
    service.find_groups(ctx, mode="similar", rotations=True)
    service.find_groups(ctx, mode="similar")
    assert service.list_groups(ctx).groups_total == 0


def test_photos_scanned_before_rehash_are_reported(folder, ctx):
    run_scan(ctx, str(folder))
    with ctx.db.session() as conn:
        conn.execute("UPDATE photos SET phash_r90 = NULL, dhash_r90 = NULL WHERE path LIKE '%turned-90.png'")
    result = service.find_groups(ctx, mode="similar", rotations=True)
    assert any("rehash" in n for n in result.notes)
    assert result.groups_total == 1                      # only the 180 pair: 90 needs the missing fingerprint
    # ... but the photo WITH fingerprints still matches the one without, in the other direction
    keeper_names = {m.file_name for m in result.groups[0].members}
    assert keeper_names == {"other.png", "other-180.png"}


def test_exact_mode_ignores_rotations_and_says_so(folder, ctx):
    run_scan(ctx, str(folder))
    result = service.find_groups(ctx, mode="exact", rotations=True)
    assert result.rotations is False and any("only applies to the similar" in n for n in result.notes)


def test_auto_mode_fallback_can_use_rotations(folder, ctx):
    run_scan(ctx, str(folder))
    result = service.find_groups(ctx, mode="auto", rotations=True)
    assert result.mode_used == "similar" and result.fallback_used and result.groups_total == 2


def test_database_has_the_new_columns():
    assert any("match_members ADD COLUMN rotation" in m for m in MIGRATIONS)


# ---------------- tool and command line ----------------

def test_the_tool_and_the_command_accept_rotations(folder, ctx, capsys):
    run_scan(ctx, str(folder))
    server = create_server()
    out = asyncio.run(server.call_tool("match_find_groups", {"mode": "similar", "rotations": True})).structured_content
    assert out["rotations"] is True and out["groups_total"] == 2
    assert any(m["rotation_degrees"] for g in out["groups"] for m in g["members"])

    assert build_arguments(BY_NAME["find"], {"rotations": True, "mode": "similar"}) == {"rotations": True, "mode": "similar"}
    code = cli.main(["--no-input", "find", "--mode", "similar", "--rotations"])
    text = capsys.readouterr().out
    assert code == 0 and "2 group(s)" in text and "degrees counter-clockwise to match" in text