"""The matching logic. Pure functions: no database, no MCP, easy to test.

Two kinds of match:
  exact    identical files (same SHA-256)
  similar  perceptual hashes (64 bits) that differ in at most `max_distance` bits

How "similar" groups are built (leader clustering):
  Photos are sorted best-first (highest resolution, then largest file, then earliest date).
  The best photo that is not in a group yet becomes the LEADER; every free photo within
  `max_distance` bits of it joins its group. The leader is, by construction, the best photo
  of its group, so it is the suggested keeper, and every member is within max_distance of
  the keeper. Photos can never chain together into one giant group (A~B, B~C, but A far from C).

Rotation search (optional):
  Every photo also has fingerprints of how it looks turned 90, 180 and 270 degrees counter-clockwise.
  A photo joins a leader's group when ANY of its four versions is within `max_distance` bits of the
  leader. The group remembers which turn it was (`rotations`): turning that member that many degrees
  counter-clockwise makes it look like the keeper. Photos without rotation fingerprints (scanned before
  they existed) can only match unturned.

How neighbours are found quickly (multi-index hashing):
  If two 64-bit hashes differ in at most d bits, then when the hash is cut into d+1 pieces,
  at least one piece is IDENTICAL in both (d differences cannot touch d+1 pieces). So we sort
  the photos once per piece and only compare against photos that share a piece with the query.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePath

import numpy as np

from ...core.platform import normalize_path_text

HASH_BITS = 64


@dataclass(frozen=True)
class Candidate:
    """One indexed photo, as the matcher sees it."""

    photo_id: int
    path: str
    size: int
    width: int
    height: int
    taken_at: str | None  # ISO text, always UTC, so text order is time order
    sha256: str
    phash: int
    dhash: int
    is_edited: bool = False
    phash_rot: tuple[int, int, int] | None = None   # hashes of the photo turned 90, 180, 270 degrees
    dhash_rot: tuple[int, int, int] | None = None

    @property
    def pixels(self) -> int:
        return self.width * self.height


@dataclass
class RawGroup:
    """A group before it is saved. members[0] is always the suggested keeper."""

    members: list[Candidate]
    distances: list[int]  # distance of each member to the keeper (0 for the keeper)
    album_copy: bool = False
    rotations: list[int] = field(default_factory=list)  # degrees each member must be turned (0 = as it is)
    match_type: str = field(init=False)

    def __post_init__(self) -> None:
        if not self.rotations:
            self.rotations = [0] * len(self.members)
        same_file = len({m.sha256 for m in self.members}) == 1
        self.match_type = "exact" if same_file else "similar"

    @property
    def keeper(self) -> Candidate:
        return self.members[0]

    @property
    def reclaimable_files(self) -> int:
        return len(self.members) - 1

    @property
    def reclaimable_bytes(self) -> int:
        return sum(m.size for m in self.members[1:])

    @property
    def max_distance(self) -> int:
        return max(self.distances)

    @property
    def score(self) -> float:
        """1.0 = identical. The least similar member decides."""
        return round(1 - self.max_distance / HASH_BITS, 4)


# ---------- keeper selection ----------

def rank_key(c: Candidate) -> tuple:
    """Sort key, best first: most pixels, then biggest file, then earliest taken_at.

    Photos without a date rank after dated ones. Path and id only make the order repeatable.
    """
    return (-c.pixels, -c.size, c.taken_at or "9999", c.path, c.photo_id)


def choose_keeper(members: list[Candidate]) -> Candidate:
    return min(members, key=rank_key)


# ---------- Takeout album copies ----------

def _name_key(path: str) -> str:
    return normalize_path_text(PurePath(path).name).casefold()


def collapse_album_copies(
    candidates: list[Candidate],
) -> tuple[list[Candidate], list[list[Candidate]]]:
    """Google Takeout stores one photo several times: in "Photos from 2021" and again in each album.

    Those copies are the same Google Photos item, so they are not duplicates worth cleaning up.
    A set of album copies = identical bytes AND the same file name in different folders.
    Returns (candidates with one representative per set, the sets themselves).
    """
    buckets: dict[tuple[str, str], list[Candidate]] = defaultdict(list)
    for c in candidates:
        buckets[(c.sha256, _name_key(c.path))].append(c)

    kept: list[Candidate] = []
    sets: list[list[Candidate]] = []
    for members in buckets.values():
        if len(members) == 1:
            kept.append(members[0])
            continue
        members = sorted(members, key=rank_key)
        sets.append(members)
        kept.append(members[0])
    return kept, sets


def album_copy_groups(sets: list[list[Candidate]]) -> list[RawGroup]:
    return [RawGroup(members=s, distances=[0] * len(s), album_copy=True) for s in sets]


# ---------- exact groups ----------

def group_exact(candidates: list[Candidate]) -> list[RawGroup]:
    """Photos with identical SHA-256 (candidates must be sorted best-first)."""
    by_sha: dict[str, list[Candidate]] = defaultdict(list)
    for c in candidates:
        by_sha[c.sha256].append(c)
    return [RawGroup(members=m, distances=[0] * len(m)) for m in by_sha.values() if len(m) > 1]


# ---------- similar groups ----------

def popcount(values: np.ndarray) -> np.ndarray:
    """Number of 1-bits in each uint64 (needs numpy 2)."""
    return np.bitwise_count(values)


class HashIndex:
    """Finds all photos whose hash is within max_distance bits of a given photo."""

    def __init__(
        self, primary: np.ndarray, max_distance: int, secondary: np.ndarray | None = None
    ) -> None:
        if not 0 <= max_distance <= 32:
            raise ValueError("max_distance must be between 0 and 32")
        self.primary = np.asarray(primary, dtype=np.uint64)
        self.secondary = None if secondary is None else np.asarray(secondary, dtype=np.uint64)
        self.max_distance = max_distance
        pieces = max_distance + 1
        edges = [round(i * HASH_BITS / pieces) for i in range(pieces + 1)]
        self._pieces: list[tuple[np.uint64, np.uint64, np.ndarray, np.ndarray]] = []
        for start, end in zip(edges, edges[1:]):
            shift = np.uint64(start)
            mask = np.uint64((1 << (end - start)) - 1)
            keys = (self.primary >> shift) & mask
            order = np.argsort(keys, kind="stable")
            self._pieces.append((shift, mask, order, keys[order]))

    def neighbors(self, i: int, free: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Indices (ascending) of FREE photos within max_distance of photo i, with their distances.

        Photo i itself is included when it is free. With a secondary hash, BOTH hashes must be
        within range and the distance reported is the larger of the two.
        """
        return self.neighbors_of(
            self.primary[i], None if self.secondary is None else self.secondary[i], free)

    def neighbors_of(
        self, h: np.uint64, h2: np.uint64 | None, free: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """Like `neighbors`, for any query hash (and second hash) instead of a photo of this index."""
        parts = []
        for shift, mask, order, sorted_keys in self._pieces:
            key = (h >> shift) & mask
            lo = np.searchsorted(sorted_keys, key, side="left")
            hi = np.searchsorted(sorted_keys, key, side="right")
            if hi > lo:
                parts.append(order[lo:hi])
        if not parts:
            return np.array([], dtype=np.int64), np.array([], dtype=np.int64)
        candidates = np.concatenate(parts)
        candidates = candidates[free[candidates]]
        distance = popcount(self.primary[candidates] ^ h).astype(np.int64)
        if self.secondary is not None:
            distance = np.maximum(distance, popcount(self.secondary[candidates] ^ h2))
        close = distance <= self.max_distance
        candidates, distance = candidates[close], distance[close]
        unique, first = np.unique(candidates, return_index=True)
        return unique, distance[first]


def _rotated_array(candidates: list[Candidate], plain: np.ndarray, attr: str, turn: int) -> np.ndarray:
    """Hashes of every photo turned (turn+1)*90 degrees. Photos without them keep the plain hash (see has_rot)."""
    values = [getattr(c, attr)[turn] if getattr(c, attr) is not None else int(p) for c, p in zip(candidates, plain)]
    return np.array(values, dtype=np.uint64)


def group_similar(
    candidates: list[Candidate], max_distance: int, method: str = "phash", rotations: bool = False
) -> list[RawGroup]:
    """Leader clustering over perceptual hashes. candidates must be sorted best-first."""
    if len(candidates) < 2:
        return []
    phash = np.array([c.phash for c in candidates], dtype=np.uint64)
    dhash = np.array([c.dhash for c in candidates], dtype=np.uint64)
    if method not in ("phash", "dhash", "both"):
        raise ValueError(f"Unknown method '{method}'. Choose phash, dhash or both.")
    primary, secondary = (dhash, None) if method == "dhash" else (phash, dhash if method == "both" else None)
    primary_attr, secondary_attr = ("dhash_rot", None) if method == "dhash" else (
        "phash_rot", "dhash_rot" if method == "both" else None)

    # turns[0] is the photos as they are; the others are the photos turned 90, 180 and 270 degrees.
    turns: list[tuple[int, HashIndex]] = [(0, HashIndex(primary, max_distance, secondary))]
    has_rot = np.array([c.phash_rot is not None and c.dhash_rot is not None for c in candidates])
    if rotations:
        for turn in range(3):
            turns.append((
                (turn + 1) * 90,
                HashIndex(
                    _rotated_array(candidates, primary, primary_attr, turn), max_distance,
                    None if secondary is None else _rotated_array(candidates, secondary, secondary_attr, turn),
                ),
            ))

    free = np.ones(len(candidates), dtype=bool)
    groups: list[RawGroup] = []
    for i in range(len(candidates)):
        if not free[i]:
            continue
        h = primary[i]
        h2 = None if secondary is None else secondary[i]
        best: dict[int, tuple[int, int]] = {}                      # photo index -> (distance, degrees)
        for degrees, index in turns:
            usable = free if degrees == 0 else free & has_rot
            found, dist = index.neighbors_of(h, h2, usable)
            for j, d in zip(found.tolist(), dist.tolist()):
                if j not in best or d < best[j][0]:                # ties keep the smaller turn (0 first)
                    best[j] = (d, degrees)
        members = sorted(best)
        free[members] = False
        if len(members) > 1:
            # Everything before i is already used, so i is the smallest index: the best photo.
            groups.append(RawGroup(
                members=[candidates[j] for j in members],
                distances=[int(best[j][0]) for j in members],
                rotations=[int(best[j][1]) for j in members],
            ))
    return groups
