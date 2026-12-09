"""How a real coach talks to a student: py -m coach learn-dialogue NAME

Castien (2026-12-08) recorded a live coaching session (learn-screen, kept
recording) so the coach learns how a coach talks with the player: what they
ask, when they correct, when they praise, how they check in. Lesson cards
catch the game ideas; this catches the conversation.

From a kept screen recording's sound, Whisper writes down the session; a
local model then reads it a minute and a half at a time and writes down the
coach's "moves": a question, a correction, praise, an instruction or a
check-in, each with the situation and what the coach said, in the coach's
own words. They are saved in the app folder's dialogue/ and given to Replay
review and the live chat as style examples (never as facts).
"""

from __future__ import annotations

import difflib
import json
import logging
import random
import re
from collections.abc import Callable
from pathlib import Path

from .lessons import chunks

log = logging.getLogger(__name__)

FOLDER = "dialogue"
CHUNK_SECONDS = 90.0
KINDS = ("question", "correction", "praise", "instruction", "check-in")
MIN_WORDS, MAX_WORDS = 4, 40

SCHEMA = {
    "type": "object",
    "properties": {
        "moves": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "situation": {"type": "string"},
                    "said": {"type": "string"},
                },
                "required": ["kind", "situation", "said"],
            },
        },
    },
    "required": ["moves"],
}

SYSTEM = """\
You read part of a transcript of a live Dota 2 coaching session: a coach \
watching a student play and talking to them. The transcript has no speaker \
names; the coach is the one teaching. Pick out the coach's best moments of \
talking to the student, up to four: a question to the student ("what are you \
looking at right now?"), a correction, praise for a good play, an instruction, \
or a check-in on how the student feels or what they plan. For each, write the \
kind, the situation in a few words, and what the coach said, cleaned up into \
one or two short sentences in the coach's own style.
Kinds: "question" asks the student something about the game ("what's your \
net worth right now?"); "check-in" asks how they feel or what they think; \
"correction" says what was wrong and why; "praise" says what was right; \
"instruction" says what to do now.
Only the coach's words: the student's answers are in the same transcript, \
leave them out. Leave out ads, sponsors, links, talk to viewers ("guys"), \
and anything unclear. Speech-to-text mishears Dota words: fix the obvious \
ones (for example "network" is net worth, "arrested" is harassed, "Wanda" is \
wand, "bench" is branch, "Hentar" is Centaur). If there is nothing useful, \
answer with no moves."""


# Sponsors and talk to the viewers, not to the student (Castien's first session kept a few).
ADS = re.compile(r"\b(sponsor|partner(ing|ed)?|link|subscribe|discord|patreon|stream|course|tutorial|"
                 r"gameleap|description|guys|chat|pause the video|code)\b", re.IGNORECASE)
SAME = 0.8


def kind_of(kind: str, said: str) -> str:
    """The model's kind, put right: a question asks something; a check-in
    that asks nothing is an instruction or praise."""
    asks = said.rstrip().endswith("?")
    if asks and kind not in ("question", "check-in"):
        return "question"
    if kind in ("question", "check-in") and not asks:
        return "instruction"
    return kind


def parse(reply: str | None) -> list[dict]:
    try:
        moves = json.loads(reply or "").get("moves") or []
    except (ValueError, AttributeError):
        return []
    out = []
    for m in moves:
        if not isinstance(m, dict) or m.get("kind") not in KINDS:
            continue
        said = re.sub(r"\s+", " ", str(m.get("said") or "")).strip().strip('"')
        if not MIN_WORDS <= len(said.split()) <= MAX_WORDS or ADS.search(said):
            continue
        out.append({"kind": kind_of(m["kind"], said), "situation": str(m.get("situation") or "").strip(),
                    "said": said})
    return out


def unique(moves: list[dict]) -> list[dict]:
    """Without near-copies (the same line found in two stretches)."""
    kept: list[dict] = []
    for m in moves:
        words = m["said"].lower().split()
        if not any(difflib.SequenceMatcher(None, words, k["said"].lower().split()).ratio() >= SAME for k in kept):
            kept.append(m)
    return kept


def learn(name: str, app_dir: Path, ask: Callable[[str, list], str | None],
          segments: list[tuple[float, float, str]], say: Callable[[str], None] = print) -> Path:
    """Reads the session and saves its moves; returns the file."""
    moves: list[dict] = []
    for chunk in chunks(segments, CHUNK_SECONDS):
        found = parse(ask(f"Transcript from {chunk.start:.0f} s to {chunk.end:.0f} s:\n{chunk.text}", []))
        for m in found:
            m["at"] = round(chunk.start)
        moves += found
        say(f"{chunk.end / 60:.0f} min: {len(found)} coach moves ({len(moves)} so far)")
    moves = unique(moves)
    folder = app_dir / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{re.sub(r'[^0-9A-Za-z_-]+', '-', name).strip('-') or 'session'}.json"
    path.write_text(json.dumps({"source": name, "moves": moves}, indent=1), encoding="utf-8")
    return path


def load(app_dir: Path) -> list[dict]:
    moves: list[dict] = []
    for path in sorted((app_dir / FOLDER).glob("*.json")):
        try:
            moves += [m for m in json.loads(path.read_text(encoding="utf-8")).get("moves", []) if m.get("said")]
        except (OSError, ValueError, AttributeError):
            log.warning("Can't read %s", path)
    return moves


def examples(moves: list[dict], kinds: tuple[str, ...] = KINDS, n: int = 2,
             rng: random.Random | None = None) -> list[str]:
    """A few of the coach's lines, for the style only."""
    pool = [m for m in moves if m.get("kind") in kinds]
    if not pool:
        return []
    picked = (rng or random).sample(pool, min(n, len(pool)))
    return [f"({m['kind']}, {m['situation']}) \"{m['said']}\"" if m.get("situation") else f"({m['kind']}) \"{m['said']}\""
            for m in picked]


def style_block(moves: list[dict], kinds: tuple[str, ...] = KINDS, n: int = 2) -> str:
    lines = examples(moves, kinds, n)
    if not lines:
        return ""
    return ("How a real coach talks to a student, for the tone only (never copy these words or their facts):\n"
            + "\n".join(f"- {x}" for x in lines))
