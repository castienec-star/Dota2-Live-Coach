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
