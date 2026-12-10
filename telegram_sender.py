"""
telegram_sender.py — Send a rendered mp4, image, or text error to Telegram.

Design:
  * Plain HTTPS multipart upload using `requests`.
  * One shared upload helper (_upload) with retry for video AND photo.
    Retry on network errors, HTTP 5xx and 429 (rate limit).
  * Errors go out as PLAIN TEXT (no parse_mode), so any error text is
    delivered safely. Captions are plain text as well.
  * Never logs the bot token (token is also scrubbed from exception text).
  * Returns True on success, False on definitive failure; never raises for
    network/Telegram problems, so an error report can never cause a loop.
  * For 2-3 images call send_photo once per image.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import requests

log = logging.getLogger("telegram")

API_BASE = "https://api.telegram.org"
UPLOAD_TIMEOUT = (15, 120)   # (connect, read) seconds — big files, slow net
MESSAGE_TIMEOUT = 15
RETRY_DELAY_SEC = 3
MAX_RETRY_AFTER_SEC = 30     # never sleep longer than this for a 429
MAX_TEXT_LEN = 4000          # Telegram text limit is 4096


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _scrub(text: str, token: str) -> str:
    """Remove the bot token from any text before it is logged."""
    return text.replace(token, "<TOKEN>") if token else text


def _sleep(seconds: float) -> None:
    log.debug("Sleeping %.1fs before retry", seconds)
    time.sleep(seconds)


def _retry_wait(body: dict) -> float:
    """Seconds to wait before retrying (honours Telegram's retry_after)."""
    try:
        retry_after = int(body.get("parameters", {}).get("retry_after") or 0)
    except (TypeError, ValueError):
        retry_after = 0
    if retry_after > 0:
        return min(retry_after, MAX_RETRY_AFTER_SEC)
    return RETRY_DELAY_SEC


def _post_with_retry(
    method: str,
    bot_token: str,
    *,
    data: dict,
    file_field: str | None = None,
    file_path: Path | None = None,
    file_mime: str | None = None,
    json_payload: dict | None = None,
    timeout=UPLOAD_TIMEOUT,
    retries: int = 1,
) -> bool:
    """
    POST to a Telegram Bot API method.
    Returns True on HTTP 2xx + ok=true, False otherwise.
    """
    url = f"{API_BASE}/bot{bot_token}/{method}"
    safe_url = f"{API_BASE}/bot<TOKEN>/{method}"

    attempt = 0
    while attempt <= retries:
        attempt += 1
        log.info("Telegram %s attempt %d/%d — %s",
                 method, attempt, retries + 1, safe_url)

        # --- Send request --------------------------------------------
        try:
            if file_path is not None:
                with file_path.open("rb") as fh:
                    resp = requests.post(
                        url,
                        data=data,
                        files={file_field: (file_path.name, fh, file_mime)},
                        timeout=timeout,
                    )
            else:
                resp = requests.post(url, json=json_payload, timeout=timeout)
        except requests.RequestException as exc:
            log.warning("Network error on attempt %d: %s",
                        attempt, _scrub(str(exc), bot_token))
            if attempt <= retries:
                _sleep(RETRY_DELAY_SEC)
                continue
            log.error("%s failed after %d attempt(s): network", method, attempt)
            return False
        except OSError as exc:
            log.error("%s: could not read file: %s", method, exc)
            return False

        # --- Interpret response --------------------------------------
        try:
            body = resp.json()
        except ValueError:
            log.error("Non-JSON response (HTTP %d): %.200s",
                      resp.status_code, _scrub(resp.text, bot_token))
            return False

        if resp.ok and body.get("ok") is True:
            log.info("Telegram %s OK — message_id=%s",
                     method, body.get("result", {}).get("message_id"))
            return True

        status = resp.status_code
        desc = body.get("description", "")

        # Retry on 5xx and 429
        if status >= 500 or status == 429:
            will_retry = attempt <= retries
            log.warning("Transient failure (HTTP %d): %s — will %s",
                        status, desc, "retry" if will_retry else "give up")
            if will_retry:
                _sleep(_retry_wait(body))
                continue
            return False

        # Other 4xx (bad token, wrong chat, file too big...) -> no retry
        log.error("Telegram rejected %s (HTTP %d): %s", method, status, desc)
        return False

    return False


def _check_file(path: Path, who: str) -> bool:
    if not path.exists() or path.stat().st_size == 0:
        log.error("%s: file missing/empty: %s", who, path)
        return False
    return True


# ---------------------------------------------------------------------------
# 1. Video sender
# ---------------------------------------------------------------------------
def send_video(
    bot_token: str,
    chat_id: str,
    video_path: str | Path,
    *,
    caption: str = "",
    retries: int = 1,
) -> bool:
    """Upload `video_path` via sendVideo. Caption is plain text."""
    path = Path(video_path)
    if not _check_file(path, "send_video"):
        return False
    log.info("send_video: %s (%.2f MB)", path.name,
             path.stat().st_size / (1024 * 1024))
    return _post_with_retry(
        "sendVideo",
        bot_token,
        data={
            "chat_id": chat_id,
            "caption": caption,
            "supports_streaming": "true",
        },
        file_field="video",
        file_path=path,
        file_mime="video/mp4",
        retries=retries,
    )


# ---------------------------------------------------------------------------
# 2. Photo sender (one call per image; pipeline calls it for each of 1-3)
# ---------------------------------------------------------------------------
def send_photo(
    bot_token: str,
    chat_id: str,
    image_path: str | Path,
    caption: str = "",
    retries: int = 1,
) -> bool:
    """Upload an image via sendPhoto. Caption is plain text."""
    path = Path(image_path)
    if not _check_file(path, "send_photo"):
        return False
    return _post_with_retry(
        "sendPhoto",
        bot_token,
        data={"chat_id": chat_id, "caption": caption},
        file_field="photo",
        file_path=path,
        file_mime="image/png",
        retries=retries,
    )


# ---------------------------------------------------------------------------
# 3. Error message sender — PLAIN TEXT (no parse_mode)
# ---------------------------------------------------------------------------
def send_error_message(
    bot_token: str,
    chat_id: str,
    error_text: str,
    retries: int = 1,
) -> bool:
    """
    Send a text error to Telegram. No parse_mode, so characters like
    _ * [ ` < & in the error text can never make Telegram reject it.
    """
    if not bot_token or not chat_id:
        log.error("Cannot send error: bot_token or chat_id missing")
        return False

    text = f"❌ CineBox Error:\n\n{error_text}"
    if len(text) > MAX_TEXT_LEN:
        text = text[:MAX_TEXT_LEN] + "\n... (truncated)"

    return _post_with_retry(
        "sendMessage",
        bot_token,
        data={},
        json_payload={"chat_id": chat_id, "text": text},
        timeout=MESSAGE_TIMEOUT,
        retries=retries,
    )
