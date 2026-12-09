"""Command line entry point: py -m coach [run|install|replay|refresh-items|refresh-benchmarks|refresh-brackets|refresh-hero-stats|review|say|settings|app]."""

from __future__ import annotations

import argparse
import dataclasses
import functools
import json
import logging
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from aiohttp import web

from . import config as config_mod
from . import chat as chat_mod
from . import enemy_items, first_run, game_questions, hero_stats, item_advisor, learn, situational
from . import health as health_mod
from . import i18n, llm
from . import pregame as pregame_mod
from . import review as review_mod
from . import voice
from . import benchmarks as benchmarks_mod
from .benchmarks import Benchmarks, status
from .gsi_server import Coach, make_app
from .heroes import HeroIndex, load_heroes
from .install import find_dota, install
from .items import load_items
from .lineup import Interview, Question, TypedQuestions, configured_position
from .opendota import OpenDota
from .profile import summarize
from .rank import TIERS, PlayerRank, tell
from .recorder import MatchRecorder
from .replay import replay
from . import replay_review as replay_review_mod
from . import replay_notes as replay_notes_mod
from . import hero_window as hero_window_mod
from . import dialogue as dialogue_mod
from . import progress as progress_mod
from .rank import PoliteGet
from . import vision
from . import lessons as lessons_mod
from .replay_view import known_accounts
from .rules import (
    Engine,
    PositionOf,
    death_tip,
    focus_check,
    for_positions,
    game_check,
    hero,
    last_hits,
    objectives,
    split_positions,
    timers,
    windows,
)
from .speaker import HIGH, LOW, Speaker, make_backend
from .state import Snapshot


def notes_of(coach: Coach) -> Callable[[], game_questions.Notes | None]:
    """What the player told the coach so far: the answers to the in-match
    questions and the enemy items they reported."""

    def notes() -> game_questions.Notes | None:
        answered = coach.questions.notes if coach.questions is not None else None
        told = coach.enemy_items.told() if coach.enemy_items is not None else {}
        if not told:
            return answered
        return dataclasses.replace(answered or game_questions.Notes(), enemy_items=told)

    return notes


def make_translator(cfg: config_mod.Config) -> i18n.Translator | None:
    """Spanish for the coach's lines when [coach] language is "es": the
    built-in catalog first, then the death tips' Ollama model, remembered in
    the app folder (coach/i18n.py)."""
    if cfg.language == "en":
        return None
    tip = cfg.reminders.get("death_tip", {})
    ask = None
    if tip.get("provider", "ollama") == "ollama":
        ask = llm.ollama_asker(
            tip.get("ollama_model", llm.DEFAULT_MODEL),
            tip.get("ollama_url", llm.DEFAULT_URL),
            4.0,
            i18n.TRANSLATE_PROMPT,
            num_predict=160,
            label="Ollama translation",
            temperature=0.2,
        )
    return i18n.Translator(cfg.language, ask, cfg.app_dir / i18n.CACHE_FILE)


def make_speaker(cfg: config_mod.Config, voice: str | None = None, rate: int | None = None) -> Speaker:
    voice = cfg.voice_name if voice is None else voice
    rate = cfg.voice_rate if rate is None else rate
    return Speaker(
        lambda: make_backend(cfg.voice_backend, voice, rate, cfg.language),
        cfg.voice_max_delay,
        translate=make_translator(cfg),
    )


def reply_say(speaker: Speaker) -> Callable[[str], None]:
    """For answers and questions to the player: they are waiting for them,
    so they go first and may wait longer than a rune call."""
    return functools.partial(speaker.say, priority=HIGH, max_delay=15)


def position_of(cfg: config_mod.Config, coach: Coach) -> PositionOf:
    """The position the player told the coach this match, else the one set
    in coach.toml, else 0 (not known)."""

    def position(snap: Snapshot) -> int:
        told = coach.pregame.position if coach.pregame is not None else 0
        return told or configured_position(cfg.pregame, snap.hero_name)

    return position


def with_tip_model(cfg: config_mod.Config, table: dict) -> dict:
    """A config table whose Ollama model and address default to the death
    tips' ones, so the coach keeps one model in GPU memory, not two or three."""
    tip = cfg.reminders.get("death_tip", {})
    return {
        "ollama_model": tip.get("ollama_model", llm.DEFAULT_MODEL),
        "ollama_url": tip.get("ollama_url", llm.DEFAULT_URL),
        **table,
    }


def ollama_models(cfg: config_mod.Config) -> set[tuple[str, str]]:
    """Every (model, address) the death tips, briefing, item advice and chat ask."""
    items = with_tip_model(cfg, cfg.items)
    tip = cfg.reminders.get("death_tip", {})
    return llm.models_in_use(
        [
            tip,
            {**tip, "enabled": bool(cfg.listen.get("chat", True))},
            with_tip_model(cfg, cfg.pregame),
            {**items, "provider": items.get("advisor", "ollama")},
        ]
    )


def make_rank(cfg: config_mod.Config) -> PlayerRank:
    """The player's rank: told, set in coach.toml, or from their own OpenDota profile."""
    lookup = None
    if cfg.player.get("opendota", True) and cfg.pregame.get("opendota", True):
        lookup = OpenDota(cfg.app_dir / "opendota").player_rank
    return PlayerRank(cfg.player.get("rank", ""), cfg.app_dir / "rank.json", lookup)


def bracket_of(benchmarks: Benchmarks) -> Callable[[], int | None]:
    """The player's medal as OpenDota's bracket number (1 Herald to 8
    Immortal), or None while it isn't known: for the chat's win rates."""
    rank = benchmarks.rank
    return lambda: TIERS.get(rank.bracket()) if rank is not None else None


def make_benchmarks(cfg: config_mod.Config) -> Benchmarks:
    """Bundled hero benchmarks, plus OpenDota for other heroes if it is on,
    compared with players of the player's rank."""
    rank = make_rank(cfg)
    if not cfg.pregame.get("opendota", True):
        return Benchmarks(rank=rank)
    stats = OpenDota(cfg.app_dir / "opendota")
    hero_ids = {h.key: h.id for h in load_heroes().values()}
    return Benchmarks(fetch=stats.benchmarks, hero_ids=hero_ids, rank=rank)


