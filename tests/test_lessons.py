import json

import pytest

from coach import lessons
from coach.lessons import Chunk, Lesson, card, chunks, learn, load, matching


def test_speech_is_cut_into_stretches():
    segs = [(0, 5, "Look at this."), (5, 12, "He keeps his wand charges."), (12, 24, "Then the lotus fight."),
            (24, 30, " "), (30, 41, "Now the next thing.")]
    out = list(chunks(segs, seconds=20))
    assert [(c.start, c.end) for c in out] == [(0, 12), (12, 24), (30, 41)]
    assert out[0].text == "Look at this. He keeps his wand charges."


def test_card_reads_the_models_json():
    chunk = Chunk(754, 770, "Keep those wand charges for the lotus fight.")
    reply = json.dumps({"skip": False, "situation": "Lane at 4:00, 15 wand charges", "point": "He saved the charges",
                        "why": "They win the lotus fight", "advice": "Break the wand in the fight",
                        "stage": "laning", "tags": ["lotus", "items", "made up"]})
    lesson = card(reply, chunk, "pro-review")
    assert lesson.source == "pro-review at 12:34" and lesson.tags == ["lotus", "items"]
    assert lesson.said.startswith("Keep those wand")
    assert card(json.dumps({"skip": True}), chunk, "x") is None
    assert card("not json", chunk, "x") is None


def test_learn_saves_cards_and_load_reads_them(tmp_path):
    video = tmp_path / "Pro Lane Review.mp4"
    video.write_bytes(b"")
    replies = iter([
        json.dumps({"skip": True}),
        json.dumps({"skip": False, "situation": "Mid lane, enemy missing", "point": "He backed off",
                    "why": "The enemy support was coming", "advice": "Back off when two heroes go missing",
                    "stage": "laning", "tags": ["map awareness", "positioning"]}),
    ])
    asked = []

    def ask(prompt, frames):
        asked.append((prompt, frames))
        return next(replies)

    segs = [(0, 10, "Hi everyone, welcome back."), (30, 45, "See how he backs off when the support is missing.")]
    said = []
    out = learn(video, tmp_path, ask, segs, grab=lambda v, times: [b"jpg1", b"jpg2"], say=said.append)
    assert len(out) == 1 and len(asked) == 2
    assert asked[1][0].startswith('The coach said: "See how')
    folder = tmp_path / "lessons" / "pro-lane-review"
    assert (folder / "002.json").is_file() and (folder / "002-1.jpg").read_bytes() == b"jpg2"
    assert out[0].frames == ["002-0.jpg", "002-1.jpg"]
    loaded = load(tmp_path)
    assert loaded[0].point == "He backed off" and loaded[0].source == "Pro Lane Review at 0:30"
    (folder / "bad.json").write_text("{")
    assert len(load(tmp_path)) == 1


def test_matching_prefers_the_stage_and_kind_of_moment():
    lane_death = Lesson("s", "Died in lane", "w", "a", "laning", ["death", "positioning"])
    lane_farm = Lesson("s", "Missed last hits", "w", "a", "laning", ["last hits"])
    late_fight = Lesson("s", "Bad fight", "w", "a", "late", ["fight", "death"])
    found = matching([lane_farm, late_fight, lane_death], "died", "laning")
    assert found[0] is lane_death and late_fight not in found
    assert matching([late_fight], "regular", "laning") == []


def test_frames_at_reads_a_real_video(tmp_path):
    av = pytest.importorskip("av")
    pytest.importorskip("PIL")
    import numpy as np

    path = tmp_path / "clip.mp4"
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=10)
        stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"
        for i in range(30):
            img = np.full((48, 64, 3), i * 8, dtype=np.uint8)
            for packet in stream.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    frames = lessons.frames_at(path, [0.5, 2.0])
    assert len(frames) == 2 and all(f[:2] == b"\xff\xd8" for f in frames)


