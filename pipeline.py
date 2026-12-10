"""
pipeline.py — Render pipeline core (importable, no sys.exit).

Exposes:
  load_plan_file(path) -> dict   (validated)
  validate_plan(data) -> dict    (raises PipelineError on bad schema)
  run_pipeline(plan_dict, route) -> bool
  main()                         (CLI wrapper; HTTP wrapper lives in app.py)
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from renderer import render_frame, make_surface
from ffmpeg_writer import FFmpegWriter
from telegram_sender import send_video, send_photo, send_error_message

LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
logging.basicConfig(
    level=logging.INFO,
    format=LOG_FORMAT,
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger("pipeline")

REQUIRED_TOP_KEYS = ("meta", "world", "frames")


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


def validate_plan(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise PipelineError("plan must be a JSON object")
    missing = [k for k in REQUIRED_TOP_KEYS if k not in data]
    if missing:
        raise PipelineError(f"plan missing required keys: {missing}")
    meta = data["meta"]
    canvas = meta.get("canvas", {}) if isinstance(meta, dict) else {}
    if "width" not in canvas or "height" not in canvas:
        raise PipelineError("meta.canvas.width/height missing")
    frames = data["frames"]
    if not isinstance(frames, list) or not frames:
        raise PipelineError("frames[] is empty or not a list")
    log.info(
        "Plan validated — canvas=%sx%s fps=%s frames=%d lines=%s",
        canvas["width"], canvas["height"],
        meta.get("fps", 15), len(frames), meta.get("lines", "?"),
    )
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
# Core render (Routes: raw_image, raw_video)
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
        # एरर सीधे टेलीग्राम पर भेजें (अगर टोकन उपलब्ध है)
        _send_direct_error(f"Setup Error: {exc}")
        return False

    meta = plan["meta"]
    canvas = meta["canvas"]
    width = int(canvas["width"])
    height = int(canvas["height"])
    fps = int(meta.get("fps", 15))
    frames = plan["frames"]
    lines_map = {e["line"]: e["text"] for e in plan.get("plan", [])}
    world = plan.get("world", {})

    surface = make_surface(width, height)

    # -----------------------------------------------------------------
    # रास्ता 1: Single Image Mode (Direct to Output Area)
    # -----------------------------------------------------------------
    if route == "raw_image":
        try:
            log.info("Mode: Single Image Test. Rendering frame 1...")
            # सिर्फ पहला फ्रेम रेंडर करें
            render_frame(surface=surface, frame_obj=frames[0], lines_map=lines_map, world=world)
            
            out_path = f"/tmp/render_{int(time.time())}.png"
            surface.write_to_png(out_path)
            log.info("Image saved: %s", out_path)
            
            # टेलीग्राम पर इमेज भेजें
            ok = send_photo(token, chat_id, out_path, caption="CineBox Preview")
            _safe_unlink(out_path)
            return ok
        except Exception as exc:
            log.exception("Image Render failed")
            send_error_message(token, chat_id, f"Image Render Failed: {exc}")
            return False

    # -----------------------------------------------------------------
    # रास्ता 2: Video Mode (Cairo -> FFmpeg -> Output Area)
    # -----------------------------------------------------------------
    out_fd, out_path = tempfile.mkstemp(prefix="render_", suffix=".mp4", dir="/tmp")
    os.close(out_fd)
    log.info("Output video file: %s", out_path)

    writer = FFmpegWriter(output_path=out_path, width=width, height=height, fps=fps)

    try:
        writer.start()
        total = len(frames)
        for idx, frame_obj in enumerate(frames):
            render_frame(surface=surface, frame_obj=frame_obj,
                         lines_map=lines_map, world=world)
            surface.flush()
            writer.write_frame(surface.get_data())
            if idx % 15 == 0 or idx == total - 1:
                log.info("Rendered frame %d/%d", idx + 1, total)
        writer.finish()
    except Exception as exc:
        log.exception("Render/encode failed")
        writer.kill()
        _safe_unlink(out_path)
        # एरर सीधे टेलीग्राम पर भेजें
        send_error_message(token, chat_id, f"Video Render/Encode Failed: {exc}")
        return False

    log.info("Render complete in %.1fs → %.2f MB",
             time.monotonic() - t_start,
             Path(out_path).stat().st_size / (1024 * 1024))

    # Final Delivery
    try:
        ok = send_video(token, chat_id, out_path, caption="Rendered Scene")
    except Exception as exc:
        log.exception("Telegram raised")
        send_error_message(token, chat_id, f"Telegram Exception: {exc}")
        ok = False

    if not ok:
        log.error("Telegram delivery failed")
        _safe_unlink(out_path)
        return False

    _safe_unlink(out_path)
    log.info("Pipeline success in %.1fs", time.monotonic() - t_start)
    return True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _safe_unlink(path: str) -> None:
    try:
        os.unlink(path)
        log.info("Removed temp file: %s", path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.warning("Could not remove %s: %s", path, exc)


def _send_direct_error(error_msg: str) -> None:
    """अगर load_env फेल हो जाए तो सीधे env से टोकन निकालकर एरर भेजें।"""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if token and chat_id:
        send_error_message(token, chat_id, error_msg)


# ---------------------------------------------------------------------------
# CLI (local use: `python pipeline.py --json plan.json`)
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--json", default="plan.json", type=Path)
    return p.parse_args(argv)


def main() -> int:
    args = parse_args()
    log.info("CLI start — json=%s", args.json)
    try:
        plan = load_plan_file(args.json)
    except PipelineError as exc:
        log.error("%s", exc)
        _send_direct_error(f"CLI JSON Error: {exc}")
        return 2
    
    # CLI से रन करने पर डिफ़ॉल्ट रूप से वीडियो बनेगा
    return 0 if run_pipeline(plan, route="raw_video") else 1


if __name__ == "__main__":
    sys.exit(main())
