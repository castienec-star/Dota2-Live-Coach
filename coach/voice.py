"""Hands-free questions: say "hey coach", then ask, and the coach answers aloud.

Everything runs on this PC. The microphone is only heard by a small local
wake-word model until it catches the wake word; then a few seconds of speech
are turned into text by a local model and thrown away. Nothing is recorded or
sent anywhere. Answers come only from your own hero's GSI data, your build
list, the game clock and the enemy heroes you told the coach, like every
other reminder.

Needs the optional packages:  pip install -e ".[voice]"
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from . import hero_stats, i18n, learn
from . import rank as rank_mod
from . import review as review_mod
from . import situational
from .benchmarks import Benchmarks, status
from .chat import Chat
from .game_questions import Notes
from .enemy_items import EnemyItems
from .heroes import HeroIndex, HeroInfo
from .item_advisor import Advice, ItemAdvisor
from .items import load_items
from .lineup import Question
from .rules import PositionOf, timers
from .rules.death_tip import BuiltinTips
from .rules.hero import ItemReady, parse_builds
from .state import MatchState, Snapshot

log = logging.getLogger(__name__)

RATE = 16000  # samples per second, 16-bit mono: what both speech models expect
FRAME = 1280  # samples per microphone read (80 ms)

UNKNOWN = (
    "I can't help with that yet. Ask me how you're doing, what to focus on, "
    "what to buy, how you did today, what hero to learn, or about your next item, buyback or runes."
)

# First match wins, so the narrower questions come first.
INTENTS: list[tuple[str, re.Pattern[str]]] = [
    ("buyback", re.compile(r"\bbuy ?backs?\b")),
    # "What hero should I learn?", "which heroes are easy?", "who should I play as support?"
    (
        "learn_hero",
        re.compile(
            r"\b((what|which) heroe?s? (should|do|can|to|would) i (learn|play|pick|main|start)"
            r"|(what|which) heroe?s? (are|is) (easy|simple|good for beginners)"
            r"|heroe?s? to (learn|main|start with)|who should i (play|pick|learn|main)"
            r"|(easy|simple|beginner|beginner friendly) heroe?s?)\b"
        ),
    ),
    # "My rank is Archon", "my MMR is 2500", "I'm a Herald", "what's my rank?"
    (
        "rank",
        re.compile(
            r"\b(my (rank|m ?m ?r|medal)|m ?m ?r|i'?m (an? |in )?(" + "|".join(rank_mod.TIERS) + r")"
            r"|i am (an? |in )?(" + "|".join(rank_mod.TIERS) + r")|what'?s my rank)\b"
        ),
    ),
    # "Am I getting better?", "am I improving?", "how was my week?"
    (
        "trend",
        re.compile(
            r"\b(am i (getting|playing) better|am i improving|getting better|improving|my progress"
            r"|this week|my week|last (few|five|ten) games|trend)\b"
        ),
    ),
    (
        "how_am_i_doing",
        re.compile(
            r"\b(ahead|behind|winning|losing|how am i doing|how'?m i doing|how'?s my game"
            r"|how is my game|how'?s it going|am i doing (ok|okay|well|good|bad|badly))\b"
        ),
    ),
    ("rune", re.compile(r"\b(runes?|shrines?|bounty|bounties|wisdom)\b")),
    # "What's my next item?" is the build list; "what should I buy?" weighs
    # the game and the enemy heroes too.
    ("next_item", re.compile(r"\b(next item|next on my build|my build|build list|get next)\b")),
    (
        "what_to_buy",
        re.compile(r"\b(items?|buy|build|purchase|shop|recommend|counters?|what (should|do|can) i get)\b"),
    ),
    # "What should I focus on?", "what should I do now?", "any tips?"
    (
        "focus",
        re.compile(
            r"\b(focus|concentrate|priority|what (should|do) i (do|be doing|work on)"
            r"|what now|any tips?|give me a tip|tips? for now)\b"
        ),
    ),
    # "How did I do today?", "what's my record?", "how many games did I win?"
    (
        "today",
        re.compile(
            r"\b(today|tonight|this session|my record|how many games|win loss|wins and losses"
            r"|how did i do|how have i done)\b"
        ),
    ),
]

# The same questions in Spanish ([coach] language = "es"), accents dropped:
# "¿Cómo voy?", "¿qué compro?", "¿cuál es mi siguiente objeto?".
INTENTS_ES: list[tuple[str, re.Pattern[str]]] = [
    ("buyback", re.compile(r"\b(buy ?backs?|recompra|comprar de vuelta)\b")),
    (
        "learn_hero",
        re.compile(
            r"\b(que heroes? (deberia |debo |puedo )?(aprender|jugar|elegir|usar)"
            r"|heroes? (facil(es)?|sencillos?|para aprender|para principiantes))\b"
        ),
    ),
    ("rank", re.compile(r"\b(mi (rango|medalla|m ?m ?r)|m ?m ?r|cual es mi rango)\b")),
    (
        "trend",
        re.compile(r"\b(estoy mejorando|he mejorado|mejorando|mi progreso|esta semana|ultimas partidas)\b"),
    ),
    (
        "how_am_i_doing",
        re.compile(
            r"\b(como voy|como vamos|como va (mi )?(partida|juego)|voy (ganando|perdiendo|bien|mal)"
            r"|estoy (adelante|atras|ganando|perdiendo)|como lo estoy haciendo)\b"
        ),
    ),
    ("rune", re.compile(r"\b(runas?|santuarios?|recompensas?|sabiduria)\b")),
    (
        "next_item",
        re.compile(r"\b((siguiente|proximo) (objeto|item)|mi build|mi lista|que sigue en mi build)\b"),
    ),
    (
        "what_to_buy",
        re.compile(r"\b(que (compro|debo comprar|deberia comprar|me compro|saco)|comprar|objetos?|items?|recomiendas)\b"),
    ),
    (
        "focus",
        re.compile(
            r"\b(en que me (enfoco|concentro)|que (hago|deberia hacer|debo hacer)( ahora)?|algun consejo"
            r"|dame un consejo|consejos?|prioridad)\b"
        ),
    ),
    ("today", re.compile(r"\b(hoy|esta sesion|como me fue|cuantas partidas|mi record)\b")),
]


def intent(text: str) -> str:
    """Turn a transcribed question into one of the intents, or "unknown"."""
    folded = re.sub(r"[^a-z' ]+", " ", i18n.fold(text))
    # The coach's language first: "mi build" is the next item, not "build".
    lists = (INTENTS_ES, INTENTS) if i18n.language() == "es" else (INTENTS, INTENTS_ES)
    for intents in lists:
        found = next((name for name, pattern in intents if pattern.search(folded)), None)
        if found is not None:
            return found
    return "unknown"


def _clock(seconds: int) -> str:
    minutes, secs = divmod(max(0, seconds), 60)
    return f"{minutes}:{secs:02d}"


def _next_time(reminder: timers.TimedReminder, now: int) -> int | None:
    """The first event time strictly after now, or None when they have stopped."""
    if now < reminder.first:
        return reminder.first
    if reminder.every <= 0:
        return None
    t = reminder.first + ((now - reminder.first) // reminder.every + 1) * reminder.every
    if reminder.until is not None and t > reminder.until:
        return None
    return t


class Answers:
    """Short spoken answers built from the latest snapshot."""

    RUNES = (("power_rune", "Power rune"), ("bounty_rune", "Gold runes"), ("wisdom_shrine", "Wisdom shrines"))

    def __init__(
        self,
        reminders: dict[str, dict],
        builds: dict[str, list[str]],
        position: PositionOf | None = None,
        benchmarks: Benchmarks | None = None,
        enemies: Callable[[], list[HeroInfo]] | None = None,
        notes: Callable[[], Notes | None] | None = None,
        advice: Advice | None = None,
        enemy_items: EnemyItems | None = None,
        chat: Chat | None = None,
        reviews: Path | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        settings = {name: reminders.get(name, {}) for name, _ in self.RUNES}
        self.timers = {r.name: r for r in timers.build(settings) if r.name in dict(self.RUNES)}
        self.heroes = HeroIndex()
        self.all_items = load_items()
        self.items = ItemReady(parse_builds(builds, self.all_items), self.heroes, position) if builds else None
        self.position = position
        self.benchmarks = benchmarks if benchmarks is not None else Benchmarks()
        self.enemies = enemies or list
        self.notes = notes or (lambda: None)
        self.advice = advice or Advice(ItemAdvisor(None), builds, position, self.benchmarks, enemies, notes)
        self.enemy_items = enemy_items
        self.chat = chat
        self.tips = BuiltinTips(self.notes, position)
        self.reviews = reviews  # the saved post-game reviews, for "how did I do today?"
        self.clock = clock
        self._hero_stats: dict | None = None  # loaded on the first "what hero should I learn?"

    def answer(self, text: str, snap: Snapshot) -> str:
        """The spoken answer; "" when there is nothing to say any more."""
        # "Lion has Glimmer": the player telling the coach, not asking.
        if self.enemy_items is not None and self.enemy_items.is_report(text):
            return self.enemy_items.report(text) or UNKNOWN
        kind = intent(text)
        if kind == "unknown":
            # The built-in answers are fast and exact; anything else goes to the model.
            if self.chat is None:
                return UNKNOWN
            reply = self.chat(text, snap)
            return self.chat.off if reply is None else reply
        if kind == "rank":
            return rank_mod.tell(self.benchmarks.rank, text)
        if kind == "today":
            return review_mod.day_summary(self.reviews, self.clock())
        if kind == "learn_hero":
            return self.learn_hero(text, snap)
        if kind == "trend":
            return review_mod.trend_summary(self.reviews, self.clock())
        if snap.hero_name is None:
            return "I can't see your hero yet. Ask me again once the game has started."
        return getattr(self, kind)(snap)

    def learn_hero(self, text: str, snap: Snapshot) -> str:
        """"What hero should I learn?", in a match or between games (coach/learn.py)."""
        if self._hero_stats is None:
            self._hero_stats = hero_stats.load()
        rank = self.benchmarks.rank.bracket() if self.benchmarks.rank is not None else None
        position = self.position(snap) if self.position and snap.hero_name else 0
        names = {h.key: h.name for h in self.heroes.heroes.values()}
        return learn.suggest(text, rank, self._hero_stats, names, position)

    def next_item(self, snap: Snapshot) -> str:
        target = self.items.next_item(snap) if self.items else None
        if target is None:
            # Still name an item: a counter, a defensive or a late-game one.
            pick, _, _ = self.advice(snap)
            line = situational.spoken(pick, None, snap)
            if pick is not None and pick.reason == situational.BUILD_DONE:
                return line  # it already says the build is done
            return f"Your build list is done. {line}"
        if snap.gold >= target.cost:
            return f"Buy {target.name} now, you have the gold."
        return f"Next is {target.name}. You need {target.cost - snap.gold} more gold."

    def what_to_buy(self, snap: Snapshot) -> str:
        # The rules make a short list and the model, if one is on, picks from
        # it; usually already worked out in the background.
        pick, verdict, _ = self.advice(snap)
        return situational.spoken(pick, verdict, snap)

    def how_am_i_doing(self, snap: Snapshot) -> str:
        hero = self.heroes.by_key(snap.hero_name)
        return status(self.benchmarks, snap, hero, self.position(snap) if self.position else 0)

    def focus(self, snap: Snapshot) -> str:
        # The death tips' checks and lines, worded for now (death_tip.py).
        if not snap.alive:
            return self.tips(snap)
        return self.tips.focus(snap)

    def buyback(self, snap: Snapshot) -> str:
        if snap.buyback_cost <= 0:
            return "Buyback isn't available yet."
        if snap.buyback_cooldown > 0:
            return f"Buyback is on cooldown for {snap.buyback_cooldown} seconds."
        if snap.gold < snap.buyback_cost:
            return f"You can't buy back. It costs {snap.buyback_cost} and you have {snap.gold}."
        return (
            f"You can buy back for {snap.buyback_cost}. "
            "Only do it to defend your base or join a big fight."
        )

    def rune(self, snap: Snapshot) -> str:
        now = snap.clock_time or 0
        parts = []
        for name, label in self.RUNES:
            reminder = self.timers.get(name)
            t = _next_time(reminder, now) if reminder else None
            if t is not None:
                parts.append(f"{label} at {_clock(t)}")
        if not parts:
            return "Rune reminders are turned off."
        return ", ".join(parts) + "."


class Endpointer:
    """Decides when a spoken question has ended, from microphone loudness.

    Gives up if nobody starts talking within wait seconds, and stops after
    silence seconds of quiet once they have, or after max_seconds in all.
    """

    def __init__(
        self,
        level: float = 500,
        wait: float = 3.0,
        silence: float = 0.8,
        max_seconds: float = 5.0,
    ) -> None:
        self.level = level
        self.wait = wait
        self.silence = silence
        self.max_seconds = max_seconds

    def collect(self, frames: Iterator[bytes]) -> bytes:
        """Read frames until the question ends; returns b"" if nobody spoke."""
        wait, silence, most = (frames_in(s) for s in (self.wait, self.silence, self.max_seconds))
        audio = bytearray()
        heard = False
        quiet = count = 0
        for frame in frames:
            count += 1
            if rms(frame) >= self.level:
                heard, quiet = True, 0
            elif heard:
                quiet += 1
            if heard:
                audio += frame
            if (heard and quiet >= silence) or count >= most:
                break
            if not heard and count >= wait:
                return b""
        return bytes(audio) if heard else b""


def frames_in(seconds: float) -> int:
    """How many microphone frames cover this many seconds (at least one)."""
    return max(1, math.ceil(seconds * RATE / FRAME - 1e-9))


def rms(frame: bytes) -> float:
    import numpy as np

    samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0


class VoiceLoop:
    """Wake word, then one question, then one spoken answer, forever.

    The parts are passed in so the loop can be tested without a microphone:
    wake(frame) says whether the wake word just ended, transcribe(audio)
    returns text, busy() is true while the coach is talking (so it never wakes
    itself up), and chime() tells the player it is listening. pending()
    returns a question the coach wants to ask the player (no wake word
    needed), such as the start-of-game questions.

    After answering a question (and after an open question such as "how's
    the game going?") it beeps and listens again for follow_up seconds, no
    wake word needed, so the player can keep talking: "and after that?".
    Silence ends the conversation; so do turns replies in a row.
    """

    def __init__(
        self,
        wake: Callable[[bytes], bool],
        transcribe: Callable[[bytes], str],
        answer: Callable[[str], str],
        say: Callable[[str], None],
        busy: Callable[[], bool] = lambda: False,
        chime: Callable[[], None] = lambda: None,
        endpointer: Endpointer | None = None,
        cooldown: float = 3.0,
        wake_word: str = "",
        clock: Callable[[], float] = time.monotonic,
        pending: Callable[[], Question | None] = lambda: None,
        follow_up: float = 6.0,
        turns: int = 4,
    ) -> None:
        self.wake = wake
        self.transcribe = transcribe
        self.answer = answer
        self.say = say
        self.busy = busy
        self.chime = chime
        self.endpointer = endpointer or Endpointer()
        self.cooldown = cooldown
        self.wake_word = wake_word.lower()
        self.clock = clock
        self.pending = pending
        # Answers can be a list of five heroes: give them more time.
        self.answer_endpointer = Endpointer(
            self.endpointer.level, wait=5.0, silence=1.0, max_seconds=max(10.0, self.endpointer.max_seconds)
        )
        # A follow-up can be a longer sentence: "we lost the fight mid, they have Black King Bar".
        self.follow_up = follow_up
        self.turns = turns
        self.follow_endpointer = Endpointer(
            self.endpointer.level,
            wait=follow_up,
            silence=1.0,
            max_seconds=max(8.0, self.endpointer.max_seconds),
        )
        self._ready_at = 0.0

    def run(self, frames: Iterable[bytes]) -> None:
        stream = iter(frames)
        for frame in stream:
            # Keep feeding the detector so it never hears a stale half-word,
            # but ignore it while the coach talks or just after a question.
            woke = self.wake(frame)
            if self.busy() or self.clock() < self._ready_at:
                continue
            question = self.pending()
            if question is not None:
                if self.put(question, stream) and question.talk:
                    self.converse(stream)
                continue  # the next question follows straight on
            if woke:
                self.chime()
                if self.ask(self.endpointer.collect(stream)):
                    self.converse(stream)
            else:
                continue
            self._ready_at = self.clock() + self.cooldown

    def put(self, question: Question, stream: Iterator[bytes]) -> bool:
        """Ask the player a question, then listen for the answer; True when
        the coach replied."""
        self.say(question.text)
        if not self._wait(stream):
            return False
        self.chime()
        audio = self.answer_endpointer.collect(stream)
        text = self._clean(self.transcribe(audio)) if audio else ""
        if text:
            log.info("You answered: %s", text)
        try:
            reply = question.answer(text)
        except Exception:  # a bad answer must never stop the listening
            log.exception("Could not use the answer %r", text)
            reply = None
        if reply:
            self.say(reply)
        return bool(reply)

    def _wait(self, stream: Iterator[bytes]) -> bool:
        """Wait until the coach has finished talking; False when the microphone stopped."""
        while self.busy():
            if next(stream, None) is None:
                return False
        return True

    def converse(self, stream: Iterator[bytes]) -> None:
        """Keep listening after a reply, without the wake word, until the
        player stays quiet for follow_up seconds or turns replies were said."""
        if self.follow_up <= 0:
            return
        for _ in range(self.turns):
            if not self._wait(stream):
                return
            self.chime()
            if not self.ask(self.follow_endpointer.collect(stream)):
                return

    def _clean(self, text: str) -> str:
        if self.wake_word:
            # Whisper writes "Hey, coach." as often as "hey coach".
            pattern = r"\W*".join(map(re.escape, self.wake_word.split()))
            text = re.sub(pattern, "", text, flags=re.IGNORECASE)
        return text.strip(" .,!?")

    def ask(self, audio: bytes) -> bool:
        """Answer what the player said; True when the coach replied."""
        if not audio:
            return False
        text = self._clean(self.transcribe(audio))
        if not text:
            return False
        log.info("You asked: %s", text)
        reply = self.answer(text)
        if reply:
            self.say(reply)
        return bool(reply)


class VoskWakeWord:
    """Spots the wake word with Vosk's small English model limited to that phrase."""

    def __init__(self, phrase: str, model_name: str = "vosk-model-small-en-us-0.15") -> None:
        from vosk import KaldiRecognizer, Model, SetLogLevel

        SetLogLevel(-1)
        self.phrase = phrase.lower()
        # Downloaded once (about 40 MB) to the user's cache folder.
        grammar = json.dumps([self.phrase, "[unk]"])
        self.recognizer = KaldiRecognizer(Model(model_name=model_name), RATE, grammar)

    def __call__(self, frame: bytes) -> bool:
        if self.recognizer.AcceptWaveform(frame):
            text = json.loads(self.recognizer.Result()).get("text", "")
        else:
            text = json.loads(self.recognizer.PartialResult()).get("partial", "")
        if self.phrase in text:
            self.recognizer.Reset()
            return True
        return False


class WhisperTranscriber:
    """Speech to text with faster-whisper on the CPU, kept small so FPS doesn't drop."""

    def __init__(self, model: str = "base.en", language: str = "en") -> None:
        from faster_whisper import WhisperModel

        self.language = language
        if language != "en":
            # The ".en" models only understand English; the same size
            # without it understands Spanish too.
            model = model.removesuffix(".en")
        # Downloaded once (about 150 MB for base.en).
        self.model = WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=2)

    def __call__(self, audio: bytes) -> str:
        import numpy as np

        samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        segments, _ = self.model.transcribe(samples, language=self.language, beam_size=1)
        return " ".join(s.text for s in segments)


