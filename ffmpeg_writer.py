"""
ffmpeg_writer.py — Stream raw BGRA frames into ffmpeg → H.264 mp4.

Cairo `FORMAT_ARGB32` on little-endian produces BGRA byte order in
memory. We therefore tell ffmpeg the input pix_fmt is `bgra` and let
it convert to `yuv420p` (broad-player-compatible H.264).

yuv420p needs EVEN width and height. start() checks this first and
raises a clear error (the pipeline reports it to Telegram) instead of
letting ffmpeg fail with a confusing message.

ffmpeg's stderr goes to a temp file (not a pipe), so a chatty ffmpeg can
never fill the pipe and block the render.

Lifecycle:
    w = FFmpegWriter(path, w, h, fps)
    w.start()          → checks size, spawns ffmpeg, opens stdin pipe
    w.write_frame(...)→ per-frame raw bytes (W*H*4 each)
    w.finish()         → close stdin, wait for ffmpeg to exit 0
    w.kill()           → on error: kill proc, best-effort cleanup
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger("ffmpeg")

STDERR_TAIL_CHARS = 1500  # keep error messages short enough for Telegram


class FFmpegWriter:
    """Pipe raw frames to ffmpeg's stdin and produce an mp4 file."""

    def __init__(
        self,
        output_path: str | Path,
        width: int,
        height: int,
        fps: int,
        *,
        crf: int = 20,
        preset: str = "veryfast",
    ) -> None:
        self.output_path = Path(output_path)
        self.width = int(width)
        self.height = int(height)
        self.fps = int(fps)
        self.crf = int(crf)
        self.preset = preset
        self.frame_size = self.width * self.height * 4  # BGRA
        self.proc: subprocess.Popen | None = None
        self._stderr_file = None
        self._finished = False

    # ------------------------------------------------------------------
    # Checks
    # ------------------------------------------------------------------
    def _check_params(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError(
                f"Video size must be greater than 0, got {self.width}x{self.height}"
            )
        if self.width % 2 != 0 or self.height % 2 != 0:
            raise ValueError(
                f"Video width and height must be even numbers (yuv420p), "
                f"got {self.width}x{self.height}"
            )
        if self.fps <= 0:
            raise ValueError(f"fps must be greater than 0, got {self.fps}")

    # ------------------------------------------------------------------
    # Build the ffmpeg command
    # ------------------------------------------------------------------
    def _build_cmd(self) -> list[str]:
        return [
            "ffmpeg",
            "-hide_banner",
            "-loglevel", "warning",
            "-nostats",

            # ---- input: raw BGRA frames from stdin ----
            "-f", "rawvideo",
            "-pix_fmt", "bgra",
            "-s", f"{self.width}x{self.height}",
            "-r", str(self.fps),
            "-i", "pipe:0",

            # ---- encode: H.264 / yuv420p ----
            "-c:v", "libx264",
            "-preset", self.preset,
            "-crf", str(self.crf),
            "-pix_fmt", "yuv420p",
            "-profile:v", "high",
            "-level", "4.0",
            "-movflags", "+faststart",

            "-y",
            str(self.output_path),
        ]

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        if self.proc is not None:
            raise RuntimeError("FFmpegWriter already started")
        self._check_params()
        cmd = self._build_cmd()
        log.info("Starting ffmpeg → %s (%dx%d @ %dfps)",
                 self.output_path, self.width, self.height, self.fps)
        log.debug("ffmpeg cmd: %s", " ".join(cmd))
        self._stderr_file = tempfile.TemporaryFile()
        try:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=self._stderr_file,
                bufsize=0,  # unbuffered — we control frame writes
            )
        except FileNotFoundError as exc:
            self._close_stderr()
            raise RuntimeError("ffmpeg binary not found in PATH") from exc

    def write_frame(self, frame_bytes: bytes) -> None:
        if self.proc is None or self.proc.stdin is None:
            raise RuntimeError("write_frame() called before start()")
        if self._finished:
            raise RuntimeError("write_frame() called after finish()")
        if len(frame_bytes) != self.frame_size:
            raise ValueError(
                f"Frame size mismatch: got {len(frame_bytes)} bytes, "
                f"expected {self.frame_size} (W*H*4)"
            )
        try:
            self.proc.stdin.write(frame_bytes)
        except BrokenPipeError as exc:
            # ffmpeg exited early → give it a moment, then surface its stderr
            try:
                self.proc.wait(timeout=2)
            except Exception:
                pass
            err = self._read_stderr()
            raise RuntimeError(f"ffmpeg closed stdin early. stderr:\n{err}") from exc

    def finish(self) -> None:
        if self.proc is None or self._finished:
            return
        self._finished = True
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:
            log.exception("Error closing ffmpeg stdin")
        rc = self.proc.wait()
        if rc != 0:
            err = self._read_stderr()
            self._close_stderr()
            raise RuntimeError(f"ffmpeg exited with code {rc}. stderr:\n{err}")
        self._close_stderr()
        if not self.output_path.exists() or self.output_path.stat().st_size == 0:
            raise RuntimeError(f"ffmpeg produced empty/missing output: {self.output_path}")
        log.info("ffmpeg finished OK → %s (%.2f MB)",
                 self.output_path,
                 self.output_path.stat().st_size / (1024 * 1024))

    def kill(self) -> None:
        """Best-effort teardown on error paths. Never raises."""
        try:
            if self.proc is not None:
                if self.proc.stdin and not self._finished:
                    try:
                        self.proc.stdin.close()
                    except Exception:
                        pass
                if self.proc.poll() is None:
                    self.proc.terminate()
                    try:
                        self.proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        self.proc.kill()
                        self.proc.wait(timeout=3)
        except Exception:
            log.exception("ffmpeg kill() encountered an error (ignored)")
        finally:
            self._close_stderr()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _read_stderr(self) -> str:
        """Last part of ffmpeg's stderr (kept short for Telegram)."""
        if self._stderr_file is None:
            return ""
        try:
            self._stderr_file.flush()
            self._stderr_file.seek(0)
            text = self._stderr_file.read().decode("utf-8", errors="replace").strip()
            if len(text) > STDERR_TAIL_CHARS:
                text = "..." + text[-STDERR_TAIL_CHARS:]
            return text
        except Exception:
            return ""

    def _close_stderr(self) -> None:
        if self._stderr_file is not None:
            try:
                self._stderr_file.close()
            except Exception:
                pass
            self._stderr_file = None
