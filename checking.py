# checking_v2.py  (on the server, save it as: checking.py)
"""
Checking layer: validate the request basics and decide the render route.

Two request kinds:

  JSON mode  : body has meta + frames[]            (as before)
  Code mode  : body has meta + code (Python text)  (NEW)
               meta.frames is a NUMBER here (how many frames to draw).
               Sending both "code" and "frames" is an error.

Rules (both kinds):
  * meta.mode  : "image" or "video". Missing -> "video".
  * meta.fps   : 15 / 20 / 25. Missing -> 15 (DEFAULT_FPS).
  * mode "image" with more than 3 frames -> switched to "video".
  * The final mode and fps are written back into plan["meta"].

Code mode extras:
  * meta.canvas.width / height required, size limited (code_runner.MAX_PIXELS)
  * meta.frames default 1, allowed 1..code_runner.MAX_FRAMES
  * code must be non-empty text, at most code_runner.MAX_CODE_BYTES

Routes returned:
  "raw_image" / "raw_video"   (JSON mode)
  "code_image" / "code_video" (code mode)

Raises PipelineError on bad input (app.py reports it to Telegram).
The "key" is removed by app.py before this module; it is never read here.
"""
import logging

from pipeline import PipelineError
from code_runner import MAX_CODE_BYTES, MAX_FRAMES, MAX_PIXELS

log = logging.getLogger("checking")

DEFAULT_FPS = 15
ALLOWED_FPS = (15, 20, 25)
MAX_IMAGE_FRAMES = 3
VALID_MODES = ("image", "video")


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
def is_code_mode(plan) -> bool:
    """True when the request carries Python code."""
    return isinstance(plan, dict) and plan.get("code") is not None


def _resolve_mode(meta: dict, frame_count: int) -> str:
    raw = meta.get("mode")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        mode = "video"
    else:
        mode = str(raw).strip().lower()
        if mode not in VALID_MODES:
            raise PipelineError(
                f"meta.mode must be 'image' or 'video', got {raw!r}"
            )

    if mode == "image" and frame_count > MAX_IMAGE_FRAMES:
        log.warning(
            "mode=image but %d frames (max %d) - switching to video",
            frame_count, MAX_IMAGE_FRAMES,
        )
        mode = "video"
    return mode


def _resolve_fps(meta: dict) -> int:
    raw = meta.get("fps")
    if raw is None:
        return DEFAULT_FPS
    if isinstance(raw, bool):
        raise PipelineError(f"meta.fps must be one of {ALLOWED_FPS}, got {raw!r}")
    try:
        fps = int(raw)
    except (TypeError, ValueError):
        raise PipelineError(f"meta.fps must be one of {ALLOWED_FPS}, got {raw!r}")
    if fps not in ALLOWED_FPS:
        raise PipelineError(f"meta.fps must be one of {ALLOWED_FPS}, got {raw!r}")
    return fps


def _canvas_size(meta: dict) -> tuple[int, int]:
    canvas = meta.get("canvas")
    if not isinstance(canvas, dict) or "width" not in canvas or "height" not in canvas:
        raise PipelineError("meta.canvas.width/height missing")
    try:
        w, h = int(canvas["width"]), int(canvas["height"])
    except (TypeError, ValueError):
        raise PipelineError("meta.canvas.width/height must be numbers")
    if w <= 0 or h <= 0:
        raise PipelineError("meta.canvas.width/height must be greater than 0")
    return w, h


def _log_holds(meta: dict) -> None:
    # Paths on hold (future): world library and video effect.
    if meta.get("use_world_library"):
        log.info("World Library is ON HOLD - using raw route")
    if meta.get("use_video_effect"):
        log.info("Video Effect is ON HOLD - using raw route")


# ---------------------------------------------------------------------------
# JSON mode
# ---------------------------------------------------------------------------
def _route_json(plan: dict, meta: dict) -> str:
    frames = plan.get("frames")
    if not isinstance(frames, list) or not frames:
        raise PipelineError("plan.frames is missing, empty or not a list")

    mode = _resolve_mode(meta, len(frames))
    fps = _resolve_fps(meta)

    meta["mode"] = mode
    meta["fps"] = fps
    _log_holds(meta)

    route = "raw_image" if mode == "image" else "raw_video"
    log.info("Checking OK (json) - mode=%s fps=%d frames=%d route=%s",
             mode, fps, len(frames), route)
    return route


# ---------------------------------------------------------------------------
# Code mode
# ---------------------------------------------------------------------------
def _resolve_frame_count(meta: dict) -> int:
    raw = meta.get("frames", 1)
    if isinstance(raw, bool):
        raise PipelineError(f"meta.frames must be a number 1..{MAX_FRAMES}, got {raw!r}")
    try:
        count = int(raw)
    except (TypeError, ValueError):
        raise PipelineError(f"meta.frames must be a number 1..{MAX_FRAMES}, got {raw!r}")
    if count < 1 or count > MAX_FRAMES:
        raise PipelineError(f"meta.frames must be 1..{MAX_FRAMES}, got {count}")
    return count


def _route_code(plan: dict, meta: dict) -> str:
    code = plan.get("code")
    if not isinstance(code, str) or not code.strip():
        raise PipelineError("code must be non-empty text")
    if len(code.encode("utf-8")) > MAX_CODE_BYTES:
        raise PipelineError(f"code is too large (max {MAX_CODE_BYTES} bytes)")
    if "frames" in plan:
        raise PipelineError(
            "send either 'code' or 'frames' (a frames list), not both; "
            "in code mode the frame count goes in meta.frames"
        )

    width, height = _canvas_size(meta)
    if width * height > MAX_PIXELS:
        raise PipelineError(
            f"canvas too large: {width}x{height} (max {MAX_PIXELS} pixels)"
        )

    total = _resolve_frame_count(meta)
    mode = _resolve_mode(meta, total)
    fps = _resolve_fps(meta)

    meta["frames"] = total
    meta["mode"] = mode
    meta["fps"] = fps
    _log_holds(meta)

    route = "code_image" if mode == "image" else "code_video"
    log.info("Checking OK (code) - mode=%s fps=%d frames=%d size=%dx%d route=%s",
             mode, fps, total, width, height, route)
    return route


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def route_request(plan: dict) -> str:
    """Validate the request, normalise meta, and pick the route."""
    if not isinstance(plan, dict):
        raise PipelineError("plan must be a JSON object")

    meta = plan.get("meta")
    if not isinstance(meta, dict):
        raise PipelineError("plan.meta is missing or not an object")

    if is_code_mode(plan):
        return _route_code(plan, meta)
    return _route_json(plan, meta)
