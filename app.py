"""
app_v2.py  (on the server, save it as: app.py)

HTTP server wrapper for the render pipeline.

Endpoints:
  GET  /, /health  -> 200 {"status":"ok", ...}                (Render health-check)
  POST /render     -> run the pipeline (sync)

Request body (JSON object):
  JSON mode : {"key": "...", "meta": {...}, "world": {...}, "frames": [...]}
  Code mode : {"key": "...", "meta": {... "frames": 90 ...}, "code": "def draw(...): ..."}

Auth:
  * The key goes in the body ("key") or in the header X-Auth-Token.
  * The key is REMOVED from the body right here. It never goes to
    checking, pipeline, the code runner, logs, Telegram or responses.
  * Keys live in the Render environment, never in code / GitHub.

Env:
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID   (required)
  RENDER_KEYS    JSON list, one entry per person/system, e.g.
                 [{"name":"lkj","key":"<long random secret>","allow":["json","code"]},
                  {"name":"friend","key":"<another secret>","allow":["json"]}]
                 "allow" can contain "json" and/or "code".
  RENDER_SECRET  (old style, optional) one full-access key.
  If neither is set: JSON mode is open (as before) but CODE MODE IS REFUSED.
  If RENDER_KEYS is set but broken: every POST is refused (fail closed).
  PORT           (auto-set by Render; default 8080)

Wrong keys: 5 failures from one IP within 10 minutes -> 10 minute block.
Returns: 200 ok | 400 bad request | 401 key | 403 not allowed |
         429 busy / blocked | 500 fail | 503 auth config error
"""
from __future__ import annotations

import datetime as _dt
import hmac
import json
import logging
import os
import sys
import threading
import time

from flask import Flask, jsonify, request

from pipeline import PipelineError, run_pipeline, validate_plan
from checking import route_request
from code_runner import MAX_CODE_BYTES
from telegram_sender import send_error_message

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger("app")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024  # 8 MB body cap

_render_lock = threading.Lock()
_state = {"running": False, "last_result": None, "last_finished_at": None}

MAX_FAILS = 5
FAIL_WINDOW_SEC = 600
BLOCK_SEC = 600
MIN_KEY_LEN = 16
_fail_lock = threading.Lock()
_fails: dict[str, list[float]] = {}
_blocked_until: dict[str, float] = {}


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _err(message: str, status: int):
    return jsonify({"ok": False, "error": message}), status


# ---------------------------------------------------------------------------
# GET — health / status only
# ---------------------------------------------------------------------------
@app.get("/")
@app.get("/health")
def health():
    return jsonify({
        "status": "ok",
        "service": "cinebox-renderer",
        "render_running": _state["running"],
        "last_result": _state["last_result"],
        "last_finished_at": _state["last_finished_at"],
    }), 200


# ---------------------------------------------------------------------------
# Keys / auth
# ---------------------------------------------------------------------------
def _load_keys() -> tuple[list[dict], bool]:
    """Return (entries, config_error). Entries: {"name","key","allow":set}."""
    entries: list[dict] = []
    raw = os.environ.get("RENDER_KEYS", "").strip()
    if raw:
        try:
            data = json.loads(raw)
            if not isinstance(data, list) or not data:
                raise ValueError("RENDER_KEYS must be a non-empty JSON list")
            for item in data:
                name = str(item["name"])
                key = str(item["key"])
                allow = set(item.get("allow", ["json"]))
                if not key or not allow <= {"json", "code"}:
                    raise ValueError(f"bad entry for {name!r}")
                if len(key) < MIN_KEY_LEN:
                    log.warning("Key for %r is shorter than %d chars", name, MIN_KEY_LEN)
                entries.append({"name": name, "key": key, "allow": allow})
        except Exception as exc:
            log.error("RENDER_KEYS config error: %s", exc)
            return [], True

    legacy = os.environ.get("RENDER_SECRET", "").strip()
    if legacy:
        entries.append({"name": "legacy", "key": legacy, "allow": {"json", "code"}})
    return entries, False


def _authenticate(provided) -> tuple[dict | None, str]:
    """Return (entry, status). status: ok | open | denied | config."""
    entries, bad_config = _load_keys()
    if bad_config:
        return None, "config"
    if not entries:
        return {"name": "open", "key": "", "allow": {"json"}}, "open"

    given = provided.encode("utf-8") if isinstance(provided, str) else b""
    matched = None
    for entry in entries:  # check all entries: no early exit
        if hmac.compare_digest(given, entry["key"].encode("utf-8")) and given:
            matched = entry
    return (matched, "ok") if matched else (None, "denied")


