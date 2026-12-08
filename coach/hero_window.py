"""Public games of one hero by players near your MMR, for Replay review.

Castien (2026-12-08): compare their Riki with public Riki games, but only of
players within about 1000 MMR of theirs. The bundled medal numbers
(coach/data/brackets.json) list only the most played heroes, so this reads
OpenDota's public matches (free, the same calls as `refresh-brackets`):
recent ranked matches whose average rank is within the window, the ones
with this hero, and that hero's whole-match numbers from each. The result is
kept a few days in %APPDATA%\\Dota2LiveCoach\\hero_window.

Rank tiers count stars: Herald 1 is 11, Legend 3 is 53. A star is about 154
MMR, so 1000 MMR is about 6.5 stars either way.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import rank as rank_mod

log = logging.getLogger(__name__)

DIRECTORY = "hero_window"
STAR_MMR = 154
WINDOW_MMR = 1000
KEEP_DAYS = 3
WANT = 40  # games of the hero
MIN_GAMES = 12  # fewer than this and the window isn't used
PAGES = 40
METRICS = ("gold_per_min", "last_hits_per_min", "kills_per_min")


def tier_of(mmr: int) -> int:
    """OpenDota's rank tier for an MMR: 11 (Herald 1) to 75 (Divine 5), and
    80 for Immortal (past Divine 5, about 5400 MMR)."""
    star = max(0, int(mmr // STAR_MMR))
    if star >= 35:
        return 80
    return (star // 5 + 1) * 10 + star % 5 + 1


def window(mmr: int, spread: int = WINDOW_MMR) -> tuple[int, int]:
    return tier_of(max(0, mmr - spread)), tier_of(mmr + spread)


def mmr_of_medal(medal: str | None) -> int | None:
    """The middle of a medal (Legend 3), for when only the medal is known."""
    tier = rank_mod.TIERS.get(medal or "")
    return None if tier is None else int(((tier - 1) * 5 + 2.5) * STAR_MMR)


def _heroes(team: Any) -> list[int]:
    if isinstance(team, str):
        return [int(x) for x in team.split(",") if x.strip().isdigit()]
    return [int(x) for x in team or [] if str(x).isdigit()]


def sample(get: Callable[[str], Any], hero_id: int, low: int, high: int, since: int = 0,
           want: int = WANT, pages: int = PAGES, pause: float = 1.0) -> dict[str, list[float]]:
    """{metric: values} from up to `want` recent ranked games of this hero
    whose players average a rank tier between low and high."""
    found: dict[str, list[float]] = {m: [] for m in METRICS}
    before = None
    for _ in range(pages):
        params = [f"min_rank={low}", f"max_rank={high}"] + ([f"less_than_match_id={before}"] if before else [])
        listed = [m for m in get("/publicMatches?" + "&".join(params)) or [] if isinstance(m, dict) and m.get("match_id")]
        if not listed:
            break
        before = min(m["match_id"] for m in listed)
        if since and all((m.get("start_time") or 0) < since for m in listed):
            break
        for m in listed:
            if (m.get("lobby_type") != rank_mod.RANKED_LOBBY or m.get("game_mode") == rank_mod.TURBO
                    or (m.get("duration") or 0) < rank_mod.MIN_DURATION or (m.get("start_time") or 0) < since
                    or hero_id not in _heroes(m.get("radiant_team")) + _heroes(m.get("dire_team"))):
                continue
            time.sleep(pause)
            detail = get(f"/matches/{m['match_id']}") or {}
            minutes = (detail.get("duration") or 0) / 60
            row = next((p for p in detail.get("players") or [] if p.get("hero_id") == hero_id), None)
            if row is None or minutes < rank_mod.MIN_DURATION / 60 or (row.get("leaver_status") or 0) > 1:
                continue
            found["gold_per_min"].append(float(row.get("gold_per_min") or 0))
            found["last_hits_per_min"].append((row.get("last_hits") or 0) / minutes)
            found["kills_per_min"].append((row.get("kills") or 0) / minutes)
            if len(found["gold_per_min"]) >= want:
                return found
    return found


class HeroWindow:
    """The hero's median numbers near the player's MMR, read once in the
    background and kept on disk; `curves(hero)` is None until ready."""

    def __init__(self, directory: Path, get: Callable[[str], Any] | None, hero_ids: dict[str, int],
                 mmr: Callable[[], int | None], run: Callable[[Callable[[], None]], None] | None = None) -> None:
        self.directory, self.get, self.hero_ids, self.mmr = directory, get, hero_ids, mmr
        self._run = run or (lambda job: threading.Thread(target=job, name="hero-window", daemon=True).start())
        self._ready: dict[str, dict] = {}
        self._asked: set[str] = set()

    def info(self, hero: str) -> dict | None:
        """{"curves": {metric: curve}, "games": n, "low": tier, "high": tier}
        or None (not read yet, too few games, or no MMR)."""
        if hero in self._ready:
            return self._ready[hero]
        mmr = self.mmr()
        if mmr is None or hero not in self.hero_ids:
            return None
        low, high = window(mmr)
        path = self.directory / f"{hero}-{low}-{high}.json"
        saved = self._load(path)
        if saved is not None:
            self._ready[hero] = saved
            return saved
        if hero not in self._asked and self.get is not None:
            self._asked.add(hero)
            self._run(lambda: self._fetch(hero, low, high, path))
        return None

    def _load(self, path: Path) -> dict | None:
        try:
            if time.time() - path.stat().st_mtime > KEEP_DAYS * 86400:
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if data.get("games", 0) < MIN_GAMES:
            return None
        data["curves"] = {m: [tuple(p) for p in c] for m, c in data["curves"].items()}
        return data

    def _fetch(self, hero: str, low: int, high: int, path: Path) -> None:
        assert self.get is not None
        log.info("Replay review: reading public %s games of players near your MMR from OpenDota...", hero)
        try:
            since = rank_mod.patch_start(self.get)[1]
        except Exception:
            since = 0
        try:
            found = sample(self.get, self.hero_ids[hero], low, high, since)
        except Exception:
            log.exception("Replay review: couldn't read public %s games", hero)
            return
        games = len(found["gold_per_min"])
        data = {"hero": hero, "low": low, "high": high, "games": games,
                "curves": {m: [list(p) for p in zip(rank_mod.PERCENTILES, rank_mod.percentiles(v))]
                           for m, v in found.items() if v}}
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data), encoding="utf-8")
        except OSError:
            pass
        if games >= MIN_GAMES:
            data["curves"] = {m: [tuple(p) for p in c] for m, c in data["curves"].items()}
            self._ready[hero] = data
            log.info("Replay review: comparing with %d public %s games of players within 1000 MMR of yours",
                     games, hero)
        else:
            log.info("Replay review: only %d public %s games near your MMR; comparing with all %s games",
                     games, hero, hero)
