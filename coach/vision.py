"""Screen frames and a local vision model, for replay review only.

Frames are grabbed only when replay_view.ScreenGate says a replay is playing.
They stay in memory: nothing is saved to disk or sent anywhere except the
Ollama model running on this PC.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable

from . import llm

log = logging.getLogger(__name__)

# Reads game screens well; about 6 GB of graphics memory.
DEFAULT_MODEL = "qwen2.5vl:7b"
# For smaller graphics cards: about 4 GB.
LIGHT_MODEL = "gemma3:4b"
# For a big graphics card (24 GB): reasons much better about what it sees.
BIG_MODEL = "qwen3-vl:30b-a3b-instruct"  # not the default tag: that one thinks first and answers empty
# Slow per frame: replay review sends them fewer frames so comments come sooner.
BIG_MODELS = {BIG_MODEL, "qwen2.5vl:32b", "qwen3-vl:32b"}
MODELS = {
    DEFAULT_MODEL: "Qwen2.5-VL 7B (best, about 6 GB)",
    BIG_MODEL: "Qwen3-VL 30B (smartest, about 20 GB; slower on smaller cards)",
    LIGHT_MODEL: "Gemma 3 4B (lighter, about 4 GB)",
}
# Wide enough to read health bars and the minimap, small enough that a few
# frames fit in one ask (about 600 tokens each for Qwen2.5-VL).
MAX_WIDTH = 896
# Room for eight frames (about 1,000 tokens each in Ollama), the numbers and
# the instructions.
CONTEXT = 16384

Frame = bytes  # a JPEG
Grab = Callable[[], "Frame | None"]
SeeAsk = Callable[[str, "list[Frame]"], "str | None"]


GRAB_FAILS_SAID = 3  # failures in a row before the window hears about it
_failed = 0


def grab_screen(max_width: int = MAX_WIDTH, crop_bars: bool = False) -> Frame | None:
    """The main screen as a JPEG, or None where it can't be captured. With
    crop_bars, black bars around a video (a 16:9 video on an ultrawide
    screen) are cut off first, so the video keeps its detail."""
    try:
        from PIL import ImageGrab
    except ImportError:
        log.warning("Screen capture needs Pillow: py -m pip install pillow")
        return None
    global _failed
    try:
        image = ImageGrab.grab()
    except Exception as exc:  # no display, not Windows, or a moment on the secure desktop (UAC, lock screen)
        _failed += 1
        # One frame missed now and then doesn't matter (Castien saw a lone
        # "screen grab failed"): only say so when it keeps failing.
        (log.warning if _failed == GRAB_FAILS_SAID else log.debug)("Could not capture the screen (%s)", exc)
        return None
    _failed = 0
    if crop_bars:
        image = without_bars(image)
    if image.width > max_width:
        image = image.resize((max_width, round(image.height * max_width / image.width)))
    out = io.BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=80)
    return out.getvalue()


def without_bars(image, dark: int = 16, min_share: float = 0.25):
    """The image without the bars around a video; unchanged when what is
    left would be tiny (a dark scene, a black screen). On a screen wider
    than 16:9 a full-screen video fills the height in the middle, so the
    middle 16:9 is kept, whatever YouTube draws beside it (its "ambient
    mode" glow isn't black)."""
    if image.width * 9 > image.height * 16 * 1.05:
        keep = round(image.height * 16 / 9)
        left = (image.width - keep) // 2
        image = image.crop((left, 0, left + keep, image.height))
    mask = image.convert("L").point(lambda v: 255 if v > dark else 0)
    box = mask.getbbox()
    if not box:
        return image
    left, top, right, bottom = box
    if (right - left) * (bottom - top) < min_share * image.width * image.height:
        return image
    return image.crop(box)


def ollama_vision(model: str, url: str, timeout: float, system: str, num_predict: int = 120,
                  fmt: dict | None = None) -> SeeAsk:
    """Ask a local Ollama vision model about a few frames (oldest first);
    None if it is off or slow."""
    warned = False

    def ask(prompt: str, frames: list[Frame], temperature: float = 0.4, num_predict: int = num_predict) -> str | None:
        nonlocal warned
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt, "images": [base64.b64encode(f).decode() for f in frames]},
            ],
            "stream": False,
            "keep_alive": llm.KEEP_ALIVE,
            "options": {"num_predict": num_predict, "temperature": temperature, "num_ctx": CONTEXT},
        }
        if fmt is not None:
            body["format"] = fmt  # a JSON schema the reply must follow
        request = urllib.request.Request(
            url.rstrip("/") + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = json.load(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:200]
            if "not found" in detail:
                log.warning("Vision model %s not found. Install it: ollama pull %s", model, model)
            else:
                log.warning("Vision model failed: %s %s", exc.code, detail)
            return None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if not warned:
                warned = True
                log.warning("Ollama not reachable at %s (%s)", url, exc)
            return None
        content = (data.get("message") or {}).get("content", "")
        return content.strip() if fmt is not None else llm.clean(content)

    return ask


TRAINED = "dota-coach"


def trained(url: str, timeout: float = 3) -> list[str]:
    """Installed models trained on coaching videos (training/README.md
    names them dota-coach-...), newest name last."""
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/tags", timeout=timeout) as response:
            tags = json.load(response)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return []
    names = {m.get("name", "").removesuffix(":latest") for m in tags.get("models", [])}
    return sorted(n for n in names if n.startswith(TRAINED))


def installed(model: str, url: str, timeout: float = 3) -> bool | None:
    """True if Ollama has the model, False if not, None if Ollama isn't running."""
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/tags", timeout=timeout) as response:
            tags = json.load(response)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    names = {m.get("name", "") for m in tags.get("models", [])}
    return model in names or f"{model}:latest" in names
