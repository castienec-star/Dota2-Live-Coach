import json

from coach import tip_audit
from coach.lessons import Lesson


def lesson(tags, point, source="video at 1:00"):
    return Lesson(situation="Mid lane at 5:55.", point=point, why="It wins the rune.", advice="Walk early.",
                  stage="laning", tags=tags, source=source)


def test_spoken_lines_skip_docstrings_and_logs():
    source = '''
"""Module docstring that is long enough to look like a sentence."""
import logging
log = logging.getLogger(__name__)
NIGHT = "Night has started: stay near your team."

class Wand:
    """Use the wand when you are low on health."""
    def check(self):
        log.info("Said the wand line to the player now.")
        return [f"Use your wand, {3} charges now."]
'''
    assert tip_audit.spoken(source) == {"NIGHT": ["Night has started: stay near your team."],
                                        "Wand": ["Use your wand, {...} charges now."]}


def test_tips_have_timings_and_rule_lines():
    tips = {t.name: t for t in tip_audit.tips({"stack": {"first": 113, "every": 60, "until": 713}})}
    assert tips["stack"].when.startswith("from 1:53; every 1:00; until 11:53")
    assert tips["power_rune"].lines[0] == "Power rune in {lead} seconds."
    assert any("Roshan" in line for line in tips["roshan"].lines)
    assert not any(line.startswith("You are a") for t in tips.values() for line in t.lines)


def test_check_shows_related_lessons_and_reads_the_verdict():
    tip = tip_audit.Tip("power_rune", ["Power rune in {lead} seconds."], "from 6:00", {"rune"})
    lessons = [lesson(["rune"], "Mid should walk to the power rune 15 seconds early."),
               lesson(["last hits"], "Last hit the ranged creep first.")]
    seen = []

    def ask(prompt, frames):
        seen.append(prompt)
        return json.dumps({"verdict": "partly", "lessons_say": "Walk early.", "timing": "too_late",
                           "timing_note": "Say it 20 s early.", "better_line": "Rune in {lead}: walk now.", "add": ""})

    result = tip_audit.check(tip, lessons, ask)
    assert result["verdict"] == "partly" and result["timing"] == "too_late"
    assert "power rune 15 seconds" in seen[0] and "ranged creep" not in seen[0]
    assert tip_audit.check(tip_audit.Tip("ward", ["Place your ward."], "", {"vision"}), lessons[1:], ask)[
        "verdict"] == "no_match"


def test_report_lists_conflicts_first_and_ideas(tmp_path):
    report = {"lessons": 2, "tips": [
        {"tip": "a", "when": "", "lines": ["A line here."], "lessons": [], "verdict": "agrees", "timing": "ok",
         "lessons_say": "", "timing_note": "", "better_line": "", "add": ""},
        {"tip": "b", "when": "at 5:00", "lines": ["B line here."], "lessons": ["v at 1:00"], "verdict": "conflicts",
         "timing": "too_early", "lessons_say": "No.", "timing_note": "", "better_line": "Better.", "add": ""}],
        "ideas": [{"topic": "vision", "when": "at 10:00", "line": "Ward the jungle.", "why": "Safer farm.",
                   "sources": ["v at 2:00"]}]}
    text = tip_audit.save(report, tmp_path).read_text(encoding="utf-8")
    assert text.index("## b") < text.index("## a")
    assert "Ward the jungle." in text and (tmp_path / "tip_audit" / "report.json").exists()