def make_coach(
    cfg: config_mod.Config,
    speaker: Speaker,
    recorder: MatchRecorder | None = None,
    summary_interval: float | None = None,
    tips: bool = True,
    benchmarks: Benchmarks | None = None,
) -> Coach:
    """tips turns on the features that call a model."""
    if summary_interval is None:
        summary_interval = cfg.summary_interval
    coach = Coach(cfg.token, recorder, summary_interval)
    position = position_of(cfg, coach)
    if benchmarks is None:
        benchmarks = make_benchmarks(cfg) if tips else Benchmarks()
    # The enemy heroes the player told the coach; pregame is made below.
    enemies = lambda: coach.pregame.enemies if coach.pregame is not None else []  # noqa: E731
    # "What should I buy?": the model picks only when tips are on.
    coach.advice = item_advisor.Advice(
        item_advisor.build(with_tip_model(cfg, cfg.items)) if tips else item_advisor.ItemAdvisor(None),
        cfg.builds,
        position,
        benchmarks,
        enemies,
        notes_of(coach),
    )
    coach.enemy_items = enemy_items.EnemyItems(enemies=enemies)
    coach.listeners.append(coach.enemy_items)
    if benchmarks.rank is not None:
        coach.listeners.append(benchmarks.rank)  # reads your medal once it sees your account
    # A death tip has its own deadline too: the respawn.
    tip_say = functools.partial(speaker.say, priority=HIGH, max_delay=10)
    reminders, positions = split_positions(cfg.unasked)
    power_windows = windows.build(reminders)
    review = None
    if reminders.get("review", {}).get("enabled", True):
        # The last thing said, and players often leave within seconds of the
        # end: first in line, most useful point first; the file has the rest.
        review_say = functools.partial(speaker.say, priority=HIGH, max_delay=5)
        # A fast replay (no tips) only prints it.
        folder = cfg.app_dir / "reviews" if tips else None
        coach.reviews = folder
        review = review_mod.Review(
            review_say,
            folder,
            position,
            break_after=reminders.get("review", {}).get("break_after_losses", review_mod.BREAK_AFTER),
            stop_after=reminders.get("review", {}).get("stop_after_games", review_mod.STOP_AFTER),
        )
    rules = (
        timers.build(reminders, beginner=cfg.mode == "beginner")
        + hero.build(reminders, cfg.builds, position, enemies)
        + power_windows
        + objectives.build(reminders)
        + last_hits.build(reminders, position, review.previous_last_hits if review else None, benchmarks.bracket)
        + game_check.build(
            reminders,
            benchmarks,
            position,
            enemies,
            notes_of(coach),
            # Never waits for the model: its pick if ready, else the rules'.
            lambda snap: coach.advice(snap, wait=False)[0],
        )
        + focus_check.build(reminders, position, notes_of(coach))
        + (death_tip.build(reminders, tip_say, position, notes_of(coach)) if tips else [])
    )
    coach.listeners.append(Engine(for_positions(rules, positions, position), speaker.say, cfg.voice_max_lines, prioritized=True))
    if review is not None:
        coach.listeners.append(review)
    if tips:
        coach.pregame = pregame_mod.build(
            with_tip_model(cfg, cfg.pregame),
            # Long, and only useful before the game: any reminder goes first.
            functools.partial(speaker.say, priority=LOW, max_delay=20),
            power_windows[0] if power_windows else None,
            cfg.app_dir,
            cfg.record_dir,
        )
        if coach.pregame is not None:
            coach.listeners.append(coach.pregame)
        models = ollama_models(cfg)
        if len({model for model, _ in models}) > 1:
            logging.warning(
                "The coach asks Ollama for %s; each one takes GPU memory. Use one "
                "ollama_model everywhere in coach.toml to save memory for Dota.",
                " and ".join(sorted({model for model, _ in models})),
            )
        if models and cfg.items.get("free_after_match", True):
            coach.listeners.append(llm.ModelMemory(models))
    return coach


# Typed in the coach window for "what should I buy?", e.g. without a microphone.
BUY_COMMANDS = ("buy", "item", "items")


def what_to_buy(coach: Coach) -> str:
    """The same answer as asking "what should I buy?"."""
    snap = coach.state.current
    if snap.hero_name is None:
        return "I can't see your hero yet. Ask me again once the game has started."
    pick, verdict, _ = coach.advice(snap)
    return situational.spoken(pick, verdict, snap)


# Typed picks and position, read by the pre-game briefing.
PICK_COMMANDS = ("vs", "with", "pos", "clear")

# Typed for "how am I doing?".
HOW_COMMANDS = ("how", "status")

# Typed for "what should I focus on now?".
FOCUS_COMMANDS = ("focus", "tip")

# Typed for "how did I do today?".
TODAY_COMMANDS = ("today", "record")

# Typed for "what hero should I learn?": "learn", "learn support".
LEARN_COMMANDS = ("learn", "heroes")
# Typed for "am I getting better?".
TREND_COMMANDS = ("trend", "progress")

# Typed to set or hear your rank: "rank archon", "mmr 2500".
RANK_COMMANDS = ("rank", "mmr", "medal")


def how_am_i_doing(coach: Coach) -> str:
    """The same answer as asking "how am I doing?"."""
    snap = coach.state.current
    if snap.hero_name is None:
        return "I can't see your hero yet. Ask me again once the game has started."
    advice = coach.advice
    position = advice.position(snap) if advice.position else 0
    return status(advice.benchmarks, snap, advice.heroes.by_key(snap.hero_name), position)


def focus(coach: Coach, tips: death_tip.BuiltinTips) -> str:
    """The same answer as asking "what should I focus on now?"."""
    snap = coach.state.current
    if snap.hero_name is None:
        return "I can't see your hero yet. Ask me again once the game has started."
    return tips.focus(snap) if snap.alive else tips(snap)


def learn_hero(coach: Coach, text: str) -> str:
    """The same answer as asking "what hero should I learn?"."""
    advice = coach.advice
    rank = advice.benchmarks.rank.bracket() if advice is not None and advice.benchmarks.rank is not None else None
    snap = coach.state.current
    position = advice.position(snap) if advice is not None and advice.position and snap.hero_name else 0
    names = {h.key: h.name for h in load_heroes().values()}
    return learn.suggest(text, rank, hero_stats.load(), names, position)