def microphone(device: str | int | None = None) -> Iterator[bytes]:
    import sounddevice

    with sounddevice.RawInputStream(
        samplerate=RATE, blocksize=FRAME, dtype="int16", channels=1, device=device or None
    ) as stream:
        while True:
            data, _ = stream.read(FRAME)
            yield bytes(data)


def beep() -> None:
    try:
        import winsound

        winsound.Beep(880, 120)
    except Exception:  # not Windows, or no sound device
        pass


def _ears(settings: dict, say: Callable[[str], None]):
    """The wake word spotter and the transcriber, or None (said out loud
    when the voice packages are missing)."""
    wake_word = str(settings.get("wake_word", "hey coach"))
    try:
        wake = VoskWakeWord(wake_word)
        transcribe = WhisperTranscriber(str(settings.get("model", "base.en")), i18n.language())
    except ImportError:
        # Most of the coach's questions and answers need these, so say it out
        # loud too: a line in the console is easy to miss.
        log.warning(
            'Voice questions are OFF: the voice packages are not installed. '
            'Run update.bat, or:  py -m pip install -e ".[voice]"'
        )
        say("Voice questions are off. Run update dot bat to turn them on.")
        return None
    except Exception as exc:
        log.warning("Voice questions unavailable (%s)", exc)
        return None
    return wake, transcribe, wake_word


