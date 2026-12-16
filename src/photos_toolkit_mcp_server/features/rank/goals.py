"""Goals: what "best" means depends on what the photo is for. A goal is a mix of score groups.

Groups available now: technical (sharpness, exposure ...), composition (subject, placement, colour ...) and
cropfit (does the subject survive a 4:5 or square crop for social media). People (eyes, smiles) and a learned
"looks good" score arrive in later stages; until then the shares are spread over what is measured.
"""
from __future__ import annotations

from dataclasses import dataclass

GROUPS = ("technical", "composition", "cropfit")


class GoalError(ValueError):
    """The goal or weights cannot be used. The message says what is allowed."""


@dataclass(frozen=True)
class Goal:
    name: str
    label: str
    mix: dict[str, float]          # group -> percent, adds up to 100


# Planned shares (to the right the shares that only exist in later stages): post online 30 technical + 40 looks/composition
# + 10 crop fit + 20 people; keep memories 35 technical + 25 composition + 40 people.
_PRESETS = {
    "post_online": ("Post online", {"technical": 30, "composition": 40, "cropfit": 10}),
    "keep_memories": ("Keep memories", {"technical": 35, "composition": 25}),
    "technical_only": ("Technical quality only", {"technical": 100}),
}
GOAL_NAMES = (*_PRESETS, "custom")
DEFAULT_GOAL = "post_online"


def _normalise(mix: dict[str, float]) -> dict[str, float]:
    total = sum(mix.values())
    return {k: round(v / total * 100, 1) for k, v in mix.items() if v > 0}


def resolve_goal(goal: str | None = None, weights: dict[str, float] | None = None) -> Goal:
    """The goal to score with. `weights` (group -> any positive numbers) always means a custom goal."""
    name = (goal or DEFAULT_GOAL).strip().lower().replace("-", "_").replace(" ", "_")
    if weights:
        bad = [k for k in weights if k not in GROUPS]
        if bad:
            raise GoalError(f"Unknown weight name(s): {', '.join(sorted(map(str, bad)))}. Use {', '.join(GROUPS)}.")
        if any(float(v) < 0 for v in weights.values()) or sum(float(v) for v in weights.values()) <= 0:
            raise GoalError("Weights must not be negative and at least one must be above 0, for example technical=70,composition=30.")
        return Goal("custom", "Custom weights", _normalise({k: float(v) for k, v in weights.items()}))
    if name == "custom":
        raise GoalError("goal 'custom' needs weights, for example technical=70,composition=30 (names: " + ", ".join(GROUPS) + ").")
    if name not in _PRESETS:
        raise GoalError(f"Unknown goal '{goal}'. Choose one of: {', '.join(GOAL_NAMES)}.")
    label, mix = _PRESETS[name]
    return Goal(name, label, _normalise(dict(mix)))