def read_typed_picks(coach: Coach, questions: TypedQuestions | None = None) -> None:
    """Lets you type the draft in the coach window: "vs am cm lion pudge sf",
    "buy" for what to buy now, "how" for how you are doing, "focus" for the
    one thing to work on now, "today" for today's games, "learn" for heroes
    to learn, "trend" for whether you're getting better, "rank archon"
    to set your rank, the answer to
    a start-of-game question shown there, or any other question for the model."""
    advice = coach.advice
    tips = death_tip.BuiltinTips(notes_of(coach), advice.position if advice is not None else None)
    for line in sys.stdin:
        if not line.strip():
            continue
        command = line.strip().split(maxsplit=1)[0].lower()
        if command in BUY_COMMANDS and coach.advice is not None:
            print(what_to_buy(coach), flush=True)
            continue
        if command in HOW_COMMANDS and coach.advice is not None:
            print(how_am_i_doing(coach), flush=True)
            continue
        if command in FOCUS_COMMANDS:
            print(focus(coach, tips), flush=True)
            continue
        if command in TODAY_COMMANDS:
            print(review_mod.day_summary(coach.reviews, time.time()), flush=True)
            continue
        if command in LEARN_COMMANDS:
            print(learn_hero(coach, line), flush=True)
            continue
        if command in TREND_COMMANDS:
            print(review_mod.trend_summary(coach.reviews, time.time()), flush=True)
            continue
        if command in RANK_COMMANDS and coach.advice is not None:
            print(tell(coach.advice.benchmarks.rank, line), flush=True)
            continue
        if command not in PICK_COMMANDS and questions and questions.answer(line):
            continue
        # What an enemy has: "lion has glimmer and force".
        if coach.enemy_items is not None and coach.enemy_items.is_report(line):
            print(coach.enemy_items.report(line), flush=True)
            continue
        # "how do I play against pudge?": the same free chat as out loud.
        if command not in PICK_COMMANDS and coach.chat is not None:
            reply = coach.chat(line.strip(), coach.state.current)
            print(coach.chat.off if reply is None else reply or "Ask me again once the fight is over.", flush=True)
            continue
        reply = coach.pregame.typed(line)
        if reply:
            print(reply, flush=True)


def make_interview(cfg: config_mod.Config, coach: Coach) -> Interview | None:
    """The start-of-game questions (position, teammates, enemies), if turned on."""
    if coach.pregame is None or not cfg.listen.get("start_questions", True):
        return None
    positions = cfg.pregame.get("positions", {})
    return Interview(
        coach.pregame.index,
        coach.pregame,
        position=int(cfg.pregame.get("position", 0)),
        hero_positions={k: int(v) for k, v in positions.items()},
        rank=coach.advice.benchmarks.rank if coach.advice is not None else None,
    )


def make_game_questions(cfg: config_mod.Config, coach: Coach) -> game_questions.GameQuestions | None:
    """The in-match questions (lane, trouble hero, enemy carry, fights, enemy
    items), if turned on."""
    check_items = coach.enemy_items.answer if coach.enemy_items is not None else None
    if coach.pregame is None:
        return game_questions.build(cfg.listen, HeroIndex(), check_items=check_items)
    return game_questions.build(cfg.listen, coach.pregame.index, lambda: coach.pregame.enemies, check_items)


def first_pending(*askers) -> Callable[[], Question | None] | None:
    """The voice loop asks the first waiting question: start-of-game ones first."""
    askers = tuple(a for a in askers if a is not None)
    if not askers:
        return None
    return lambda: next((q for q in (a.pending() for a in askers) if q is not None), None)


BUILD_FILE = "BUILD"


def version() -> str:
    """The date and commit of this copy, so you can tell an update arrived.

    The Windows app (packaging/build_exe.py) has no Git folder, so its build
    writes the same line into a BUILD file inside the bundle."""
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle is not None:
        try:
            return (Path(bundle) / BUILD_FILE).read_text(encoding="utf-8").strip() or "unknown"
        except OSError:
            return "unknown (app build without a BUILD file)"
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%cd (%h)", "--date=format:%Y-%m-%d %H:%M"],
            cwd=Path(__file__).resolve().parent.parent,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown (not a git download)"
    return out.stdout.strip() or "unknown (not a git download)"


