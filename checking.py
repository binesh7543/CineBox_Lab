# checking.py
"""
Checking layer: validate the request basics and decide the render route.

Rules:
  * meta.mode  : "image" or "video". Missing -> "video".
  * meta.fps   : 15 / 20 / 25. Missing -> 15 (DEFAULT_FPS).
  * mode "image" with more than 3 frames -> switched to "video" automatically.
  * The final mode and fps are written back into plan["meta"], so the
    pipeline always sees the resolved values.

Returns a route string: "raw_image" or "raw_video".
Raises PipelineError on bad input (app.py reports it to Telegram).
"""
import logging

from pipeline import PipelineError

log = logging.getLogger("checking")

DEFAULT_FPS = 15
ALLOWED_FPS = (15, 20, 25)
MAX_IMAGE_FRAMES = 3
VALID_MODES = ("image", "video")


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


def route_request(plan: dict) -> str:
    """Validate mode/fps/frames, normalise meta, and pick the route."""
    if not isinstance(plan, dict):
        raise PipelineError("plan must be a JSON object")

    meta = plan.get("meta")
    if not isinstance(meta, dict):
        raise PipelineError("plan.meta is missing or not an object")

    frames = plan.get("frames")
    if not isinstance(frames, list) or not frames:
        raise PipelineError("plan.frames is missing, empty or not a list")

    mode = _resolve_mode(meta, len(frames))
    fps = _resolve_fps(meta)

    # Write resolved values back so the pipeline uses the same ones.
    meta["mode"] = mode
    meta["fps"] = fps

    # Paths on hold (future): world library and video effect.
    if meta.get("use_world_library"):
        log.info("World Library is ON HOLD - using raw route")
    if meta.get("use_video_effect"):
        log.info("Video Effect is ON HOLD - using raw route")

    route = "raw_image" if mode == "image" else "raw_video"
    log.info("Checking OK - mode=%s fps=%d frames=%d route=%s",
             mode, fps, len(frames), route)
    return route
