"""Lessons from a coaching video you play on screen: py -m coach learn-screen NAME

For videos you can watch but not download (YouTube in the browser): while
you play the video, this records the screen (four frames a second) and what the
PC plays through its speakers (Windows loopback, with the `soundcard`
package). When the video ends (or you press Ctrl+C, or the time runs out),
it writes down what the coach said and makes lesson cards exactly like
learn-video, from the frames of each moment.

It records the main screen (Windows' "main display"). Black bars around
the video are cut off, so an ultrawide screen works too.

Fair play: this captures the screen only while the command runs, for a
coaching video. Never run it during a match of your own.

The recording is kept in the app folder's screen-recordings/ (pass
--discard to delete it once the lessons are made), and --again NAME remakes
the lessons from a kept recording.
"""

from __future__ import annotations

import bisect
import logging
import re
import shutil
import threading
import time
import wave
from collections.abc import Callable
from functools import partial
from pathlib import Path

from .vision import Frame, grab_screen

log = logging.getLogger(__name__)

FOLDER = "screen-recordings"
RATE = 16000  # what Whisper wants
FRAME_EVERY = 0.25  # four a second, like replay review
# Below this level (0..1) a second counts as silent. When a video ends, the
# speakers' loopback goes to exactly 0, while a coach's pause still carries
# the game's sound, so a short wait is enough.
SILENCE = 0.0005


class Recording:
    """Screen frames and speaker sound, on the same clock (seconds from start).

    Windows loopback hands back about 10% more sound than the time that
    passed (Castien's 5090: 1817 s of audio over 1648 s of frames), so a time
    in the sound is scaled onto the frames' clock before picking frames."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.frames_dir = folder / "frames"
        self.audio = folder / "audio.wav"
        self._scale: float | None = None

    def audio_seconds(self) -> float:
        try:
            with wave.open(str(self.audio), "rb") as wav:
                return wav.getnframes() / wav.getframerate()
        except (OSError, EOFError, wave.Error):
            return 0.0

    def scale(self) -> float:
        """Frame seconds per audio second (1.0 when they already agree)."""
        if self._scale is None:
            times, sound = self.frame_times(), self.audio_seconds()
            ratio = times[-1] / sound if times and times[-1] > 0 and sound > 0 else 1.0
            self._scale = ratio if abs(ratio - 1) > 0.01 else 1.0
            if self._scale != 1.0:
                log.info("Sound and frames drift apart: audio times x%.3f", self._scale)
        return self._scale

    def frame_times(self) -> list[float]:
        return sorted(self._paths())

    def _paths(self) -> dict[float, Path]:
        return {float(p.stem): p for p in self.frames_dir.glob("*.jpg")}

    def frames_at(self, times: list[float]) -> list[Frame]:
        """The saved frame nearest each time in the sound."""
        paths = self._paths()
        have = sorted(paths)
        scale = self.scale()
        out = []
        for t in (t * scale for t in times):
            if not have:
                break
            i = bisect.bisect_left(have, t)
            near = min(have[max(i - 1, 0):i + 1], key=lambda x: abs(x - t))
            out.append(paths[near].read_bytes())
        return out


def record(
    folder: Path,
    minutes: float = 0,
    idle: float = 10,
    grab: Callable[[], Frame | None] = partial(grab_screen, crop_bars=True),
    listen: Callable[[], Callable[[], list[float] | None]] | None = None,
    clock: Callable[[], float] = time.monotonic,
    stop: threading.Event | None = None,
    say: Callable[[str], None] = print,
) -> Recording:
    """Records until `minutes` pass, `idle` seconds of silence after the
    video started talking, Ctrl+C, or `stop` is set."""
    rec = Recording(folder)
    rec.frames_dir.mkdir(parents=True, exist_ok=True)
    stop = stop or threading.Event()
    start = clock()
    read = (listen or speaker_loopback)()

    def frames() -> None:
        next_at = 0.0
        while not stop.is_set():
            now = clock() - start
            if now >= next_at:
                frame = grab()
                if frame:
                    (rec.frames_dir / f"{now:09.2f}.jpg").write_bytes(frame)
                next_at += FRAME_EVERY
            stop.wait(0.05)

    shooter = threading.Thread(target=frames, daemon=True)
    shooter.start()
    heard_at = None
    try:
        with wave.open(str(rec.audio), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(RATE)
            while not stop.is_set():
                block = read()  # about a second of sound, -1..1
                if block is None:
                    break
                out.writeframes(_pcm16(block))
                now = clock() - start
                if block and max(abs(x) for x in block) > SILENCE:
                    if heard_at is None:
                        say("Hearing the video. Recording...")
                    heard_at = now
                if minutes and now >= minutes * 60:
                    say("Time is up.")
                    break
                if idle and heard_at is not None and now - heard_at >= idle:
                    say(f"{int(idle)} seconds of silence: the video seems to be over.")
                    break
    except KeyboardInterrupt:
        say("Stopped.")
    finally:
        stop.set()
        shooter.join(timeout=5)
    return rec


def speaker_loopback() -> Callable[[], list[float] | None]:
    """Reads what the default speakers play, a second at a time (Windows
    WASAPI loopback through the `soundcard` package)."""
    import warnings

    import soundcard as sc

    # WASAPI loopback reports a "discontinuity" whenever nothing plays or a
    # read comes a little late; the gap is tiny and Whisper doesn't mind.
    warnings.filterwarnings("ignore", message="data discontinuity in recording")
    speaker = sc.default_speaker()
    mic = sc.get_microphone(id=str(speaker.name), include_loopback=True)
    recorder = mic.recorder(samplerate=RATE, channels=1)
    recorder.__enter__()

    def read() -> list[float] | None:
        try:
            data = recorder.record(numframes=RATE)
        except Exception as exc:
            log.warning("Speaker sound stopped (%s)", exc)
            recorder.__exit__(None, None, None)
            return None
        return data.reshape(-1).tolist()

    return read


def _pcm16(block: list[float]) -> bytes:
    import array

    return array.array("h", (int(max(-1.0, min(1.0, x)) * 32767) for x in block)).tobytes()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "screen-video"


def cleanup(rec: Recording) -> None:
    shutil.rmtree(rec.folder, ignore_errors=True)