def cmd_run(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    logging.info("Dota 2 Live Coach, version from %s", version())
    if cfg.mode == "experienced":
        logging.info("Experienced mode: only item gold, stacks, power rune and buyback reminders")
    recorder = MatchRecorder(cfg.record_dir) if cfg.record else None
    speaker = make_speaker(cfg)
    # Writes Dota's config file when it is missing and says what is left to do.
    first_run.run(cfg, speaker.say)
    benchmarks = make_benchmarks(cfg)
    coach = make_coach(cfg, speaker, recorder, benchmarks=benchmarks)
    if recorder is not None:
        speaker.on_line = lambda text, spoken: recorder.said(text, coach.state.current.clock_time, spoken)
    typing = coach.pregame is not None and sys.stdin is not None and sys.stdin.isatty()
    interview = make_interview(cfg, coach)
    questions = make_game_questions(cfg, coach)
    enemies = lambda: coach.pregame.enemies if coach.pregame is not None else []  # noqa: E731
    advice = coach.advice
    allies = lambda: coach.pregame.allies if coach.pregame is not None else []  # noqa: E731
    # Questions the built-in answers don't cover go to the death tips' model.
    chat = chat_mod.build(
        cfg.listen,
        cfg.reminders.get("death_tip", {}),
        advice,
        position_of(cfg, coach),
        allies,
        enemies,
        notes_of(coach),
        lambda: coach.state.current,
        bracket=bracket_of(benchmarks),
        style=dialogue_mod.style_block(dialogue_mod.load(cfg.app_dir), ("question", "check-in", "praise"), 4),
    )
    coach.chat = chat
    if questions is not None and chat is not None:
        # "How's the game going?": the answer goes to the model, then the talk goes on.
        questions.talk = lambda asked, said: chat(said, coach.state.current, asked=asked)
    # Keeps "what should I buy?" ready, and says when the pick changes.
    coach.listeners.append(Engine(item_advisor.watch(cfg.items, advice), speaker.say, prioritized=True))
    listening = voice.start(
        cfg.listen,
        coach.state,
        reply_say(speaker),
        lambda: speaker.busy,
        split_positions(cfg.reminders)[0],
        cfg.builds,
        pending=first_pending(interview, questions),
        position=position_of(cfg, coach),
        benchmarks=benchmarks,
        enemies=enemies,
        notes=notes_of(coach),
        advice=advice,
        enemy_items=coach.enemy_items,
        chat=chat,
        reviews=coach.reviews,
    )
    typed = None
    if interview is not None and listening is None and typing:
        # The coach can't hear you: ask the same questions in this window.
        typed = TypedQuestions(interview, speaker.say, lambda text: print(text, flush=True))
        logging.info("Voice is off, so the start-of-game questions will be asked here")
    if interview is not None and (listening is not None or typed is not None):
        # They go before the briefing so the briefing knows to wait for the answers.
        at = coach.listeners.index(coach.pregame)
        coach.listeners[at:at] = [interview] + ([typed] if typed else [])
        coach.pregame.waiting = lambda: interview.busy
    elif interview is not None:
        logging.warning("Nobody will be asked the picks: voice is off and there is no coach window to type in")
    if questions is not None and listening is not None:
        coach.listeners.append(questions)
        coach.questions = questions
    if typing:
        threading.Thread(target=read_typed_picks, args=(coach, typed), daemon=True).start()
        logging.info('Type the enemy picks any time, e.g.  vs am cm lion pudge sf')
        logging.info(
            'Type "buy" any time to hear what to buy now, "how" for how you are doing, '
            '"focus" for the one thing to work on now, "today" for how your games went today, '
            '"learn" (or "learn support") for heroes to learn, '
            'or "trend" for whether you are getting better'
        )
        logging.info('Type your rank to compare with players of your medal, e.g.  rank archon  or  mmr 2500')
        if chat is not None:
            logging.info("Or type any other question for the coach, e.g.  how do I play against pudge")
    if listening is None:
        logging.info("Voice is off: item advice still comes unasked, at 15 and 25 minutes and when the pick changes")
    logging.info("Listening for Dota 2 on %s", cfg.url)
    app = make_app(coach)
    coach.health = health_mod.Health(cfg)
    health_mod.watch(app, coach.health, speaker.say)
    for listener in coach.listeners:
        if isinstance(listener, llm.ModelMemory):
            # Dota closed or crashed mid-match sends no post-game: free on silence.
            health_mod.repeat(app, 30, listener.idle)
    try:
        web.run_app(app, host=cfg.host, port=cfg.port, print=None, access_log=None)
    finally:
        if recorder is not None:
            recorder.close()
        speaker.close()
        for listener in coach.listeners:
            if isinstance(listener, llm.ModelMemory):
                # Closing the coach gives the GPU memory back too; quickly, as
                # Ollama drops the model on its own timer anyway.
                listener.free(timeout=1.5)
    return 0


def replay_pace(benchmarks: Benchmarks, near: hero_window_mod.HeroWindow | None = None) -> Callable[[Snapshot], str]:
    """For Replay review: the player's farm against public games of their
    hero (and medal, when known) at this minute, as a line for the prompt."""
    heroes = HeroIndex(load_heroes())

    def pace(snap: Snapshot) -> str:
        if not snap.hero_name or not snap.clock_time or snap.clock_time < 60:
            return ""
        hero = heroes.by_key(snap.hero_name)
        support = benchmarks_mod.is_support(hero)
        rank = benchmarks.bracket()
        minute = snap.clock_time / 60
        lines = []
        key = snap.hero_name.removeprefix("npc_dota_hero_")
        window = near.info(key) if near is not None else None
        mine = benchmarks_mod.hero_pace(benchmarks, snap, window["curves"] if window else None)
        name = hero.name if hero is not None else "this hero"
        if mine:  # the hero's own public games first (Castien: Riki near my MMR, not cores in general)
            who = (f"Public {name} games of players within 1000 MMR of the player ({window['games']} games)"
                   if window else f"Public {name} games")
            kills = f", {mine['kills']} kills" if "kills" in mine else ""
            lines.append(f"{who} have about {mine.get('last_hits', '?')} last hits, {mine.get('gpm', '?')} GPM{kills} "
                         f"at this minute; the player has {snap.last_hits}, {snap.gpm} GPM, {snap.kills} kills.")
        elif not support:
            target = benchmarks_mod.last_hit_target(minute, rank)
            lines.append(f"A fair core has about {target} last hits at this minute{f' in {rank}' if rank else ''}; "
                         f"the player has {snap.last_hits}.")
        verdict = benchmarks.verdict(snap, support)
        if verdict is not None:
            weakest = verdict.weakest.replace("_per_min", " per minute").replace("_", " ")
            lines.append(f"Compared with public games of this hero{f' in {rank}' if rank else ''}: "
                         f"{verdict.kind} (weakest: {weakest}).")
        return " ".join(lines)

    return pace


def cmd_replay_review(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """Review a replay with the coach: your own hero only, plus a vision model
    looking at the replay on screen (only while a replay plays)."""
    logging.info("Dota 2 Live Coach, version from %s", version())
    speaker = make_speaker(cfg)
    # Only the review talks: the live reminders say what to do now, and a
    # replay review talks over what already happened (Castien, 2026-11-06).
    # No recording, no post-game review, no "take a break" count either.
    coach = Coach(cfg.token)
    hero = args.hero or None
    if hero:
        found = HeroIndex(load_heroes()).find(hero)
        hero = "npc_dota_hero_" + (found.key if found is not None else hero.removeprefix("npc_dota_hero_"))
    accounts = known_accounts(cfg.record_dir)
    notes = replay_notes_mod.Notes(cfg.app_dir / replay_notes_mod.DIRECTORY)
    url = cfg.reminders.get("death_tip", {}).get("ollama_url", llm.DEFAULT_URL)
    ask = None
    if args.vision_model != "off":
        ask = vision.ollama_vision(args.vision_model, url, args.timeout, i18n.prompt(replay_review_mod.SYSTEM))
        have = vision.installed(args.vision_model, url)
        if have is False:
            logging.warning("Vision model %s not found. Install it: ollama pull %s", args.vision_model, args.vision_model)
        elif have is None:
            logging.warning("Ollama not reachable at %s: replay review works without looking at the screen", url)
        else:
            threading.Thread(target=llm.load, args=(args.vision_model, url), daemon=True).start()
    benchmarks = make_benchmarks(cfg)
    near = None
    if cfg.pregame.get("opendota", True):
        # Public games of your hero by players within 1000 MMR of yours (Castien).
        polite = PoliteGet(OpenDota(cfg.app_dir / "opendota"), pause=1.0)
        near = hero_window_mod.HeroWindow(
            cfg.app_dir / hero_window_mod.DIRECTORY, polite, {h.key: h.id for h in load_heroes().values()},
            lambda: progress_mod.latest_mmr(cfg.app_dir)
            or hero_window_mod.mmr_of_medal(benchmarks.rank.bracket() if benchmarks.rank else None))
    lessons = lessons_mod.load(cfg.app_dir)
    if lessons:
        logging.info("Replay review: %d lessons from coaching videos", len(lessons))
    review = replay_review_mod.ReplayReview(
        accounts, hero, args.mode, ask, vision.grab_screen, speaker.say, interval=args.interval or None,
        busy=lambda: speaker.busy, lessons=lessons, pace=replay_pace(benchmarks, near),
        guided=args.guided, notes=notes, prepare=args.prepare,
        sample=cfg.app_dir / LOG_DIR / "replay-gsi-sample.json",
        deep_file=cfg.app_dir / replay_review_mod.DEEP_FILE,
        dialogue=dialogue_mod.load(cfg.app_dir),
        # Preparing has no hurry: more frames for each look.
        frames_per_look=args.frames or (4 if args.vision_model in vision.BIG_MODELS and not args.prepare
                                        else replay_review_mod.FRAMES_PER_LOOK),
    )
    coach.replay = review
    coach.listeners.append(review)
    logging.info(
        "Replay review (%s): open one of your replays in Dota 2. The coach follows %s only, and looks at "
        "the screen only while a replay plays.",
        "key moments" if args.mode == "moments" else f"looks back every {review.interval:.0f} seconds",
        hero.removeprefix("npc_dota_hero_") if hero else "your own hero",
    )
    if not accounts and not hero:
        logging.warning("Replay review: can't tell which hero is yours yet. Pick your hero in the Replay review window.")

    def ticking() -> None:
        while True:
            time.sleep(replay_review_mod.FRAME_EVERY)
            try:
                review.tick()
            except Exception:
                logging.exception("Replay review check failed")

    threading.Thread(target=ticking, name="replay-review", daemon=True).start()
    # "Hey coach, what should I have done there?": asked about the last seconds.
    if ask is not None and not args.prepare:
        voice.listen(cfg.listen, review.question, reply_say(speaker), lambda: speaker.busy)
    logging.info("Listening for Dota 2 on %s", cfg.url)
    try:
        web.run_app(make_app(coach), host=cfg.host, port=cfg.port, print=None, access_log=None)
    finally:
        speaker.close()
        if ask is not None:
            llm.unload(args.vision_model, url, timeout=1.5)
    return 0


def cmd_learn_video(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """Lesson cards for replay review from a coaching video on this PC."""
    found = lessons_mod.videos(args.video) if args.video.exists() else []
    if not found:
        print(f"No video at {args.video}")
        return 1
    url = cfg.reminders.get("death_tip", {}).get("ollama_url", llm.DEFAULT_URL)
    if vision.installed(args.vision_model, url) is not True:
        print(f"Needs Ollama running with {args.vision_model}: ollama pull {args.vision_model}")
        return 1
    try:
        import av  # noqa: F401
        import faster_whisper  # noqa: F401
    except ImportError:
        print('Needs the voice packages: py -m pip install -e ".[voice]"')
        return 1
    ask = vision.ollama_vision(args.vision_model, url, 120, lessons_mod.SYSTEM, num_predict=300,
                               fmt=lessons_mod.CARD_SCHEMA)
    for video in found:
        print(f"Learning from {video.name}...", flush=True)
        segments = lessons_mod.transcribe(video, args.whisper, args.language or None, args.device)
        lessons_mod.learn(video, cfg.app_dir, ask, segments, say=lambda text: print(text, flush=True))
    return 0


def cmd_learn_screen(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """Lesson cards from a coaching video you play on screen (YouTube)."""
    from . import screen_learn

    url = cfg.reminders.get("death_tip", {}).get("ollama_url", llm.DEFAULT_URL)
    if vision.installed(args.vision_model, url) is not True:
        print(f"Needs Ollama running with {args.vision_model}: ollama pull {args.vision_model}")
        return 1
    try:
        import faster_whisper  # noqa: F401
        import soundcard  # noqa: F401
    except ImportError:
        print('Needs the voice packages: py -m pip install -e ".[voice]"')
        return 1
    if args.again:
        name = args.again.strip()
        rec = screen_learn.Recording(cfg.app_dir / screen_learn.FOLDER / screen_learn.slug(name))
        if not rec.frame_times() or not rec.audio.exists():
            print(f"No kept recording named {name!r} in {rec.folder.parent}")
            return 1
    else:
        name = args.name.strip() or time.strftime("screen video %Y-%m-%d %H-%M")
        folder = cfg.app_dir / screen_learn.FOLDER / screen_learn.slug(name)
        if args.wait:
            print(f"Recording starts in {args.wait} seconds: start the video now.", flush=True)
            time.sleep(args.wait)
        print("Recording the screen and the PC sound. Play the video full screen; Ctrl+C stops.", flush=True)
        rec = screen_learn.record(folder, args.minutes, args.idle, say=lambda text: print(text, flush=True))
        if not rec.frame_times():
            print("No frames were captured.")
            return 1
    print("Writing down what the coach said...", flush=True)
    segments = lessons_mod.transcribe(rec.audio, args.whisper, args.language or None, args.device)
    ask = vision.ollama_vision(args.vision_model, url, 120, lessons_mod.SYSTEM, num_predict=300,
                               fmt=lessons_mod.CARD_SCHEMA)
    lessons_mod.learn(Path(name + ".screen"), cfg.app_dir, ask, segments, grab=lambda _v, times: rec.frames_at(times),
                      say=lambda text: print(text, flush=True))
    if args.discard:
        screen_learn.cleanup(rec)
    else:
        print(f"Recording kept in {rec.folder} (remake its lessons with --again \"{name}\")", flush=True)
    return 0


def cmd_learn_dialogue(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """How the coach in a kept learn-screen recording talks to the student."""
    from . import screen_learn

    rec = screen_learn.Recording(cfg.app_dir / screen_learn.FOLDER / screen_learn.slug(args.name))
    if not rec.audio.exists():
        print(f"No kept recording named {args.name!r} in {rec.folder.parent}")
        return 1
    url = cfg.reminders.get("death_tip", {}).get("ollama_url", llm.DEFAULT_URL)
    if vision.installed(args.model, url) is not True:
        print(f"Needs Ollama running with {args.model}: ollama pull {args.model}")
        return 1
    saved = rec.folder / "transcript.json"
    if saved.exists():
        segments = [tuple(s) for s in json.loads(saved.read_text(encoding="utf-8"))]
    else:
        print("Writing down the session...", flush=True)
        segments = lessons_mod.transcribe(rec.audio, args.whisper, args.language or None, args.device)
        saved.write_text(json.dumps(segments), encoding="utf-8")
    ask = vision.ollama_vision(args.model, url, 240, dialogue_mod.SYSTEM, num_predict=700, fmt=dialogue_mod.SCHEMA)
    path = dialogue_mod.learn(args.name, cfg.app_dir, ask, segments, say=lambda text: print(text, flush=True))
    print(f"Saved the coach's moves to {path}")
    return 0


def cmd_audit_tips(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """The live coach's tips checked against the coaching-video lessons."""
    from . import tip_audit

    found = lessons_mod.load(cfg.app_dir)
    if not found:
        print("No lessons yet: make some with learn-video or learn-screen first.")
        return 1
    url = cfg.reminders.get("death_tip", {}).get("ollama_url", llm.DEFAULT_URL)
    if vision.installed(args.model, url) is not True:
        print(f"Needs Ollama running with {args.model}: ollama pull {args.model}")
        return 1
    tip_list = tip_audit.tips(cfg.reminders)
    print(f"Checking {len(tip_list)} tips against {len(found)} lessons...", flush=True)
    check = vision.ollama_vision(args.model, url, 240, tip_audit.SYSTEM, num_predict=500, fmt=tip_audit.SCHEMA)
    ideas = vision.ollama_vision(args.model, url, 240, tip_audit.IDEAS_SYSTEM, num_predict=700,
                                 fmt=tip_audit.IDEAS_SCHEMA)
    report = tip_audit.audit(found, tip_list, check, ideas, say=lambda text: print(text, flush=True))
    print(f"Report: {tip_audit.save(report, cfg.app_dir)}")
    return 0


def cmd_export_lessons(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """The saved lessons as a training set for fine-tuning the vision model."""
    out = args.out or cfg.app_dir / "training"
    train, test = lessons_mod.export(cfg.app_dir, out, system=replay_review_mod.SYSTEM)
    print(f"{train} training examples and {test} test examples in {out}")
    if train < 300:
        print("Fewer than about 500 examples mostly teaches the coach's tone, not how to judge "
              "a moment. Add more coaching videos with learn-video first.")
    return 0


def cmd_install(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    dota = args.dota_path or find_dota()
    if dota is None:
        logging.error("Could not find Dota 2. Pass its folder with --dota-path.")
        return 1
    target = install(cfg, dota)
    print(f"Wrote {target}")
    print("Last step: in Steam, right-click Dota 2 > Properties > Launch Options,")
    print("and add:  -gamestateintegration")
    return 0


def cmd_replay(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    # A fast replay would skip every spoken line as late, so it prints them
    # instead, and leaves out the state summaries.
    if args.speed > 0:
        speaker, summary_interval = make_speaker(cfg), None
    else:
        speaker, summary_interval = Speaker(), float("inf")
    # A fast replay skips model calls (tips, briefing): they would arrive too late.
    coach = make_coach(cfg, speaker, summary_interval=summary_interval, tips=args.speed > 0)
    count = replay(coach, args.recording, args.speed)
    speaker.close(timeout=30)
    print(f"Replayed {count} updates")
    return 0


def cmd_refresh_items(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """Saves what real players build on each hero, from OpenDota's public stats."""
    from . import popularity

    stats = OpenDota(cfg.app_dir / "opendota", timeout=20)
    out = args.out or popularity.POPULARITY_FILE

    def get(path: str):
        # One failed hero shouldn't make the rest skip the network.
        stats._offline_until = 0.0
        return stats.get(path, max_age=86400)

    heroes = load_heroes()
    print(f"Reading item popularity for {len(heroes)} heroes from OpenDota (about 3 minutes)...")
    try:
        found = popularity.fetch(get, heroes, progress=lambda text: print(text, flush=True))
    except RuntimeError as exc:
        logging.error("%s. Check your internet connection and try again.", exc)
        return 1
    if len(found) < len(heroes) // 2:
        logging.error("Only %d of %d heroes came back; nothing saved. Try again later.", len(found), len(heroes))
        return 1
    popularity.save(found, out)
    print(f"Saved {len(found)} heroes to {out}")
    return 0


def cmd_refresh_benchmarks(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """Saves the public GPM, experience and last-hit numbers for every hero,
    so "how am I doing?" never needs the network in a match."""
    from . import benchmarks

    stats = OpenDota(cfg.app_dir / "opendota", timeout=20)
    out = args.out or benchmarks.BENCHMARKS_FILE

    def get(path: str):
        # One failed hero shouldn't make the rest skip the network.
        stats._offline_until = 0.0
        return stats.get(path, max_age=86400)

    heroes = load_heroes()
    print(f"Reading benchmarks for {len(heroes)} heroes from OpenDota (about 3 minutes)...")
    found = benchmarks.fetch_all(get, heroes, progress=lambda text: print(text, flush=True))
    if len(found) < len(heroes) // 2:
        logging.error("Only %d of %d heroes came back; nothing saved. Try again later.", len(found), len(heroes))
        return 1
    saved = benchmarks.save(found, {h.key: h.id for h in heroes.values()}, out)
    print(f"Saved {saved} heroes to {out}")
    return 0


def cmd_refresh_brackets(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """Saves what players of each medal reach on the current patch, from
    OpenDota's public ranked matches, so comparisons are with your own rank."""
    from . import rank

    stats = OpenDota(cfg.app_dir / "opendota", timeout=20)
    out = args.out or rank.BRACKETS_FILE
    show = lambda text: print(text, flush=True)  # noqa: E731
    get = rank.PoliteGet(stats, args.pause, progress=show)

    groups = len(rank.GROUPS)
    minutes = round(groups * args.matches * (args.pause + 0.3) / 60)
    print(
        f"Reading {args.matches} ranked matches for each of {groups} medals from OpenDota "
        f"(about {minutes} minutes; a run that was stopped picks up where it left off)..."
    )
    keys = {h.id: h.key for h in load_heroes().values()}
    try:
        data = rank.fetch(get, keys, args.matches, progress=show)
    except RuntimeError as exc:
        logging.error("%s. Nothing saved. Check your internet connection and try again.", exc)
        return 1
    if not data["brackets"]:
        logging.error(
            "%s. Nothing saved. Run it again in an hour or tomorrow: the matches already read are "
            "kept for 3 days, so it goes on from where it stopped.",
            data.get("stopped") or "No medal had enough matches",
        )
        return 1
    saved = rank.save(data, out)
    print(f"Saved {saved} medals ({data['patch']}) to {out}")
    if data.get("stopped"):
        logging.warning(
            "%s, so %s are still missing (players of those medals are compared with everyone). Run it "
            "again in an hour or tomorrow: the matches already read are kept for 3 days, so it goes "
            "on from where it stopped.",
            data["stopped"],
            ", ".join(rank.name(m) for m in data["missing"]),
        )
        return 2
    return 0


def cmd_refresh_hero_stats(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """Saves this patch's public picks and wins per hero and rank bracket,
    for the free chat to quote."""
    from . import hero_stats

    stats = OpenDota(cfg.app_dir / "opendota", timeout=20)
    out = args.out or hero_stats.STATS_FILE
    patch = hero_stats.current_patch()
    problem = hero_stats.check_patch(stats.get("/constants/patch", max_age=3600), patch)
    if problem:
        logging.error("%s; nothing saved.", problem)
        return 1
    heroes = load_heroes()
    print(f"Reading this week's hero win rates (patch {patch}) from OpenDota...")
    try:
        found = hero_stats.fetch(lambda path: stats.get(path, max_age=3600), heroes)
    except RuntimeError as exc:
        logging.error("%s. Check your internet connection and try again.", exc)
        return 1
    if len(found) < len(heroes) // 2:
        logging.error("Only %d of %d heroes came back; nothing saved. Try again later.", len(found), len(heroes))
        return 1
    hero_stats.save(found, out, patch)
    print(f"Saved {len(found)} heroes to {out}")
    return 0


def cmd_review(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """Prints the post-game review of a recorded match."""
    items = load_items()
    summary = summarize(args.recording, items)
    if summary is None:
        logging.error("%s holds no finished game of at least 5 minutes.", args.recording)
        return 1
    heroes = HeroIndex()
    position = configured_position(cfg.pregame, summary.hero)
    support = review_mod.is_support(heroes.by_key(summary.hero), position)
    print(review_mod.text(summary, review_mod.points(summary, support, items), heroes, support), end="")
    return 0


def cmd_say(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    if args.voice is not None or args.rate is not None:  # the app's "Test the voice"
        speaker = make_speaker(cfg, args.voice, args.rate)
    else:
        speaker = make_speaker(cfg)
    speaker.say(args.text)
    speaker.close(timeout=30)
    return 0


def cmd_settings(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """Opens the settings window."""
    try:
        from .settings_window import open_window
    except ImportError as exc:  # Python installed without tkinter
        logging.error("The settings window needs tkinter (%s). Edit coach.toml instead.", exc)
        return 1
    user_file = args.config or cfg.app_dir / "coach.toml"
    print(f"Settings are saved to {user_file}")
    open_window(user_file, cfg.record_dir)
    return 0


def cmd_app(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """Opens the app window: start/stop the coach, see what it says, and
    choose every reminder and its timings."""
    try:
        import webview  # noqa: F401  (pip install -e ".[app]")

        from .app_web import open_window
    except ImportError:
        try:
            from .app_window import open_window
        except ImportError as exc:  # Python installed without tkinter
            logging.error("The app window needs pywebview or tkinter (%s). Run  py -m coach  instead.", exc)
            return 1
        logging.info('Simple window: install the full app window with  py -m pip install -e ".[app]"')
    open_window(cfg.app_dir)
    return 0


LOG_DIR = "logs"


def log_to_file(app_dir: Path, command: str) -> Path | None:
    """Also write the log to <app dir>/logs/<command>.log (dated lines, kept
    small), so a run can be checked after the console window is gone."""
    from logging.handlers import RotatingFileHandler

    path = app_dir / LOG_DIR / f"{command}.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    except OSError as exc:
        logging.warning("No log file (%s)", exc)
        return None
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="coach", description="Dota 2 Live Coach")
    parser.add_argument("--config", type=Path, help="path to a coach.toml")
    parser.add_argument("--version", action="store_true", help="print which version this is")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="listen for game state (default)")
    p_install = sub.add_parser("install", help="write Dota 2's GSI config file")
    p_install.add_argument("--dota-path", type=Path, help='the "dota 2 beta" folder')
    p_replay = sub.add_parser("replay", help="replay a recorded match")
    p_replay.add_argument("recording", type=Path)
    p_replay.add_argument("--speed", type=float, default=0.0, help="1.0 = real time")
    p_rr = sub.add_parser("replay-review", help="review one of your replays with the coach")
    p_rr.add_argument("--mode", choices=replay_review_mod.MODES, default="moments",
                      help="moments: deaths, fights and pauses; continuous: every few seconds")
    p_rr.add_argument("--interval", type=float, default=0.0,
                      help="seconds between looks back (0 = the mode's own); a frame is taken every second")
    p_rr.add_argument("--vision-model", default=vision.DEFAULT_MODEL, help='an Ollama vision model, or "off"')
    p_rr.add_argument("--hero", default="", help="your hero in the replay, when the coach can't tell")
    p_rr.add_argument("--timeout", type=float, default=120.0, help="seconds to wait for the vision model")
    p_rr.add_argument("--guided", action="store_true",
                      help="for a moment worth seeing again, say to pause and go back to it")
    p_rr.add_argument("--prepare", action="store_true",
                      help="watch the replay alone first and save the comments for the review (no voice)")
    p_rr.add_argument("--frames", type=int, default=0, help="frames per look (0 = 8, or 4 for a big model)")
    p_learn = sub.add_parser("learn-video", help="lessons for replay review from a coaching video on this PC")
    p_learn.add_argument("video", type=Path, help="a video file, or a folder of them")
    p_learn.add_argument("--vision-model", default=vision.DEFAULT_MODEL)
    p_learn.add_argument("--whisper", default="medium", help="faster-whisper model: small (faster), medium, large-v3")
    p_learn.add_argument("--language", default="", help='"en" or "es"; empty = detect')
    p_learn.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"],
                         help="where Whisper runs; auto falls back to the CPU without the CUDA libraries")
    p_screen = sub.add_parser("learn-screen", help="lessons from a coaching video you play on screen (YouTube)")
    p_screen.add_argument("name", nargs="?", default="", help="the video's name, for the lessons folder")
    p_screen.add_argument("--minutes", type=float, default=0, help="stop after this long (0 = when the video ends)")
    p_screen.add_argument("--idle", type=float, default=10, help="seconds of silence that end the recording")
    p_screen.add_argument("--wait", type=int, default=10, help="seconds to start the video before recording")
    p_screen.add_argument("--discard", action="store_true", help="delete the recording once the lessons are made")
    p_screen.add_argument("--keep", action="store_true", help=argparse.SUPPRESS)  # the default now
    p_screen.add_argument("--again", default="", metavar="NAME", help="remake the lessons from a kept recording")
    p_screen.add_argument("--vision-model", default=vision.DEFAULT_MODEL)
    p_screen.add_argument("--whisper", default="medium", help="faster-whisper model: small (faster), medium, large-v3")
    p_screen.add_argument("--language", default="", help='"en" or "es"; empty = detect')
    p_screen.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    p_dialogue = sub.add_parser("learn-dialogue", help="how the coach in a kept learn-screen recording talks to the student")
    p_dialogue.add_argument("name", help="the recording's name, as given to learn-screen")
    p_dialogue.add_argument("--model", default=vision.BIG_MODEL, help="an Ollama model that reads the transcript")
    p_dialogue.add_argument("--whisper", default="medium")
    p_dialogue.add_argument("--language", default="")
    p_dialogue.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    p_audit = sub.add_parser("audit-tips", help="check the live coach's tips and timings against the video lessons")
    p_audit.add_argument("--model", default=vision.BIG_MODEL, help="an Ollama model that reads the tips and lessons")
    p_export = sub.add_parser("export-lessons", help="the saved lessons as a training set (training/README.md)")
    p_export.add_argument("--out", type=Path, default=None, help="folder (default: training in the app folder)")
    p_refresh = sub.add_parser("refresh-items", help="save popular items per hero from OpenDota")
    p_refresh.add_argument("--out", type=Path, default=None, help="where to save (default: the bundled data file)")
    p_bench = sub.add_parser("refresh-benchmarks", help="save public GPM and last-hit numbers per hero from OpenDota")
    p_bench.add_argument("--out", type=Path, default=None, help="where to save (default: the bundled data file)")
    p_ranks = sub.add_parser("refresh-brackets", help="save what players of each medal reach, from OpenDota")
    p_ranks.add_argument("--out", type=Path, default=None, help="where to save (default: the bundled data file)")
    p_ranks.add_argument("--matches", type=int, default=150, help="matches to read per medal")
    p_ranks.add_argument("--pause", type=float, default=2.0, help="seconds between requests to OpenDota")
    p_stats = sub.add_parser("refresh-hero-stats", help="save this patch's public win rates per hero from OpenDota")
    p_stats.add_argument("--out", type=Path, default=None, help="where to save (default: the bundled data file)")
    p_review = sub.add_parser("review", help="print the post-game review of a recorded match")
    p_review.add_argument("recording", type=Path)
    sub.add_parser("settings", help="open the settings window")
    sub.add_parser("app", help="open the app window (start, stop and see the coach)")
    p_say = sub.add_parser("say", help="test the voice")
    p_say.add_argument("text", nargs="?", default="Power rune in 15 seconds.")
    p_say.add_argument("--voice", default=None, help="an installed voice, instead of coach.toml's")
    p_say.add_argument("--rate", type=int, default=None, help="speed from -10 to 10, instead of coach.toml's")
    args = parser.parse_args(argv)
    if args.version:
        print(f"Dota 2 Live Coach, version from {version()}")
        return 0

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    cfg = config_mod.load(args.config)
    log_to_file(cfg.app_dir, args.command or "run")
    i18n.set_language(cfg.language)
    commands = {
        "run": cmd_run,
        "install": cmd_install,
        "replay": cmd_replay,
        "replay-review": cmd_replay_review,
        "learn-video": cmd_learn_video,
        "learn-screen": cmd_learn_screen,
        "learn-dialogue": cmd_learn_dialogue,
        "audit-tips": cmd_audit_tips,
        "export-lessons": cmd_export_lessons,
        "refresh-items": cmd_refresh_items,
        "refresh-benchmarks": cmd_refresh_benchmarks,
        "refresh-brackets": cmd_refresh_brackets,
        "refresh-hero-stats": cmd_refresh_hero_stats,
        "review": cmd_review,
        "say": cmd_say,
        "settings": cmd_settings,
        "app": cmd_app,
    }
    return commands[args.command or "run"](cfg, args)


if __name__ == "__main__":
    sys.exit(main())