def _client_ip() -> str:
    # Render's proxy appends the real client address as the LAST value.
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[-1].strip() or "unknown"
    return request.remote_addr or "unknown"


def _is_blocked(ip: str) -> bool:
    with _fail_lock:
        until = _blocked_until.get(ip)
        if until and until > time.time():
            return True
        _blocked_until.pop(ip, None)
        return False


def _record_failure(ip: str) -> None:
    now = time.time()
    with _fail_lock:
        recent = [t for t in _fails.get(ip, []) if now - t < FAIL_WINDOW_SEC]
        recent.append(now)
        _fails[ip] = recent
        if len(recent) >= MAX_FAILS:
            _blocked_until[ip] = now + BLOCK_SEC
            _fails.pop(ip, None)
            log.warning("Blocking %s for %ds after %d wrong keys", ip, BLOCK_SEC, MAX_FAILS)


def _clear_failures(ip: str) -> None:
    with _fail_lock:
        _fails.pop(ip, None)


def _send_server_error(msg: str) -> None:
    """Server-level errors go straight to Telegram (never the request body)."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if token and chat_id:
        try:
            send_error_message(token, chat_id, f"Server API Error: {msg}")
        except Exception:
            log.exception("Could not send server error to Telegram")


# ---------------------------------------------------------------------------
# POST — trigger render
# ---------------------------------------------------------------------------
@app.post("/render")
def render():
    ip = _client_ip()
    if _is_blocked(ip):
        return _err("too many wrong keys, try again later", 429)

    # --- 1. Read the body (any Content-Type; must be a JSON object) --------
    raw = request.get_data(cache=True)
    if not raw or not raw.strip():
        return _err("empty body: send a JSON object", 400)
    body = request.get_json(silent=True, force=True)
    if not isinstance(body, dict):
        return _err("body is not a valid JSON object", 400)

    # --- 2. Take the key OUT of the body, then authenticate ----------------
    body_key = body.pop("key", None)
    provided = request.headers.get("X-Auth-Token") or body_key
    entry, status = _authenticate(provided)
    del provided, body_key  # the key must not live on in this function

    if status == "config":
        _send_server_error("auth config error (RENDER_KEYS is invalid)")
        return _err("server auth configuration error", 503)
    if status == "denied":
        _record_failure(ip)
        return _err("unauthorized", 401)
    _clear_failures(ip)

    # --- 3. Permission for this kind of request ----------------------------
    code = body.get("code")
    kind = "code" if code is not None else "json"
    if kind not in entry["allow"]:
        if status == "open":
            return _err("code mode needs a key: set RENDER_KEYS on the server", 403)
        return _err("this key is not allowed to use code mode", 403)
    if kind == "code":
        if not isinstance(code, str) or len(code.encode("utf-8")) > MAX_CODE_BYTES:
            return _err(f"code must be text of at most {MAX_CODE_BYTES} bytes", 400)

    # --- 4. One render at a time -------------------------------------------
    if not _render_lock.acquire(blocking=False):
        return _err("render already in progress", 429)

    try:
        _state["running"] = True
        log.info("Render triggered — who=%s kind=%s", entry["name"], kind)

        plan = validate_plan(body)

        # Routing (JSON / code, image / video)
        route = route_request(plan)
        log.info("Routing to: %s", route)

        success = run_pipeline(plan, route=route)

        _state["last_result"] = "success" if success else "failed"
        _state["last_finished_at"] = _now()

        if success:
            return jsonify({
                "ok": True,
                "result": "success",
                "finished_at": _state["last_finished_at"],
            }), 200
        return _err("pipeline failed — check Telegram/Output", 500)

    except PipelineError as exc:
        _state["last_result"] = f"validation_error: {exc}"
        _state["last_finished_at"] = _now()
        log.error("Plan validation error: %s", exc)
        _send_server_error(f"Validation Error: {exc}")
        return _err(str(exc), 400)
    except Exception as exc:
        log.exception("Unhandled error in /render")
        _state["last_result"] = f"error: {exc}"
        _state["last_finished_at"] = _now()
        _send_server_error(f"Fatal Server Error: {exc}")
        return _err(str(exc), 500)
    finally:
        _state["running"] = False
        _render_lock.release()


# ---------------------------------------------------------------------------
# Dev entrypoint (gunicorn uses `app:app` in production)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    log.info("Dev server on http://0.0.0.0:%d", port)
    app.run(host="0.0.0.0", port=port, threaded=True)
