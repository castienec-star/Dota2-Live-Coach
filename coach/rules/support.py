"""Nudges for supports (positions 4 and 5): pull the small camp, buy a ward.

Supports hear little from the coach besides runes and stacks, and in low
brackets the side with any vision wins the fights. Both lines come from
docs/strategy/support-play.md ("What the coach can say, and the signal") and
use only the player's own GSI data: the clock, the hero's position, its team
and its items. The coach can't see the lane or the enemy, so:

- The pull line is said only when the hero already stands next to its own
  side's small camp at about :13, a few times early in the match. GSI doesn't
  say whether the lane has pushed or the camp is alive.
- The ward line waits until no observer ward has been in any of the hero's
  slots (stash included: a ward there is bought) for a few minutes, so it
  never fires right after the player placed both.

Both stay quiet while the position is not known: telling a carry to buy
wards would be wrong advice. Not in experienced mode (config.EXPERIENCED).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from ..state import MatchState, Snapshot
from . import PositionOf
from .timers import CAMPS_FILE, MAX_TICK

SUPPORTS = {4, 5}
SMALL = {"small", "flooded_small"}
WARDS = ("item_ward_observer", "item_ward_dispenser")

PULL = "Pull the small camp now, then walk back to lane."
PULL_EXPLAIN = (
    "Pull the small camp now: hit a creep there at :15 and walk back to your lane, "
    "so your creeps follow it and your core gets a safer lane."
)
BUY_WARD = "You have no observer ward. Buy one and keep one up near the river."


def load_small_camps(path: Path = CAMPS_FILE) -> list[tuple[str, float, float]]:
    """(team, x, y) of each small camp: the easy camp next to each lane."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return [(c.get("team", ""), c["x"], c["y"]) for c in data["camps"] if c["type"] in SMALL]


def is_support(position: PositionOf | None, snap: Snapshot) -> bool:
    return position is not None and position(snap) in SUPPORTS


class PullReminder:
    """At "second" past each minute from "first" to "until", while the support
    stands within "radius" of a small camp of its own side. Said at most
    "times" a match; the first one says why (beginner mode)."""

    name = "pull"

    def __init__(
        self,
        position: PositionOf | None = None,
        first: int = 133,
        until: int = 553,
        radius: int = 1000,
        times: int = 3,
        explain: bool = True,
        camps: list[tuple[str, float, float]] | None = None,
    ) -> None:
        self.position = position
        self.first = int(first)
        self.until = int(until)
        self.radius = radius
        self.times = int(times)
        self.explain = explain
        self.camps = load_small_camps() if camps is None else camps
        self._said = 0

    def due(self, before: int, now: int) -> bool:
        """True when a pull time (first, first + 60, ... until) is in (before, now]."""
        if now < self.first or before >= self.until:
            return False
        step = (now - self.first) // 60
        t = self.first + 60 * step
        return before < t <= min(now, self.until)

    def near_own_camp(self, snap: Snapshot) -> bool:
        if snap.x is None or snap.y is None:
            return False
        return any(
            math.dist((x, y), (snap.x, snap.y)) <= self.radius
            for team, x, y in self.camps
            if not snap.team or not team or team == snap.team
        )

    def check(self, state: MatchState) -> list[str]:
        before, now = state.previous.clock_time, state.current.clock_time
        snap = state.current
        if self._said >= self.times or before is None or now is None or not 0 < now - before <= MAX_TICK:
            return []
        if not self.due(before, now) or not snap.alive or not is_support(self.position, snap):
            return []
        if not self.near_own_camp(snap):
            return []
        line = PULL_EXPLAIN if self.explain and self._said == 0 else PULL
        self._said += 1
        return [line]

    def reset(self) -> None:
        self._said = 0


class BuyWardReminder:
    """From "first" on, when the support has had no observer ward for "empty"
    seconds; again every "every" seconds while it still has none."""

    name = "buy_ward"

    def __init__(
        self,
        position: PositionOf | None = None,
        first: int = 90,
        empty: int = 180,
        every: int = 300,
    ) -> None:
        self.position = position
        self.first = int(first)
        self.empty = int(empty)
        self.every = int(every)
        self._since: int | None = None
        self._last: int | None = None

    def check(self, state: MatchState) -> list[str]:
        snap = state.current
        now = snap.clock_time
        if now is None or not is_support(self.position, snap):
            return []
        if any(snap.has_item(w) for w in WARDS):
            self._since = None
            return []
        if self._since is None:
            self._since = max(now, self.first)
        if now - self._since < self.empty or not snap.alive:
            return []
        if self._last is not None and now - self._last < self.every:
            return []
        self._last = now
        return [BUY_WARD]

    def reset(self) -> None:
        self._since = None
        self._last = None


def build(
    settings: dict[str, dict],
    position: PositionOf | None = None,
    beginner: bool = False,
) -> list[PullReminder | BuyWardReminder]:
    rules: list[PullReminder | BuyWardReminder] = []
    pull = dict(settings.get("pull", {}))
    if pull.pop("enabled", True):
        rules.append(PullReminder(position, explain=beginner, **pull))
    ward = dict(settings.get("buy_ward", {}))
    if ward.pop("enabled", True):
        rules.append(BuyWardReminder(position, **ward))
    return rules
