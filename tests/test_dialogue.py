import json

from coach import dialogue
from coach.replay_review import ReplayReview


def test_parse_keeps_clean_coach_moves():
    reply = json.dumps({"moves": [
        {"kind": "question", "situation": "laning", "said": "What are you looking at on the minimap right now?"},
        {"kind": "praise", "situation": "deny", "said": "Nice"},  # too short
        {"kind": "advert", "situation": "", "said": "Sign up for my course at the link below"},
    ]})
    assert dialogue.parse(reply) == [
        {"kind": "question", "situation": "laning", "said": "What are you looking at on the minimap right now?"}]
    assert dialogue.parse("not json") == []


def test_learn_saves_moves_and_style_block_uses_them(tmp_path):
    segments = [(0.0, 5.0, "ok so what are you thinking here"), (100.0, 104.0, "nice pull, that's how you do it")]
    replies = iter([
        json.dumps({"moves": [{"kind": "question", "situation": "lane", "said": "What are you thinking about here?"}]}),
        json.dumps({"moves": [{"kind": "praise", "situation": "pull", "said": "Nice pull, that's exactly how you do it."}]}),
    ])
    path = dialogue.learn("session 1", tmp_path, lambda prompt, frames: next(replies), segments, say=lambda t: None)
    assert path.name == "session-1.json"
    moves = dialogue.load(tmp_path)
    assert [m["kind"] for m in moves] == ["question", "praise"] and moves[1]["at"] == 100
    block = dialogue.style_block(moves, ("praise",))
    assert "for the tone only" in block and "Nice pull" in block
    assert dialogue.style_block([], ("praise",)) == ""


def test_replay_review_never_says_a_real_coachs_line_word_for_word():
    moves = [{"kind": "praise", "situation": "pull", "said": "Nice pull, that's exactly how you do it."}]
    review = ReplayReview({42}, None, "moments", None, lambda: None, lambda *a, **k: None, dialogue=moves)
    assert review.fresh("Nice pull, that's exactly how you do it. Then you walked into their tower range.") == \
        "Then you walked into their tower range."


def test_ads_wrong_kinds_and_copies_are_cleaned():
    reply = json.dumps({"moves": [
        {"kind": "praise", "situation": "", "said": "We are partnering with Gameleap, check the link below guys."},
        {"kind": "instruction", "situation": "", "said": "What's your net worth right now, can you see?"},
        {"kind": "check-in", "situation": "", "said": "I hope you're feeling it today man."},
    ]})
    assert [(m["kind"], m["said"][:6]) for m in dialogue.parse(reply)] == [("question", "What's"), ("instruction", "I hope")]
    moves = [{"kind": "instruction", "said": "Go back to where you died, over the cliff."},
             {"kind": "instruction", "said": "Go back to where you died over the cliff."}]
    assert len(dialogue.unique(moves)) == 1


def test_misheard_words_student_lines_tags_and_cut_lines():
    reply = json.dumps({"moves": [
        {"kind": "instruction", "situation": "", "said": "Buy a Wanda and triple bench, check your network."},
        {"kind": "question", "situation": "", "said": "Go small camp, you're going to get arrested a lot, right?"},
        {"kind": "question", "situation": "", "said": "How comfortable are you with the healing ward?"},
        {"kind": "instruction", "situation": "", "said": "I get really excited to farm, but I did try a couple of games."},
        {"kind": "correction", "situation": "", "said": "I didn't see that the centaur had the..."},
        {"kind": "praise", "situation": "", "said": "This is the single best thing that you can do to support me."},
    ]})
    got = [(m["kind"], m["said"]) for m in dialogue.parse(reply)]
    assert got == [
        ("instruction", "Buy a wand and triple branch, check your net worth."),
        ("instruction", "Go small camp, you're going to get harassed a lot, right?"),
        ("check-in", "How comfortable are you with the healing ward?"),
    ]
