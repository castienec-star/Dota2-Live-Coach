"""Comments the coach prepared for a replay before the review.

`py -m coach replay-review --prepare`: the coach watches the replay alone
first (no voice, no hurry: every look waits its turn for the model), and
saves what it would say by game time. In the review afterwards it says each
comment when the replay reaches that second, instead of looking while you
watch (Castien, 2026-12-08: comments on time, more time per moment, and
little graphics card work during the review). One JSON file per match in
%APPDATA%\\Dota2LiveCoach\\replay_notes.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger(__name__)

DIRECTORY = "replay_notes"


@dataclass(frozen=True)
class Note:
    at: int  # game clock, seconds
    reason: str
    text: str
    important: bool = False


class Notes:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._lock = threading.Lock()

    def path(self, match_id: str) -> Path:
        return self.directory / f"{re.sub(r'[^0-9A-Za-z_-]', '_', match_id)}.json"

    def load(self, match_id: str | None) -> list[Note]:
        if not match_id:
            return []
        try:
            raw = json.loads(self.path(match_id).read_text(encoding="utf-8"))
            return sorted((Note(**n) for n in raw.get("notes", [])), key=lambda n: n.at)
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError) as exc:
            log.warning("Replay review: couldn't read the prepared comments for match %s: %s", match_id, exc)
            return []

    def start(self, match_id: str) -> None:
        """A new preparation replaces the old one for that match."""
        self._write(match_id, [])

    def add(self, match_id: str, note: Note) -> int:
        with self._lock:
            notes = [n for n in self.load(match_id) if n.at != note.at] + [note]
            self._write(match_id, sorted(notes, key=lambda n: n.at))
            return len(notes)

    def _write(self, match_id: str, notes: list[Note]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.path(match_id)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"match_id": match_id, "notes": [asdict(n) for n in notes]}, indent=1),
                       encoding="utf-8")
        tmp.replace(path)
