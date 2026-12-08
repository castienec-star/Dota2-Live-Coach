import pytest
import json
import wave

from coach import lessons, screen_learn


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_records_frames_and_sound_until_the_video_goes_quiet(tmp_path):
    clock = FakeClock()
    blocks = [[0.0] * 10] * 2 + [[0.2, -0.2] * 5] * 5 + [[0.0] * 10] * 50
    said = []

    def listen():
        it = iter(blocks)

        def read():
            clock.now += 1.0
            return next(it, None)

        return read

    grabs = []

    def grab():
        grabs.append(clock.now)
        return b"jpg"

    rec = screen_learn.record(tmp_path / "rec", idle=10, grab=grab, listen=listen, clock=clock, say=said.append)
    assert "Hearing the video. Recording..." in said and any("silence" in s for s in said)
    with wave.open(str(rec.audio)) as w:
        assert w.getframerate() == 16000 and w.getnframes() == 10 * 17  # stopped 10 s after the last sound
    assert grabs  # the shooter ran


def test_frames_at_picks_the_nearest_saved_frame(tmp_path):
    rec = screen_learn.Recording(tmp_path)
    rec.frames_dir.mkdir(parents=True)
    for t in (0.0, 1.0, 2.1, 3.0):
        (rec.frames_dir / f"{t:08.1f}.jpg").write_bytes(f"f{t}".encode())
    assert rec.frame_times() == [0.0, 1.0, 2.1, 3.0]
    assert rec.frames_at([0.4, 2.0, 9.0]) == [b"f0.0", b"f2.1", b"f3.0"]


def test_frames_at_corrects_sound_that_runs_ahead(tmp_path):
    import wave

    rec = screen_learn.Recording(tmp_path)
    rec.frames_dir.mkdir(parents=True)
    for t in range(0, 101):
        (rec.frames_dir / f"{float(t):08.1f}.jpg").write_bytes(b"f%d" % t)
    with wave.open(str(rec.audio), "wb") as out:  # 110 s of sound over 100 s of frames
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(100)
        out.writeframes(b"\0\0" * 11000)
    assert rec.scale() == pytest.approx(100 / 110)
    assert rec.frames_at([110.0, 55.0]) == [b"f100", b"f50"]


def test_frames_at_leaves_matching_clocks_alone(tmp_path):
    rec = screen_learn.Recording(tmp_path)
    rec.frames_dir.mkdir(parents=True)
    (rec.frames_dir / "0100.0.jpg").write_bytes(b"x")
    assert rec.scale() == 1.0  # no sound file


def test_screen_lessons_use_the_recorded_frames(tmp_path):
    rec = screen_learn.Recording(tmp_path / "rec")
    rec.frames_dir.mkdir(parents=True)
    for t in range(40):
        (rec.frames_dir / f"{float(t):08.1f}.jpg").write_bytes(b"frame%d" % t)
    reply = json.dumps({"situation": "s", "point": "Stack the camp at x:53", "why": "w", "advice": "a",
                        "line": "l", "stage": "laning", "tags": ["stacking"], "skip": False})
    out = lessons.learn(screen_learn.Path("BSJ lane review.screen"), tmp_path, lambda p, f: reply,
                        [(10, 20, "Stack this camp now.")], grab=lambda _v, times: rec.frames_at(times),
                        say=lambda _t: None)
    assert out[0].source == "BSJ lane review at 0:10"
    folder = tmp_path / "lessons" / "bsj-lane-review"
    assert (folder / "001-0.jpg").read_bytes() in (b"frame9", b"frame10")  # half a second before the coach talks
    assert len(out[0].frames) == 8  # a burst of 5 and 3 over the stretch


def test_black_bars_around_a_video_are_cut_off():
    from PIL import Image

    from coach import vision

    screen = Image.new("RGB", (5120, 1440))  # ultrawide, black
    screen.paste(Image.new("RGB", (2560, 1440), (90, 120, 60)), (1280, 0))  # a 16:9 video in the middle
    assert vision.without_bars(screen).size == (2560, 1440)
    glow = Image.new("RGB", (5120, 1440), (30, 35, 30))  # YouTube's ambient glow beside the video
    glow.paste(Image.new("RGB", (2560, 1440), (90, 120, 60)), (1280, 0))
    assert vision.without_bars(glow).size == (2560, 1440)
    assert vision.without_bars(Image.new("RGB", (160, 90))).size == (160, 90)  # all black: unchanged
    tiny = Image.new("RGB", (1000, 1000))
    tiny.paste(Image.new("RGB", (10, 10), (200, 200, 200)), (0, 0))  # a small bright spot isn't a video
    assert vision.without_bars(tiny).size == (1000, 1000)
