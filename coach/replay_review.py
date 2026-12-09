"""Review a replay with the coach: py -m coach replay-review

While you watch one of your replays in Dota, the coach follows your own hero
only, on the same data your game sent you, and drops the other nine heroes
the replay knows about. It grabs a frame of the replay every second, and a
vision model on your PC looks back over the last seconds (a few frames plus
your numbers second by second) and talks the mistakes over with you (and what you did well), in the
past tense, like a coach watching the replay next to you.

Two ways to look, so you can pick what your time and graphics card allow:

- "moments": at your deaths (the seconds before), when your health drops
  fast, when you pause, and every 90 s otherwise.
- "continuous": every few seconds (10 by default), whenever the model and
  the voice are free, over everything since the last look.

The coach doesn't talk over itself: no new look while a line is still being
said, and a point it already made isn't said again.

Fair play: the screen is only captured while Dota sends spectator updates, as
it does in a replay (replay_view.ScreenGate). A live match of your own shuts it
at once, and this mode then says to use the live coach instead.
"""

from __future__ import annotations

import difflib
import json
import queue
import logging
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import dialogue as dialogue_mod
from . import lessons as lessons_mod
from .replay_notes import Note, Notes
from .replay_view import ScreenGate, find_slot, is_own_match, is_spectating, own_payload
from .speaker import HIGH, NORMAL
from .state import MatchState, Snapshot
from .vision import Frame, Grab

log = logging.getLogger(__name__)

MODES = ("moments", "continuous")
# Key moments also look every 45 s, so the coach is never quiet for long
# (Castien: "the coach stayed quiet for too long"; a look takes ~15 s on a 5090).
DEFAULT_INTERVAL = {"moments": 45.0, "continuous": 10.0}
# Four frames a second (Castien, 2026-12-07: a second is a lot in Dota),
# kept for about 35 seconds.
FRAME_EVERY = 0.25
FRAMES_KEPT = 140
# Frames per look: a few spread over the seconds it looks back on, for the
# context, and the rest close together just before the moment (a burst at
# four a second). Eight 896-wide frames are up to about 8,000 tokens.
FRAMES_PER_LOOK = 8
BURST = 5
BURST_SECONDS = 1.25
# How far back each kind of look reaches, in seconds.
LOOK_BACK = {"died": 10.0, "hurt": 6.0, "paused": 8.0, "regular": 30.0, "asked": 8.0, "kill": 8.0}
# Health lost within HURT_WINDOW seconds that counts as a fight going badly.
HURT_SHARE = 0.35
HURT_WINDOW = 3.0
# Moments closer together than this are one moment.
MOMENT_GAP = 12.0
# Game seconds skipped at once that count as a jump ahead, not playing on.
JUMP = 20
# A reply this similar to one of the last few is a repeat and isn't said.
SAME = 0.6
# The coach comments on the past, so a line may wait a while for its turn.
MAX_DELAY = 30.0

DIED, HURT, PAUSED, REGULAR, ASKED, KILL = "died", "hurt", "paused", "regular", "asked", "kill"
REASONS = {
    DIED: "The player died at the end of these seconds. Say what they did wrong just before it.",
    HURT: "The player lost a lot of health in these seconds. Say what went wrong.",
    PAUSED: "The player paused the replay here to talk about what just happened.",
    REGULAR: "Look over these seconds for the biggest mistake, or for something the player did well.",
    KILL: "The player got a kill or an assist at the end of these seconds. Say what they did well to get it, "
          "or what was risky about it.",
    ASKED: "The player asked you a question about these seconds (below). Answer it.",
}
# How long a spoken question waits for a look already running.
# A big model's look takes about 50 s on a 5090 (Castien's test): long enough to wait it out.
QUESTION_WAIT = 120.0
# Said straight away, so the player knows the question was heard.
HEARD = "Let me look at that."

SYSTEM = """\
You are a friendly Dota 2 coach watching a replay of the player's own game \
together with them, chatting casually. You get a few frames from the last \
seconds of the replay, oldest first, and the player's own numbers over those \
seconds. Talk over a mistake you can actually see, in the past tense, the way \
a coach talks a replay through: what they did, why it hurt them, and what \
would have been better. For example: "There you stayed at half health with \
three of them missing from the map. Backing off to the tower would have saved \
that death."

A good coach also says when the player did something well, so they keep \
doing it: a deny, pulling the creeps' aggro to deny or fix the creep \
equilibrium, a good trade, a clean escape, a well-timed spell. Say what they \
did and why it worked, for example: "Nice, you pulled the creeps' aggro there \
and denied the ranged creep. That takes gold and experience from their \
laner." Praise only what the frames or numbers clearly show (denies going up, \
a trade they won), never something ordinary, and not every time.

Rules:
- Only what the frames and numbers show. Never invent heroes, items or events. \
Don't say what teammates were doing (taking Roshan, pushing, fighting) unless \
the frames clearly show it: being near the Roshan pit is not taking Roshan.
- Start with what the player did, not with farm numbers; mention farm only \
when it is the point.
- Where enemies were and what they did: only what the player could see in \
their game (their own screen and their team's vision). Numbers are fine: \
their own gold, net worth, GPM and XPM, and the replay's net worth panel or \
scoreboard when the frames show it (Castien: it's on screen in the replay), \
read exactly as shown. Never guess a number you can't read.
- Fit the advice to the game time. In the laning stage (before about 10:00) \
talk about last hits, denies, trading hits, creep equilibrium, staying near \
your creeps, runes and rotations; never tell them to leave their lane or \
move to another lane.
- After the laning stage, first work out what the player was trying to do \
(hunting a kill, farming, pushing, escaping) and judge that: for a kill \
attempt, how they approached, whether they walked into enemy tower range or \
enemy vision and were seen coming, and the timing.
- Items: Magic Wand and Magic Stick charges are saved for fights and \
escapes (a fight over the lotus, a gank) and used when health is low; they \
have nothing to do with farming, last hits or denies. Potions and other \
items are for health, mana, fights and escapes. Only mention using an item \
when it would have changed a fight or a death, for example dying with wand \
charges still unused.
- When you talk about last hits or denies, use the game totals for the game \
time ("27 last hits at 8:00"), never only the change in these seconds, and \
judge them with the comparison with public games when it is given.
- Last hits are creeps the player finished for gold. A kill means an enemy \
hero died. Never call last hits kills.
- When the frames show nothing new, talk about the game from the numbers \
instead: net worth (the player's place on the panel, the team's lead and how \
it changed, the richest enemy, item timings), kills, where the player moved, \
vision. Net worth is key in Dota.
- If nothing clearly went wrong, nothing stood out as well played and the \
numbers say nothing new, answer only: skip
- If this moment is worth watching again (a mistake that cost a death, a \
tower or a lot of farm, or a really good play), start your answer with \
IMPORTANT: and then the comment.
- Name the concrete cause and effect in plain Dota words: who or what hit \
the player (the enemy hero's harass, creep aggro, the tower) and what it cost \
(health, a death, missed last hits). Never vague words like "vulnerable" or \
"exposed".
- Don't repeat a point you already made, even in other words.
- The examples above only show the style: never say them, talk about what \
these frames show.
- One or two short sentences, at most 30 words, spoken aloud, no lists."""