def listen(
    settings: dict,
    answer: Callable[[str], str | None],
    say: Callable[[str], None],
    busy: Callable[[], bool],
) -> threading.Thread | None:
    """Wake word, question, answer(text): only that, for Replay review."""
    if not settings.get("enabled", False):
        return None
    ears = _ears(settings, say)
    if ears is None:
        return None
    wake, transcribe, wake_word = ears
    loop = VoiceLoop(
        wake,
        transcribe,
        lambda text: answer(text) or "",
        say,
        busy=busy,
        chime=beep,
        endpointer=Endpointer(
            level=float(settings.get("speech_level", 500)),
            max_seconds=float(settings.get("max_seconds", 5)),
        ),
        cooldown=float(settings.get("cooldown", 3)),
        wake_word=wake_word,
        follow_up=float(settings.get("follow_up", 6)),
    )
    thread = threading.Thread(target=lambda: _run(loop, settings), name="voice", daemon=True)
    thread.start()
    log.info('Voice questions on: say "%s", then ask', wake_word)
    return thread


def _run(loop: "VoiceLoop", settings: dict) -> None:
    try:
        loop.run(microphone(settings.get("device") or None))
    except Exception:
        log.exception("Voice questions stopped")


def start(
    settings: dict,
    state: MatchState,
    say: Callable[[str], None],
    busy: Callable[[], bool],
    reminders: dict[str, dict],
    builds: dict[str, list[str]],
    pending: Callable[[], Question | None] | None = None,
    position: PositionOf | None = None,
    benchmarks: Benchmarks | None = None,
    enemies: Callable[[], list[HeroInfo]] | None = None,
    notes: Callable[[], Notes | None] | None = None,
    advice: Advice | None = None,
    enemy_items: EnemyItems | None = None,
    chat: Chat | None = None,
    reviews: Path | None = None,
) -> threading.Thread | None:
    """Start listening on a background thread, if [listen] is on and installed."""
    if not settings.get("enabled", False):
        return None
    ears = _ears(settings, say)
    if ears is None:
        return None
    wake, transcribe, wake_word = ears
    answers = Answers(reminders, builds, position, benchmarks, enemies, notes, advice, enemy_items, chat, reviews)
    loop = VoiceLoop(
        wake,
        transcribe,
        lambda text: answers.answer(text, state.current),
        say,
        busy=busy,
        chime=beep,
        endpointer=Endpointer(
            level=float(settings.get("speech_level", 500)),
            max_seconds=float(settings.get("max_seconds", 5)),
        ),
        cooldown=float(settings.get("cooldown", 3)),
        wake_word=wake_word,
        pending=pending or (lambda: None),
        follow_up=float(settings.get("follow_up", 6)),
    )

    def run() -> None:
        try:
            loop.run(microphone(settings.get("device") or None))
        except Exception:
            log.exception("Voice questions stopped")

    thread = threading.Thread(target=run, name="voice", daemon=True)
    thread.start()
    log.info('Voice questions on: say "%s", then ask', wake_word)
    return thread
