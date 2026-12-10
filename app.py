"""
app.py — HTTP server wrapper for the render pipeline.

Endpoints:
  GET  /              → health info (same as /health)
  GET  /health        → 200 {"status":"ok", ...}          ← Render health-check
  POST /render        → run pipeline (sync, ~15-30s)
       Body: optional JSON plan (whole object). If empty → ./plan.json
       Header: X-Auth-Token  (required if RENDER_SECRET env is set)
       Returns: 200 ok | 400 bad plan | 401 auth | 429 already running | 500 fail

Env:
  TELEGRAM_BOT_TOKEN  (required)
  TELEGRAM_CHAT_ID    (required)
  RENDER_SECRET       (optional; if set, POST must send X-Auth-Token)
  PORT                (auto-set by Render; default 8080)
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
import sys
import threading
from pathlib import Path

from flask import Flask, jsonify, request

from pipeline import (
    PipelineError,
    load_plan_file,
    run_pipeline,
    validate_plan,
)
from checking import route_request
from telegram_sender import send_error_message

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger("app")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024  # 32 MB body cap

_render_lock = threading.Lock()
_state = {"running": False, "last_result": None, "last_finished_at": None}


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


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
# POST — trigger render
# ---------------------------------------------------------------------------
def _check_auth() -> bool:
    expected = os.environ.get("RENDER_SECRET", "").strip()
    if not expected:
        return True
    got = request.headers.get("X-Auth-Token", "")
    return got == expected

def _send_server_error(msg: str):
    """सर्वर लेवल एरर (जैसे गलत JSON) सीधे टेलीग्राम पर भेजने के लिए।"""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if token and chat_id:
        send_error_message(token, chat_id, f"Server API Error: {msg}")


@app.post("/render")
def render():
    if not _check_auth():
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    if not _render_lock.acquire(blocking=False):
        return jsonify({"ok": False, "error": "render already in progress"}), 429

    try:
        _state["running"] = True

        # Plan source: JSON body (if any), else ./plan.json
        body = request.get_json(silent=True) if request.is_json else None
        if body:
            plan = validate_plan(body)
            log.info("Render triggered — plan from POST body")
        else:
            plan_path = Path(request.args.get("json", "plan.json"))
            plan = load_plan_file(plan_path)
            log.info("Render triggered — plan from file: %s", plan_path)

        # 1. चेकिंग लेयर (Routing)
        route = route_request(plan)
        log.info("Routing to: %s", route)

        # 2. पाइपलाइन रन करें
        success = run_pipeline(plan, route=route)
        
        _state["last_result"] = "success" if success else "failed"
        _state["last_finished_at"] = _now()

        if success:
            return jsonify({
                "ok": True,
                "result": "success",
                "finished_at": _state["last_finished_at"],
            }), 200
        return jsonify({"ok": False, "error": "pipeline failed — check Telegram/Output"}), 500

    except PipelineError as exc:
        _state["last_result"] = f"validation_error: {exc}"
        _state["last_finished_at"] = _now()
        log.error("Plan validation error: %s", exc)
        _send_server_error(f"Validation Error: {exc}")
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        log.exception("Unhandled error in /render")
        _state["last_result"] = f"error: {exc}"
        _state["last_finished_at"] = _now()
        _send_server_error(f"Fatal Server Error: {exc}")
        return jsonify({"ok": False, "error": str(exc)}), 500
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
