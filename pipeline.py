#!/usr/bin/env python3
"""
pipeline.py — Entrypoint & orchestrator for the scene-render pipeline.

Flow:
  env-check → load JSON → open ffmpeg pipe → for each frame render & write
  → close pipe → wait ffmpeg → upload to Telegram → cleanup → exit

Responsibilities kept HERE (and only here):
  * argument parsing
  * environment validation
  * JSON load + schema sanity checks
  * frame loop driving renderer + ffmpeg writer
  * orchestration of Telegram delivery + cleanup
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

# Local modules (written in later files)
from renderer import render_frame, make_surface
from ffmpeg_writer import FFmpegWriter
from telegram_sender import send_video


# --------------------------------------------------------------------------
# Logging
# --------------------------------------------------------------------------
LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
logging.basicConfig(
    level=logging.INFO,
    format=LOG_FORMAT,
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger("pipeline")


# --------------------------------------------------------------------------
# Environment
# --------------------------------------------------------------------------
def load_env() -> tuple[str, str]:
    """Read and validate Telegram credentials. Fail fast if missing."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

    if not token:
        log.error("TELEGRAM_BOT_TOKEN is not set — aborting.")
        sys.exit(2)
    if not chat_id:
        log.error("TELEGRAM_CHAT_ID is not set — aborting.")
        sys.exit(2)

    # Never log the token itself.
    log.info("Environment OK (chat_id=%s, token=<%d chars>)", chat_id, len(token))
    return token, chat_id


# --------------------------------------------------------------------------
# JSON loading & validation
# --------------------------------------------------------------------------
REQUIRED_TOP_KEYS = ("meta", "world", "frames")


def load_plan(path: Path) -> dict[str, Any]:
    """Load plan.json and verify presence of critical top-level keys."""
    if not path.exists():
        log.error("Input JSON not found: %s", path)
        sys.exit(2)

    log.info("Loading plan JSON: %s", path)
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        log.error("Invalid JSON in %s: %s", path, exc)
        sys.exit(2)

    missing = [k for k in REQUIRED_TOP_KEYS if k not in data]
    if missing:
        log.error("JSON missing required top-level keys: %s", missing)
        sys.exit(2)

    meta = data["meta"]
    if "canvas" not in meta or "width" not in meta["canvas"] or "height" not in meta["canvas"]:
        log.error("meta.canvas.width/height missing in JSON")
        sys.exit(2)

    frames = data["frames"]
    if not isinstance(frames, list) or not frames:
        log.error("frames[] is empty or not a list")
        sys.exit(2)

    log.info(
        "Plan OK — canvas=%dx%d fps=%s frames=%d lines=%s",
        meta["canvas"]["width"],
        meta["canvas"]["height"],
        meta.get("fps", 15),
        len(frames),
        meta.get("lines", "?"),
    )
    return data


# --------------------------------------------------------------------------
# Main pipeline
# --------------------------------------------------------------------------
def run(plan_path: Path) -> int:
    t_start = time.monotonic()

    # 1) env
    token, chat_id = load_env()

    # 2) plan
    plan = load_plan(plan_path)
    meta = plan["meta"]
    canvas = meta["canvas"]
    width = int(canvas["width"])
    height = int(canvas["height"])
    fps = int(meta.get("fps", 15))
    frames = plan["frames"]
    lines_map = {entry["line"]: entry["text"] for entry in plan.get("plan", [])}

    # 3) output file — named temp in /tmp
    out_fd, out_path = tempfile.mkstemp(prefix="render_", suffix=".mp4", dir="/tmp")
    os.close(out_fd)  # ffmpeg will open it
    log.info("Output file: %s", out_path)

    # 4) render + pipe to ffmpeg
    surface = make_surface(width, height)
    ctx = None  # created lazily inside render_frame? no — pass surface

    writer = FFmpegWriter(
        output_path=out_path,
        width=width,
        height=height,
        fps=fps,
    )

    try:
        writer.start()
        total = len(frames)
        for idx, frame_obj in enumerate(frames):
            frame_no = frame_obj.get("frame", idx)
            render_frame(
                surface=surface,
                frame_obj=frame_obj,
                meta=meta,
                lines_map=lines_map,
            )
            surface.flush()
            writer.write_frame(surface.get_data())

            # progress log every 15 frames (≈1 s of video @ 15 fps)
            if idx % 15 == 0 or idx == total - 1:
                log.info("Rendered frame %d/%d", idx + 1, total)

        writer.finish()
    except Exception:
        log.exception("Rendering failed — aborting")
        writer.kill()
        _safe_unlink(out_path)
        return 1

    render_secs = time.monotonic() - t_start
    log.info("Render complete in %.1fs → %s (%.2f MB)", render_secs, out_path,
             Path(out_path).stat().st_size / (1024 * 1024))

    # 5) Telegram delivery
    try:
        ok = send_video(
            bot_token=token,
            chat_id=chat_id,
            video_path=out_path,
            caption="Rendered scene",
        )
    except Exception:
        log.exception("Telegram delivery raised — cleaning up")
        _safe_unlink(out_path)
        return 1

    if not ok:
        log.error("Telegram delivery reported failure — cleaning up")
        _safe_unlink(out_path)
        return 1

    # 6) cleanup
    _safe_unlink(out_path)

    total_secs = time.monotonic() - t_start
    log.info("Pipeline finished successfully in %.1fs", total_secs)
    return 0


def _safe_unlink(path: str) -> None:
    try:
        os.unlink(path)
        log.info("Removed temp file: %s", path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.warning("Could not remove %s: %s", path, exc)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Scene render → ffmpeg → telegram pipeline")
    p.add_argument(
        "--json",
        default="plan.json",
        type=Path,
        help="Path to input plan JSON (default: plan.json)",
    )
    return p.parse_args(argv)


def main() -> int:
    args = parse_args()
    log.info("Pipeline start — json=%s", args.json)
    try:
        return run(args.json)
    except SystemExit as exc:
        return int(exc.code or 0)
    except Exception:
        log.exception("Unhandled exception")
        return 1


if __name__ == "__main__":
    sys.exit(main())
