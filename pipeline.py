"""
pipeline_v3.py  (on the server, save it as: pipeline.py)

Render pipeline core (importable, no sys.exit).

Exposes:
  load_plan_file(path) -> dict   (validated)
  validate_plan(data) -> dict    (raises PipelineError on bad schema)
  run_pipeline(plan_dict, route) -> bool
  main()                         (CLI wrapper; HTTP wrapper lives in app.py)

Routes (decided by checking.py):
  raw_image  : JSON layers  -> Cairo -> PNG per frame (max 3) -> Telegram
  raw_video  : JSON layers  -> Cairo -> FFmpeg -> mp4 -> Telegram
  code_image : user Python code -> PNG per frame (max 3) -> Telegram
  code_video : user Python code -> frames -> FFmpeg -> mp4 -> Telegram

Errors: every failure is sent to Telegram as plain text
(step + frame number if known + error + elapsed time). The request body is
not sent.

v3 change (timing):
  * Render time = time from the start of run_pipeline until the render is
    finished (just before the Telegram upload starts). Upload time and
    server wake-up time are NOT included.
  * The render time is written in the Telegram caption of every photo/video
    (plain text), e.g.  "Rendered Scene | render 42.3s | 160 frames | 20 fps | 960x540"
  * Error messages also show the elapsed time ("Time: 12.3s").
  * telegram_sender.py needs no change.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from renderer import render_frame, make_surface
from ffmpeg_writer import FFmpegWriter
from telegram_sender import send_video, send_photo, send_error_message
from code_runner import run_code_images, run_code_video, CodeRunError

LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
logging.basicConfig(
    level=logging.INFO,
    format=LOG_FORMAT,
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger("pipeline")

IMAGE_FRAME_LIMIT = 3


class PipelineError(Exception):
    """Config / schema / runtime problem the caller should know about."""


# ---------------------------------------------------------------------------
# Env / plan loading
# ---------------------------------------------------------------------------
def load_env() -> tuple[str, str]:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token:
        raise PipelineError("TELEGRAM_BOT_TOKEN is not set")
    if not chat_id:
        raise PipelineError("TELEGRAM_CHAT_ID is not set")
    log.info("Environment OK (chat_id=%s, token=<%d chars>)", chat_id, len(token))
    return token, chat_id


def _is_code_plan(data: dict) -> bool:
    return data.get("code") is not None


def _validate_canvas(meta: dict) -> tuple[int, int]:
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


def validate_plan(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise PipelineError("plan must be a JSON object")

    meta = data.get("meta")
    if not isinstance(meta, dict):
        raise PipelineError("plan.meta is missing or not an object")
    w, h = _validate_canvas(meta)

    if _is_code_plan(data):
        # Code mode: frame count / limits are checked in checking.py.
        if not isinstance(data["code"], str) or not data["code"].strip():
            raise PipelineError("code must be non-empty text")
        log.info("Plan validated (code) — canvas=%sx%s fps=%s frames=%s",
                 w, h, meta.get("fps", 15), meta.get("frames", 1))
        return data

    # JSON mode ("world" is optional for now; world library is on hold).
    if "frames" not in data:
        raise PipelineError("plan missing required keys: ['frames'] (or send 'code')")
    frames = data["frames"]
    if not isinstance(frames, list) or not frames:
        raise PipelineError("frames[] is empty or not a list")

    log.info("Plan validated (json) — canvas=%sx%s fps=%s frames=%d lines=%s",
             w, h, meta.get("fps", 15), len(frames), meta.get("lines", "?"))
    return data


def load_plan_file(path: Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise PipelineError(f"plan file not found: {path.resolve()}")
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        raise PipelineError(f"invalid JSON in {path}: {exc}") from exc
    return validate_plan(data)


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------
def run_pipeline(plan: dict[str, Any], route: str = "raw_video") -> bool:
    """Render + upload. Returns True on success, False on any failure."""
    t_start = time.monotonic()

    # Setup (Env & Validation)
    try:
        token, chat_id = load_env()
        plan = validate_plan(plan)
    except PipelineError as exc:
        log.error("Setup error: %s", exc)
        _send_direct_error(f"Step: setup\nError: {exc}")
        return False

    meta = plan["meta"]
    width, height = _validate_canvas(meta)
    fps = int(meta.get("fps", 15))

    # ---- Code routes -------------------------------------------------------
    if route in ("code_image", "code_video"):
        if not _is_code_plan(plan):
            _report(token, chat_id, "setup", f"route {route} needs a 'code' field",
                    t_start=t_start)
            return False
        total = int(meta.get("frames", 1))
        if route == "code_image":
            return _run_code_image(plan["code"], width, height, total,
                                   token, chat_id, t_start)
        return _run_code_video(plan["code"], width, height, total, fps,
                               token, chat_id, t_start)

    # ---- JSON routes -------------------------------------------------------
    frames = plan.get("frames")
    if not isinstance(frames, list) or not frames:
        _report(token, chat_id, "setup", f"route {route} needs a frames[] list",
                t_start=t_start)
        return False

    try:
        lines_map = {e["line"]: e["text"] for e in plan.get("plan", [])}
    except (TypeError, KeyError) as exc:
        log.error("Bad plan[] entries: %s", exc)
        _report(token, chat_id, "setup",
                f"plan[] entries need 'line' and 'text' ({exc!r})", t_start=t_start)
        return False

    world = plan.get("world")
    if not isinstance(world, dict):
        world = {}  # world is optional -> renderer falls back to black

    try:
        surface = make_surface(width, height)
    except Exception as exc:
        log.exception("make_surface failed")
        _report(token, chat_id, "setup (canvas)", _exc_text(exc), t_start=t_start)
        return False

    if route == "raw_image":
        return _run_image(surface, frames, lines_map, world, token, chat_id,
                          width, height, t_start)
    return _run_video(surface, frames, lines_map, world, token, chat_id,
                      width, height, fps, t_start)


# ---------------------------------------------------------------------------
# JSON route 1: Image (every frame, max 3 -> Telegram directly)
# ---------------------------------------------------------------------------
def _run_image(surface, frames, lines_map, world, token, chat_id,
               width, height, t_start) -> bool:
    use_frames = frames[:IMAGE_FRAME_LIMIT]
    total = len(use_frames)
    log.info("Mode: Image. Rendering %d frame(s)...", total)

    paths: list[str] = []
    current = None
    try:
        stamp = int(time.time())
        for idx, frame_obj in enumerate(use_frames, start=1):
            current = idx
            render_frame(surface=surface, frame_obj=frame_obj,
                         lines_map=lines_map, world=world)
            out_path = f"/tmp/render_{stamp}_{idx}.png"
            surface.write_to_png(out_path)
            paths.append(out_path)
            log.info("Image saved: %s", out_path)
    except Exception as exc:
        log.exception("Image render failed")
        _report(token, chat_id, "render (image)", _exc_text(exc), current, total,
                t_start=t_start)
        _cleanup(paths)
        return False

    ok = _send_photos(paths, token, chat_id, t_start, f"{width}x{height}")
    _cleanup(paths)
    return ok


# ---------------------------------------------------------------------------
# JSON route 2: Video (Cairo -> FFmpeg -> Telegram)
# ---------------------------------------------------------------------------
def _run_video(surface, frames, lines_map, world, token, chat_id,
               width, height, fps, t_start) -> bool:
    out_fd, out_path = tempfile.mkstemp(prefix="render_", suffix=".mp4", dir="/tmp")
    os.close(out_fd)
    log.info("Output video file: %s", out_path)

    writer = FFmpegWriter(output_path=out_path, width=width, height=height, fps=fps)

    total = len(frames)
    stage = "ffmpeg start"
    current = None
    try:
        writer.start()
        stage = "render (video)"
        for idx, frame_obj in enumerate(frames):
            current = idx + 1
            render_frame(surface=surface, frame_obj=frame_obj,
                         lines_map=lines_map, world=world)
            surface.flush()
            writer.write_frame(surface.get_data())
            if idx % 15 == 0 or idx == total - 1:
                log.info("Rendered frame %d/%d", idx + 1, total)
        stage = "ffmpeg finish"
        current = None
        writer.finish()
    except Exception as exc:
        log.exception("Render/encode failed")
        try:
            writer.kill()
        except Exception:
            pass
        _safe_unlink(out_path)
        _report(token, chat_id, stage, _exc_text(exc), current,
                total if current else None, t_start=t_start)
        return False

    return _deliver_video(out_path, token, chat_id, t_start,
                          total, fps, width, height)


# ---------------------------------------------------------------------------
# Code route 1: Image (user code -> PNG -> Telegram)
# ---------------------------------------------------------------------------
def _run_code_image(code, width, height, total, token, chat_id, t_start) -> bool:
    total = min(total, IMAGE_FRAME_LIMIT)
    log.info("Mode: Code Image. Running code for %d frame(s)...", total)
    out_dir = tempfile.mkdtemp(prefix="img_", dir="/tmp")
    try:
        try:
            paths = run_code_images(code, width, height, total, out_dir)
        except CodeRunError as exc:
            log.error("Code run failed: %s", exc)
            _report(token, chat_id, "code run (image)", str(exc), exc.frame, total,
                    t_start=t_start)
            return False
        except Exception as exc:
            log.exception("Code image failed")
            _report(token, chat_id, "code run (image)", _exc_text(exc),
                    t_start=t_start)
            return False
        return _send_photos(paths, token, chat_id, t_start, f"{width}x{height}")
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Code route 2: Video (user code -> frames -> FFmpeg -> Telegram)
# ---------------------------------------------------------------------------
def _run_code_video(code, width, height, total, fps, token, chat_id, t_start) -> bool:
    out_fd, out_path = tempfile.mkstemp(prefix="render_", suffix=".mp4", dir="/tmp")
    os.close(out_fd)
    log.info("Mode: Code Video. %d frame(s) @ %dfps -> %s", total, fps, out_path)

    writer = FFmpegWriter(output_path=out_path, width=width, height=height, fps=fps)

    stage = "ffmpeg start"
    try:
        writer.start()
        stage = "code run (video)"
        run_code_video(code, width, height, total, writer.write_frame)
        stage = "ffmpeg finish"
        writer.finish()
    except CodeRunError as exc:
        log.error("Code run failed: %s", exc)
        _abort_video(writer, out_path)
        _report(token, chat_id, "code run (video)", str(exc), exc.frame, total,
                t_start=t_start)
        return False
    except Exception as exc:
        log.exception("Code video failed")
        _abort_video(writer, out_path)
        _report(token, chat_id, stage, _exc_text(exc), t_start=t_start)
        return False

    return _deliver_video(out_path, token, chat_id, t_start,
                          total, fps, width, height)


# ---------------------------------------------------------------------------
# Shared delivery helpers
# ---------------------------------------------------------------------------
def _caption(label: str, render_sec: float, *parts: str) -> str:
    """Plain-text caption: 'label | render 12.3s | part | part'."""
    bits = [label, f"render {render_sec:.1f}s"]
    bits.extend(p for p in parts if p)
    return " | ".join(bits)


def _send_photos(paths: list[str], token: str, chat_id: str,
                 t_start: float, size_text: str) -> bool:
    # Render is finished here; freeze the render time before uploading.
    render_sec = _elapsed(t_start)
    total = len(paths)
    log.info("Render complete in %.1fs (%d image(s))", render_sec, total)
    for idx, path in enumerate(paths, start=1):
        try:
            ok = send_photo(
                token, chat_id, path,
                caption=_caption(f"CineBox Preview {idx}/{total}",
                                 render_sec, size_text),
            )
            detail = "Telegram upload failed"
        except Exception as exc:
            log.exception("Telegram raised")
            ok = False
            detail = _exc_text(exc)
        if not ok:
            _report(token, chat_id, "telegram send (image)", detail, idx, total,
                    t_start=t_start)
            return False
    return True


def _deliver_video(out_path: str, token: str, chat_id: str, t_start: float,
                   frames: int, fps: int, width: int, height: int) -> bool:
    # Render + encode are finished here; freeze the render time before upload.
    render_sec = _elapsed(t_start)
    log.info("Render complete in %.1fs → %.2f MB",
             render_sec, Path(out_path).stat().st_size / (1024 * 1024))
    try:
        ok = send_video(
            token, chat_id, out_path,
            caption=_caption("Rendered Scene", render_sec,
                             f"{frames} frames", f"{fps} fps",
                             f"{width}x{height}"),
        )
        detail = "Telegram upload failed"
    except Exception as exc:
        log.exception("Telegram raised")
        ok = False
        detail = _exc_text(exc)

    _safe_unlink(out_path)
    if not ok:
        log.error("Telegram delivery failed")
        _report(token, chat_id, "telegram send (video)", detail, t_start=t_start)
        return False

    log.info("Pipeline success in %.1fs", _elapsed(t_start))
    return True


def _abort_video(writer: FFmpegWriter, out_path: str) -> None:
    try:
        writer.kill()
    except Exception:
        pass
    _safe_unlink(out_path)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _elapsed(t_start: float) -> float:
    return time.monotonic() - t_start


def _exc_text(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


def _report(token: str, chat_id: str, step: str, detail: str,
            frame: int | None = None, total: int | None = None,
            t_start: float | None = None) -> None:
    """Send a plain-text error to Telegram: step, frame (if known), error, time."""
    lines = [f"Step: {step}"]
    if frame is not None:
        lines.append(f"Frame: {frame}/{total}" if total else f"Frame: {frame}")
    lines.append(f"Error: {detail}")
    if t_start is not None:
        lines.append(f"Time: {_elapsed(t_start):.1f}s")
    try:
        send_error_message(token, chat_id, "\n".join(lines))
    except Exception:
        log.exception("Could not send error to Telegram")


def _cleanup(paths: list[str]) -> None:
    for p in paths:
        _safe_unlink(p)


def _safe_unlink(path: str) -> None:
    try:
        os.unlink(path)
        log.info("Removed temp file: %s", path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.warning("Could not remove %s: %s", path, exc)


def _send_direct_error(error_msg: str) -> None:
    """If load_env fails, still try to send the error using raw env values."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if token and chat_id:
        try:
            send_error_message(token, chat_id, error_msg)
        except Exception:
            log.exception("Could not send error to Telegram")


# ---------------------------------------------------------------------------
# CLI (local use: `python pipeline.py --json plan.json`)
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--json", default="plan.json", type=Path)
    return p.parse_args(argv)


def main() -> int:
    # Imported here to avoid a circular import (checking imports pipeline).
    from checking import route_request

    args = parse_args()
    log.info("CLI start — json=%s", args.json)
    try:
        plan = load_plan_file(args.json)
        route = route_request(plan)
    except PipelineError as exc:
        log.error("%s", exc)
        _send_direct_error(f"Step: CLI JSON check\nError: {exc}")
        return 2

    return 0 if run_pipeline(plan, route=route) else 1


if __name__ == "__main__":
    sys.exit(main())
