"""
code_runner.py — Run user-supplied Python drawing code in a separate process.

Contract for the user code (the "code" field in the request body):

    def draw(ctx, frame, total, W, H):
        # ctx   : cairo.Context (fresh, black opaque background, white source)
        # frame : 0 .. total-1
        # total : number of frames
        # W, H  : canvas size in pixels
        ...

  * `cairo`, `math` and `random` are already imported for the code.
  * Any other import is allowed for now (hardening comes later).
  * print() is safe: it goes to stderr, never into the frame data.

How it works:
  parent (this module)  --spawn-->  child (same file, `--child`)
  child loads the code, calls draw() once per frame on an ARGB32 surface.
    video mode : raw BGRA bytes (W*H*4) are streamed to the parent over
                 stdout, one frame after another -> parent hands each frame
                 to a callback (FFmpegWriter.write_frame).
    image mode : child writes frame_1.png, frame_2.png ... into out_dir.

Limits (child): time limit (parent kills it), memory (RLIMIT_AS),
CPU seconds, max file size. The child gets a minimal environment
(PATH only) so Telegram token / secrets are not visible to the code.

Errors: everything raises CodeRunError(message, frame=None).
The message is short, plain text, and safe to send to Telegram.
The request body (and any key in it) is never passed to the child.
"""
from __future__ import annotations

import json
import logging
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable

log = logging.getLogger("code_runner")

DEFAULT_TIMEOUT = 240            # seconds; keep below gunicorn -t 300
MAX_CODE_BYTES = 200_000
MAX_PIXELS = 4_200_000           # e.g. 1080x1920 = 2.07M is fine
MAX_FRAMES = 900
MEMORY_LIMIT_MB = 1536
MAX_FILE_MB = 100
STDERR_TAIL_CHARS = 1200
ERR_PREFIX = "CODE_ERROR|"


class CodeRunError(Exception):
    """User code failed (error, timeout, bad output). Message is Telegram-safe."""

    def __init__(self, message: str, frame: int | None = None) -> None:
        super().__init__(message)
        self.frame = frame