def test_export_writes_a_training_set_with_a_test_split(tmp_path):
    for v in ("video-a", "video-b"):
        folder = tmp_path / "lessons" / v
        folder.mkdir(parents=True)
        for n in range(1, 11):
            (folder / f"{n:03d}-0.jpg").write_bytes(b"img")
            lesson = Lesson("s", f"point {n}", "why", "advice", line=f"There you missed wave {n}." if n % 2 else "",
                            frames=[f"{n:03d}-0.jpg"], source=f"{v} at 0:{n:02d}")
            (folder / f"{n:03d}.json").write_text(json.dumps(lessons.asdict(lesson)))
    out = tmp_path / "training"
    train, test = lessons.export(tmp_path, out, system="SYS")
    assert (train, test) == (18, 2)
    rows = [json.loads(line) for line in (out / "train.jsonl").read_text().splitlines()]
    first = rows[0]["messages"]
    assert first[0]["role"] == "system" and first[1]["content"][0] == {"type": "image", "image": "images/video-a-001-0.jpg"}
    assert first[2]["content"][0]["text"] == "There you missed wave 1."
    assert rows[1]["messages"][2]["content"][0]["text"] == "point 2 why advice"  # no line: the card
    assert (out / "images" / "video-b-010-0.jpg").is_file()


def test_transcribe_falls_back_to_the_cpu_without_cuda(monkeypatch, tmp_path):
    import sys
    import types

    devices = []

    class Model:
        def __init__(self, name, device, compute_type):
            self.device = device
            devices.append(device)

        def transcribe(self, path, **kw):
            def segs():
                if self.device != "cpu":
                    raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
                yield types.SimpleNamespace(start=0.0, end=2.0, text="Hi")
            return segs(), None

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    assert lessons.transcribe(tmp_path / "v.mp4") == [(0.0, 2.0, "Hi")]
    assert devices == ["auto", "cpu"]


def test_the_schema_makes_the_model_write_the_card_before_skipping():
    schema = lessons.CARD_SCHEMA
    assert set(schema["required"]) == set(schema["properties"])
    assert list(schema["properties"])[-1] == "skip"
    reply = json.dumps({"situation": "Lane, wave pushed", "point": "Farm the lane, then the camps",
                        "why": "More gold", "advice": "Move to camps when the wave is pushed",
                        "line": "There you waited for the wave instead of taking the camps.",
                        "stage": "laning", "tags": ["farming"], "skip": False})
    assert card(reply, Chunk(0, 20, "x"), "v").point == "Farm the lane, then the camps"


def test_moment_times_burst_then_context():
    times = lessons.moment_times(Chunk(30, 50, "x"))
    assert times[:5] == [29.5, 29.75, 30.0, 30.25, 30.5]
    assert times[5:] == pytest.approx([30 + 20 / 3, 30 + 40 / 3, 50])
    assert lessons.moment_times(Chunk(0, 1, "x"))[0] == 0.0


def test_trained_lists_only_coach_models(monkeypatch):
    import io

    from coach import vision

    body = json.dumps({"models": [{"name": "qwen2.5vl:7b"}, {"name": "dota-coach-vision:latest"},
                                  {"name": "dota-coach-vision-v2:latest"}]}).encode()
    monkeypatch.setattr(vision.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(body))
    assert vision.trained("http://x") == ["dota-coach-vision", "dota-coach-vision-v2"]


def test_export_leaves_out_patch_bound_advice(tmp_path):
    folder = tmp_path / "lessons" / "old-video"
    folder.mkdir(parents=True)
    for n, line in enumerate(["Pick the second facet for lane.", "You stayed too far from your creeps."], 1):
        (folder / f"{n:03d}-0.jpg").write_bytes(b"img")
        lesson = Lesson("s", "p", "w", "a", line=line, frames=[f"{n:03d}-0.jpg"])
        (folder / f"{n:03d}.json").write_text(json.dumps(lessons.asdict(lesson)))
    assert lessons.export(tmp_path, tmp_path / "out", holdout=0) == (1, 0)
