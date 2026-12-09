"""The live coach's tips checked against the coaching-video lessons: py -m coach audit-tips

Every line the live coach can say on its own (clock reminders with their
timings, and the lines written in coach/rules) goes to your Ollama model
together with the lessons from coaching videos that are about the same thing
(learn-video / learn-screen). For each tip the model says whether the real
coaches agree, whether the timing fits what they teach, and how a coach from
the videos would say it. Then it reads the lessons by topic and suggests new
tips the videos teach that the live coach never says.

Nothing in the coach changes: the report (report.md and report.json in the
app folder's tip_audit/) is for a person to read and apply.
"""

from __future__ import annotations

import ast
import json
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .lessons import TAGS, Lesson

log = logging.getLogger(__name__)

FOLDER = "tip_audit"
RULES_DIR = Path(__file__).resolve().parent / "rules"
PER_TIP = 6  # lessons shown with each tip
PER_TOPIC = 25  # lessons read per topic when looking for new tips

# What each reminder is about, in the lessons' tags.
TIP_TAGS = {
    "power_rune": {"rune"}, "bounty_rune": {"rune"}, "wisdom_shrine": {"rune", "objectives"},
    "water_rune": {"rune"}, "stack": {"stacking", "farming", "pulling"}, "neutral_items": {"items", "farming"},
    "night": {"vision", "map awareness"}, "roshan": {"objectives", "fight"},
    "low_health": {"escape", "positioning", "death"}, "buyback": {"death", "objectives"},
    "wand": {"items", "fight", "escape", "spell use"}, "ward": {"vision", "map awareness"},
    "aegis": {"objectives", "fight"}, "death_tip": {"death", "positioning", "map awareness"},
    "item_ready": {"items"}, "worth_buying": {"items"}, "game_check": {"farming", "objectives"},
    "last_hits": {"last hits", "laning", "creep equilibrium"},
    "focus_check": {"farming", "rotation", "map awareness", "objectives"},
    "power_window": {"fight", "objectives"}, "skill_point": {"spell use"},
}
# Rule files whose name differs from their [reminders.*] table.
ALIASES = {"windows": "power_window", "timers": ""}

SYSTEM = """\
You check a Dota 2 live coach's spoken tips against what real coaches teach \
in coaching videos. You get one tip (when it is said and its words) and \
lesson cards from the videos. Use only those lessons: if they don't talk \
about this tip, the verdict is "no_match" and the other fields stay short. \
Ignore patch-bound details in old videos (facets, removed items). Timings are \
game-clock times (6:00 = 360 seconds). Judge whether the tip is said at the \
right moment for what the lessons teach, and write better_line the way the \
coaches in the lessons would say it: short, spoken, under 25 words, telling \
the player what to do and why. Keep the tip's placeholders such as {lead} or \
{camp} when you rewrite it. Answer in JSON."""

SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["agrees", "partly", "conflicts", "no_match"]},
        "lessons_say": {"type": "string"},
        "timing": {"type": "string", "enum": ["ok", "too_early", "too_late", "not_timed", "unclear"]},
        "timing_note": {"type": "string"},
        "better_line": {"type": "string"},
        "add": {"type": "string"},
    },
    "required": ["verdict", "lessons_say", "timing", "timing_note", "better_line", "add"],
}

IDEAS_SYSTEM = """\
You read lesson cards from Dota 2 coaching videos about one topic and find \
advice the coaches repeat that a live coach could say on its own during a \
match, at a game time or when something visible to the game happens (low \
health, a level-up, an item bought, a death, a rune, the clock). Skip advice \
the live coach already gives (listed). Skip patch-bound details. Up to three \
ideas, each with when it is said, the spoken line (under 25 words) and which \
lessons it comes from. Answer in JSON."""

IDEAS_SCHEMA = {
    "type": "object",
    "properties": {
        "ideas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "when": {"type": "string"},
                    "line": {"type": "string"},
                    "why": {"type": "string"},
                    "sources": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["when", "line", "why", "sources"],
            },
        }
    },
    "required": ["ideas"],
}


@dataclass
class Tip:
    name: str
    lines: list[str]
    when: str = ""
    tags: set[str] = field(default_factory=set)

    def text(self) -> str:
        said = "\n".join(f'- "{line}"' for line in self.lines)
        return f"Tip: {self.name}\nWhen: {self.when or 'when its situation happens'}\nSays:\n{said}"


# Tips ------------------------------------------------------------------------