# ===========================================================================
# PARENT SIDE
# ===========================================================================
def run_code_images(
    code: str,
    width: int,
    height: int,
    total: int,
    out_dir: str | Path,
    *,
    timeout: int = DEFAULT_TIMEOUT,
) -> list[str]:
    """Render `total` frames as PNG files into out_dir. Returns the paths."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    _run(code, width, height, total, "image", out_dir, None, timeout)
    paths = [str(out_dir / f"frame_{i}.png") for i in range(1, total + 1)]
    missing = [p for p in paths if not Path(p).exists() or Path(p).stat().st_size == 0]
    if missing:
        raise CodeRunError(f"Code finished but {len(missing)} image(s) were not produced")
    return paths


def run_code_video(
    code: str,
    width: int,
    height: int,
    total: int,
    on_frame: Callable[[bytes], None],
    *,
    timeout: int = DEFAULT_TIMEOUT,
) -> None:
    """Render `total` frames; call on_frame(raw_bgra_bytes) for each one."""
    _run(code, width, height, total, "video", None, on_frame, timeout)


def _check_inputs(code: str, width: int, height: int, total: int) -> None:
    if not isinstance(code, str) or not code.strip():
        raise CodeRunError("code is empty")
    if len(code.encode("utf-8")) > MAX_CODE_BYTES:
        raise CodeRunError(f"code is too large (max {MAX_CODE_BYTES} bytes)")
    if width <= 0 or height <= 0:
        raise CodeRunError(f"invalid size {width}x{height}")
    if width * height > MAX_PIXELS:
        raise CodeRunError(f"canvas too large: {width}x{height} (max {MAX_PIXELS} pixels)")
    if total < 1 or total > MAX_FRAMES:
        raise CodeRunError(f"frame count must be 1..{MAX_FRAMES}, got {total}")


def _read_exact(stream, size: int) -> bytes | None:
    """Read exactly `size` bytes, or None if the stream ended early."""
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _tail(fh) -> str:
    try:
        fh.flush()
        fh.seek(0)
        text = fh.read().decode("utf-8", errors="replace").strip()
    except Exception:
        return ""
    if len(text) > STDERR_TAIL_CHARS:
        text = "..." + text[-STDERR_TAIL_CHARS:]
    return text


def _parse_code_error(stderr_text: str) -> tuple[int | None, str] | None:
    """Find the last CODE_ERROR|frame|message line written by the child."""
    for line in reversed(stderr_text.splitlines()):
        if line.startswith(ERR_PREFIX):
            parts = line[len(ERR_PREFIX):].split("|", 1)
            if len(parts) == 2:
                try:
                    frame = int(parts[0])
                except ValueError:
                    frame = None
                return (frame if frame and frame > 0 else None), parts[1]
    return None


def _run(code, width, height, total, mode, out_dir, on_frame, timeout) -> None:
    width, height, total = int(width), int(height), int(total)
    _check_inputs(code, width, height, total)

    workdir = tempfile.mkdtemp(prefix="code_", dir="/tmp")
    stderr_file = tempfile.TemporaryFile()
    timed_out = threading.Event()
    timer = None
    proc = None
    got = 0
    rc = None

    try:
        Path(workdir, "user_code.py").write_text(code, encoding="utf-8")
        Path(workdir, "spec.json").write_text(json.dumps({
            "width": width, "height": height, "total": total, "mode": mode,
            "out_dir": str(out_dir) if out_dir else "", "timeout": int(timeout),
        }), encoding="utf-8")

        # Minimal environment: no Telegram token, no secrets.
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": workdir,
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        cmd = [sys.executable, "-I", str(Path(__file__).resolve()), "--child", workdir]
        log.info("Starting code child: mode=%s %dx%d frames=%d timeout=%ds",
                 mode, width, height, total, timeout)

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if mode == "video" else subprocess.DEVNULL,
            stderr=stderr_file,
            cwd=workdir,
            env=env,
            bufsize=0,
        )

        def _on_timeout() -> None:
            timed_out.set()
            try:
                proc.kill()
            except Exception:
                pass

        timer = threading.Timer(timeout, _on_timeout)
        timer.daemon = True
        timer.start()

        if mode == "video":
            frame_size = width * height * 4
            while got < total:
                buf = _read_exact(proc.stdout, frame_size)
                if buf is None:
                    break
                on_frame(buf)
                got += 1
                if got % 15 == 0 or got == total:
                    log.info("Code frames received: %d/%d", got, total)

        try:
            rc = proc.wait(timeout=10 if mode == "video" else None)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = proc.wait()

    finally:
        if timer is not None:
            timer.cancel()
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except Exception:
                pass
        err_text = _tail(stderr_file)
        stderr_file.close()
        shutil.rmtree(workdir, ignore_errors=True)

    # ---- decide the outcome ------------------------------------------------
    if timed_out.is_set():
        extra = f" ({got}/{total} frames done)" if mode == "video" else ""
        raise CodeRunError(f"Code timed out after {timeout}s{extra}", frame=got + 1)

    parsed = _parse_code_error(err_text)
    if parsed is not None:
        frame, message = parsed
        raise CodeRunError(message, frame=frame)

    if rc != 0:
        detail = f"\n{err_text}" if err_text else ""
        raise CodeRunError(
            f"Code process stopped unexpectedly (exit code {rc}). "
            f"Possible reasons: out of memory or crash.{detail}"
        )
    if mode == "video" and got < total:
        raise CodeRunError(f"Code produced only {got}/{total} frames", frame=got + 1)

    log.info("Code run OK (%s, %d frame(s))", mode, total)


# ===========================================================================
# CHILD SIDE  (runs as: python -I code_runner.py --child <workdir>)
# ===========================================================================
def _describe(exc: BaseException) -> str:
    """One short line: ErrorType: message, line N (source line)."""
    import traceback

    where = ""
    if isinstance(exc, SyntaxError) and exc.lineno:
        where = f", line {exc.lineno}"
    else:
        entries = [e for e in traceback.extract_tb(exc.__traceback__)
                   if e.filename.endswith("user_code.py")]
        if entries:
            last = entries[-1]
            where = f", line {last.lineno}"
            if last.line:
                where += f" ({last.line.strip()[:80]})"
    msg = f"{type(exc).__name__}: {exc}{where}"
    return msg.replace("\n", " ")[:400]


def _child_fail(frame: int, exc: BaseException) -> None:
    print(f"{ERR_PREFIX}{frame}|{_describe(exc)}", file=sys.stderr, flush=True)
    sys.exit(3)


def _child_main(workdir: str) -> None:
    spec = json.loads(Path(workdir, "spec.json").read_text(encoding="utf-8"))
    width, height = spec["width"], spec["height"]
    total, mode = spec["total"], spec["mode"]

    # Keep the frame channel clean: user print() must not reach it.
    frame_out = os.fdopen(os.dup(1), "wb", buffering=0)
    os.dup2(2, 1)

    # Resource limits (best effort).
    try:
        import resource
        mem = MEMORY_LIMIT_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        cpu = int(spec.get("timeout", DEFAULT_TIMEOUT)) + 5
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        fsize = MAX_FILE_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
    except Exception as exc:  # pragma: no cover
        print(f"warning: could not set limits: {exc}", file=sys.stderr, flush=True)

    import random
    import cairo

    source = Path(workdir, "user_code.py").read_text(encoding="utf-8")
    namespace = {"__name__": "user_code", "cairo": cairo, "math": math, "random": random}
    try:
        exec(compile(source, "user_code.py", "exec"), namespace)
    except BaseException as exc:
        _child_fail(0, exc)
    draw = namespace.get("draw")
    if not callable(draw):
        print(f"{ERR_PREFIX}0|code must define: def draw(ctx, frame, total, W, H)",
              file=sys.stderr, flush=True)
        sys.exit(3)

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    out_dir = spec.get("out_dir", "")

    for i in range(total):
        try:
            ctx = cairo.Context(surface)
            ctx.set_source_rgb(0, 0, 0)       # black opaque background
            ctx.paint()
            ctx.set_source_rgb(1, 1, 1)       # default source: white
            draw(ctx, i, total, width, height)
            surface.flush()
        except BaseException as exc:
            _child_fail(i + 1, exc)

        if mode == "image":
            surface.write_to_png(os.path.join(out_dir, f"frame_{i + 1}.png"))
        else:
            frame_out.write(surface.get_data())

    frame_out.close()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--child":
        _child_main(sys.argv[2])
    else:
        print("code_runner.py is a module; it is not meant to be run directly.")
