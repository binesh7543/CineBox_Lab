"""
telegram_sender.py — Upload a rendered mp4 to Telegram via sendVideo.

Design:
  * Plain HTTPS multipart upload using `requests`.
  * One retry on network errors or 5xx responses (per planning decision).
  * Never logs the bot token.
  * Returns True on success, False on definitive failure (4xx, retry exhausted).
  * Raises only on programming errors — callers can treat False as "deliver failed".
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import requests

log = logging.getLogger("telegram")

API_BASE = "https://api.telegram.org"
UPLOAD_TIMEOUT = (15, 120)   # (connect, read) seconds — big files, slow net
RETRY_DELAY_SEC = 3


def send_video(
    bot_token: str,
    chat_id: str,
    video_path: str | Path,
    *,
    caption: str = "",
    retries: int = 1,
) -> bool:
    """
    Upload `video_path` to `chat_id` via sendVideo.

    Returns True on 2xx + ok=true, False otherwise.
    """
    path = Path(video_path)
    if not path.exists() or path.stat().st_size == 0:
        log.error("send_video: file missing/empty: %s", path)
        return False

    # Sanitize token in any URL we print
    url = f"{API_BASE}/bot{bot_token}/sendVideo"
    safe_url = f"{API_BASE}/bot<TOKEN>/sendVideo"

    attempt = 0
    while attempt <= retries:
        attempt += 1
        log.info("Telegram sendVideo attempt %d/%d — %s (%.2f MB)",
                 attempt, retries + 1, safe_url,
                 path.stat().st_size / (1024 * 1024))

        try:
            with path.open("rb") as fh:
                files = {"video": (path.name, fh, "video/mp4")}
                data = {
                    "chat_id": chat_id,
                    "caption": caption,
                    "supports_streaming": "true",
                    "parse_mode": "HTML",
                }
                resp = requests.post(
                    url,
                    data=data,
                    files=files,
                    timeout=UPLOAD_TIMEOUT,
                )
        except requests.RequestException as exc:
            log.warning("Network error on attempt %d: %s", attempt, exc)
            if attempt <= retries:
                _sleep(RETRY_DELAY_SEC)
                continue
            log.error("sendVideo failed after %d attempt(s): network", attempt)
            return False

        # --- Interpret response ------------------------------------
        try:
            body = resp.json()
        except ValueError:
            log.error("Non-JSON response (HTTP %d): %.200s",
                      resp.status_code, resp.text)
            return False

        if resp.ok and body.get("ok") is True:
            msg = body.get("result", {})
            file_id = msg.get("video", {}).get("file_id", "?")
            log.info("Telegram delivery OK — message_id=%s file_id=%s",
                     msg.get("message_id"), file_id)
            return True

        # ---- Failure paths ----
        status = resp.status_code
        desc = body.get("description", "")

        # Retry on 5xx and 429 (rate limit)
        if status >= 500 or status == 429:
            log.warning("Transient failure (HTTP %d): %s — will %s",
                        status, desc,
                        "retry" if attempt <= retries else "give up")
            if attempt <= retries:
                retry_after = body.get("parameters", {}).get("retry_after")
                _sleep(int(retry_after) if retry_after else RETRY_DELAY_SEC)
                continue
            return False

        # 4xx (bad token, wrong chat, file too big...) → no retry
        log.error("Telegram rejected upload (HTTP %d): %s", status, desc)
        return False

    return False


# ---------------------------------------------------------------------------
def _sleep(seconds: float) -> None:
    import time
    log.debug("Sleeping %.1fs before retry", seconds)
    time.sleep(seconds)