def clock(seconds: int | float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


def when_of(name: str, options: dict) -> str:
    """The reminder's timing in words, from its coach.toml table."""
    parts = []
    if "first" in options:
        parts.append(f"from {clock(options['first'])}")
        if options.get("every"):
            parts.append(f"every {clock(options['every'])}")
        if options.get("until"):
            parts.append(f"until {clock(options['until'])}")
    if options.get("lead"):
        parts.append(f"said {options['lead']} s early")
    if options.get("thin_after"):
        parts.append(f"every other one after {clock(options['thin_after'])}")
    for key in ("at", "minutes", "minute", "from_minute", "until_minute"):
        if key in options:
            value = options[key]
            if key == "at":
                value = ", ".join(clock(v) for v in (value if isinstance(value, list) else [value]))
            parts.append(f"{key.replace('_', ' ')}: {value}")
    rest = {k: v for k, v in options.items()
            if k not in {"first", "every", "until", "lead", "thin_after", "at", "minutes", "minute",
                         "from_minute", "until_minute", "message", "explain", "first_message", "enabled",
                         "provider", "ollama_model", "ollama_url", "claude_model", "effort", "timeout",
                         "explain_times"}
            and isinstance(v, (int, float, list))}
    parts += [f"{k} = {v}" for k, v in rest.items()]
    return "; ".join(parts)


def _sentence(text: str) -> bool:
    """A line the coach speaks, not a key, a path or a log message."""
    text = text.strip()
    return (4 <= len(text.split()) <= 45 and text[:1].isupper() and not text.startswith("You are a") and bool(re.search(r"[.!?]\s*$|[.!?] ", text))
            and "%s" not in text and "\n\n" not in text and "http" not in text)


def _literal(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{...}" for v in node.values)
    return None


def spoken(source: str) -> dict[str, list[str]]:
    """The spoken lines in a rules file, by the top-level class, function or
    constant they're in. Docstrings and log calls are left out."""
    tree = ast.parse(source)
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and _literal(first.value) is not None:
                skip.add(id(first.value))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                and node.func.value.id in {"log", "logging", "logger"}:
            skip.update(id(a) for a in node.args)
    out: dict[str, list[str]] = {}
    for top in tree.body:
        if isinstance(top, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            name = top.name
        elif isinstance(top, (ast.Assign, ast.AnnAssign)):
            target = top.targets[0] if isinstance(top, ast.Assign) else top.target
            name = target.id if isinstance(target, ast.Name) else ""
        else:
            continue
        for node in ast.walk(top):
            if id(node) in skip or isinstance(node, ast.Constant) and _inside_joined(top, node):
                continue
            text = _literal(node)
            if text and _sentence(text):
                lines = out.setdefault(name, [])
                if text.strip() not in lines:
                    lines.append(text.strip())
    return out


def _inside_joined(top: ast.AST, const: ast.AST) -> bool:
    return any(isinstance(n, ast.JoinedStr) and const in n.values for n in ast.walk(top))


def tips(settings: dict[str, dict], rules_dir: Path = RULES_DIR) -> list[Tip]:
    """Every tip the live coach says on its own, with its timing."""
    from .rules import timers
    from .rules.hero import RULES

    found: list[Tip] = []
    for name, defaults in timers.DEFAULTS.items():
        options = {**defaults, **settings.get(name, {})}
        lines = [options[k] for k in ("message", "explain", "first_message") if options.get(k)]
        found.append(Tip(name, lines, when_of(name, options), TIP_TAGS.get(name, set())))
    by_class = {cls.__name__: name for name, cls in RULES.items()}
    for path in sorted(rules_dir.glob("*.py")):
        if path.stem in {"__init__", "timers"}:
            continue
        for part, lines in spoken(path.read_text(encoding="utf-8")).items():
            name = by_class.get(part) or (part.lower() if part.lower() in settings or part.lower() in TIP_TAGS else "")
            name = name or ALIASES.get(path.stem, path.stem) or path.stem
            tip = next((t for t in found if t.name == name), None)
            if tip is None:
                tip = Tip(name, [], when_of(name, settings.get(name, {})), TIP_TAGS.get(name, set()))
                found.append(tip)
            tip.lines += [line for line in lines if line not in tip.lines]
    return [t for t in found if t.lines]


# Lessons ---------------------------------------------------------------------

WORD = re.compile(r"[a-z]{4,}")
COMMON = {"your", "that", "this", "with", "they", "them", "from", "when", "have", "will", "what", "more",
          "seconds", "said", "says", "into", "just", "then", "there", "their", "it's", "good"}


def words(text: str) -> set[str]:
    return set(WORD.findall(text.lower())) - COMMON


def related(tip: Tip, lessons: list[Lesson], n: int = PER_TIP) -> list[Lesson]:
    """The lessons about the same thing as the tip: shared tags count most."""
    mine = words(" ".join(tip.lines) + " " + tip.name.replace("_", " "))

    def score(lesson: Lesson) -> int:
        return 3 * len(tip.tags & set(lesson.tags)) + len(mine & words(lesson.text()))

    ranked = sorted(((score(ls), i, ls) for i, ls in enumerate(lessons)), key=lambda x: (-x[0], x[1]))
    return [ls for s, _, ls in ranked[:n] if s >= 3]


def card_text(lesson: Lesson) -> str:
    return f"[{lesson.source or 'video'}] ({lesson.stage}; {', '.join(lesson.tags)}) {lesson.text()}"


def _json(reply: str | None) -> dict:
    try:
        data = json.loads(reply or "")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


# The audit -------------------------------------------------------------------

Ask = Callable[[str, list], "str | None"]


def check(tip: Tip, lessons: list[Lesson], ask: Ask) -> dict:
    """The model's verdict on one tip, with the lessons it was shown."""
    shown = related(tip, lessons)
    result = {"tip": tip.name, "when": tip.when, "lines": tip.lines, "lessons": [ls.source for ls in shown]}
    if not shown:
        return {**result, "verdict": "no_match", "lessons_say": "No lesson is about this tip.", "timing": "unclear",
                "timing_note": "", "better_line": "", "add": ""}
    prompt = tip.text() + "\n\nLessons from coaching videos:\n" + "\n".join(f"- {card_text(ls)}" for ls in shown)
    answer = _json(ask(prompt, []))
    if not answer:
        return {**result, "verdict": "unclear", "lessons_say": "The model gave no answer.", "timing": "unclear",
                "timing_note": "", "better_line": "", "add": ""}
    return {**result, **{k: str(answer.get(k, "")).strip() for k in SCHEMA["required"]}}


def ideas(lessons: list[Lesson], tip_list: list[Tip], ask: Ask, say: Callable[[str], None] = print) -> list[dict]:
    """New tips the videos teach, read topic by topic."""
    given = "\n".join(f"- {t.name}: {t.lines[0]}" for t in tip_list)
    out: list[dict] = []
    for tag in TAGS:
        about = [ls for ls in lessons if tag in ls.tags][:PER_TOPIC]
        if len(about) < 3:
            continue
        prompt = (f"Topic: {tag}\nThe live coach already says:\n{given}\n\nLessons about {tag}:\n"
                  + "\n".join(f"- {card_text(ls)}" for ls in about))
        found = _json(ask(prompt, [])).get("ideas") or []
        kept = [dict(i, topic=tag) for i in found if isinstance(i, dict) and str(i.get("line", "")).strip()][:3]
        say(f"{tag}: {len(kept)} new tip ideas from {len(about)} lessons")
        out += kept
    return out


def audit(lessons: list[Lesson], tip_list: list[Tip], check_ask: Ask, ideas_ask: Ask,
          say: Callable[[str], None] = print) -> dict:
    checked = []
    for i, tip in enumerate(tip_list, 1):
        result = check(tip, lessons, check_ask)
        say(f"{i}/{len(tip_list)} {tip.name}: {result['verdict']}, timing {result['timing']}")
        checked.append(result)
    return {"lessons": len(lessons), "tips": checked, "ideas": ideas(lessons, tip_list, ideas_ask, say)}


ORDER = {"conflicts": 0, "partly": 1, "agrees": 2, "unclear": 3, "no_match": 4}


def markdown(report: dict) -> str:
    out = [f"# Live tips checked against {report['lessons']} video lessons", ""]
    tips_ = sorted(report["tips"], key=lambda r: ORDER.get(r["verdict"], 5))
    counts: dict[str, int] = {}
    for r in tips_:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    out += [", ".join(f"{v}: {n}" for v, n in counts.items()), ""]
    for r in tips_:
        out += [f"## {r['tip']} ({r['verdict']}, timing {r['timing']})", ""]
        if r["when"]:
            out.append(f"- When: {r['when']}")
        out.append(f"- Says: \"{r['lines'][0]}\"" + (f" (+{len(r['lines']) - 1} more)" if len(r["lines"]) > 1 else ""))
        for key, label in (("lessons_say", "Lessons say"), ("timing_note", "Timing"),
                           ("better_line", "Better line"), ("add", "Add")):
            if r.get(key):
                out.append(f"- {label}: {r[key]}")
        if r["lessons"]:
            out.append(f"- From: {'; '.join(r['lessons'])}")
        out.append("")
    if report["ideas"]:
        out += ["# New tips the videos teach", ""]
        for i in report["ideas"]:
            out.append(f"- ({i['topic']}) {i.get('when', '')}: \"{i['line']}\" {i.get('why', '')}"
                       + (f" From: {'; '.join(map(str, i.get('sources') or []))}" if i.get("sources") else ""))
    return "\n".join(out).rstrip() + "\n"


def save(report: dict, app_dir: Path) -> Path:
    folder = app_dir / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    path = folder / "report.md"
    path.write_text(markdown(report), encoding="utf-8")
    return path


def as_dict(tip: Tip) -> dict:
    return {**asdict(tip), "tags": sorted(tip.tags)}
