"""
telegram_sender.py — Upload a rendered mp4, image, or text error to Telegram.

Design:
  * Plain HTTPS multipart upload using `requests`.
  * One retry on network errors or 5xx responses (for video uploads).
  * Never logs the bot token.
  * Returns True on success, False on definitive failure.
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


# ---------------------------------------------------------------------------
# 1. Video Sender (पुराना वाला, वैसा ही है)
# ---------------------------------------------------------------------------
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
# 2. Photo Sender (नया: सिंगल इमेज प्रीव्यू के लिए)
# ---------------------------------------------------------------------------
def send_photo(bot_token: str, chat_id: str, image_path: str | Path, caption: str = "") -> bool:
    """Upload an image to Telegram via sendPhoto."""
    path = Path(image_path)
    if not path.exists() or path.stat().st_size == 0:
        log.error("send_photo: file missing/empty: %s", path)
        return False

    url = f"{API_BASE}/bot{bot_token}/sendPhoto"
    safe_url = f"{API_BASE}/bot<TOKEN>/sendPhoto"
    log.info("Telegram sendPhoto — %s", safe_url)

    try:
        with path.open("rb") as fh:
            files = {"photo": (path.name, fh, "image/png")}
            data = {"chat_id": chat_id, "caption": caption}
            resp = requests.post(url, data=data, files=files, timeout=UPLOAD_TIMEOUT)
            
        body = resp.json()
        if resp.ok and body.get("ok") is True:
            log.info("Telegram Photo delivery OK")
            return True
            
        log.error("Telegram Photo rejected (HTTP %d): %s", resp.status_code, body.get("description"))
        return False
    except Exception as exc:
        log.error("sendPhoto failed: %s", exc)
        return False


# ---------------------------------------------------------------------------
# 3. Error Message Sender (नया: सिस्टम एरर टेलीग्राम पर भेजने के लिए)
# ---------------------------------------------------------------------------
def send_error_message(bot_token: str, chat_id: str, error_text: str) -> bool:
    """Send a text error message directly to Telegram."""
    if not bot_token or not chat_id:
        log.error("Cannot send error: bot_token or chat_id missing")
        return False

    url = f"{API_BASE}/bot{bot_token}/sendMessage"
    safe_url = f"{API_BASE}/bot<TOKEN>/sendMessage"
    
    # टेलीग्राम का टेक्स्ट लिमिट (4096 chars) से बचने के लिए ट्रिम करें
    safe_text = f"❌ CineBox Error:\n\n{error_text}"
    if len(safe_text) > 4000:
        safe_text = safe_text[:4000] + "\n... (truncated)"

    payload = {
        "chat_id": chat_id,
        "text": safe_text,
        "parse_mode": "Markdown"
    }

    log.info("Sending error message via Telegram — %s", safe_url)
    try:
        resp = requests.post(url, json=payload, timeout=15)
        if resp.ok and resp.json().get("ok") is True:
            return True
        log.error("Failed to send error (HTTP %d): %s", resp.status_code, resp.text)
        return False
    except Exception as exc:
        log.error("send_error_message failed: %s", exc)
        return False


# ---------------------------------------------------------------------------
def _sleep(seconds: float) -> None:
    import time
    log.debug("Sleeping %.1fs before retry", seconds)
    time.sleep(seconds)