class ReplayReview:
    """Feeds the coach your own hero from a replay and asks the vision model.

    `see` sits in front of the coach's state (gsi_server.Coach.replay); the
    object itself is a listener on that state; `tick` runs once a second.
    `ask(prompt, frames)` asks the vision model about several frames.
    """

    def __init__(
        self,
        accounts: set[int],
        hero: str | None,
        mode: str,
        ask: Callable[[str, list[Frame]], str | None] | None,
        grab: Grab,
        say: Callable[..., None],
        interval: float | None = None,
        clock: Callable[[], float] = time.monotonic,
        run: Callable[[Callable[[], None]], None] | None = None,
        busy: Callable[[], bool] = lambda: False,
        lessons: list | None = None,
        pace: Callable[[Snapshot], str] | None = None,
        frames_per_look: int = FRAMES_PER_LOOK,
        guided: bool = False,
        notes: Notes | None = None,
        prepare: bool = False,
        sample: Path | None = None,
        deep_file: Path | None = None,
        dialogue: list[dict] | None = None,
    ) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        self.accounts, self.hero, self.mode = accounts, hero, mode
        self.ask, self.grab, self.say, self.clock = ask, grab, say, clock
        self.speaking = busy
        self.lessons = lessons or []  # lesson cards from coaching videos (coach/lessons.py)
        # How the player's farm compares with public games at this minute (coach/benchmarks.py).
        self.pace = pace or (lambda snap: "")
        # Fewer frames make a big model answer sooner (each frame is about 1,000 tokens).
        self.frames_per_look = frames_per_look
        self.burst_frames = min(BURST, max(1, frames_per_look - 1))
        # Guided pauses (Castien, a choice when starting): for a moment worth
        # seeing again, say to pause and go back to it, then wait for the rewind.
        self.guided = guided
        self._hold_until: float | None = None  # no new looks until a rewind or this time
        self.interval = interval or DEFAULT_INTERVAL[mode]
        # Prepared comments (coach/replay_notes.py): with prepare, the coach
        # watches alone and saves them; otherwise it says the saved ones on time.
        self.notes, self.prepare = notes, prepare and notes is not None
        self.planned: list[Note] = []
        self._spoken: set[int] = set()
        self._match: str | None = None
        self._jobs: queue.Queue | None = None
        if self.prepare and run is None:  # every look waits its turn: nothing is dropped as busy
            self._jobs = queue.Queue()
            threading.Thread(target=self._work, name="replay-prepare", daemon=True).start()
            run = self._jobs.put
        self.gate = ScreenGate(clock)
        self.where: tuple[str, str] | None = None
        self.snap = Snapshot()
        self.frames: deque[tuple[float, Frame]] = deque(maxlen=FRAMES_KEPT)
        # (time, snapshot) once a second, for the numbers behind each look.
        self.history: deque[tuple[float, Snapshot]] = deque(maxlen=FRAMES_KEPT)
        self.health: deque[tuple[float, int]] = deque()
        self.recent: deque[str] = deque(maxlen=6)
        self._run = run or (lambda job: threading.Thread(target=job, daemon=True).start())
        self._lock = threading.Lock()
        self._busy = False
        self._last_ask = clock()
        self._last_moment = -MOMENT_GAP
        self._last_frame = -FRAME_EVERY
        self._told: set[str] = set()
        self._focus = -1
        self.dialogue = dialogue or []  # a real coach's lines, for the tone (coach/dialogue.py)
        self._dialogue_said = [x for m in self.dialogue for x in _sentences(m.get("said", ""))]
        self.deep_file = deep_file  # the window's in-depth button drops this file
        self.sample = sample  # the first replay update is saved here, to check Dota's field names
        self.lead: int | None = None  # the team's net worth lead now, and at the last look
        self._lead_before: int | None = None
        self._kills_seen: set[tuple[int, int]] = set()
        self.board = ""  # the replay's net worth panel, from the spectator data
        self.talk: deque[tuple[str, str]] = deque(maxlen=3)  # the player's questions and the answers
        self._asked = False  # a spoken question waits: no new looks until it is answered

    # Game state ---------------------------------------------------------

    def see(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        """The update the coach should see: your hero only, or None."""
        self.gate.see(payload)
        if is_own_match(payload):
            self._tell_once("live", "Replay review: this is a live match, so the screen stays off. "
                                    "Close Replay review and start the live coach instead.")
            return None
        if not is_spectating(payload):
            return payload  # the menu: nothing about any hero
        if self.sample is not None:
            path, self.sample = self.sample, None
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
            except (OSError, TypeError, ValueError):
                pass
        where = find_slot(payload, self.accounts, self.hero)
        if where is None:
            self._tell_once("hero", "Replay review: can't tell which hero is yours yet. "
                                    "Pick your hero in the Replay review window.")
            return None
        if where != self.where:
            self.where = where
            hero = ((payload.get("hero") or {}).get(where[0]) or {}).get(where[1], {}).get("name", "")
            log.info("Replay review: following your hero %s", hero.removeprefix("npc_dota_hero_"))
        self.board = net_worth_board(payload, where)
        self.lead = team_lead(payload, where)
        return own_payload(payload, where)

    def __call__(self, state: MatchState) -> None:
        cur, prev = state.current, state.previous
        self.snap = cur
        now = self.clock()
        if cur.clock_time is not None and prev.clock_time is not None and cur.clock_time < prev.clock_time - 5:
            self._forget()  # the replay was rewound: those seconds are gone
            self._hold_until = None  # the player went back, as asked
        elif cur.clock_time is not None and prev.clock_time is not None and cur.clock_time > prev.clock_time + JUMP:
            self._forget()  # skipped ahead: the old frames are from another moment
        if cur.match_id and cur.match_id != self._match:
            self._new_match(cur.match_id)
        if self.planned:
            self._say_notes(cur, prev)
        self.health.append((now, cur.health))
        while self.health and now - self.health[0][0] > HURT_WINDOW:
            self.health.popleft()
        if self.mode != "moments" or not cur.in_game or cur.hero_name is None or self.planned:
            return
        if prev.alive and not cur.alive and prev.hero_name == cur.hero_name:
            self.moment(DIED)
        elif cur.paused and not prev.paused:
            self.moment(PAUSED)
        elif prev.hero_name == cur.hero_name and (cur.kills > prev.kills or cur.assists > prev.assists) \
                and (cur.kills, cur.assists) not in self._kills_seen:
            self._kills_seen.add((cur.kills, cur.assists))  # a rewind doesn't praise the same kill again
            self.moment(KILL)
        elif cur.alive and cur.max_health and max(h for _, h in self.health) - cur.health >= HURT_SHARE * cur.max_health:
            self.health.clear()
            self.moment(HURT)

    # Looking at the screen ----------------------------------------------

    def tick(self) -> None:
        """Four times a second: a frame and the numbers, and the regular looks."""
        if not self.gate.open or self.ask is None:
            self._forget()
            return
        if self.deep_file is not None and self.deep_file.exists():
            try:
                self.deep_file.unlink()
            except OSError:
                pass
            threading.Thread(target=self.deep, name="replay-deep", daemon=True).start()
        now = self.clock()
        playing = self.snap.in_game and not self.snap.paused
        if playing and now - self._last_frame >= FRAME_EVERY:
            self._last_frame = now
            frame = self.grab()
            if frame is not None:
                self.frames.append((now, frame))
                self.history.append((now, self.snap))
        if playing and not self.planned and now - self._last_ask >= self.interval:
            self.look(REGULAR)

    def moment(self, reason: str) -> None:
        now = self.clock()
        if now - self._last_moment < MOMENT_GAP:
            return
        self._last_moment = now
        self.look(reason)

    def look(self, reason: str) -> bool:
        """Ask the model about the last seconds. False when the gate is
        shut, the model or the voice is busy, or there are no frames."""
        if self._hold_until is not None and self.clock() >= self._hold_until:
            self._hold_until = None
        if self.ask is None or not self.gate.open:
            return False
        if not self.prepare:
            if self.speaking() or self._asked or self._hold_until is not None:
                return False
            with self._lock:
                if self._busy:
                    return False
                self._busy = True
        now = self.clock()
        since = max(now - LOOK_BACK[reason], self._last_ask) if reason == REGULAR else now - LOOK_BACK[reason]
        timed = [(t, f) for t, f in self.frames if t >= since] or list(self.frames)[-1:]
        frames = [f for _, f in timed]
        if not frames:
            frame = self.grab()
            frames = [frame] if frame is not None else []
        if not frames:
            self._busy = False
            return False
        self._last_ask = now
        window = [snap for t, snap in self.history if t >= since] + [self.snap]
        unused = unused_at_death(window) if reason == DIED else []
        fought = any(s.kills > window[0].kills or s.deaths > window[0].deaths or not s.alive for s in window)
        prompt = self.prompt(reason, since, unused)
        picked = burst(timed, self.frames_per_look, self.burst_frames, now - BURST_SECONDS) if timed else frames
        when = self.snap.clock_time
        self._run(lambda: self._answer(prompt, picked, reason, unused, fought, when))
        return True

    def _answer(self, prompt: str, frames: list[Frame], reason: str, unused: list[str] | None = None,
                fought: bool = False, when: int | None = None, again: bool = False) -> None:
        started = time.monotonic()
        try:
            reply = self._ask(prompt, frames, again)
        finally:
            self._busy = False
        took = f"{time.monotonic() - started:.0f} s"
        # Notes for the window, so the player sees why the coach is quiet.
        if not reply:
            log.info("Replay review: the vision model gave no answer (%s). Is Ollama running?", took)
            return
        if reply.strip(" .\"'").lower() in ("skip", "omitir") or not (self.gate.open or self.prepare):
            log.info("Replay review: looked (%s), nothing stood out (%s)", reason, took)
            return
        marked = bool(IMPORTANT.match(reply))  # the marker is for the coach, never said or logged as said
        reply = finished(IMPORTANT.sub("", reply).strip())
        if not reply:
            log.info("Replay review: dropped an unfinished answer (%s)", took)
            return
        # Small vision models tie items to farming ("use your wand to farm
        # creeps") and call last hits kills (Castien, 2026-11-06): those go.
        if items_for_farming(reply, self.snap):
            log.info("Replay review: dropped item advice about farming (%s): %s", took, reply)
            return
        if not fought and KILLS.search(reply):
            log.info("Replay review: dropped a line about kills that didn't happen (%s): %s", took, reply)
            return
        fresh = self.fresh(reply)
        if not fresh and not again and self.gate.open | self.prepare and not self._asked:
            # The big model said the same old point again and again, and the
            # review went quiet (Castien's test): ask once more for another one.
            log.info("Replay review: dropped a repeat, asking again (%s): %s", took, reply)
            self._busy = True
            self._answer(prompt + "\n" + AGAIN, frames, reason, unused, fought, when, again=True)
            return
        if not fresh:
            log.info("Replay review: dropped a repeat (%s): %s", took, reply)
            return
        if fresh != reply and self.lost_fix(reply, fresh):
            # "You stood too close to the creeps" without its "backing off
            # would have..." says what went wrong but not why or what to do
            # (Castien's replay test): drop the half comment.
            log.info("Replay review: dropped a repeat (%s): %s", took, reply)
            return
        if fresh != reply:
            log.info("Replay review: cut repeated parts (%s): %s", took, reply)
            # "That's a 25% farm deficit." means nothing once what "that" was is cut.
            parts = _sentences(fresh)
            while parts and BACK_REFERENCE.match(parts[0]) and not reply.startswith(parts[0]):
                parts = parts[1:]
            if not parts:
                return
            reply = " ".join(parts)
        if self.prepare:
            self.recent.append(reply)
            self._note(reply, reason, when, marked)
            return
        if reason == REGULAR and time.monotonic() - started > self.interval:
            log.info("Replay review: the vision model took %s, longer than the %.0f s you set, so it looks "
                     "less often. Try the lighter model or a longer time.", took, self.interval)
        self.recent.append(reply)
        log.info("Replay review: said (%s, %s): %s", reason, took, reply)
        # The replay has moved on while the model looked: say which moment it
        # means, and for one worth seeing again, to go back to it (Castien).
        important = self.guided and (marked or reason in (DIED, HURT))
        if when is not None and when >= 0 and reason != PAUSED:
            at = f"{when // 60}:{when % 60:02d}"
            if important:
                reply = f"Pause the replay and go back to {at}. {reply}"
                self._hold_until = self.clock() + HOLD
            elif not CLOCK.search(reply):
                reply = f"At {at}, {reply[:1].lower()}{reply[1:]}"
        self.say(reply, priority=NORMAL if reason == REGULAR else HIGH, max_delay=MAX_DELAY)

    def _ask(self, prompt: str, frames: list[Frame], again: bool = False) -> str | None:
        """A second try asks with more variety: at the same temperature the
        big model wrote the very same old line again (Castien's test)."""
        assert self.ask is not None
        if not again:
            return self.ask(prompt, frames)
        try:
            return self.ask(prompt, frames, temperature=AGAIN_TEMPERATURE)
        except TypeError:  # an ask without a temperature
            return self.ask(prompt, frames)

    def _ask_long(self, prompt: str, frames: list[Frame]) -> str | None:
        assert self.ask is not None
        try:
            return self.ask(prompt, frames, num_predict=DEEP_WORDS)
        except TypeError:  # an ask without num_predict
            return self.ask(prompt, frames)

    def deep(self) -> None:
        """The window's "Analyze this moment in depth" button."""
        reply = self.question("analyze this moment in depth")
        if reply:
            self.say(reply, priority=HIGH, max_delay=MAX_DELAY)

    # Prepared comments ------------------------------------------------------

    def _new_match(self, match_id: str) -> None:
        self._match = match_id
        self.planned, self._spoken = [], set()
        if self.notes is None:
            return
        if self.prepare:
            self.notes.start(match_id)
            log.info("Replay review: preparing comments for match %s. Let the replay play to the end "
                     "(normal speed or 2x); the coach says nothing until the review.", match_id)
            return
        self.planned = self.notes.load(match_id)
        if self.planned:
            log.info("Replay review: using %d comments prepared for match %s; questions are still answered live.",
                     len(self.planned), match_id)

    def _say_notes(self, cur: Snapshot, prev: Snapshot) -> None:
        """Each prepared comment when the replay reaches its second: not
        after a jump far past it, and again after a rewind before it."""
        if cur.clock_time is None:
            return
        if prev.clock_time is not None and cur.clock_time < prev.clock_time - 5:
            self._spoken = {at for at in self._spoken if at < cur.clock_time}
        for note in self.planned:
            if note.at in self._spoken or note.at > cur.clock_time or cur.clock_time - note.at > NOTE_LATE:
                continue
            self._spoken.add(note.at)
            self.recent.append(note.text)
            text = f"Pause the replay here. {note.text}" if self.guided and note.important else note.text
            self.say(text, priority=NORMAL if note.reason == REGULAR else HIGH, max_delay=NOTE_LATE)

    def _note(self, reply: str, reason: str, when: int | None, marked: bool = False) -> None:
        if self.notes is None or not self._match or when is None:
            return
        important = marked or reason in (DIED, HURT)
        count = self.notes.add(self._match, Note(when, reason, reply, important))
        waiting = self._jobs.qsize() if self._jobs is not None else 0
        log.info("Replay review: prepared a comment for %d:%02d (%d so far, %d moments waiting)",
                 when // 60, when % 60, count, waiting)

    def _work(self) -> None:
        assert self._jobs is not None
        while True:
            job = self._jobs.get()
            try:
                job()
            except Exception:
                log.exception("Replay review: a prepared look failed")

    def question(self, text: str) -> str | None:
        """Answers a question the player said out loud ("hey coach, what
        should I have done there?") from the last seconds. None when the
        screen is off or there is no model."""
        if self.ask is None:
            return None
        if not self.gate.open:
            return "Open a replay first, then ask me about it."
        if set(_words(text)) & THANKS and len(_words(text)) <= 4:
            return "You're welcome."
        deep = bool(DEEP.search(text))
        if not deep and len([w for w in _words(text) if w not in FILLER]) < 2:  # "a star coach": a misheard wake word
            return "Yes? Ask me about this moment."
        self._asked = True
        self.say(DEEP_HEARD if deep else HEARD, priority=HIGH, max_delay=5)
        waited = time.monotonic()
        try:
            while True:  # one question to the model at a time: wait for a look in progress
                with self._lock:
                    if not self._busy:
                        self._busy = True
                        break
                if time.monotonic() - waited > QUESTION_WAIT:
                    return "Sorry, I took too long. Ask me again."
                time.sleep(0.2)
        finally:
            self._asked = False
        try:
            now = self.clock()
            since = now - (DEEP_SECONDS if deep else LOOK_BACK[ASKED])
            timed = [(t, f) for t, f in self.frames if t >= since] or list(self.frames)[-1:]
            count = max(self.frames_per_look, DEEP_FRAMES) if deep else self.frames_per_look
            frames = burst(timed, count, self.burst_frames, now - BURST_SECONDS) if timed else []
            if not frames:
                return None
            prompt = self.prompt(ASKED, since)
            if deep:
                events = timeline([(t, s) for t, s in self.history if t >= since], now)
                if events:
                    prompt += "\nWhat happened, second by second (seconds before now):\n" + "\n".join(
                        f"- {e}" for e in events)
            if self.talk:
                prompt += "\nEarlier questions:\n" + "\n".join(f"- Player: {q}\n- You (about another moment): {topic(a)}"
                                                          for q, a in self.talk)
            if deep:
                prompt += "\n" + DEEP_ASK
            else:
                prompt += (f"\nThe player asks: {text}\nAnswer from the frames and numbers in one to three short "
                           "sentences. Health, mana and farm come from the numbers above, not from your earlier "
                           "points (those were about other moments). Never answer skip; if the frames don't show "
                           "it, say so.")
            started = time.monotonic()
            reply = self._ask_long(prompt, frames) if deep else self.ask(prompt, frames)
            log.info("Replay review: you asked %r; answer in %.0f s: %s", text, time.monotonic() - started, reply)
        finally:
            self._busy = False
        if reply:  # never the prompt's style examples, nor the IMPORTANT: marker
            reply = " ".join(x for x in _sentences(finished(IMPORTANT.sub("", reply.split("|")[0].strip())))
                             if not copied(x))
        if not reply or reply.strip(" .\"'").lower() in ("skip", "omitir"):
            return "I can't tell from these frames. Pause on the moment and ask again."
        self.talk.append((text, reply))
        self.recent.append(reply)
        return reply

    def fresh(self, reply: str) -> str:
        """The reply without what was already said: small models copy the
        "points you already made" back, glued with "|" (Castien's first
        replay test), so each sentence is checked on its own."""
        reply = reply.split("|")[0].strip()
        said = [x for old in self.recent for x in _sentences(old)]
        kept: list[str] = []
        for x in _sentences(reply):  # neither said before nor twice in this reply, nor an example
            if not any(difflib.SequenceMatcher(None, _words(x), _words(o)).ratio() >= SAME for o in said + kept) \
                    and not copied(x) and not self._copies_dialogue(x):
                kept.append(x)
        keep = " ".join(kept)
        return "" if not keep or self.repeats(keep) else keep

    @staticmethod
    def lost_fix(reply: str, fresh: str) -> bool:
        """True when the cut took the reply's last sentence, which is where
        the coach says what would have been better."""
        parts = _sentences(reply.split("|")[0].strip())
        if len(parts) < 2:
            return False
        last = _words(parts[-1])
        return not any(difflib.SequenceMatcher(None, last, _words(k)).ratio() >= SAME for k in _sentences(fresh))

    def _copies_dialogue(self, sentence: str) -> bool:
        words = _words(sentence)
        return len(words) >= 5 and any(
            difflib.SequenceMatcher(None, words, _words(x)).ratio() >= COPIED for x in self._dialogue_said)

    def repeats(self, reply: str) -> bool:
        words = _words(reply)
        return any(difflib.SequenceMatcher(None, words, _words(old)).ratio() >= SAME for old in self.recent)

    def prompt(self, reason: str, since: float, unused: list[str] | None = None) -> str:
        s = self.snap
        hero = (s.hero_name or "unknown").removeprefix("npc_dota_hero_").replace("_", " ")
        items = ", ".join(
            i.name.removeprefix("item_").replace("_", " ") + (f" ({i.charges} charges)" if i.charges else "")
            for i in s.items if i.slot.startswith("slot")
        )
        facts = [
            f"The player is {hero}, level {s.level}.",
            stage(s.clock_time),
            numbers([snap for t, snap in self.history if t >= since] + [s]),
            used_line([snap for t, snap in self.history if t >= since] + [s]),
            self._pace(s),
            self.board,
            self._lead_change(),
            f"Items: {items}." if items else "",
            f"When they died they still had ready: {', '.join(unused)}." if unused else "",
            REASONS[reason],
            (f"This is a new kill at {s.clock_time // 60}:{s.clock_time % 60:02d}: now {s.kills}/{s.deaths}/"
             f"{s.assists}, health {s.health_percent:.0f}% after it. Talk about this kill, not an earlier one."
             if reason == KILL and s.clock_time is not None else ""),
            f"This time, look most at: {self.focus()}." if reason == REGULAR else "",
        ]
        style = dialogue_mod.style_block(self.dialogue, ("correction", "praise", "instruction"), 2)
        if style:
            facts.append(style)
        examples = lessons_mod.matching(self.lessons, reason, stage_name(s.clock_time))
        if examples:
            facts.append("A real coach's lessons from similar moments, for how to think about it "
                         "(only use one if the frames show the same thing):")
            facts += [f"- {ex.text()}" for ex in examples]
        if self.recent:
            # Only the start of each: whole sentences here were copied back word for word.
            facts.append("Already covered earlier, about other moments (don't bring these up again; "
                         "talk about what is new in these frames):")
            facts += [f"- {topic(old)}" for old in self.recent]
        return "\n".join(f for f in facts if f)

    def _lead_change(self) -> str:
        """How the team's net worth lead moved since the last look (Castien:
        net worth is key in Dota)."""
        before, self._lead_before = self._lead_before, self.lead
        if before is None or self.lead is None or before == self.lead:
            return ""
        return f"Since the last look, the team's net worth lead went from {before:+d} to {self.lead:+d}."

    def _pace(self, snap: Snapshot) -> str:
        try:
            return self.pace(snap)
        except Exception:  # a comparison must never stop a look
            log.exception("Replay review: couldn't compare with public games")
            return ""

    def focus(self) -> str:
        """A different thing to look at each regular look, so the coach
        notices different mistakes instead of one theme."""
        topics = FOCUS[stage_name(self.snap.clock_time)]
        self._focus = (self._focus + 1) % len(topics)
        return topics[self._focus]

    def _forget(self) -> None:
        self.frames.clear()
        self.history.clear()

    def _tell_once(self, key: str, text: str) -> None:
        if key not in self._told:
            self._told.add(key)
            log.warning("%s", text)


def burst(timed: list[tuple[float, Frame]], n: int, dense: int, since: float) -> list[Frame]:
    """n frames, oldest first: the last `dense` from after `since` (the
    moment itself, close together) and the rest spread over what came before."""
    recent = [f for t, f in timed if t >= since][-dense:]
    before = [f for t, f in timed if t < since]
    return spread(before, n - len(recent)) + recent if before else spread(recent, n)


def spread(items: list, n: int) -> list:
    """Up to n items, evenly spread and always ending with the newest."""
    if len(items) <= n:
        return list(items)
    if n <= 1:
        return items[-1:] if n == 1 else []
    step = (len(items) - 1) / (n - 1)
    return [items[round(i * step)] for i in range(n)]


def stage(clock: int | None) -> str:
    if clock is None:
        return ""
    when = f"{clock // 60}:{clock % 60:02d}" if clock >= 0 else "before the horn"
    if clock < 600:
        return f"Game time {when}: the laning stage."
    if clock < 1800:
        return (f"Game time {when}: the mid game. The laning stage is over: heroes roam, hunt for kills, push "
                "towers and farm the jungle, so don't talk about the lane or laning.")
    return f"Game time {when}: the late game."


# What a regular look focuses on, in turn, by stage of the game.
FOCUS = {
    "laning": ("last hits and denies", "trading hits with the enemy laner", "where you stood compared with your creeps",
               "the creep equilibrium (where the waves meet) and pulling creep aggro", "the minimap and missing enemies",
               "using your spells well (mana, timing)"),
    "mid": ("net worth: the player's against the others on the panel, and how fast it grows",
            "how you went for kills: approach, tower range and enemy vision",
            "movement on the map: where you walked and whether the enemy could see you",
            "vision: wards, smoke, and staying out of enemy vision", "where you farmed and how safe it was", "the minimap and missing enemies",
            "how you joined or avoided fights", "towers, Roshan and other objectives", "using your spells well"),
    "late": ("net worth: the player's against the others on the panel, and what to spend it on",
             "positioning in fights", "vision: wards, smoke, and staying out of enemy vision", "buyback and dying before objectives", "the minimap and missing enemies",
             "farming safe areas between fights", "using your spells and items in fights"),
}


def stage_name(clock: int | None) -> str:
    """The lesson cards' name for the stage: laning, mid or late."""
    if clock is None or clock < 600:
        return "laning"
    return "mid" if clock < 1800 else "late"


def topic(text: str, words: int = 7) -> str:
    """The first words of an earlier comment: enough to know what it was about."""
    first = _sentences(CLOCK_PREFIX.sub("", text))[:1] or [text]
    cut = first[0].split()
    return " ".join(cut[:words]) + (" ..." if len(cut) > words else "")


def finished(text: str) -> str:
    """The text without a last sentence cut off mid-way (the model ran out of
    words: "Better: fall back to your tower when you"), and without a lone
    "Better:" left over."""
    parts = _sentences(text.strip())
    if parts and not re.search(r"[.!?\"')]$", parts[-1]):
        parts = parts[:-1]
    if parts and re.fullmatch(r"\W*better\W*", parts[-1], re.IGNORECASE):
        parts = parts[:-1]
    return " ".join(parts)


def _sentences(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+", text) if x.strip()]


CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b")
CLOCK_PREFIX = re.compile(r"^at \d{1,2}:\d{2},\s*", re.IGNORECASE)
# How long guided pauses wait for the player to go back before looking again.
HOLD = 60.0
AGAIN_TEMPERATURE = 0.8
# "Analyze this moment in depth" (Castien): a longer look at one moment.
DEEP = re.compile(r"\b(in depth|in detail|deep|a fondo|en detalle|profundidad|analy[sz]e this|analiza)", re.IGNORECASE)
DEEP_SECONDS = 20.0
DEEP_FILE = "replay_deep.request"
DEEP_FRAMES = 12
DEEP_WORDS = 380
DEEP_HEARD = "Let me look at this moment in depth."
DEEP_ASK = ("The player asked for an in-depth look at this moment. Answer in five short parts, one or two "
            "sentences each, each starting with its name: Reaction time: how fast they reacted once the danger "
            "or chance started, using the seconds in the timeline. Decision making: what they chose to do and "
            "whether it was right. Abilities: which spells they used, when, and what they should have used. "
            "Items: which items they used or should have used (only the ones in the timeline count as used). "
            "To improve: the one thing to practise. Only what the frames, numbers and timeline show.")
AGAIN = ("Your last answer only repeated a point you already made. Look again: say something different that "
         "these frames show (a mistake or a good play), or answer only: skip")
NOTE_LATE = 15  # game seconds: a prepared comment isn't said after a jump further past it
IMPORTANT = re.compile(r"^\W*(important|importante)\W*:?\s*", re.IGNORECASE)
# Words that don't make a question on their own.
FILLER = {"hey", "hi", "a", "the", "coach", "ok", "okay", "oye", "eh", "uh", "um", "mhm", "mm", "hmm", "hm", "ah", "oh"}
# A sentence this close to a style example is the example said back (a real
# praise of a deny may share words with it, so only near copies go).
COPIED = 0.85
BACK_REFERENCE = re.compile(r"(?:at \d{1,2}:\d{2},\s*)?(?:that|this|it|which)\b", re.IGNORECASE)
THANKS = {"thanks", "thank", "thx", "gracias", "cool", "nice", "great", "perfect", "perfecto", "vale"}
# The style examples in SYSTEM: a big model sometimes says them word for word.
# The praise example stays out: a real deny praised in nearly its words is fine.
EXAMPLES = [x for q in re.findall(r'"([^"]{40,})"', SYSTEM) if not q.startswith("Nice") for x in _sentences(q)]


def copied(sentence: str) -> bool:
    """Whether a sentence is one of the prompt's style examples said back."""
    return any(difflib.SequenceMatcher(None, _words(sentence), _words(e)).ratio() >= COPIED for e in EXAMPLES)


_PRICES: dict[str, int] | None = None


def net_worth(snap: Snapshot) -> int:
    """The player's own net worth: Dota's figure, or their gold plus what
    their items cost (Castien asked about it in a replay)."""
    if snap.net_worth:
        return snap.net_worth
    global _PRICES
    if _PRICES is None:
        from .items import load_items
        try:
            _PRICES = {k: i.cost for k, i in load_items().items()}
        except (OSError, ValueError, KeyError):
            _PRICES = {}
    return snap.gold + sum(_PRICES.get(i.name, 0) for i in snap.items)


def team_lead(payload: dict[str, Any], where: tuple[str, str]) -> int | None:
    """The player's team's net worth minus the other team's, from the spectator data."""
    totals: dict[str, int] = {}
    for team, slots in (payload.get("player") or {}).items():
        for p in (slots.values() if isinstance(slots, dict) else ()):
            if isinstance(p, dict) and p.get("net_worth") is not None:
                totals[team] = totals.get(team, 0) + int(p["net_worth"])
    if where[0] not in totals or len(totals) < 2:
        return None
    return totals[where[0]] - sum(v for t, v in totals.items() if t != where[0])


def net_worth_board(payload: dict[str, Any], where: tuple[str, str]) -> str:
    """The replay's net worth panel as a line: the player's place, their team's
    total against the other's (Castien: the replay shows it on screen, and
    Dota sends it with the spectator data). Empty when Dota doesn't send it."""
    players, heroes = payload.get("player") or {}, payload.get("hero") or {}
    rows: list[tuple[int, str, str]] = []
    for team, slots in players.items():
        for slot, p in (slots or {}).items() if isinstance(slots, dict) else ():
            if isinstance(p, dict) and p.get("net_worth") is not None:
                rows.append((int(p["net_worth"]), team, slot))
    if len(rows) < 2:
        return ""
    rows.sort(reverse=True)
    own = next((i for i, (_, t, sl) in enumerate(rows) if (t, sl) == where), None)
    if own is None:
        return ""
    mine = sum(n for n, t, _ in rows if t == where[0])
    theirs = sum(n for n, t, _ in rows if t != where[0])
    lead = mine - theirs
    top = rows[0]
    top_hero = (((heroes.get(top[1]) or {}).get(top[2]) or {}).get("name") or "").removeprefix("npc_dota_hero_")
    side = "ally" if top[1] == where[0] else "enemy"
    return (f"Net worth panel: the player has {rows[own][0]}, {own + 1} of {len(rows)} heroes; their team "
            f"{mine} against {theirs} ({'+' if lead >= 0 else ''}{lead}); the richest is the {side} "
            f"{top_hero.replace('_', ' ') or 'hero'} with {top[0]}.")


def numbers(snaps: list[Snapshot]) -> str:
    """The player's own numbers from the first to the last of these seconds."""
    snaps = [s for s in snaps if s.clock_time is not None and s.hero_name]
    if not snaps:
        return ""
    a, b = snaps[0], snaps[-1]

    def clock(s: Snapshot) -> str:
        return f"{s.clock_time // 60}:{s.clock_time % 60:02d}"

    parts = [f"health {a.health_percent:.0f}% to {b.health_percent:.0f}%"]
    if b.max_mana:
        parts.append(f"mana {100 * a.mana / max(a.max_mana, 1):.0f}% to {100 * b.mana / b.max_mana:.0f}%")
    # Totals for the game so far first (Castien: "27 last hits at 8:00", not
    # "5 more in the last seconds"), then what changed in these seconds.
    totals = (f"Totals at {clock(b)}: {b.last_hits} last hits, {b.denies} denies, {b.kills}/{b.deaths}/{b.assists}, "
              f"net worth {net_worth(b)}, {b.gpm} GPM, {b.xpm} XPM.")
    if b.last_hits != a.last_hits:
        parts.append(f"{b.last_hits - a.last_hits:+d} last hits")
    if b.denies != a.denies:
        parts.append(f"{b.denies - a.denies:+d} denies")
    parts.append(f"gold {a.gold} to {b.gold}")
    if net_worth(b) != net_worth(a):
        parts.append(f"net worth {net_worth(b) - net_worth(a):+d}")
    deaths = b.deaths - a.deaths
    if deaths > 0 or not b.alive:
        parts.append("died" if deaths <= 1 else f"died {deaths} times")
    if b.kills > a.kills:
        parts.append(f"{b.kills - a.kills} kill(s)")
    span = f"From {clock(a)} to {clock(b)}" if b.clock_time != a.clock_time else f"At {clock(b)}"
    return f"{totals} {span}: " + ", ".join(parts) + "."


# Item words; the player's own item names are added.
ITEM_WORDS = {"wand", "stick", "item", "items", "potion", "salve", "tango", "tangos", "clarity", "mango",
              "faerie", "bottle", "varita", "objeto", "objetos", "poción", "pocion"}
# Farming words: an item in the same sentence as one of these is the wrong idea.
FARM_WORDS = {"farm", "farming", "farmed", "creep", "creeps", "last", "hit", "hits", "deny", "denies",
              "denying", "cs", "wave", "experience", "xp", "granjear", "farmear", "farmeo", "creeps",
              "súbditos", "subditos", "negar", "oleada"}
KILLS = re.compile(r"\b(kills?|asesinatos?|kill\s+gold)\b", re.IGNORECASE)
# Charges worth saving for a fight.
CHARGES_WORTH = 5


def items_for_farming(reply: str, snap: Snapshot) -> bool:
    """True when a sentence ties using an item to farming or last hits."""
    spells = {w for a in snap.abilities for w in a.name.split("_")}
    own = {w for i in snap.items for w in i.name.removeprefix("item_").split("_") if len(w) > 3} - spells
    for sentence in re.split(r"[.!?]+", reply):
        words = set(_words(sentence))
        if words & (ITEM_WORDS | own) and words & FARM_WORDS:
            return True
    return False


def timeline(history: list[tuple[float, Snapshot]], now: float) -> list[str]:
    """The player's moment second by second: health lost or regained, spells
    and items used, kills and death, with how long before now; then the
    reaction time from the first hit to the first spell or item."""
    events: list[str] = []
    first_hit = first_use = None
    for (t0, a), (t1, b) in zip(history, history[1:]):
        at = f"{now - t1:.1f} s"
        if a.max_health and b.max_health and abs(b.health_percent - a.health_percent) >= 8:
            events.append(f"{at}: health {a.health_percent:.0f}% to {b.health_percent:.0f}%")
            if b.health_percent < a.health_percent and first_hit is None:
                first_hit = t1
        for name in used_in([a, b]):
            events.append(f"{at}: used {name}")
            if first_hit is not None and first_use is None:
                first_use = t1
        if b.kills > a.kills:
            events.append(f"{at}: got a kill")
        if a.alive and not b.alive:
            events.append(f"{at}: died")
    if first_hit is not None:
        events.append(f"Reaction time: {first_use - first_hit:.1f} s from the first hit to the first spell or item"
                      if first_use is not None else "No spell or item was used after the first hit.")
    return events[-25:]


def used_in(snaps: list[Snapshot]) -> list[str]:
    """Items and spells that went on cooldown in these seconds: what the
    player really used (Castien: the coach said Manta, which wasn't used)."""
    out: list[str] = []
    for a, b in zip(snaps, snaps[1:]):
        before = {i.name: i.cooldown for i in a.items} | {x.name: x.cooldown for x in a.abilities}
        for name, cooldown in [(i.name, i.cooldown) for i in b.items] + [(x.name, x.cooldown) for x in b.abilities]:
            if cooldown > before.get(name, cooldown) and name not in out:
                out.append(name)
    return [n.removeprefix("item_").replace("_", " ") if n.startswith("item_") else n.split("_", 1)[-1].replace("_", " ")
            for n in out]


def used_line(snaps: list[Snapshot]) -> str:
    if len(snaps) < 2 or not any(s.items or s.abilities for s in snaps):
        return ""
    used = used_in(snaps)
    if not used:
        return "No item or spell was used in these seconds: never say the player used one."
    return f"Used in these seconds: {', '.join(used)}. Never say they used any other item or spell."


def unused_at_death(snaps: list[Snapshot]) -> list[str]:
    """Items and spells the player could still use right before dying."""
    alive = [s for s in snaps if s.alive and s.hero_name]
    if not alive:
        return []
    last = alive[-1]
    out = []
    for i in last.items:
        if not i.slot.startswith("slot") or not i.can_cast or i.cooldown:
            continue
        if i.name in ("item_magic_wand", "item_magic_stick") and (i.charges or 0) < CHARGES_WORTH:
            continue
        name = i.name.removeprefix("item_").replace("_", " ")
        out.append(f"{name} ({i.charges} charges)" if i.charges else name)
    for a in last.abilities:
        if a.can_cast and a.level and not a.cooldown:
            out.append(a.name.split("_", 1)[-1].replace("_", " "))
    return out


def _words(text: str) -> list[str]:
    return [w.strip(".,!?\"'").lower() for w in text.split()]
